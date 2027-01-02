import SwiftUI
import BaiMaoCore

/// 磨耳朵导入区：在线搜索 / 粘贴链接导入卡片 + 本地上传 / 扫描本地目录卡片。
/// 保持 `init(store:model:)` 签名，供 `LibraryView` 既有位置直接嵌入。
@MainActor
struct LibraryImportSection: View {
    let store: LibraryStore
    let model: AppModel
    @State private var importStore = LibraryImportStore()

    init(store: LibraryStore, model: AppModel) {
        self.store = store
        self.model = model
    }

    var body: some View {
        VStack(alignment: .leading, spacing: Theme.spacingM) {
            LibraryOnlineImportCard(importStore: importStore)
            LibraryUploadCard(importStore: importStore)
        }
        .onAppear {
            importStore.attach(model: model, libraryStore: store)
        }
    }
}
