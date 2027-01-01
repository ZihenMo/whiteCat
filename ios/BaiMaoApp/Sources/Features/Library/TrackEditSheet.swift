import SwiftUI
import BaiMaoCore

/// 曲目编辑 Sheet：对齐 PWA openEditTrackModal（改名/作者/分类、匹配歌词、取消、保存）。
struct TrackEditSheet: View {
    let track: TrackDTO
    let store: LibraryStore

    @Environment(\.dismiss) private var dismiss

    @State private var title: String
    @State private var author: String
    @State private var category: String
    @State private var isMatching = false
    @State private var isSaving = false

    private static let selectableCategories: [LibraryCategory] = LibraryCategory.tabs.filter { $0 != .all }

    init(track: TrackDTO, store: LibraryStore) {
        self.track = track
        self.store = store
        _title = State(initialValue: track.title)
        _author = State(initialValue: track.author)
        let selectable = Self.selectableCategories.map(\.rawValue)
        _category = State(initialValue: selectable.contains(track.category) ? track.category : "song")
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: Theme.spacingM) {
                    field(label: "曲目名称") {
                        TextField("曲目名称", text: $title)
                            .textFieldStyle(.plain)
                            .disabled(isSaving)
                            .padding(.horizontal, 12)
                            .padding(.vertical, 9)
                            .background(Theme.surfaceSoft)
                            .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                            .accessibilityIdentifier("track-edit-title")
                    }
                    field(label: "歌手 / 作者（用于精准匹配歌词版本）") {
                        TextField("例如：刘德华 / 五月天 / 骆宾王", text: $author)
                            .textFieldStyle(.plain)
                            .disabled(isSaving || isMatching)
                            .padding(.horizontal, 12)
                            .padding(.vertical, 9)
                            .background(Theme.surfaceSoft)
                            .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                            .accessibilityIdentifier("track-edit-author")
                    }
                    field(label: "所属分类") {
                        Picker("所属分类", selection: $category) {
                            ForEach(Self.selectableCategories, id: \.rawValue) { item in
                                Text(item.label).tag(item.rawValue)
                            }
                        }
                        .pickerStyle(.segmented)
                        .disabled(isSaving || isMatching)
                    }
                    actionRow
                }
                .padding(Theme.spacingM)
            }
            .background(Theme.background.ignoresSafeArea())
            .navigationTitle("修改歌名与分类")
            .navigationBarTitleDisplayMode(.inline)
        }
        .presentationDetents([.medium, .large])
        .presentationDragIndicator(.visible)
    }

    private func field<Content: View>(label: String, @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(label)
                .font(.footnote.weight(.semibold))
                .foregroundStyle(Theme.inkMuted)
            content()
        }
    }

    private var actionRow: some View {
        HStack(spacing: 10) {
            Button {
                Task { await matchLyrics() }
            } label: {
                Text(isMatching ? "匹配中..." : "匹配歌词")
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundStyle(Theme.ink)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 9)
                    .background(Theme.surfaceSoft)
                    .clipShape(Capsule())
                    .overlay(Capsule().stroke(Theme.border, lineWidth: 1))
            }
            .buttonStyle(.plain)
            .disabled(isMatching || isSaving)
            .opacity(isMatching || isSaving ? 0.5 : 1)
            .accessibilityIdentifier("track-edit-match-lyrics")

            Spacer(minLength: 0)

            Button {
                dismiss()
            } label: {
                Text("取消")
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundStyle(Theme.ink)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 9)
                    .background(Theme.surfaceSoft)
                    .clipShape(Capsule())
                    .overlay(Capsule().stroke(Theme.border, lineWidth: 1))
            }
            .buttonStyle(.plain)
            .disabled(isSaving)
            .opacity(isSaving ? 0.5 : 1)
            .accessibilityIdentifier("track-edit-cancel")

            Button {
                Task { await save() }
            } label: {
                Text("保存")
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundStyle(.white)
                    .padding(.horizontal, 18)
                    .padding(.vertical, 9)
                    .background(Theme.accent)
                    .clipShape(Capsule())
            }
            .buttonStyle(.plain)
            .disabled(isSaving || isMatching)
            .opacity(isSaving || isMatching ? 0.5 : 1)
            .accessibilityIdentifier("track-edit-save")
        }
        .padding(.top, 4)
    }

    private func matchLyrics() async {
        guard !isMatching, !isSaving else { return }
        isMatching = true
        let response = await store.matchLyrics(trackId: track.id, title: title, author: author)
        if let response, response.ok,
           author.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
           let matchedArtist = response.matchedArtist,
           !matchedArtist.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            author = matchedArtist
        }
        isMatching = false
    }

    private func save() async {
        guard !isSaving, !isMatching else { return }
        isSaving = true
        let success = await store.saveTrack(id: track.id, title: title, author: author, category: category)
        isSaving = false
        if success {
            dismiss()
        }
    }
}
