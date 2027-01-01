import SwiftUI

struct HomeView: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        FeaturePlaceholder(
            title: "遥控台",
            message: "功能建设中（T-014）",
            symbol: "dot.radiowaves.left.and.right"
        )
    }
}
