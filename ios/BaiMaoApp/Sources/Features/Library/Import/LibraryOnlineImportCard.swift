import SwiftUI
import BaiMaoCore

/// 搜在线音频 / 粘贴链接入库卡片：关键词与分类搜索候选，候选一键缓存入库，或直接粘贴链接导入。
@MainActor
struct LibraryOnlineImportCard: View {
    @Bindable var importStore: LibraryImportStore

    var body: some View {
        LibraryCard {
            VStack(alignment: .leading, spacing: 10) {
                Text("🌐 搜在线音频 / 粘贴链接入库")
                    .font(.headline)
                    .foregroundStyle(Theme.ink)
                searchRow
                if !importStore.candidates.isEmpty {
                    candidateList
                }
                directURLRow
            }
        }
    }

    // MARK: - Search row

    private var searchRow: some View {
        HStack(spacing: 8) {
            TextField("搜儿歌/诗词/故事/歌曲（如：小燕子、卡农）", text: $importStore.biliQuery)
                .textFieldStyle(.plain)
                .padding(.horizontal, 12)
                .padding(.vertical, 9)
                .background(Theme.surfaceSoft)
                .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                .submitLabel(.search)
                .onSubmit {
                    Task { await importStore.search() }
                }
                .accessibilityIdentifier("import-bili-query")
            Picker("分类", selection: $importStore.biliCategory) {
                ForEach(LibraryImportLogic.importCategories) { item in
                    Text(item.label).tag(item.rawValue)
                }
            }
            .pickerStyle(.menu)
            .labelsHidden()
            .tint(Theme.ink)
            .accessibilityIdentifier("import-bili-category")
            LibraryActionButton(
                title: "搜索",
                kind: .primary,
                disabled: importStore.isSearching
            ) {
                Task { await importStore.search() }
            }
            .accessibilityIdentifier("import-bili-search")
        }
    }

    // MARK: - Candidates

    private var candidateList: some View {
        LazyVStack(alignment: .leading, spacing: 10) {
            ForEach(Array(importStore.candidates.enumerated()), id: \.offset) { index, candidate in
                candidateRow(candidate: candidate, index: index)
            }
        }
    }

    private func candidateRow(candidate: BilibiliCandidateDTO, index: Int) -> some View {
        let isImporting = importStore.importingCandidateIndex == index
        let isBusy = importStore.importingCandidateIndex != nil
        return HStack(alignment: .center, spacing: 8) {
            VStack(alignment: .leading, spacing: 3) {
                Text(candidate.title)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(Theme.ink)
                Text(LibraryImportLogic.candidateSubtitle(candidate: candidate))
                    .font(.caption)
                    .foregroundStyle(Theme.inkMuted)
            }
            Spacer(minLength: 8)
            LibraryActionButton(
                title: isImporting ? "下载转码中..." : "缓存入库",
                kind: .sage,
                disabled: isBusy
            ) {
                Task { await importStore.importCandidate(at: index) }
            }
            .accessibilityIdentifier("import-candidate-\(index)")
        }
        .padding(.vertical, 2)
    }

    // MARK: - Direct URL

    private var directURLRow: some View {
        HStack(spacing: 8) {
            TextField("或直接粘贴 B站/YouTube 链接一键响度标准化入库", text: $importStore.importURLText)
                .textFieldStyle(.plain)
                .padding(.horizontal, 12)
                .padding(.vertical, 9)
                .background(Theme.surfaceSoft)
                .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                .keyboardType(.URL)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled(true)
                .submitLabel(.go)
                .onSubmit {
                    Task { await importStore.importDirectURL() }
                }
                .accessibilityIdentifier("import-url-field")
            LibraryActionButton(
                title: "导入",
                kind: .plain,
                disabled: importStore.isImportingURL
            ) {
                Task { await importStore.importDirectURL() }
            }
            .accessibilityIdentifier("import-url-button")
        }
    }
}
