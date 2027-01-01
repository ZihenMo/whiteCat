import SwiftUI

struct LibraryView: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        FeaturePlaceholder(
            title: "磨耳朵",
            message: "功能建设中（T-015 / T-016）",
            symbol: "book.fill"
        )
    }
}
