import SwiftUI
import BaiMaoCore

/// 磨耳朵 Tab：最近主听清单、导入区占位与全部曲库浏览/筛选/管理。
@MainActor
struct LibraryView: View {
    @Environment(AppModel.self) private var model
    @State private var store = LibraryStore()
    @State private var eventHandlerID: UUID?
    @State private var hasAppearedOnce = false
    @State private var editingTarget: EditTarget?
    @State private var pendingDelete: TrackDTO?
    @State private var showDeleteConfirm = false

    private struct EditTarget: Identifiable {
        let id: Int
        let track: TrackDTO
    }

    var body: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: Theme.spacingM) {
                weeklySection
                LibraryImportSection(store: store, model: model)
                librarySection
            }
            .padding(.horizontal, Theme.spacingM)
            .padding(.vertical, Theme.spacingM)
        }
        .background(Theme.background.ignoresSafeArea())
        .navigationTitle("磨耳朵")
        .task {
            store.attach(model: model)
            registerEventHandlerIfNeeded()
            await store.refresh()
        }
        .onAppear {
            if hasAppearedOnce {
                registerEventHandlerIfNeeded()
                Task { await store.refresh() }
            } else {
                hasAppearedOnce = true
            }
        }
        .onDisappear {
            unregisterEventHandler()
        }
        .sheet(item: $editingTarget) { target in
            TrackEditSheet(track: target.track, store: store)
        }
        .alert("确定删除这首曲目及其缓存音频吗？", isPresented: $showDeleteConfirm, presenting: pendingDelete) { track in
            Button("删除", role: .destructive) {
                Task { await store.deleteTrack(track) }
            }
            Button("取消", role: .cancel) {}
        }
    }

    // MARK: - Role name

    private var roleName: String {
        let name = model.session.state.settings.roleName
        return name.isEmpty ? "白猫" : name
    }

    // MARK: - Weekly section

    private var weeklySection: some View {
        LibraryCard {
            VStack(alignment: .leading, spacing: 10) {
                HStack(alignment: .center) {
                    Text("🌟 最近主听清单（\(store.weekly.count) 首）")
                        .font(.headline)
                        .foregroundStyle(Theme.ink)
                        .accessibilityIdentifier("weekly-title")
                    Spacer(minLength: 8)
                    LibraryActionButton(title: "▶️ 顺序播放", kind: .sage, disabled: store.isMutating) {
                        Task { await store.playWeekly() }
                    }
                    .accessibilityIdentifier("weekly-play-all")
                }
                Text("建议保持 5～8 首核心曲目反复听，支持按儿歌、诗词、故事、歌曲分类查看。")
                    .font(.footnote)
                    .foregroundStyle(Theme.inkMuted)
                LibraryPillTabs(tabs: LibraryCategory.tabs, selected: store.weeklyFilter) { value in
                    store.weeklyFilter = value
                }
                if store.filteredWeekly.isEmpty {
                    Text(store.weekly.isEmpty ? "清单为空，从下方曲库点“+ 清单”加入即可。" : "当前分类下暂无曲目。")
                        .font(.footnote)
                        .foregroundStyle(Theme.inkMuted)
                } else {
                    LazyVStack(alignment: .leading, spacing: 10) {
                        ForEach(Array(store.filteredWeekly.enumerated()), id: \.element.id) { index, track in
                            weeklyRow(track: track, index: index)
                        }
                    }
                }
            }
        }
    }

    private func weeklyRow(track: TrackDTO, index: Int) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Text("\(index + 1). \(track.title)")
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(Theme.ink)
                LibraryTagBadge.category(track.category)
                LibraryTagBadge.plain(LibraryLogic.audioBadgeText(track: track, role: roleName))
                Spacer(minLength: 0)
            }
            Text(LibraryLogic.weeklySubtitle(track: track))
                .font(.caption)
                .foregroundStyle(Theme.inkMuted)
            HStack(spacing: 6) {
                LibraryActionButton(title: "播", kind: .primary, disabled: store.isMutating) {
                    Task { await store.play(track: track, preferMode: "auto") }
                }
                LibraryActionButton(title: "改名", kind: .plain, disabled: store.isMutating) {
                    editingTarget = EditTarget(id: track.id, track: track)
                }
                if store.weeklyFilter == LibraryCategory.all.rawValue {
                    LibraryActionButton(
                        title: "↑",
                        kind: .plain,
                        disabled: store.isMutating || !LibraryLogic.canMoveUp(index: index, count: store.weekly.count)
                    ) {
                        Task { await store.moveWeekly(from: index, to: index - 1) }
                    }
                    LibraryActionButton(
                        title: "↓",
                        kind: .plain,
                        disabled: store.isMutating || !LibraryLogic.canMoveDown(index: index, count: store.weekly.count)
                    ) {
                        Task { await store.moveWeekly(from: index, to: index + 1) }
                    }
                }
                LibraryActionButton(title: "移出", kind: .danger, disabled: store.isMutating) {
                    Task { await store.toggleWeekly(track: track, inWeekly: false) }
                }
                Spacer(minLength: 0)
            }
        }
        .padding(.vertical, 4)
    }

    // MARK: - Library section

    private var librarySection: some View {
        @Bindable var store = store
        return LibraryCard {
            VStack(alignment: .leading, spacing: 12) {
                Text("📚 全部曲库（\(store.filteredTracks.count)）")
                    .font(.headline)
                    .foregroundStyle(Theme.ink)
                    .accessibilityIdentifier("library-title")
                LibraryPillTabs(tabs: LibraryCategory.tabs, selected: store.libraryFilter) { value in
                    store.libraryFilter = value
                }
                TextField("按歌名、拼音或诗句搜索（如：鹅鹅鹅 / yong e）", text: $store.librarySearch)
                    .textFieldStyle(.plain)
                    .padding(.horizontal, 12)
                    .padding(.vertical, 9)
                    .background(Theme.surfaceSoft)
                    .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                    .accessibilityIdentifier("library-search-field")
                LazyVStack(alignment: .leading, spacing: 10) {
                    ForEach(store.filteredTracks, id: \.id) { track in
                        libraryRow(track: track)
                    }
                }
            }
        }
    }

    private func libraryRow(track: TrackDTO) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Text(track.title)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(Theme.ink)
                LibraryTagBadge.category(track.category)
                if track.inWeekly == true {
                    LibraryTagBadge.weekly()
                }
                if track.sourceType == "bilibili_cache" {
                    LibraryTagBadge.plain("已缓存")
                }
                Spacer(minLength: 0)
            }
            Text(LibraryLogic.librarySubtitle(track: track))
                .font(.caption)
                .foregroundStyle(Theme.inkMuted)
            HStack(spacing: 6) {
                LibraryActionButton(title: "播", kind: .primary, disabled: store.isMutating) {
                    Task { await store.play(track: track, preferMode: "auto") }
                }
                if LibraryLogic.canRecite(track: track) {
                    LibraryActionButton(title: "念", kind: .plain, disabled: store.isMutating) {
                        Task { await store.play(track: track, preferMode: "tts") }
                    }
                }
                LibraryActionButton(title: "改名", kind: .plain, disabled: store.isMutating) {
                    editingTarget = EditTarget(id: track.id, track: track)
                }
                LibraryActionButton(
                    title: track.inWeekly == true ? "移出清单" : "+ 清单",
                    kind: .plain,
                    disabled: store.isMutating
                ) {
                    Task { await store.toggleWeekly(track: track, inWeekly: !(track.inWeekly ?? false)) }
                }
                if LibraryLogic.canDelete(track: track) {
                    LibraryActionButton(title: "删", kind: .danger, disabled: store.isMutating) {
                        pendingDelete = track
                        showDeleteConfirm = true
                    }
                    .accessibilityIdentifier("library-delete-\(track.id)")
                }
                Spacer(minLength: 0)
            }
        }
        .padding(.vertical, 4)
    }

    // MARK: - Event subscription

    private func registerEventHandlerIfNeeded() {
        guard eventHandlerID == nil else { return }
        eventHandlerID = model.session.addEventHandler { message, _ in
            guard message.event == WSEvent.listenRecorded.rawValue else { return }
            Task { await store.refresh() }
        }
    }

    private func unregisterEventHandler() {
        guard let eventHandlerID else { return }
        model.session.removeEventHandler(eventHandlerID)
        self.eventHandlerID = nil
    }
}
