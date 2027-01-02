import SwiftUI

/// 在线搜索 / 链接导入 / 多文件上传 / 扫描本地目录的占位组件；
/// T-20270102-016 将替换本文件内容，并保持 `init(store:model:)` 签名不变。
struct LibraryImportSection: View {
    let store: LibraryStore
    let model: AppModel

    init(store: LibraryStore, model: AppModel) {
        self.store = store
        self.model = model
    }

    var body: some View {
        LibraryCard {
            VStack(alignment: .leading, spacing: 6) {
                Text("🌐 在线获取与上传")
                    .font(.headline)
                    .foregroundStyle(Theme.ink)
                Text("在线获取与上传（T-20270102-016 接入）")
                    .font(.footnote)
                    .foregroundStyle(Theme.inkMuted)
            }
        }
    }
}
