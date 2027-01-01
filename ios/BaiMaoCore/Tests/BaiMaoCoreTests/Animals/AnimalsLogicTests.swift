import XCTest
@testable import BaiMaoCore

final class AnimalsLogicTests: XCTestCase {
    private func animal(
        id: String = "dog",
        name: String = "小狗",
        emoji: String = "🐶",
        soundWord: String = "汪汪叫",
        available: Bool = true,
        durationSec: Double = 6.2
    ) -> AnimalDTO {
        AnimalDTO(
            id: id,
            name: name,
            emoji: emoji,
            soundWord: soundWord,
            aliases: [],
            filename: "\(id).mp3",
            audioPath: available ? "/data/\(id).mp3" : nil,
            available: available,
            durationSec: durationSec
        )
    }

    private func gameAnimal(_ id: String, name: String, emoji: String) -> AnimalGameAnimal {
        AnimalGameAnimal(id: id, name: name, emoji: emoji, soundWord: "叫")
    }

    func testAvailableAnimalsFiltersAndCounts() {
        let list = [
            animal(id: "dog", available: true),
            animal(id: "cat", name: "小猫", emoji: "🐱", soundWord: "喵喵叫", available: false, durationSec: 0),
            animal(id: "duck", name: "小鸭子", emoji: "🦆", soundWord: "嘎嘎叫", available: true, durationSec: 7.0),
        ]
        XCTAssertEqual(AnimalsLogic.availableAnimals(list).map(\.id), ["dog", "duck"])
        XCTAssertEqual(AnimalsLogic.availableCount(list), 2)
        XCTAssertEqual(AnimalsLogic.availableCount([]), 0)
    }

    func testTileSubtitleForAvailableAndUnavailable() {
        XCTAssertEqual(
            AnimalsLogic.tileSubtitle(animal: animal(soundWord: "汪汪叫", durationSec: 6.2)),
            "汪汪叫 · 6.2s"
        )
        XCTAssertEqual(
            AnimalsLogic.tileSubtitle(animal: animal(soundWord: "喵喵叫", durationSec: 6.0)),
            "喵喵叫 · 6s"
        )
        XCTAssertEqual(
            AnimalsLogic.tileSubtitle(animal: animal(soundWord: "哞哞叫", durationSec: 7.25)),
            "哞哞叫 · 7.25s"
        )
        let unavailable = animal(
            id: "cat",
            name: "小猫",
            emoji: "🐱",
            soundWord: "喵喵叫",
            available: false,
            durationSec: 0
        )
        XCTAssertEqual(AnimalsLogic.tileSubtitle(animal: unavailable), "未下载")
    }

    func testDurationTextStripsTrailingZerosAndHandlesInvalidValues() {
        XCTAssertEqual(AnimalsLogic.durationText(6.2), "6.2")
        XCTAssertEqual(AnimalsLogic.durationText(6.0), "6")
        XCTAssertEqual(AnimalsLogic.durationText(7.25), "7.25")
        XCTAssertEqual(AnimalsLogic.durationText(7.256), "7.26")
        XCTAssertEqual(AnimalsLogic.durationText(0), "0")
        XCTAssertEqual(AnimalsLogic.durationText(-3), "0")
        XCTAssertEqual(AnimalsLogic.durationText(.nan), "0")
        XCTAssertEqual(AnimalsLogic.durationText(.infinity), "0")
    }

    func testSoundboardTitleAndDescriptionsMatchPWA() {
        XCTAssertEqual(
            AnimalsLogic.soundboardTitle(availableCount: 12),
            "🐾 真实动物原声点播（12 种 · 6～8秒淡入淡出）"
        )
        XCTAssertEqual(
            AnimalsLogic.soundboardTitle(availableCount: 0),
            "🐾 真实动物原声点播（0 种 · 6～8秒淡入淡出）"
        )
        XCTAssertEqual(
            AnimalsLogic.soundboardDescriptionText(),
            "点击任意动物柔和播放真实原声；也可以直接语音说“学大象叫”“小狗怎么叫”。"
        )
        XCTAssertEqual(AnimalsLogic.soundboardDescriptionText(role: "白猫"), AnimalsLogic.soundboardDescription)
        XCTAssertEqual(
            AnimalsLogic.gameDescriptionText,
            "点击下方或直接语音说“猜动物 / 玩猜动物游戏”，音箱会柔和随机播放 2～3 种动物原声（每段 6～8 秒，中间停顿 5 秒留给宝宝和大人猜），播完温和揭晓并自动停止。"
        )
        XCTAssertEqual(AnimalsLogic.gameTitle, "🎲 听声猜动物（随机 2～3 种 · 间隔 5 秒）")
        XCTAssertEqual(AnimalsLogic.gameStopToast, "已停止动物声音播放")
        XCTAssertEqual(AnimalsLogic.gameStopButtonTitle, "⏹️ 停止播放")
        XCTAssertEqual(AnimalsLogic.gameStartButtonTitle, "🎲 随机放 2～3 种动物声音")
        XCTAssertEqual(AnimalsLogic.parentOrderTitle, "👀 家长查看本轮动物顺序")
    }

