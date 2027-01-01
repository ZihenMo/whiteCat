import SwiftUI
import BaiMaoCore

/// 留声机 Tab：近 7 天磨耳朵成长概览 + 手动录宝宝 + 宝宝原声时间线，对齐 PWA moments.js。
struct MomentsView: View {
    @Environment(AppModel.self) private var model
    @State private var store = MomentsStore()
    @State private var player = MomentAudioPlayer()
    @State private var handlerID: UUID?
    @State private var pendingDelete: MomentDTO?

    var body: some View {
        let isRecording = model.session.state.interactionState == .recordingClip
        ScrollView {
            VStack(spacing: 12) {
                statsCard
                recordCard(isRecording: isRecording)
                timelineCard
            }
            .padding(.horizontal, 14)
            .padding(.top, 8)
            .padding(.bottom, 24)
        }
        .background(Theme.background.ignoresSafeArea())
        .navigationTitle("留声机")
        .task {
            store.attach(model: model)
            subscribeEvents()
            await store.refresh()
        }
        .onDisappear {
            unsubscribeEvents()
            player.stop()
        }
        .confirmationDialog(
            MomentsLogic.deleteConfirmMessage,
            isPresented: deleteDialogPresented,
            titleVisibility: .visible
        ) {
            Button("删除", role: .destructive) {
                confirmDelete()
            }
            Button("取消", role: .cancel) {
                pendingDelete = nil
            }
        }
    }

    // MARK: - Stats card

