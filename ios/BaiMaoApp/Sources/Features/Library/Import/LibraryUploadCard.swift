import SwiftUI
import UniformTypeIdentifiers
import BaiMaoCore

/// 本地上传音频（多选）与扫描本地目录卡片。
@MainActor
struct LibraryUploadCard: View {
    @Bindable var importStore: LibraryImportStore
    @State private var isShowingFileImporter = false

    var body: some View {
        LibraryCard {
            VStack(alignment: .leading, spacing: 10) {
                HStack(alignment: .center) {
                    Text("📁 本地上传音频（支持多选）")
                        .font(.headline)
                        .foregroundStyle(Theme.ink)
                    Spacer(minLength: 8)
                    LibraryActionButton(
                        title: "扫描本地目录",
                        kind: .plain,
                        disabled: importStore.isScanning
                    ) {
                        Task { await importStore.scanLocal() }
                    }
                    .accessibilityIdentifier("import-scan-button")
                }
                Text("选择 MP3 / M4A / WAV 等音频文件，可多选")
                    .font(.footnote)
                    .foregroundStyle(Theme.inkMuted)
                Text("若上传同名古诗音频（如“咏鹅.mp3”），将自动绑定到已有古诗条目。")
                    .font(.footnote)
                    .foregroundStyle(Theme.inkMuted)
                HStack(spacing: 10) {
                    Picker("分类", selection: $importStore.uploadCategory) {
                        ForEach(LibraryImportLogic.importCategories) { item in
                            Text(item.label).tag(item.rawValue)
                        }
                    }
                    .pickerStyle(.menu)
                    .tint(Theme.ink)
                    .accessibilityIdentifier("import-upload-category")
                    Toggle("加入最近清单", isOn: $importStore.uploadToWeekly)
                        .font(.footnote)
                        .tint(Theme.sage)
                        .accessibilityIdentifier("import-upload-weekly")
                    Spacer(minLength: 0)
                    LibraryActionButton(
                        title: importStore.isUploading ? "正在上传..." : "选择音频文件",
                        kind: .primary,
                        disabled: importStore.isUploading
                    ) {
                        isShowingFileImporter = true
                    }
                    .accessibilityIdentifier("import-pick-files")
                }
            }
        }
        .fileImporter(
            isPresented: $isShowingFileImporter,
            allowedContentTypes: [.audio],
            allowsMultipleSelection: true
        ) { result in
            switch result {
            case .success(let urls):
                Task { await importStore.uploadFiles(urls) }
            case .failure(let error):
                importStore.handleFileImportFailure(error)
            }
        }
    }
}
