import Foundation
import XCTest
@testable import BaselineCore
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

func date(_ s: String, file: StaticString = #filePath, line: UInt = #line) -> Date {
    guard let d = PayloadCoding.date(from: s) else {
        XCTFail("bad date \(s)", file: file, line: line)
        return Date(timeIntervalSince1970: 0)
    }
    return d
}

func makeTempDir() -> URL {
    let url = FileManager.default.temporaryDirectory.appendingPathComponent("baseline-tests-\(UUID().uuidString)")
    try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
    return url
}

func fixtureURL(_ name: String) -> URL {
    // Tests/BaselineCoreTests/Support.swift -> Tests/Fixtures/<name>
    URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent().deletingLastPathComponent()
        .appendingPathComponent("Fixtures").appendingPathComponent(name)
}

func sample(_ i: Int) -> Sample {
    Sample(type: .steps, uuid: "s\(i)", start: Date(timeIntervalSince1970: 1_700_000_000),
           end: Date(timeIntervalSince1970: 1_700_000_060), value: Double(i), unit: "count")
}
