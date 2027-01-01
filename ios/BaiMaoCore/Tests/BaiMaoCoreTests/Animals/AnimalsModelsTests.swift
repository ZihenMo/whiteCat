import XCTest
@testable import BaiMaoCore

final class AnimalsModelsTests: XCTestCase {
    private func decode<T: Decodable>(_ type: T.Type, from json: String) throws -> T {
        try JSONDecoder().decode(T.self, from: Data(json.utf8))
    }

    func testAnimalsResponseDecodesSfxListShape() throws {
        let json = #"""
        {
          "animals": [
            {
              "id": "dog",
              "name": "小狗",
              "emoji": "🐶",
              "filename": "dog.mp3",
              "sound_word": "汪汪叫",
              "aliases": ["小狗", "狗", "汪汪"],
              "hint": "它会摇尾巴，爱啃骨头，会汪汪汪地叫",
              "fun_fact": "小狗开心的时候会把尾巴摇得像小风扇一样！",
              "audio_path": "/Users/test/data/assets/sfx/animals/dog.mp3",
              "available": true,
              "duration_sec": 6.2
            },
            {
              "id": "cat",
              "name": "小猫",
              "emoji": "🐱",
              "filename": "cat.mp3",
              "sound_word": "喵喵叫",
              "aliases": ["小猫", "喵喵"],
              "audio_path": null,
              "available": false,
              "duration_sec": 0.0
            }
          ],
          "available_count": 1,
          "game": {
            "active": true,
            "phase": "playing",
            "total": 2,
            "current_index": 0,
            "status_text": "正在播放第 1 / 2 种动物声音...",
            "animals": [
              {"id": "dog", "name": "小狗", "emoji": "🐶", "sound_word": "汪汪叫"},
              {"id": "cat", "name": "小猫", "emoji": "🐱", "sound_word": "喵喵叫"}
            ]
          },
          "future_field": "ignored"
        }
        """#
        let response = try decode(AnimalsResponse.self, from: json)
        XCTAssertEqual(response.animals.count, 2)
        XCTAssertEqual(response.availableCount, 1)

        let dog = response.animals[0]
        XCTAssertEqual(dog.id, "dog")
        XCTAssertEqual(dog.name, "小狗")
        XCTAssertEqual(dog.emoji, "🐶")
        XCTAssertEqual(dog.soundWord, "汪汪叫")
        XCTAssertEqual(dog.aliases, ["小狗", "狗", "汪汪"])
        XCTAssertEqual(dog.audioPath, "/Users/test/data/assets/sfx/animals/dog.mp3")
        XCTAssertTrue(dog.available)
        XCTAssertEqual(dog.durationSec, 6.2)

        let cat = response.animals[1]
        XCTAssertEqual(cat.id, "cat")
        XCTAssertFalse(cat.available)
        XCTAssertNil(cat.audioPath)
        XCTAssertEqual(cat.durationSec, 0)

        let game = try XCTUnwrap(response.game)
        XCTAssertTrue(game.active)
        XCTAssertEqual(game.phase, "playing")
        XCTAssertEqual(game.total, 2)
        XCTAssertEqual(game.currentIndex, 0)
        XCTAssertEqual(game.statusText, "正在播放第 1 / 2 种动物声音...")
        XCTAssertEqual(game.animals.map(\.id), ["dog", "cat"])
        XCTAssertEqual(game.animals[0].soundWord, "汪汪叫")
    }

    func testAnimalsResponseToleratesMissingFields() throws {
        let empty = try decode(AnimalsResponse.self, from: "{}")
        XCTAssertTrue(empty.animals.isEmpty)
        XCTAssertNil(empty.availableCount)
        XCTAssertNil(empty.game)

        let partial = try decode(
            AnimalsResponse.self,
            from: #"{"animals":[{"id":"dog","name":"小狗","available":true,"duration_sec":7.5}]}"#
        )
        XCTAssertEqual(partial.animals.count, 1)
        XCTAssertEqual(partial.animals[0].soundWord, "")
        XCTAssertTrue(partial.animals[0].aliases.isEmpty)
        XCTAssertEqual(partial.animals[0].durationSec, 7.5)
        XCTAssertNil(partial.availableCount)
        XCTAssertNil(partial.game)
    }

    func testAnimalsResponseDecodesGamePhases() throws {
        let samples: [(phase: String, active: Bool, index: Int, status: String, ids: [String])] = [
            ("idle", false, -1, "", []),
            ("intro", true, 0, "准备播放 2 种动物声音，中间间隔 5 秒...", ["dog", "cat"]),
            ("playing", true, 1, "正在播放第 2 / 2 种动物声音...", ["dog", "cat"]),
            ("waiting", true, 0, "第 1 种播完啦，留出 5 秒猜一猜...", ["dog", "cat"]),
            ("done", false, 1, "播放完成！刚才依次是：小狗、小猫", ["dog", "cat"]),
        ]
        for sample in samples {
            let animalsJSON = sample.ids
                .map { "{\"id\":\"\($0)\",\"name\":\"\($0)\",\"emoji\":\"🐾\",\"sound_word\":\"叫\"}" }
                .joined(separator: ",")
            let json = """
            {
              "game": {
                "active": \(sample.active),
                "phase": "\(sample.phase)",
                "total": \(sample.ids.count),
                "current_index": \(sample.index),
                "status_text": "\(sample.status)",
                "animals": [\(animalsJSON)]
              }
            }
            """
            let response = try decode(AnimalsResponse.self, from: json)
            let game = try XCTUnwrap(response.game)
            XCTAssertEqual(game.phase, sample.phase)
            XCTAssertEqual(game.active, sample.active)
            XCTAssertEqual(game.total, sample.ids.count)
            XCTAssertEqual(game.currentIndex, sample.index)
            XCTAssertEqual(game.statusText, sample.status)
            XCTAssertEqual(game.animals.map(\.id), sample.ids)
        }
    }

    func testPlayAnimalResponseDecodesSuccessAndFailureShapes() throws {
        let success = try decode(
            PlayAnimalResponse.self,
            from: #"{"ok": true, "animal": "dog", "name": "小狗", "played_sec": 7.25}"#
        )
        XCTAssertEqual(success.ok, true)
        XCTAssertEqual(success.animal, "dog")
        XCTAssertEqual(success.name, "小狗")
        XCTAssertEqual(success.playedSec, 7.25)
        XCTAssertNil(success.reason)

        let missing = try decode(
            PlayAnimalResponse.self,
            from: #"{"ok": false, "animal": "cat", "reason": "file_missing"}"#
        )
        XCTAssertEqual(missing.ok, false)
        XCTAssertEqual(missing.animal, "cat")
        XCTAssertEqual(missing.reason, "file_missing")
        XCTAssertNil(missing.name)
        XCTAssertNil(missing.playedSec)

        let empty = try decode(PlayAnimalResponse.self, from: "{}")
        XCTAssertNil(empty.ok)
        XCTAssertNil(empty.animal)
        XCTAssertNil(empty.reason)
    }

    func testStartGameRequestEncodesGapSecWithoutNilCount() throws {
        let data = try JSONEncoder().encode(StartGameRequest())
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        XCTAssertEqual(json.keys.sorted(), ["gap_sec"])
        XCTAssertEqual(try XCTUnwrap(json["gap_sec"] as? Double), 5.0, accuracy: 0.0001)
        XCTAssertNil(json["count"])
    }

    func testStartGameRequestEncodesExplicitCount() throws {
        let data = try JSONEncoder().encode(StartGameRequest(count: 3, gapSec: 2.5))
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        XCTAssertEqual(json["count"] as? Int, 3)
        XCTAssertEqual(try XCTUnwrap(json["gap_sec"] as? Double), 2.5, accuracy: 0.0001)
    }

    func testStartGameResponseDecodesGameAndFailureShapes() throws {
        let gameJSON = #"""
        {
          "ok": true,
          "game": {
            "active": true,
            "phase": "intro",
            "total": 2,
            "current_index": 0,
            "status_text": "准备播放 2 种动物声音，中间间隔 5 秒...",
            "animals": [
              {"id": "dog", "name": "小狗", "emoji": "🐶", "sound_word": "汪汪叫"},
              {"id": "duck", "name": "小鸭子", "emoji": "🦆", "sound_word": "嘎嘎叫"}
            ]
          }
        }
        """#
        let response = try decode(StartGameResponse.self, from: gameJSON)
        XCTAssertEqual(response.ok, true)
        let game = try XCTUnwrap(response.game)
        XCTAssertTrue(game.active)
        XCTAssertEqual(game.phase, "intro")
        XCTAssertEqual(game.total, 2)
        XCTAssertEqual(game.animals.map(\.name), ["小狗", "小鸭子"])

        let failure = try decode(StartGameResponse.self, from: #"{"ok": false, "reason": "no_animal_sfx"}"#)
        XCTAssertEqual(failure.ok, false)
        XCTAssertEqual(failure.reason, "no_animal_sfx")
        XCTAssertNil(failure.game)
    }

    func testStopGameResponseDecodesGameAndMissingFields() throws {
        let json = #"""
        {
          "ok": true,
          "game": {
            "active": false,
            "phase": "idle",
            "total": 0,
            "current_index": -1,
            "status_text": "",
            "animals": []
          }
        }
        """#
        let response = try decode(StopGameResponse.self, from: json)
        XCTAssertEqual(response.ok, true)
        let game = try XCTUnwrap(response.game)
        XCTAssertFalse(game.active)
        XCTAssertEqual(game.phase, "idle")
        XCTAssertEqual(game.total, 0)
        XCTAssertEqual(game.currentIndex, -1)
        XCTAssertTrue(game.animals.isEmpty)

        let missing = try decode(StopGameResponse.self, from: #"{"ok": true}"#)
        XCTAssertNil(missing.game)
        XCTAssertEqual(missing.ok, true)
    }
}
