import SwiftUI

struct AnimalsView: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        FeaturePlaceholder(
            title: "动物园",
            message: "功能建设中（T-017）",
            symbol: "pawprint.fill"
        )
    }
}