    private var statsCard: some View {
        let stats = store.stats
        let topTracks = MomentsLogic.visibleTopTracks(stats?.topTracks ?? [])
        return VStack(alignment: .leading, spacing: 12) {
            cardTitle("📊 近 7 天磨耳朵成长概览")
            HStack(spacing: 10) {
                statBox(
                    value: "\(stats?.recentEffectivePlays ?? 0)",
                    label: "有效听学次数"
                )
                statBox(
                    value: MomentsLogic.formatMinutes(stats?.recentListenedMinutes ?? 0),
                    label: "磨耳朵(分钟)"
                )
                statBox(
                    value: "\(stats?.totalMoments ?? 0)",
                    label: "珍藏开口片段"
                )
            }
            if topTracks.isEmpty {
                Text(MomentsLogic.statsEmptyHint)
                    .font(.footnote)
                    .foregroundStyle(Theme.inkMuted)
            } else {
                MomentsFlowLayout(spacing: 6) {
                    ForEach(topTracks, id: \.id) { track in
                        Text(MomentsLogic.statsTopTrackBadge(track: track))
                            .font(.system(size: 11, weight: .semibold))
                            .foregroundStyle(Theme.accentStrong)
                            .padding(.horizontal, 8)
                            .padding(.vertical, 4)
                            .background(Theme.accentSoft)
                            .clipShape(Capsule())
                    }
                }
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.surface)
        .clipShape(RoundedRectangle(cornerRadius: Theme.cornerRadius))
    }

    private func statBox(value: String, label: String) -> some View {
        VStack(spacing: 4) {
            Text(value)
                .font(.title3.weight(.bold))
                .foregroundStyle(Theme.ink)
                .lineLimit(1)
                .minimumScaleFactor(0.7)
            Text(label)
                .font(.caption2)
                .foregroundStyle(Theme.inkMuted)
                .lineLimit(1)
                .minimumScaleFactor(0.75)
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 10)
        .padding(.horizontal, 6)
        .background(Theme.surfaceSoft)
        .clipShape(RoundedRectangle(cornerRadius: 14))
    }

    // MARK: - Recording card

    private func recordCard(isRecording: Bool) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            cardTitle("🎙️ 手动录宝宝背诗 / 唱歌")
            HStack(spacing: 10) {
                Picker(
                    selection: Binding(
                        get: { store.selectedTrackId },
                        set: { store.selectedTrackId = $0 }
                    )
                ) {
                    Text(MomentsLogic.trackPickerTitle(track: nil))
                        .tag(Int?.none)
                    ForEach(store.tracks, id: \.id) { track in
                        Text(MomentsLogic.trackPickerTitle(track: track))
                            .tag(Int?.some(track.id))
                    }
                } label: {
                    Label("曲目", systemImage: "music.note")
                }
                .labelsHidden()
                .pickerStyle(.menu)
                .tint(Theme.ink)
                .padding(.horizontal, 10)
                .padding(.vertical, 6)
                .background(Theme.surfaceSoft)
                .clipShape(RoundedRectangle(cornerRadius: 12))
                .frame(maxWidth: .infinity, alignment: .leading)

                recordButton(isRecording: isRecording)
            }
            Text(MomentsLogic.recordingHint(isRecording: isRecording))
                .font(.footnote)
                .foregroundStyle(Theme.inkMuted)
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.surface)
        .clipShape(RoundedRectangle(cornerRadius: Theme.cornerRadius))
    }

    private func recordButton(isRecording: Bool) -> some View {
        let busy = isRecording ? store.isStoppingRecord : store.isStartingRecord
        return Button {
            Task {
                if isRecording {
                    await store.stopRecording()
                } else {
                    await store.startRecording()
                }
            }
        } label: {
            Text(MomentsLogic.recordButtonTitle(isRecording: isRecording))
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(.white)
                .padding(.horizontal, 14)
                .padding(.vertical, 9)
                .background(isRecording ? Theme.danger : Theme.accent)
                .clipShape(Capsule())
        }
        .buttonStyle(.plain)
        .disabled(busy)
        .opacity(busy ? 0.55 : 1)
    }

    // MARK: - Timeline card

    private var timelineCard: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                cardTitle("✨ 宝宝原声留声机（\(store.moments.count)）")
                if store.isLoading {
                    ProgressView()
                        .controlSize(.small)
                }
                Spacer(minLength: 0)
                filterButton
            }
            if store.moments.isEmpty {
                Text(MomentsLogic.momentsEmptyHint)
                    .font(.footnote)
                    .foregroundStyle(Theme.inkMuted)
            } else {
                LazyVStack(spacing: 8) {
                    ForEach(store.moments, id: \.id) { moment in
                        momentRow(moment)
                    }
                }
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.surface)
        .clipShape(RoundedRectangle(cornerRadius: Theme.cornerRadius))
    }

    private var filterButton: some View {
        Button {
            Task { await store.toggleStarredFilter() }
        } label: {
            Text(MomentsLogic.filterToggleTitle(starredOnly: store.starredOnly))
                .font(.system(size: 12, weight: .semibold))
                .foregroundStyle(store.starredOnly ? .white : Theme.ink)
                .padding(.horizontal, 10)
                .padding(.vertical, 6)
                .background(store.starredOnly ? Theme.accent : Theme.surfaceSoft)
                .clipShape(Capsule())
        }
        .buttonStyle(.plain)
        .disabled(store.isLoading)
    }

    private func momentRow(_ moment: MomentDTO) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .top, spacing: 8) {
                VStack(alignment: .leading, spacing: 4) {
                    HStack(spacing: 6) {
                        Text(MomentsLogic.momentTitle(moment: moment))
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(Theme.ink)
                        typeBadge(moment)
                    }
                    Text(MomentsLogic.momentSubtitle(moment: moment))
                        .font(.caption)
                        .foregroundStyle(Theme.inkMuted)
                }
                Spacer(minLength: 0)
                HStack(spacing: 6) {
                    starButton(moment)
                    deleteButton(moment)
                }
            }
            if MomentsLogic.hasAudioClip(moment: moment) {
                audioControls(moment)
            } else {
                Text("（纯文本记录，未附带音频文件）")
                    .font(.caption2)
                    .foregroundStyle(Theme.inkMuted)
            }
        }
        .padding(10)
        .background(Theme.surfaceSoft.opacity(0.6))
        .clipShape(RoundedRectangle(cornerRadius: 12))
    }

    private func typeBadge(_ moment: MomentDTO) -> some View {
        let kind = MomentsLogic.momentTypeBadgeKind(moment: moment)
        let background = kind == .autoUtterance ? Theme.accentSoft : Theme.sageSoft
        let foreground = kind == .autoUtterance ? Theme.accentStrong : Theme.sage
        return Text(MomentsLogic.momentTypeLabel(moment: moment))
            .font(.system(size: 11, weight: .semibold))
            .foregroundStyle(foreground)
            .padding(.horizontal, 8)
            .padding(.vertical, 2)
            .background(background)
            .clipShape(Capsule())
    }

    private func starButton(_ moment: MomentDTO) -> some View {
        Button {
            Task { await store.toggleStar(moment) }
        } label: {
            Text(moment.isStarred ? "⭐" : "☆")
                .font(.system(size: 13))
                .padding(.horizontal, 9)
                .padding(.vertical, 6)
                .background(Theme.surface)
                .clipShape(RoundedRectangle(cornerRadius: 9))
        }
        .buttonStyle(.plain)
        .disabled(store.isUpdating)
    }

    private func deleteButton(_ moment: MomentDTO) -> some View {
        Button {
            pendingDelete = moment
        } label: {
            Text("删")
                .font(.system(size: 12, weight: .semibold))
                .foregroundStyle(Theme.danger)
                .padding(.horizontal, 9)
                .padding(.vertical, 6)
                .background(Theme.dangerSoft)
                .clipShape(RoundedRectangle(cornerRadius: 9))
        }
        .buttonStyle(.plain)
        .disabled(store.isUpdating)
    }

    private func audioControls(_ moment: MomentDTO) -> some View {
        let url = model.api.momentAudioURL(id: moment.id, baseURL: model.currentBaseURL)
        let isCurrent = player.playingMomentId == moment.id
        let isPlaying = isCurrent && player.isPlaying
        return HStack(spacing: 8) {
            Button {
                player.toggle(url: url, momentId: moment.id) { message in
                    model.toast.show(message, duration: 3.0)
                }
            } label: {
                Label(isPlaying ? "暂停" : "播放", systemImage: isPlaying ? "pause.fill" : "play.fill")
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(Theme.accentStrong)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 6)
                    .background(Theme.accentSoft)
                    .clipShape(Capsule())
            }
            .buttonStyle(.plain)

            if isCurrent {
                ProgressView(value: progressValue)
                    .tint(Theme.accent)
                Text("\(MomentsLogic.formatSeconds(player.currentTime))/\(MomentsLogic.formatSeconds(player.duration))")
                    .font(.caption2.monospacedDigit())
                    .foregroundStyle(Theme.inkMuted)
            }
        }
    }

    private var progressValue: Double {
        guard player.duration > 0 else { return 0 }
        return min(1, max(0, player.currentTime / player.duration))
    }

    // MARK: - Helpers

    private func cardTitle(_ text: String) -> some View {
        Text(text)
            .font(.headline)
            .foregroundStyle(Theme.ink)
    }

    private var deleteDialogPresented: Binding<Bool> {
        Binding(
            get: { pendingDelete != nil },
            set: { newValue in
                if !newValue {
                    pendingDelete = nil
                }
            }
        )
    }

    private func confirmDelete() {
        guard let moment = pendingDelete else { return }
        pendingDelete = nil
        if player.playingMomentId == moment.id {
            player.stop()
        }
        Task { await store.delete(moment) }
    }

    // MARK: - Event subscription

    private func subscribeEvents() {
        guard handlerID == nil else { return }
        let storeRef = store
        handlerID = model.session.addEventHandler { message, _ in
            switch message.event {
            case WSEvent.momentCaptured.rawValue, WSEvent.listenRecorded.rawValue:
                storeRef.refreshForEvents()
            default:
                break
            }
        }
    }

    private func unsubscribeEvents() {
        if let handlerID {
            model.session.removeEventHandler(handlerID)
            self.handlerID = nil
        }
    }
}

