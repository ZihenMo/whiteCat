import Foundation

/// 动物接口的业务错误（响应缺少 game 或播放返回 ok=false 时抛出）。
public struct AnimalsAPIError: Error, LocalizedError, Equatable, Sendable {
    public let message: String

    public init(_ message: String) {
        self.message = message
    }

    public var errorDescription: String? { message }
}

public extension APIClient {
    /// GET /api/sfx/animals：动物目录、可用数量与当前游戏状态。
    func fetchAnimals() async throws -> AnimalsResponse {
        try await get("/api/sfx/animals")
    }

    /// POST /api/sfx/animals/{id}/play?announce=false：让后端音箱播放真实动物原声。
    func playAnimal(id: String, announce: Bool = false) async throws {
        let pathID = encodeAnimalPathSegment(id)
        let response: PlayAnimalResponse = try await post(
            "/api/sfx/animals/\(pathID)/play",
            query: ["announce": announce ? "true" : "false"]
        )
        if response.ok == false {
            let message = response.reason == "file_missing"
                ? AnimalsLogic.playAnimalFileMissingMessage
                : AnimalsLogic.playAnimalFailure
            throw AnimalsAPIError(message)
        }
    }

    /// POST /api/game/animals/start body {"gap_sec": 5.0}（不传 count）；解析响应 game。
    func startAnimalGame(gapSec: Double = 5.0) async throws -> AnimalGameState {
        let response: StartGameResponse = try await post(
            "/api/game/animals/start",
            body: StartGameRequest(count: nil, gapSec: gapSec)
        )
        if let game = response.game {
            return game
        }
        if response.reason == "no_animal_sfx" {
            throw AnimalsAPIError(AnimalsLogic.noAnimalSFXMessage)
        }
        throw AnimalsAPIError(AnimalsLogic.gameStartFailure)
    }

    /// POST /api/game/animals/stop；解析响应 game。
    func stopAnimalGame() async throws -> AnimalGameState {
        let response: StopGameResponse = try await post("/api/game/animals/stop")
        if let game = response.game {
            return game
        }
        throw AnimalsAPIError(AnimalsLogic.gameStopFailure)
    }
}

private func encodeAnimalPathSegment(_ value: String) -> String {
    var allowed = CharacterSet.urlPathAllowed
    allowed.remove(charactersIn: "/")
    return value.addingPercentEncoding(withAllowedCharacters: allowed) ?? value
}
