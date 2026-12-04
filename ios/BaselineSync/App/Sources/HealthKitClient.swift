import BaselineCore
import Foundation
import HealthKit

// HealthKit access. Docs:
// - HKObserverQuery:          https://developer.apple.com/documentation/healthkit/hkobserverquery
// - HKAnchoredObjectQuery:    https://developer.apple.com/documentation/healthkit/hkanchoredobjectquery
// - enableBackgroundDelivery: https://developer.apple.com/documentation/healthkit/hkhealthstore/enablebackgrounddelivery(for:frequency:withcompletion:)
// - Sleep stages:             https://developer.apple.com/documentation/healthkit/hkcategoryvaluesleepanalysis

/// One synchronised data stream. `rawValue` is also the anchor / status key.
enum SyncStream: String, CaseIterable {
    case hrv
    case restingHR = "resting_hr"
    case sleep
    case workouts
    case steps

    var title: String {
        switch self {
        case .hrv: return "HRV"
        case .restingHR: return "Ruhepuls"
        case .sleep: return "Schlaf"
        case .workouts: return "Workouts"
        case .steps: return "Schritte"
        }
    }

    var sampleType: HKSampleType {
        switch self {
        case .hrv: return HKQuantityType(.heartRateVariabilitySDNN)
        case .restingHR: return HKQuantityType(.restingHeartRate)
        case .sleep: return HKCategoryType(.sleepAnalysis)
        case .workouts: return HKObjectType.workoutType()
        case .steps: return HKQuantityType(.stepCount)   // observer trigger only; data comes from statistics
        }
    }

    /// Step counts may only be delivered hourly; everything else immediately.
    var backgroundFrequency: HKUpdateFrequency {
        self == .steps ? .hourly : .immediate
    }
}

struct HealthDelta {
    var added: [HKSample]
    var deleted: [HKDeletedObject]
    var newAnchor: HKQueryAnchor?
    var count: Int { added.count + deleted.count }
}

final class HealthKitClient {
    let store = HKHealthStore()

    static var isAvailable: Bool { HKHealthStore.isHealthDataAvailable() }

    func requestAuthorization() async throws {
        let read = Set(SyncStream.allCases.map { $0.sampleType as HKObjectType })
        try await store.requestAuthorization(toShare: Set<HKSampleType>(), read: read)
    }

    func enableBackgroundDelivery(for stream: SyncStream) async {
        // Errors (e.g. missing entitlement or authorisation) surface as sync status, not as logs.
        try? await store.enableBackgroundDelivery(for: stream.sampleType, frequency: stream.backgroundFrequency)
    }

    /// Calls `onUpdate` for every observer notification. `onUpdate` MUST call its completion handler exactly once,
    /// after the upload finished or failed; otherwise HealthKit stops delivering updates.
    func observe(_ stream: SyncStream, onUpdate: @escaping (_ done: @escaping () -> Void) -> Void) -> HKObserverQuery {
        let query = HKObserverQuery(sampleType: stream.sampleType, predicate: nil) { _, completionHandler, error in
            if error != nil {
                completionHandler()
                return
            }
            onUpdate(completionHandler)
        }
        store.execute(query)
        return query
    }

    func stop(_ query: HKObserverQuery) {
        store.stop(query)
    }

    /// Next page of changes since `anchor`, restricted to samples that start after `since`.
    func fetchDelta(stream: SyncStream, anchor: HKQueryAnchor?, since: Date, limit: Int) async throws -> HealthDelta {
        let predicate = HKQuery.predicateForSamples(withStart: since, end: nil, options: [])
        return try await withCheckedThrowingContinuation { continuation in
            let query = HKAnchoredObjectQuery(
                type: stream.sampleType, predicate: predicate, anchor: anchor, limit: limit
            ) { _, added, deleted, newAnchor, error in
                if let error {
                    continuation.resume(throwing: error)
                } else {
                    continuation.resume(returning: HealthDelta(
                        added: added ?? [], deleted: deleted ?? [], newAnchor: newAnchor))
                }
            }
            store.execute(query)
        }
    }
}

extension HealthKitClient: SleepSegmentSource {
    /// All sleep segments overlapping the window (sessions are aggregated from complete nights, not from deltas).
    func segments(from start: Date, to end: Date) async throws -> [SleepSegment] {
        let predicate = HKQuery.predicateForSamples(withStart: start, end: end, options: [])
        let samples: [HKSample] = try await withCheckedThrowingContinuation { continuation in
            let query = HKSampleQuery(
                sampleType: HKCategoryType(.sleepAnalysis), predicate: predicate,
                limit: HKObjectQueryNoLimit, sortDescriptors: nil
            ) { _, results, error in
                if let error {
                    continuation.resume(throwing: error)
                } else {
                    continuation.resume(returning: results ?? [])
                }
            }
            store.execute(query)
        }
        return samples.compactMap(HealthMapper.sleepSegment)
    }
}