/// 热门曲目 badge 的简单流式换行布局。
private struct MomentsFlowLayout: Layout {
    var spacing: CGFloat = 6

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let maxWidth = proposal.width ?? .infinity
        var currentX: CGFloat = 0
        var currentY: CGFloat = 0
        var rowHeight: CGFloat = 0
        var widestRow: CGFloat = 0
        for subview in subviews {
            let size = subview.sizeThatFits(.unspecified)
            if currentX > 0 && currentX + size.width > maxWidth {
                currentX = 0
                currentY += rowHeight + spacing
                rowHeight = 0
            }
            currentX += size.width + spacing
            widestRow = max(widestRow, currentX - spacing)
            rowHeight = max(rowHeight, size.height)
        }
        return CGSize(width: proposal.width ?? widestRow, height: currentY + rowHeight)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        var currentX = bounds.minX
        var currentY = bounds.minY
        var rowHeight: CGFloat = 0
        for subview in subviews {
            let size = subview.sizeThatFits(.unspecified)
            if currentX > bounds.minX && currentX + size.width > bounds.maxX {
                currentX = bounds.minX
                currentY += rowHeight + spacing
                rowHeight = 0
            }
            subview.place(at: CGPoint(x: currentX, y: currentY), proposal: ProposedViewSize(size))
            currentX += size.width + spacing
            rowHeight = max(rowHeight, size.height)
        }
    }
}
