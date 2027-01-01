import SwiftUI
import BaiMaoCore

/// 动物园页：听声猜动物游戏卡片 + 真实动物原声点播网格。
struct AnimalsView: View {
    @Environment(AppModel.self) private var model
    @State private var store = AnimalsStore()

    var body: some View {
        let state = model.session.state
        let game = AnimalsLogic.resolvedGame(
            session: state.animalGame,
            fallback: store.fallbackGame,
            wsOnline: state.wsOnline
        )
        ScrollView {
            VStack(spacing: Theme.spacingM) {
                AnimalsGameCard(store: store, game: game)
                AnimalsSoundboardCard(store: store)
            }
            .padding(.horizontal, 14)
            .padding(.top, 12)
            .padding(.bottom, 24)
        }
        .background(Theme.background.ignoresSafeArea())
        .task {
            await store.refresh(using: model)
        }
    }
}

/// 卡片容器：白底、圆角、细边框，对齐 PWA `.card`。
struct AnimalsCard<Content: View>: View {
    private let content: Content

    init(@ViewBuilder content: () -> Content) {
        self.content = content()
    }

    var body: some View {
        content
            .padding(16)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(
                RoundedRectangle(cornerRadius: Theme.cornerRadius, style: .continuous)
                    .fill(Theme.surface)
            )
            .overlay(
                RoundedRectangle(cornerRadius: Theme.cornerRadius, style: .continuous)
                    .stroke(Theme.border, lineWidth: 1)
            )
    }
}
