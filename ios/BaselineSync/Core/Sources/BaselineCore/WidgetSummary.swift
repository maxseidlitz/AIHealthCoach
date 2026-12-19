import Foundation

/// Response of `GET /widget/summary` (contract: docs/loop/m10-plan.md, "Server-Vertrag").
/// Values are `nil` when the server cannot compute them. Never log instances of this type.
public struct WidgetSummary: Codable, Equatable {
    public static let supportedSchemaVersion = 1

    public var schemaVersion: Int
    public var generatedAt: Date
    /// Local day of the summary, `YYYY-MM-DD` (Europe/Berlin).
    public var date: String
    public var dataState: WidgetDataState
    public var readiness: Int?
    /// `good|limited|low` or `nil`; see `WidgetFormatter.tier(for:)`.
    public var readinessLabel: String?
    public var hrvMs: Double?
    public var hrvBaseline: Double?
    public var rhr: Double?
    public var rhrBaseline: Double?
    public var sleepH: Double?
    public var sleepBaselineH: Double?
    public var briefLine: String?
    public var plan: WidgetPlanProgress
    public var next: [WidgetNextItem]

    public init(
        schemaVersion: Int = WidgetSummary.supportedSchemaVersion, generatedAt: Date, date: String,
        dataState: WidgetDataState, readiness: Int? = nil, readinessLabel: String? = nil,
        hrvMs: Double? = nil, hrvBaseline: Double? = nil, rhr: Double? = nil, rhrBaseline: Double? = nil,
        sleepH: Double? = nil, sleepBaselineH: Double? = nil, briefLine: String? = nil,
        plan: WidgetPlanProgress = WidgetPlanProgress(done: 0, total: 0), next: [WidgetNextItem] = []
    ) {
        self.schemaVersion = schemaVersion
        self.generatedAt = generatedAt
        self.date = date
        self.dataState = dataState
        self.readiness = readiness
        self.readinessLabel = readinessLabel
        self.hrvMs = hrvMs
        self.hrvBaseline = hrvBaseline
        self.rhr = rhr
        self.rhrBaseline = rhrBaseline
        self.sleepH = sleepH
        self.sleepBaselineH = sleepBaselineH
        self.briefLine = briefLine
        self.plan = plan
        self.next = next
    }

    enum CodingKeys: String, CodingKey {
        case schemaVersion = "schema_version"
        case generatedAt = "generated_at"
        case date
        case dataState = "data_state"
        case readiness
        case readinessLabel = "readiness_label"
        case hrvMs = "hrv_ms"
        case hrvBaseline = "hrv_baseline"
        case rhr
        case rhrBaseline = "rhr_baseline"
        case sleepH = "sleep_h"
        case sleepBaselineH = "sleep_baseline_h"
        case briefLine = "brief_line"
        case plan, next
    }

    /// Nullable fields are always written (as `null`), matching the server contract.
    public func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(schemaVersion, forKey: .schemaVersion)
        try c.encode(generatedAt, forKey: .generatedAt)
        try c.encode(date, forKey: .date)
        try c.encode(dataState, forKey: .dataState)
        try c.encode(readiness, forKey: .readiness)
        try c.encode(readinessLabel, forKey: .readinessLabel)
        try c.encode(hrvMs, forKey: .hrvMs)
        try c.encode(hrvBaseline, forKey: .hrvBaseline)
        try c.encode(rhr, forKey: .rhr)
        try c.encode(rhrBaseline, forKey: .rhrBaseline)
        try c.encode(sleepH, forKey: .sleepH)
        try c.encode(sleepBaselineH, forKey: .sleepBaselineH)
        try c.encode(briefLine, forKey: .briefLine)
        try c.encode(plan, forKey: .plan)
        try c.encode(next, forKey: .next)
    }
}

public enum WidgetDataState: String, Codable, Equatable {
    case ok
    case empty
}

public struct WidgetPlanProgress: Codable, Equatable {
    public var done: Int
    public var total: Int

    public init(done: Int, total: Int) {
        self.done = done
        self.total = total
    }
}

public enum WidgetItemKind: String, Codable, Equatable {
    case plan
    case healthCheck = "health_check"
}

public struct WidgetNextItem: Codable, Equatable {
    /// Local time `HH:MM` (Europe/Berlin).
    public var time: String
    public var title: String
    public var kind: WidgetItemKind
    /// Plan entry type, e.g. `training`, `wellness`.
    public var type: String

    public init(time: String, title: String, kind: WidgetItemKind, type: String) {
        self.time = time
        self.title = title
        self.kind = kind
        self.type = type
    }
}

public enum WidgetDecodingError: Error, Equatable {
    case malformed
    case unsupportedSchema(Int)
}

public enum WidgetCoding {
    private struct VersionProbe: Decodable {
        let schemaVersion: Int
        enum CodingKeys: String, CodingKey { case schemaVersion = "schema_version" }
    }

    /// Decodes a summary; rejects other schema versions instead of misreading them.
    public static func decode(_ data: Data) throws -> WidgetSummary {
        let decoder = PayloadCoding.makeDecoder()
        guard let probe = try? decoder.decode(VersionProbe.self, from: data) else {
            throw WidgetDecodingError.malformed
        }
        guard probe.schemaVersion == WidgetSummary.supportedSchemaVersion else {
            throw WidgetDecodingError.unsupportedSchema(probe.schemaVersion)
        }
        do {
            return try decoder.decode(WidgetSummary.self, from: data)
        } catch {
            throw WidgetDecodingError.malformed
        }
    }

    public static func encode(_ summary: WidgetSummary) throws -> Data {
        try PayloadCoding.makeEncoder().encode(summary)
    }
}