    func testGameBadgeTextHandlesInactiveAndNegativeIndex() {
        XCTAssertNil(
            AnimalsLogic.gameBadgeText(
                game: AnimalGameState(active: false, phase: "done", total: 2, currentIndex: 1)
            )
        )
        XCTAssertEqual(
            AnimalsLogic.gameBadgeText(
                game: AnimalGameState(active: true, phase: "intro", total: 2, currentIndex: -1)
            ),
            "播放中 1 / 2"
        )
        XCTAssertEqual(
            AnimalsLogic.gameBadgeText(
                game: AnimalGameState(active: true, phase: "playing", total: 3, currentIndex: 0)
            ),
            "播放中 1 / 3"
        )
        XCTAssertEqual(
            AnimalsLogic.gameBadgeText(
                game: AnimalGameState(active: true, phase: "playing", total: 3, currentIndex: 2)
            ),
            "播放中 3 / 3"
        )
        XCTAssertEqual(
            AnimalsLogic.gameBadgeText(
                game: AnimalGameState(active: true, phase: "intro", total: 0, currentIndex: 0)
            ),
            "播放中 1 / 0"
        )
    }

    func testGameBannerEmojiUsesHourglassOnlyWhileWaiting() {
        for phase in ["idle", "intro", "playing", "done", "unknown"] {
            XCTAssertEqual(
                AnimalsLogic.gameBannerEmoji(game: AnimalGameState(phase: phase)),
                "🔊🐾",
                "phase=\(phase)"
            )
        }
        XCTAssertEqual(AnimalsLogic.gameBannerEmoji(game: AnimalGameState(phase: "waiting")), "⏳👂")
    }

    func testGameStatusTextFallsBackWhenEmpty() {
        XCTAssertEqual(AnimalsLogic.gameStatusText(game: AnimalGameState()), "正在播放动物声音...")
        XCTAssertEqual(
            AnimalsLogic.gameStatusText(
                game: AnimalGameState(statusText: "第 1 种播完啦，留出 5 秒猜一猜...")
            ),
            "第 1 种播完啦，留出 5 秒猜一猜..."
        )
    }

    func testGameDoneBannerRequiresDonePhaseAndNonEmptyStatus() {
        XCTAssertEqual(
            AnimalsLogic.gameDoneBannerText(
                game: AnimalGameState(
                    active: false,
                    phase: "done",
                    statusText: "播放完成！刚才依次是：小狗、小猫"
                )
            ),
            "播放完成！刚才依次是：小狗、小猫"
        )
        XCTAssertNil(
            AnimalsLogic.gameDoneBannerText(
                game: AnimalGameState(active: true, phase: "done", statusText: "播放完成")
            )
        )
        XCTAssertNil(
            AnimalsLogic.gameDoneBannerText(
                game: AnimalGameState(active: false, phase: "done", statusText: "")
            )
        )
        XCTAssertNil(
            AnimalsLogic.gameDoneBannerText(
                game: AnimalGameState(active: false, phase: "idle", statusText: "准备播放")
            )
        )
        XCTAssertNil(
            AnimalsLogic.gameDoneBannerText(
                game: AnimalGameState(active: false, phase: "waiting", statusText: "等待")
            )
        )
    }

    func testParentOrderItemsFormat() {
        let game = AnimalGameState(
            active: true,
            phase: "playing",
            total: 3,
            currentIndex: 0,
            animals: [
                gameAnimal("dog", name: "小狗", emoji: "🐶"),
                gameAnimal("cat", name: "小猫", emoji: "🐱"),
                gameAnimal("duck", name: "小鸭子", emoji: "🦆"),
            ]
        )
        XCTAssertEqual(
            AnimalsLogic.parentOrderItems(game: game),
            ["1. 🐶 小狗", "2. 🐱 小猫", "3. 🦆 小鸭子"]
        )
        XCTAssertTrue(AnimalsLogic.parentOrderItems(game: AnimalGameState()).isEmpty)
    }

    func testResolvedGamePrefersSessionWhenOnlineAndInitialized() {
        let session = AnimalGameState(
            active: true,
            phase: "playing",
            total: 2,
            currentIndex: 0,
            statusText: "正在播放"
        )
        let fallback = AnimalGameState(active: false, phase: "idle")
        XCTAssertEqual(AnimalsLogic.resolvedGame(session: session, fallback: fallback, wsOnline: true), session)
        XCTAssertEqual(AnimalsLogic.resolvedGame(session: session, fallback: fallback, wsOnline: false), fallback)
        XCTAssertEqual(AnimalsLogic.resolvedGame(session: session, fallback: nil, wsOnline: false), session)
    }

    func testResolvedGameUsesFallbackWhenSessionUninitialized() {
        let fallback = AnimalGameState(
            active: false,
            phase: "done",
            total: 2,
            currentIndex: 1,
            statusText: "播放完成！"
        )
        XCTAssertEqual(AnimalsLogic.resolvedGame(session: AnimalGameState(), fallback: fallback, wsOnline: true), fallback)
        XCTAssertEqual(AnimalsLogic.resolvedGame(session: AnimalGameState(), fallback: fallback, wsOnline: false), fallback)
        XCTAssertEqual(
            AnimalsLogic.resolvedGame(session: AnimalGameState(), fallback: nil, wsOnline: true),
            AnimalGameState()
        )
    }
}
