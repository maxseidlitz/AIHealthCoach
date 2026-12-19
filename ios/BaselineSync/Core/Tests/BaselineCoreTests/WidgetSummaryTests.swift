import XCTest
@testable import BaselineCore

func widgetSample(
    hrv: Double? = 41, sleep: Double? = 6.2, label: String? = "low"
) -> WidgetSummary {
    WidgetSummary(
        generatedAt: Date(timeIntervalSince1970: 1_764_830_520), date: "2025-12-04", dataState: .ok,
        readiness: 26, readinessLabel: label, hrvMs: hrv, hrvBaseline: 49, rhr: 58, rhrBaseline: 55,
        sleepH: sleep, sleepBaselineH: 7.25, briefLine: "Locker bleiben.",
        plan: WidgetPlanProgress(done: 1, total: 2),
        next: [WidgetNextItem(time: "17:30", title: "Lauf", kind: .plan, type: "training")])
}

final class WidgetSummaryTests: XCTestCase {
    func testDecodesSharedFixture() throws {
        let raw = try Data(contentsOf: fixtureURL("widget_summary_v1.json"))
        let s = try WidgetCoding.decode(raw)
        XCTAssertEqual(s.schemaVersion, 1)
        XCTAssertEqual(s.generatedAt, date("2026-12-04T06:42:00Z"))
        XCTAssertEqual(s.date, "2026-12-04")
        XCTAssertEqual(s.dataState, .ok)
        XCTAssertEqual(s.readiness, 26)
        XCTAssertEqual(s.readinessLabel, "low")
        XCTAssertEqual(s.hrvMs, 41)
        XCTAssertEqual(s.hrvBaseline, 49)
        XCTAssertEqual(s.rhr, 58)
        XCTAssertEqual(s.rhrBaseline, 55)
        XCTAssertEqual(s.sleepH, 6.2)
        XCTAssertEqual(s.sleepBaselineH, 7.25)
        XCTAssertEqual(s.briefLine, "Heute locker bleiben: Zone-2-Lauf statt Intervallen.")
        XCTAssertEqual(s.plan, WidgetPlanProgress(done: 1, total: 2))
        XCTAssertEqual(s.next, [
            WidgetNextItem(time: "17:30", title: "Lockerer Lauf, Zone 2", kind: .plan, type: "training"),
            WidgetNextItem(time: "18:15", title: "1 Min Atmung", kind: .healthCheck, type: "wellness"),
        ])
    }

    func testFixtureRoundTripsToSameJSONObject() throws {
        let raw = try Data(contentsOf: fixtureURL("widget_summary_v1.json"))
        let encoded = try WidgetCoding.encode(try WidgetCoding.decode(raw))
        let a = try JSONSerialization.jsonObject(with: raw) as? NSDictionary
        let b = try JSONSerialization.jsonObject(with: encoded) as? NSDictionary
        XCTAssertEqual(a, b)
    }

    func testNullValuesAndEmptyState() throws {
        let json = #"""
        {"schema_version":1,"generated_at":"2026-12-04T06:42:00Z","date":"2026-12-04","data_state":"empty",
         "readiness":null,"readiness_label":null,"hrv_ms":null,"hrv_baseline":null,"rhr":null,"rhr_baseline":null,
         "sleep_h":null,"sleep_baseline_h":null,"brief_line":null,"plan":{"done":0,"total":0},"next":[]}
        """#
        let s = try WidgetCoding.decode(Data(json.utf8))
        XCTAssertEqual(s.dataState, .empty)
        XCTAssertNil(s.readiness)
        XCTAssertNil(s.readinessLabel)
        XCTAssertNil(s.hrvMs)
        XCTAssertNil(s.briefLine)
        XCTAssertTrue(s.next.isEmpty)
    }

    func testEncodesNullsExplicitlyWithSnakeCaseKeys() throws {
        let s = WidgetSummary(generatedAt: date("2026-12-04T06:42:00Z"), date: "2026-12-04", dataState: .empty)
        let obj = try XCTUnwrap(try JSONSerialization.jsonObject(with: WidgetCoding.encode(s)) as? [String: Any])
        XCTAssertEqual(Set(obj.keys), [
            "schema_version", "generated_at", "date", "data_state", "readiness", "readiness_label", "hrv_ms",
            "hrv_baseline", "rhr", "rhr_baseline", "sleep_h", "sleep_baseline_h", "brief_line", "plan", "next",
        ])
        XCTAssertTrue(obj["hrv_ms"] is NSNull)
        XCTAssertEqual(obj["generated_at"] as? String, "2026-12-04T06:42:00Z")
    }

    func testDecimalHealthValues() throws {
        let raw = try Data(contentsOf: fixtureURL("widget_summary_v1.json"))
        var obj = try XCTUnwrap(try JSONSerialization.jsonObject(with: raw) as? [String: Any])
        obj["hrv_ms"] = 41.6
        let s = try WidgetCoding.decode(try JSONSerialization.data(withJSONObject: obj))
        XCTAssertEqual(s.hrvMs, 41.6)
    }

    func testRejectsOtherSchemaVersion() throws {
        let raw = try Data(contentsOf: fixtureURL("widget_summary_v1.json"))
        var obj = try XCTUnwrap(try JSONSerialization.jsonObject(with: raw) as? [String: Any])
        obj["schema_version"] = 2
        XCTAssertThrowsError(try WidgetCoding.decode(try JSONSerialization.data(withJSONObject: obj))) {
            XCTAssertEqual($0 as? WidgetDecodingError, .unsupportedSchema(2))
        }
    }

    func testRejectsMalformedAndUnknownKind() throws {
        XCTAssertThrowsError(try WidgetCoding.decode(Data("not json".utf8))) {
            XCTAssertEqual($0 as? WidgetDecodingError, .malformed)
        }
        let raw = try Data(contentsOf: fixtureURL("widget_summary_v1.json"))
        var obj = try XCTUnwrap(try JSONSerialization.jsonObject(with: raw) as? [String: Any])
        obj["next"] = [["time": "17:30", "title": "x", "kind": "calendar", "type": "training"]]
        XCTAssertThrowsError(try WidgetCoding.decode(try JSONSerialization.data(withJSONObject: obj))) {
            XCTAssertEqual($0 as? WidgetDecodingError, .malformed)
        }
        obj = try XCTUnwrap(try JSONSerialization.jsonObject(with: raw) as? [String: Any])
        obj.removeValue(forKey: "plan")
        XCTAssertThrowsError(try WidgetCoding.decode(try JSONSerialization.data(withJSONObject: obj)))
    }
}
