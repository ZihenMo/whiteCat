import Foundation

/// `GET /api/sfx/animals` 响应：动物目录、可用数量与当前游戏状态。
public struct AnimalsResponse: Decodable, Equatable, Sendable {
    public var animals: [AnimalDTO]
    public var availableCount: Int?
    public var game: AnimalGameState?

    private enum CodingKeys: String, CodingKey {
        case animals
        case availableCount = "available_count"
        case game
    }

    public init(
        animals: [AnimalDTO] = [],
        availableCount: Int? = nil,
        game: AnimalGameState? = nil
    ) {
        self.animals = animals
        self.availableCount = availableCount
        self.game = game
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        animals = try container.decodeIfPresent([AnimalDTO].self, forKey: .animals) ?? []
        availableCount = try container.decodeIfPresent(Int.self, forKey: .availableCount)
        game = try container.decodeIfPresent(AnimalGameState.self, forKey: .game)
    }
}

/// `POST /api/sfx/animals/{id}/play` 响应：字段不固定，按可选字段容错解析。
public struct PlayAnimalResponse: Decodable, Equatable, Sendable {
    public var ok: Bool?
    public var animal: String?
    public var name: String?
    public var playedSec: Double?
    public var reason: String?

    private enum CodingKeys: String, CodingKey {
        case ok, animal, name, reason
        case playedSec = "played_sec"
    }

    public init(
        ok: Bool? = nil,
        animal: String? = nil,
        name: String? = nil,
        playedSec: Double? = nil,
        reason: String? = nil
    ) {
        self.ok = ok
        self.animal = animal
        self.name = name
        self.playedSec = playedSec
        self.reason = reason
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        ok = try container.decodeIfPresent(Bool.self, forKey: .ok)
        animal = try container.decodeIfPresent(String.self, forKey: .animal)
        name = try container.decodeIfPresent(String.self, forKey: .name)
        playedSec = try container.decodeIfPresent(Double.self, forKey: .playedSec)
        reason = try container.decodeIfPresent(String.self, forKey: .reason)
    }
}

/// `POST /api/game/animals/start` 请求体：默认不传 count（后端随机 2～3 种），间隔默认 5 秒。
public struct StartGameRequest: Encodable, Equatable, Sendable {
    public var count: Int?
    public var gapSec: Double

    private enum CodingKeys: String, CodingKey {
        case count
        case gapSec = "gap_sec"
    }

    public init(count: Int? = nil, gapSec: Double = 5.0) {
        self.count = count
        self.gapSec = gapSec
    }

    public func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encodeIfPresent(count, forKey: .count)
        try container.encode(gapSec, forKey: .gapSec)
    }
}

/// `POST /api/game/animals/start` 响应：以 `game` 字段为主，其余字段容错。
public struct StartGameResponse: Decodable, Equatable, Sendable {
    public var ok: Bool?
    public var reason: String?
    public var game: AnimalGameState?

    private enum CodingKeys: String, CodingKey {
        case ok, reason, game
    }

    public init(ok: Bool? = nil, reason: String? = nil, game: AnimalGameState? = nil) {
        self.ok = ok
        self.reason = reason
        self.game = game
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        ok = try container.decodeIfPresent(Bool.self, forKey: .ok)
        reason = try container.decodeIfPresent(String.self, forKey: .reason)
        game = try container.decodeIfPresent(AnimalGameState.self, forKey: .game)
    }
}

/// `POST /api/game/animals/stop` 响应：以 `game` 字段为主，其余字段容错。
public struct StopGameResponse: Decodable, Equatable, Sendable {
    public var ok: Bool?
    public var reason: String?
    public var game: AnimalGameState?

    private enum CodingKeys: String, CodingKey {
        case ok, reason, game
    }

    public init(ok: Bool? = nil, reason: String? = nil, game: AnimalGameState? = nil) {
        self.ok = ok
        self.reason = reason
        self.game = game
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        ok = try container.decodeIfPresent(Bool.self, forKey: .ok)
        reason = try container.decodeIfPresent(String.self, forKey: .reason)
        game = try container.decodeIfPresent(AnimalGameState.self, forKey: .game)
    }
}
