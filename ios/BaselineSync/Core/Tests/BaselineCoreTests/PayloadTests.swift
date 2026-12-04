import XCTest
@testable import BaselineCore

final class PayloadTests: XCTestCase {
    func testFixtureDecodesAndReencodesToIdenticalJSON() throws {
        let raw = try Data(contentsOf: fixtureURL("payload_v1.json"))
        let payload = try PayloadCoding.makeDecoder().decode(Payload.self, from: raw)
        XCTAssertEqual(payload.schemaVersion, 1)
        XCTAssertEqual(payload.samples.count, 7)
        XCTAssertEqual(Set(payload.samples.map(\.type)), Set(SampleType.allCases))
        XCTAssertEqual(payload.sleep.count, 1)
        XCTAssertEqual(payload.workouts.count, 1)
        XCTAssertEqual(payload.deleted.count, 1)

        let encoded = try PayloadCoding.encode(payload)
        let a = try JSONSerialization.jsonObject(with: raw) as? NSDictionary
        let b = try JSONSerialization.jsonObject(with: encoded) as? NSDictionary
        XCTAssertNotNil(a)
        XCTAssertEqual(a, b)
    }

    func testExactEncodingOfSmallPayload() throws {
        var p = Payload(device: "iPhone15,2")
        p.samples = [Sample(type: .hrv, uuid: "u1", start: date("2026-12-04T05:31:00Z"),
                            end: date("2026-12-04T05:31:00Z"), value: 48.5, unit: "ms")]
        p.deleted = ["d1"]
        let json = String(decoding: try PayloadCoding.encode(p), as: UTF8.self)
        XCTAssertEqual(
            json,
            #"{"deleted":["d1"],"device":"iPhone15,2","samples":[{"end":"2026-12-04T05:31:00Z","start":"2026-12-04T05:31:00Z","type":"hrv","unit":"ms","uuid":"u1","value":48.5}],"schema_version":1,"sleep":[],"workouts":[]}"#
        )
    }

    func testOptionalFieldsAreOmittedWhenNil() throws {
        var p = Payload()
        p.sleep = [SleepSession(uuid: "x", start: date("2026-12-04T00:00:00Z"), end: date("2026-12-04T08:00:00Z"), asleepMin: 400)]
        p.workouts = [Workout(uuid: "w", type: "Yoga", start: date("2026-12-04T00:00:00Z"), end: date("2026-12-04T00:30:00Z"), durationMin: 30)]
        let json = String(decoding: try PayloadCoding.encode(p), as: UTF8.self)
        XCTAssertFalse(json.contains("device"))
        XCTAssertFalse(json.contains("deep_min"))
        XCTAssertFalse(json.contains("energy_kcal"))
        XCTAssertTrue(json.contains("\"asleep_min\":400"))
        XCTAssertTrue(json.contains("\"duration_min\":30"))
    }

    func testDatesAreUTCWithZEvenForFractionalInput() throws {
        let d = Date(timeIntervalSince1970: 1_764_826_260.75)
        XCTAssertTrue(PayloadCoding.string(from: d).hasSuffix("Z"))
        XCTAssertFalse(PayloadCoding.string(from: d).contains("."))
        XCTAssertNotNil(PayloadCoding.date(from: "2026-12-04T05:31:00.250Z"))
        XCTAssertNotNil(PayloadCoding.date(from: "2026-12-04T06:31:00+01:00"))
        XCTAssertNil(PayloadCoding.date(from: "yesterday"))
    }

    func testSampleTypeRawValuesMatchServerContract() {
        XCTAssertEqual(
            Set(SampleType.allCases.map(\.rawValue)),
            ["hrv", "resting_hr", "heart_rate", "steps", "active_energy", "vo2max", "respiratory_rate"])
    }
}
