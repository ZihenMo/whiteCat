import Foundation
import Observation
import BaiMaoCore

/// 动物园页本地状态：动物目录加载、游戏开始/停止与单曲原声点播请求状态。
@MainActor
@Observable
final class AnimalsStore {
    private(set) var animals: [AnimalDTO] = []
    private(set) var isLoading = false
    private(set) var isStarting = false
    private(set) var isStopping = false
    private(set) var playingAnimalId: String?
    private(set) var loadErrorMessage: String?
    /// 仅在 WS 离线或会话状态尚未初始化时作为兜底展示（见 AnimalsLogic.resolvedGame）。
    private(set) var fallbackGame: AnimalGameState?

    func refresh(using model: AppModel) async {
        guard !isLoading else { return }
        isLoading = true
        defer { isLoading = false }
        do {
            let response = try await model.api.fetchAnimals()
            animals = response.animals
            if let game = response.game {
                fallbackGame = game
            }
            loadErrorMessage = nil
        } catch {
            guard !Self.isCancellation(error), !Task.isCancelled else { return }
            let message = Self.errorMessage(error, fallback: AnimalsLogic.animalsLoadFailure)
            loadErrorMessage = message
            model.toast.show(message, duration: 3.0)
        }
    }

    func startGame(using model: AppModel) async {
        guard !isStarting else { return }
        isStarting = true
        defer { isStarting = false }
        do {
            let game = try await model.session.withListeningPending {
                try await model.api.startAnimalGame(gapSec: 5.0)
            }
            fallbackGame = game
        } catch {
            guard !Self.isCancellation(error), !Task.isCancelled else { return }
            model.toast.show(Self.errorMessage(error, fallback: AnimalsLogic.gameStartFailure))
        }
    }

    func stopGame(using model: AppModel) async {
        guard !isStopping else { return }
        isStopping = true
        defer { isStopping = false }
        do {
            let game = try await model.session.withListeningPending {
                try await model.api.stopAnimalGame()
            }
            fallbackGame = game
            model.toast.show(AnimalsLogic.gameStopToast)
        } catch {
            guard !Self.isCancellation(error), !Task.isCancelled else { return }
            model.toast.show(Self.errorMessage(error, fallback: AnimalsLogic.gameStopFailure))
        }
    }

    func play(animal: AnimalDTO, using model: AppModel) async {
        guard animal.available, playingAnimalId == nil else { return }
        playingAnimalId = animal.id
        defer { playingAnimalId = nil }
        do {
            try await model.session.withListeningPending {
                try await model.api.playAnimal(id: animal.id, announce: false)
            }
        } catch {
            guard !Self.isCancellation(error), !Task.isCancelled else { return }
            model.toast.show(
                Self.errorMessage(error, fallback: AnimalsLogic.playAnimalFailure),
                duration: 4.0
            )
        }
    }

    private static func errorMessage(_ error: Error, fallback: String) -> String {
        if let localized = error as? LocalizedError,
           let description = localized.errorDescription,
           !description.isEmpty {
            return description
        }
        return fallback
    }

    private static func isCancellation(_ error: Error) -> Bool {
        if error is CancellationError { return true }
        if let apiError = error as? APIError, case .transport(let underlying) = apiError {
            if underlying is CancellationError { return true }
            if let urlError = underlying as? URLError, urlError.code == .cancelled { return true }
        }
        return false
    }
}
