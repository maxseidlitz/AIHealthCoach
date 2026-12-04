import Foundation

// Wire format of POST /ingest/ios, schema version 1. Contract: docs/loop/m7-plan.md ("Server-Vertrag"),
// server fixture server/tests/fixtures/ios/payload_v1.json (identical to Tests/Fixtures/payload_v1.json).

public let payloadSchemaVersion = 1

/// Allowed `type` values of a quantity sample (server contract).
public enum SampleType: String, Codable, CaseIterable, Equatable {
    case hrv
    case restingHR = "resting_hr"
    case heartRate = "heart_rate"
    case steps
    case activeEnergy = "active_energy"
    case vo2max
    case respiratoryRate = "respiratory_rate"
}

public struct Sample: Codable, Equatable {
    public var type: SampleType
    public var uuid: String
    public var start: Date
    public var end: Date
    public var value: Double
    public var unit: String

    public init(type: SampleType, uuid: String, start: Date, end: Date, value: Double, unit: String) {
        self.type = type
        self.uuid = uuid
        self.start = start
        self.end = end
        self.value = value
        self.unit = unit
    }
}

public struct SleepSession: Codable, Equatable {
    public var uuid: String
    public var start: Date
    public var end: Date
    public var asleepMin: Int
    public var deepMin: Int?
    public var remMin: Int?
    public var coreMin: Int?
    public var awakeMin: Int?

    public init(
        uuid: String, start: Date, end: Date, asleepMin: Int,
        deepMin: Int? = nil, remMin: Int? = nil, coreMin: Int? = nil, awakeMin: Int? = nil
    ) {
        self.uuid = uuid
        self.start = start
        self.end = end
        self.asleepMin = asleepMin
        self.deepMin = deepMin
        self.remMin = remMin
        self.coreMin = coreMin
        self.awakeMin = awakeMin
    }

    enum CodingKeys: String, CodingKey {
        case uuid, start, end
        case asleepMin = "asleep_min"
        case deepMin = "deep_min"
        case remMin = "rem_min"
        case coreMin = "core_min"
        case awakeMin = "awake_min"
    }
}

public struct Workout: Codable, Equatable {
    public var uuid: String
    public var type: String
    public var start: Date
    public var end: Date
    public var durationMin: Double
    public var energyKcal: Double?
    public var avgHR: Double?
    public var distanceKm: Double?

    public init(
        uuid: String, type: String, start: Date, end: Date, durationMin: Double,
        energyKcal: Double? = nil, avgHR: Double? = nil, distanceKm: Double? = nil
    ) {
        self.uuid = uuid
        self.type = type
        self.start = start
        self.end = end
        self.durationMin = durationMin
        self.energyKcal = energyKcal
        self.avgHR = avgHR
        self.distanceKm = distanceKm
    }

    enum CodingKeys: String, CodingKey {
        case uuid, type, start, end
        case durationMin = "duration_min"
        case energyKcal = "energy_kcal"
        case avgHR = "avg_hr"
        case distanceKm = "distance_km"
    }
}

public struct Payload: Codable, Equatable {
    public var schemaVersion: Int
    public var device: String?
    public var samples: [Sample]
    public var sleep: [SleepSession]
    public var workouts: [Workout]
    public var deleted: [String]

    public init(
        device: String? = nil, samples: [Sample] = [], sleep: [SleepSession] = [],
        workouts: [Workout] = [], deleted: [String] = []
    ) {
        self.schemaVersion = payloadSchemaVersion
        self.device = device
        self.samples = samples
        self.sleep = sleep
        self.workouts = workouts
        self.deleted = deleted
    }

    /// Total number of entries across all lists.
    public var entryCount: Int { samples.count + sleep.count + workouts.count + deleted.count }
    public var isEmpty: Bool { entryCount == 0 }

    enum CodingKeys: String, CodingKey {
        case schemaVersion = "schema_version"
        case device, samples, sleep, workouts, deleted
    }
}

/// JSON coding with ISO-8601 UTC timestamps ("2026-12-04T05:31:00Z", whole seconds).
public enum PayloadCoding {
    private static func makeFormatter(fractional: Bool) -> ISO8601DateFormatter {
        let f = ISO8601DateFormatter()
        f.timeZone = TimeZone(identifier: "UTC") ?? TimeZone(secondsFromGMT: 0)!
        f.formatOptions = fractional ? [.withInternetDateTime, .withFractionalSeconds] : [.withInternetDateTime]
        return f
    }

    public static func string(from date: Date) -> String {
        makeFormatter(fractional: false).string(from: date)
    }

    public static func date(from string: String) -> Date? {
        makeFormatter(fractional: false).date(from: string) ?? makeFormatter(fractional: true).date(from: string)
    }

    /// Deterministic output (sorted keys, no escaped slashes).
    public static func makeEncoder() -> JSONEncoder {
        let e = JSONEncoder()
        e.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        e.dateEncodingStrategy = .custom { date, encoder in
            var c = encoder.singleValueContainer()
            try c.encode(PayloadCoding.string(from: date))
        }
        return e
    }

    public static func makeDecoder() -> JSONDecoder {
        let d = JSONDecoder()
        d.dateDecodingStrategy = .custom { decoder in
            let c = try decoder.singleValueContainer()
            let s = try c.decode(String.self)
            guard let date = PayloadCoding.date(from: s) else {
                throw DecodingError.dataCorruptedError(in: c, debugDescription: "invalid ISO-8601 date")
            }
            return date
        }
        return d
    }

    public static func encode(_ payload: Payload) throws -> Data {
        try makeEncoder().encode(payload)
    }
}
