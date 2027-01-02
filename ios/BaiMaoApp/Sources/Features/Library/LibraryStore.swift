import Foundation
import Observation
import BaiMaoCore

/// 磨耳朵页面状态与操作：曲库/周清单加载、筛选、播放、清单调整、改名、歌词匹配与删除。
@MainActor
@Observable
final class LibraryStore {
    // MARK: - State

    var tracks: [TrackDTO] = []
    var weekly: [TrackDTO] = []
    var libraryFilter: String = LibraryCategory.all.rawValue
    var weeklyFilter: String = LibraryCategory.all.rawValue
    var librarySearch: String = ""
    var isLoading: Bool = false
    var isMutating: Bool = false
    var errorMessage: String?

    @ObservationIgnored private weak var model: AppModel?

    // MARK: - Attach

    func attach(model: AppModel) {
        self.model = model
    }

    // MARK: - Derived lists

    var filteredWeekly: [TrackDTO] {
        LibraryLogic.filterWeekly(weekly, filter: weeklyFilter)
    }

    var filteredTracks: [TrackDTO] {
        LibraryLogic.filterTracks(tracks, filter: libraryFilter, search: librarySearch)
    }

    // MARK: - Loading

    /// 并发拉取曲库与周清单；失败记录 errorMessage 并 toast 一次，不做自动重试。
    func refresh() async {
        guard let model, !isLoading else { return }
        isLoading = true
        defer { isLoading = false }
        let api = model.api
        do {
            async let tracksRequest = api.fetchTracks()
            async let weeklyRequest = api.fetchWeeklyPlaylist()
            let (loadedTracks, loadedWeekly) = try await (tracksRequest, weeklyRequest)
            tracks = loadedTracks
            weekly = loadedWeekly
            errorMessage = nil
        } catch {
            let message = errorText(error, fallback: "曲库加载失败")
            errorMessage = message
            model.toast.show(message, duration: 3.5)
        }
    }

    // MARK: - Playback

    /// 顺序播放周清单；播放类操作包裹 withListeningPending 以驱动全局 THINKING 状态。
    func playWeekly() async -> Bool {
        guard let model else { return false }
        isMutating = true
        defer { isMutating = false }
        let api = model.api
        do {
            let response = try await model.session.withListeningPending {
                try await api.playWeekly()
            }
            if response.ok == false {
                model.toast.show("顺序播放失败", duration: 3.5)
                return false
            }
            model.toast.show("开始播放本周主听清单")
            return true
        } catch {
            model.toast.show(errorText(error, fallback: "顺序播放失败"), duration: 3.5)
            return false
        }
    }

    /// 播放单曲：preferMode = "auto" 播音频/TTS，`"tts"` 对应“念”。
    func play(track: TrackDTO, preferMode: String = "auto") async {
        guard let model else { return }
        isMutating = true
        defer { isMutating = false }
        let api = model.api
        do {
            let response = try await model.session.withListeningPending {
                try await api.playTrack(id: track.id, preferMode: preferMode)
            }
            if response.ok == false {
                model.toast.show("播放失败", duration: 3.5)
            } else {
                model.toast.show("已开始播放")
            }
        } catch {
            model.toast.show(errorText(error, fallback: "播放失败"), duration: 3.5)
        }
    }

    // MARK: - Weekly playlist

    /// 加入/移出最近主听清单，成功后刷新曲库与周清单。
    func toggleWeekly(track: TrackDTO, inWeekly: Bool) async {
        guard let model else { return }
        isMutating = true
        defer { isMutating = false }
        do {
            weekly = try await model.api.setTrackWeekly(id: track.id, inWeekly: inWeekly)
            model.toast.show(inWeekly ? "已加入最近主听清单" : "已移出最近主听清单")
            await refresh()
        } catch {
            model.toast.show(errorText(error, fallback: inWeekly ? "加入清单失败" : "移出清单失败"), duration: 3.5)
        }
    }

    /// 按 swapWeeklyIds 交换相邻顺序后 PUT 整个周清单，再刷新。
    func moveWeekly(from idx: Int, to newIdx: Int) async {
        guard let model, !isMutating else { return }
        let currentIds = weekly.map(\.id)
        let swappedIds = LibraryLogic.swapWeeklyIds(currentIds, from: idx, to: newIdx)
        guard swappedIds != currentIds else { return }
        isMutating = true
        defer { isMutating = false }
        do {
            weekly = try await model.api.replaceWeekly(trackIds: swappedIds)
            await refresh()
        } catch {
            model.toast.show(errorText(error, fallback: "调整顺序失败"), duration: 3.5)
        }
    }

    // MARK: - CRUD

    /// 删除曲目及其缓存音频；成功后 toast 并刷新。
    func deleteTrack(_ track: TrackDTO) async {
        guard let model else { return }
        isMutating = true
        defer { isMutating = false }
        do {
            _ = try await model.api.deleteTrack(id: track.id)
            model.toast.show("已删除")
            await refresh()
        } catch {
            model.toast.show(errorText(error, fallback: "删除失败"), duration: 3.5)
        }
    }

    /// 校验标题并 PATCH title/author/category；成功 toast 并刷新，返回是否成功。
    func saveTrack(id: Int, title: String, author: String, category: String) async -> Bool {
        if let validation = LibraryLogic.validateTrackTitle(title) {
            model?.toast.show(validation)
            return false
        }
        guard let model else { return false }
        let trimmedTitle = title.trimmingCharacters(in: .whitespacesAndNewlines)
        let trimmedAuthor = author.trimmingCharacters(in: .whitespacesAndNewlines)
        isMutating = true
        defer { isMutating = false }
        do {
            _ = try await model.api.updateTrack(id: id, title: trimmedTitle, author: trimmedAuthor, category: category)
            model.toast.show("已更新《\(trimmedTitle)》")
            await refresh()
            return true
        } catch {
            model.toast.show(errorText(error, fallback: "保存失败"), duration: 3.5)
            return false
        }
    }

    // MARK: - Lyrics

    /// 调用匹配歌词接口并按响应 toast；成功后刷新并返回响应供 Sheet 回填作者。
    func matchLyrics(trackId: Int, title: String, author: String) async -> LyricsFetchResponse? {
        guard let model else { return nil }
        let trimmedTitle = title.trimmingCharacters(in: .whitespacesAndNewlines)
        let trimmedAuthor = author.trimmingCharacters(in: .whitespacesAndNewlines)
        isMutating = true
        defer { isMutating = false }
        do {
            let response = try await model.api.fetchLyrics(
                trackId: trackId,
                title: trimmedTitle,
                author: trimmedAuthor,
                force: true
            )
            if response.ok {
                let toast = LibraryLogic.lyricsSuccessToast(response: response, fallbackTitle: trimmedTitle)
                model.toast.show(toast, duration: 3.6)
                await refresh()
            } else {
                let detail = (response.detail ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                model.toast.show(detail.isEmpty ? "未找到匹配歌词" : detail, duration: 3.6)
            }
            return response
        } catch {
            model.toast.show(errorText(error, fallback: "匹配歌词失败"), duration: 3.5)
            return nil
        }
    }

    // MARK: - Helpers

    private func errorText(_ error: Error, fallback: String) -> String {
        if let localized = error as? LocalizedError,
           let description = localized.errorDescription,
           !description.isEmpty {
            return description
        }
        let nsError = error as NSError
        if !nsError.localizedDescription.isEmpty {
            return nsError.localizedDescription
        }
        return fallback
    }
}
