import XCTest
@testable import BaselineCore

final class SerialRunnerTests: XCTestCase {
    private final class Log {
        private let lock = NSLock()
        private var items: [String] = []
        func add(_ s: String) { lock.lock(); items.append(s); lock.unlock() }
        var all: [String] { lock.lock(); defer { lock.unlock() }; return items }
    }

    func testOperationsDoNotInterleave() async {
        let runner = SerialRunner()
        let log = Log()
        await withTaskGroup(of: Void.self) { group in
            for i in 0..<5 {
                group.addTask {
                    await runner.run {
                        log.add("start\(i)")
                        try? await Task.sleep(nanoseconds: 5_000_000)
                        log.add("end\(i)")
                    }
                }
            }
        }
        let all = log.all
        XCTAssertEqual(all.count, 10)
        for pair in stride(from: 0, to: 10, by: 2) {
            XCTAssertTrue(all[pair].hasPrefix("start"))
            XCTAssertEqual(all[pair + 1], all[pair].replacingOccurrences(of: "start", with: "end"))
        }
    }
}
