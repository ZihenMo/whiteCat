import SwiftUI

struct MomentsView: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        FeaturePlaceholder(
            title: "留声机",
            message: "功能建设中（T-018）",
            symbol: "sparkles"
        )
    }
}
