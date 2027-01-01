import Foundation
import Observation
import BaiMaoCore

/// 留声机页状态与动作：成长概览、曲目下拉、手动录制与时间线操作。
@MainActor
@Observable
final class MomentsStore {
    var moments: [MomentDTO] = []
    var stats: StatsSummaryDTO?
    var tracks: [TrackDTO] = []
    var starredOnly = false
    var isLoading = false
    var selectedTrackId: Int?
    var isStartingRecord = false
    var isStoppingRecord = false
    var isUpdating = false

    @ObservationIgnored private var model: AppModel?
    @ObservationIgnored private var pendingRefresh = false
    @ObservationIgnored private var eventRefreshTask: Task<Void, Never>?

    func attach(model: AppModel) {
        self.model = model
    }

    // MARK: - Refresh

    /// 并发拉取留声机列表（按筛选）、近 7 天统计与曲库；加载中再次调用会合并为一次补刷。
    func refresh() async {
        guard let model else { return }
        if isLoading {
            pendingRefresh = true
            return
        }
        repeat {
            pendingRefresh = false
            isLoading = true
            await performRefresh(model: model)
            isLoading = false
        } while pendingRefresh
    }

    func toggleStarredFilter() async {
        starredOnly.toggle()
        await refresh()
    }

    /// 事件触发刷新（200ms 合并节流，避免 moment_captured / listen_recorded 连续到达重复请求）。
    func refreshForEvents() {
        eventRefreshTask?.cancel()
        eventRefreshTask = Task { @MainActor [weak self] in
            try? await Task.sleep(nanoseconds: 200_000_000)
            guard !Task.isCancelled else { return }
            await self?.refresh()
            self?.eventRefreshTask = nil
        }
    }

    // MARK: - Recording

    func startRecording() async {
        guard let model, !isStartingRecord else { return }
        isStartingRecord = true
        defer { isStartingRecord = false }
        do {
            let trackId = selectedTrackId
            try await model.session.withListeningPending {
                try await model.api.startRecording(trackId: trackId, note: "", announce: true)
            }
            if !model.session.state.streamModeActive {
                await model.session.startDefaultHandsFree()
            }
            model.toast.show("已开始录制宝宝原声", duration: 2.6)
        } catch {
            model.toast.show(Self.errorMessage(error), duration: 3.0)
        }
    }

    func stopRecording() async {
        guard let model, !isStoppingRecord else { return }
        isStoppingRecord = true
        defer { isStoppingRecord = false }
        do {
            _ = try await model.session.withListeningPending {
                try await model.api.stopRecording()
            }
            model.toast.show("录音已保存！", duration: 2.6)
            await refresh()
        } catch {
            model.toast.show(Self.errorMessage(error), duration: 3.0)
        }
    }

    // MARK: - Timeline actions

    func toggleStar(_ moment: MomentDTO) async {
        guard let model, !isUpdating else { return }
        isUpdating = true
        defer { isUpdating = false }
        do {
            try await model.api.updateMoment(id: moment.id, isStarred: !moment.isStarred)
            await refresh()
        } catch {
            model.toast.show(Self.errorMessage(error), duration: 3.0)
        }
    }

    func delete(_ moment: MomentDTO) async {
        guard let model, !isUpdating else { return }
        isUpdating = true
        defer { isUpdating = false }
        do {
            try await model.api.deleteMoment(id: moment.id)
            model.toast.show("已删除", duration: 2.2)
            await refresh()
        } catch {
            model.toast.show(Self.errorMessage(error), duration: 3.0)
        }
    }
}

// MARK: - Private helpers

private extension MomentsStore {
    func performRefresh(model: AppModel) async {
        let api = model.api
        let starred = starredOnly
        async let momentsTask: Result<MomentsResponse, Error> = Self.capture {
            try await api.fetchMoments(starredOnly: starred, limit: 50)
        }
        async let statsTask: Result<StatsSummaryDTO, Error> = Self.capture {
            try await api.fetchStatsSummary(days: 7)
        }
        async let tracksTask: Result<[TrackDTO], Error> = Self.capture {
            try await api.fetchTracks()
        }
        let (momentsResult, statsResult, tracksResult) = await (momentsTask, statsTask, tracksTask)

        guard !Task.isCancelled else { return }

        var failure: Error?
        switch momentsResult {
        case .success(let response):
            moments = response.moments
        case .failure(let error):
            failure = error
        }
        switch statsResult {
        case .success(let summary):
            stats = summary
        case .failure(let error):
            failure = failure ?? error
        }
        switch tracksResult {
        case .success(let list):
            tracks = list
            if let selected = selectedTrackId, !list.contains(where: { $0.id == selected }) {
                selectedTrackId = nil
            }
        case .failure(let error):
            failure = failure ?? error
        }
        if let failure {
            model.toast.show(Self.errorMessage(failure), duration: 2.6)
        }
    }

    nonisolated static func capture<T: Sendable>(
        _ operation: @escaping @Sendable () async throws -> T
    ) async -> Result<T, Error> {
        do {
            return .success(try await operation())
        } catch {
            return .failure(error)
        }
    }

    static func errorMessage(_ error: Error) -> String {
        if let localized = error as? LocalizedError,
           let description = localized.errorDescription,
           !description.isEmpty {
            return description
        }
        return "留声机操作失败，请重试"
    }
}