extension HealthKitClient: StepBucketProvider {
    /// Hourly cumulative sums. HealthKit merges overlapping sources (iPhone + Watch) inside statistics, so
    /// the totals are not double counted.
    /// https://developer.apple.com/documentation/healthkit/hkstatisticscollectionquery
    func hourlySums(from start: Date, to end: Date) async throws -> [StepBucket] {
        let calendar = Calendar.current
        guard let anchorDate = calendar.dateInterval(of: .hour, for: start)?.start else { return [] }
        return try await withCheckedThrowingContinuation { continuation in
            let query = HKStatisticsCollectionQuery(
                quantityType: HKQuantityType(.stepCount), quantitySamplePredicate: nil,
                options: .cumulativeSum, anchorDate: anchorDate, intervalComponents: DateComponents(hour: 1))
            query.initialResultsHandler = { _, collection, error in
                if let error {
                    continuation.resume(throwing: error)
                    return
                }
                var buckets: [StepBucket] = []
                collection?.enumerateStatistics(from: anchorDate, to: end) { statistics, _ in
                    if let sum = statistics.sumQuantity()?.doubleValue(for: HKUnit.count()) {
                        buckets.append(StepBucket(start: statistics.startDate, end: statistics.endDate, count: sum))
                    }
                }
                continuation.resume(returning: buckets)
            }
            store.execute(query)
        }
    }
}

/// HealthKit objects → BaselineCore payload types. Pure mapping, no I/O.
enum HealthMapper {
    private static let perMinute = HKUnit.count().unitDivided(by: HKUnit.minute())
    private static let milliseconds = HKUnit.secondUnit(with: .milli)

    static func sample(_ s: HKSample) -> Sample? {
        guard let q = s as? HKQuantitySample else { return nil }
        guard let (type, unit, unitName) = mapping(for: q.quantityType.identifier) else { return nil }
        return Sample(type: type, uuid: q.uuid.uuidString, start: q.startDate, end: q.endDate,
                      value: q.quantity.doubleValue(for: unit), unit: unitName)
    }

    private static func mapping(for identifier: String) -> (SampleType, HKUnit, String)? {
        switch identifier {
        case HKQuantityTypeIdentifier.heartRateVariabilitySDNN.rawValue: return (.hrv, milliseconds, "ms")
        case HKQuantityTypeIdentifier.restingHeartRate.rawValue: return (.restingHR, perMinute, "count/min")
        default: return nil
        }
    }

    static func sleepSegment(_ s: HKSample) -> SleepSegment? {
        guard let c = s as? HKCategorySample,
              let value = HKCategoryValueSleepAnalysis(rawValue: c.value) else { return nil }
        let stage: SleepStage
        switch value {
        case .inBed: stage = .inBed
        case .awake: stage = .awake
        case .asleepUnspecified: stage = .asleepUnspecified
        case .asleepCore: stage = .core
        case .asleepDeep: stage = .deep
        case .asleepREM: stage = .rem
        @unknown default: return nil
        }
        return SleepSegment(uuid: c.uuid.uuidString, start: c.startDate, end: c.endDate, stage: stage)
    }

    static func workout(_ s: HKSample) -> Workout? {
        guard let w = s as? HKWorkout else { return nil }
        let energy = w.statistics(for: HKQuantityType(.activeEnergyBurned))?.sumQuantity()?.doubleValue(for: .kilocalorie())
        let avgHR = w.statistics(for: HKQuantityType(.heartRate))?.averageQuantity()?.doubleValue(for: perMinute)
        let distanceTypes: [HKQuantityTypeIdentifier] = [.distanceWalkingRunning, .distanceCycling, .distanceSwimming]
        let meters = distanceTypes.lazy
            .compactMap { w.statistics(for: HKQuantityType($0))?.sumQuantity()?.doubleValue(for: .meter()) }
            .first
        return Workout(
            uuid: w.uuid.uuidString, type: name(of: w.workoutActivityType), start: w.startDate, end: w.endDate,
            durationMin: w.duration / 60, energyKcal: energy, avgHR: avgHR, distanceKm: meters.map { $0 / 1000 })
    }

    /// English names, like Health Auto Export uses; anything else becomes "Other".
    static func name(of type: HKWorkoutActivityType) -> String {
        switch type {
        case .running: return "Running"
        case .walking: return "Walking"
        case .hiking: return "Hiking"
        case .cycling: return "Cycling"
        case .swimming: return "Swimming"
        case .yoga: return "Yoga"
        case .traditionalStrengthTraining, .functionalStrengthTraining: return "Strength Training"
        case .highIntensityIntervalTraining: return "HIIT"
        case .rowing: return "Rowing"
        case .elliptical: return "Elliptical"
        default: return "Other"
        }
    }
}
