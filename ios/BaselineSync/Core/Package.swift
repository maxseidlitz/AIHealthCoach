// swift-tools-version:5.10
import PackageDescription

// BaselineCore: platform-independent sync logic (Foundation only). The SwiftUI/HealthKit app in ../App stays thin.
let package = Package(
    name: "BaselineCore",
    platforms: [.iOS(.v16), .macOS(.v13)],
    products: [
        .library(name: "BaselineCore", targets: ["BaselineCore"]),
    ],
    targets: [
        .target(name: "BaselineCore"),
        .testTarget(name: "BaselineCoreTests", dependencies: ["BaselineCore"]),
    ],
    swiftLanguageVersions: [.v5]
)
