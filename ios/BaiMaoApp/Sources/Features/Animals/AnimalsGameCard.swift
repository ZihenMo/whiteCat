import SwiftUI
import BaiMaoCore

/// 听声猜动物卡片：active 显示进度、横幅、家长顺序与停止；非 active 显示说明、完成横幅与开始按钮。
struct AnimalsGameCard: View {
    @Environment(AppModel.self) private var model
    let store: AnimalsStore
    let game: AnimalGameState
    @State private var isParentOrderExpanded = false

    var body: some View {
        AnimalsCard {
            VStack(alignment: .leading, spacing: 12) {
                header
                if game.active {
                    activeContent
                } else {
                    idleContent
                }
            }
        }
    }

    // MARK: - Header

    private var header: some View {
        HStack(alignment: .top, spacing: 8) {
            Text(AnimalsLogic.gameTitle)
                .font(.system(size: 16, weight: .bold))
                .foregroundStyle(Theme.ink)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 4)
            if let badge = AnimalsLogic.gameBadgeText(game: game) {
                Text(badge)
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(Theme.accentStrong)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 4)
                    .background(Capsule().fill(Theme.accentSoft))
                    .fixedSize()
                    .accessibilityIdentifier("animal-game-badge")
            }
        }
    }

    // MARK: - Active

    @ViewBuilder
    private var activeContent: some View {
        VStack(spacing: 4) {
            Text(AnimalsLogic.gameBannerEmoji(game: game))
                .font(.system(size: 32))
                .accessibilityHidden(true)
            Text(AnimalsLogic.gameStatusText(game: game))
                .font(.system(size: 15, weight: .bold))
                .foregroundStyle(Theme.ink)
                .multilineTextAlignment(.center)
                .frame(maxWidth: .infinity)
        }
        .padding(14)
        .frame(maxWidth: .infinity)
        .background(RoundedRectangle(cornerRadius: 14).fill(Theme.accentSoft))
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Color(hex: 0xF3D2BA), lineWidth: 1))
        .accessibilityIdentifier("animal-game-banner")

        parentOrderDisclosure
        stopButton
    }

    private var parentOrderDisclosure: some View {
        let items = AnimalsLogic.parentOrderItems(game: game)
        return DisclosureGroup(isExpanded: $isParentOrderExpanded) {
            LazyVGrid(
                columns: [GridItem(.adaptive(minimum: 108), spacing: 8)],
                alignment: .leading,
                spacing: 8
            ) {
                ForEach(items.indices, id: \.self) { index in
                    Text(items[index])
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundStyle(Theme.inkMuted)
                        .padding(.horizontal, 10)
                        .padding(.vertical, 4)
                        .background(Capsule().fill(Theme.surfaceSoft))
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
            }
            .padding(.top, 6)
        } label: {
            Text(AnimalsLogic.parentOrderTitle)
                .font(.system(size: 13))
                .foregroundStyle(Theme.inkMuted)
        }
        .tint(Theme.inkMuted)
        .accessibilityIdentifier("animal-game-parent-order")
    }

    private var stopButton: some View {
        Button {
            Task { await store.stopGame(using: model) }
        } label: {
            Text(store.isStopping ? AnimalsLogic.gameStoppingButtonTitle : AnimalsLogic.gameStopButtonTitle)
                .font(.system(size: 15, weight: .semibold))
                .foregroundStyle(.white)
                .frame(maxWidth: .infinity, minHeight: 46)
                .background(RoundedRectangle(cornerRadius: 14).fill(Theme.danger))
                .opacity(store.isStopping ? 0.55 : 1)
        }
        .buttonStyle(.plain)
        .disabled(store.isStopping)
        .accessibilityIdentifier("animal-game-stop")
    }

    // MARK: - Idle

    @ViewBuilder
    private var idleContent: some View {
        Text(AnimalsLogic.gameDescriptionText)
            .font(.system(size: 13))
            .foregroundStyle(Theme.inkMuted)
            .fixedSize(horizontal: false, vertical: true)

        if let banner = AnimalsLogic.gameDoneBannerText(game: game) {
            Text(banner)
                .font(.system(size: 14, weight: .bold))
                .foregroundStyle(Theme.ink)
                .multilineTextAlignment(.center)
                .frame(maxWidth: .infinity)
                .padding(14)
                .background(RoundedRectangle(cornerRadius: 14).fill(Theme.accentSoft))
                .overlay(RoundedRectangle(cornerRadius: 14).stroke(Color(hex: 0xF3D2BA), lineWidth: 1))
                .accessibilityIdentifier("animal-game-done-banner")
        }

        startButton
    }

    private var startButton: some View {
        Button {
            Task { await store.startGame(using: model) }
        } label: {
            Text(store.isStarting ? AnimalsLogic.gameStartingButtonTitle : AnimalsLogic.gameStartButtonTitle)
                .font(.system(size: 16, weight: .semibold))
                .foregroundStyle(.white)
                .frame(maxWidth: .infinity, minHeight: 54)
                .background(RoundedRectangle(cornerRadius: 14).fill(Theme.accent))
                .opacity(store.isStarting ? 0.55 : 1)
        }
        .buttonStyle(.plain)
        .disabled(store.isStarting)
        .accessibilityIdentifier("animal-game-start")
    }
}
