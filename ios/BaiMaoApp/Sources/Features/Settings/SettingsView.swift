import SwiftUI

struct SettingsView: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        FeaturePlaceholder(
            title: "设置",
            message: "功能建设中（T-019）",
            symbol: "gearshape.fill"
        )
    }
}
