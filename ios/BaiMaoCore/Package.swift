// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "BaiMaoCore",
    platforms: [
        .iOS(.v17),
        .macOS(.v14),
    ],
    products: [
        .library(name: "BaiMaoCore", targets: ["BaiMaoCore"]),
    ],
    targets: [
        .target(
            name: "BaiMaoCore",
            path: "Sources/BaiMaoCore"
        ),
        .testTarget(
            name: "BaiMaoCoreTests",
            dependencies: ["BaiMaoCore"],
            path: "Tests/BaiMaoCoreTests"
        ),
    ]
)
