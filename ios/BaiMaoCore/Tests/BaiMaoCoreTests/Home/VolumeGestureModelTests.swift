import XCTest
@testable import BaiMaoCore

final class VolumeGestureModelTests: XCTestCase {
    func testSpanUsesMaxOf180OrScreenHeightRatio() {
        XCTAssertEqual(VolumeGestureModel(startVolumePercent: 50, capPercent: 70, screenHeight: 1000, startY: 0).span, 320, accuracy: 0.0001)
        XCTAssertEqual(VolumeGestureModel(startVolumePercent: 50, capPercent: 70, screenHeight: 600, startY: 0).span, 192, accuracy: 0.0001)
        XCTAssertEqual(VolumeGestureModel(startVolumePercent: 50, capPercent: 70, screenHeight: 562.5, startY: 0).span, 180, accuracy: 0.0001)
        XCTAssertEqual(VolumeGestureModel(startVolumePercent: 50, capPercent: 70, screenHeight: 500, startY: 0).span, 180, accuracy: 0.0001)
        XCTAssertEqual(VolumeGestureModel(startVolumePercent: 50, capPercent: 70, screenHeight: 0, startY: 0).span, 180, accuracy: 0.0001)
    }

    func testZeroDyKeepsStartVolume() {
        let model = VolumeGestureModel(startVolumePercent: 40, capPercent: 70, screenHeight: 800, startY: 200)
        XCTAssertEqual(model.percent(atCurrentY: 200), 40)
        XCTAssertEqual(model.rawPercent(atCurrentY: 200), 40, accuracy: 0.0001)
    }

    func testDraggingUpIncreasesAndDraggingDownDecreases() {
        // 屏幕 800 → span = 256。
        let model = VolumeGestureModel(startVolumePercent: 40, capPercent: 70, screenHeight: 800, startY: 300)
        XCTAssertEqual(model.rawPercent(atCurrentY: 236), 40 + 16.25, accuracy: 0.0001)
        XCTAssertEqual(model.percent(atCurrentY: 236), 56)
        XCTAssertEqual(model.rawPercent(atCurrentY: 364), 40 - 16.25, accuracy: 0.0001)
        XCTAssertEqual(model.percent(atCurrentY: 364), 24)
        // 向上（dy 为负）增大，向下（dy 为正）减小。
        XCTAssertGreaterThan(model.percent(atCurrentY: 100), model.percent(atCurrentY: 300))
        XCTAssertLessThan(model.percent(atCurrentY: 500), model.percent(atCurrentY: 300))
    }

    func testClampsToFiveThroughCap() {
        let model = VolumeGestureModel(startVolumePercent: 40, capPercent: 70, screenHeight: 800, startY: 300)
        XCTAssertEqual(model.percent(atCurrentY: -10_000), 70)
        XCTAssertEqual(model.percent(atCurrentY: 10_000), 5)
    }

    func testMinimumSpanIs180WhenScreenIsShort() {
        // 屏幕 400 → 比例值 128，但最小 span 180。
        let model = VolumeGestureModel(startVolumePercent: 20, capPercent: 70, screenHeight: 400, startY: 200)
        XCTAssertEqual(model.span, 180, accuracy: 0.0001)
        XCTAssertEqual(model.rawPercent(atCurrentY: 110), 52.5, accuracy: 0.0001)
        XCTAssertEqual(model.percent(atCurrentY: 110), 53)
        XCTAssertEqual(model.percent(atCurrentY: 20), 70)
    }

    func testScreenHeightRatioDrivesSensitivity() {
        let model = VolumeGestureModel(startVolumePercent: 20, capPercent: 70, screenHeight: 1000, startY: 500)
        XCTAssertEqual(model.span, 320, accuracy: 0.0001)
        XCTAssertEqual(model.rawPercent(atCurrentY: 340), 52.5, accuracy: 0.0001)
        XCTAssertEqual(model.percent(atCurrentY: 340), 53)
    }

    func testRoundingUsesHalfAwayFromZero() {
        // span 320, dy -160 → raw = 5 + 32.5 = 37.5 → 38。
        let model = VolumeGestureModel(startVolumePercent: 5, capPercent: 70, screenHeight: 1000, startY: 500)
        XCTAssertEqual(model.rawPercent(atCurrentY: 340), 37.5, accuracy: 0.0001)
        XCTAssertEqual(model.percent(atCurrentY: 340), 38)
    }

    func testCapBelowMinimumCollapsesToFive() {
        let model = VolumeGestureModel(startVolumePercent: 5, capPercent: 3, screenHeight: 800, startY: 100)
        XCTAssertEqual(model.percent(atCurrentY: 100), 5)
        XCTAssertEqual(model.percent(atCurrentY: -500), 5)
        XCTAssertEqual(model.percent(atCurrentY: 500), 5)
    }

    func testNonFiniteInputsFallBackToStartVolume() {
        let model = VolumeGestureModel(startVolumePercent: 40, capPercent: 70, screenHeight: 800, startY: 300)
        XCTAssertEqual(model.rawPercent(atCurrentY: .nan), 40, accuracy: 0.0001)
        XCTAssertEqual(model.percent(atCurrentY: .nan), 40)
        XCTAssertEqual(model.percent(atCurrentY: .infinity), 40)

        let infiniteHeight = VolumeGestureModel(startVolumePercent: 40, capPercent: 70, screenHeight: .infinity, startY: 300)
        XCTAssertEqual(infiniteHeight.percent(atCurrentY: 100), 40)
    }

    func testCapAtMinimumIgnoredInFormula() {
        let model = VolumeGestureModel(startVolumePercent: 30, capPercent: 5, screenHeight: 800, startY: 100)
        XCTAssertEqual(model.rawPercent(atCurrentY: 0), 30, accuracy: 0.0001)
        XCTAssertEqual(model.percent(atCurrentY: 0), 5)
        XCTAssertEqual(model.percent(atCurrentY: 400), 5)
    }

    // MARK: - Throttle

    func testThrottleCommitsAtMostEvery80ms() {
        var throttle = VolumeCommitThrottle()
        XCTAssertEqual(throttle.minIntervalMs, 80)
        XCTAssertTrue(throttle.shouldCommit(at: 0))
        XCTAssertFalse(throttle.shouldCommit(at: 1))
        XCTAssertFalse(throttle.shouldCommit(at: 79))
        XCTAssertTrue(throttle.shouldCommit(at: 80))
        XCTAssertFalse(throttle.shouldCommit(at: 159))
        XCTAssertTrue(throttle.shouldCommit(at: 160))
        XCTAssertEqual(throttle.lastCommittedAtMs, 160)
    }

    func testThrottleResetAllowsImmediateCommit() {
        var throttle = VolumeCommitThrottle()
        XCTAssertTrue(throttle.shouldCommit(at: 1_000))
        XCTAssertFalse(throttle.shouldCommit(at: 1_030))
        throttle.reset()
        XCTAssertNil(throttle.lastCommittedAtMs)
        XCTAssertTrue(throttle.shouldCommit(at: 1_031))
    }

    func testThrottleRejectsWhenClockDoesNotAdvance() {
        var throttle = VolumeCommitThrottle(minIntervalMs: 0)
        XCTAssertTrue(throttle.shouldCommit(at: -5))
        XCTAssertTrue(throttle.shouldCommit(at: -5))
    }
}
