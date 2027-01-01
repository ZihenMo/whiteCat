import SwiftUI
import BaiMaoCore

/// 真实动物原声点播卡片：可用数量标题、说明、2～3 列自适应网格与空/错误状态。
struct AnimalsSoundboardCard: View {
    @Environment(AppModel.self) private var model
    let store: AnimalsStore

    private let columns = [GridItem(.adaptive(minimum: 96), spacing: 10)]

    var body: some View {
        AnimalsCard {
            VStack(alignment: .leading, spacing: 12) {
                header
                Text(AnimalsLogic.soundboardDescriptionText(role: model.session.state.settings.roleName))
                    .font(.system(size: 13))
                    .foregroundStyle(Theme.inkMuted)
                    .fixedSize(horizontal: false, vertical: true)
                content
            }
        }
    }

    private var header: some View {
        Text(AnimalsLogic.soundboardTitle(availableCount: AnimalsLogic.availableCount(store.animals)))
            .font(.system(size: 16, weight: .bold))
            .foregroundStyle(Theme.ink)
            .fixedSize(horizontal: false, vertical: true)
            .accessibilityIdentifier("animals-soundboard-title")
    }

    @ViewBuilder
    private var content: some View {
        if store.isLoading && store.animals.isEmpty {
            HStack(spacing: 8) {
                ProgressView()
                Text(AnimalsLogic.animalsLoadingText)
                    .font(.system(size: 13))
                    .foregroundStyle(Theme.inkMuted)
            }
            .frame(maxWidth: .infinity)
            .padding(.vertical, 20)
        } else if store.animals.isEmpty {
            emptyState
        } else {
            LazyVGrid(columns: columns, spacing: 10) {
                ForEach(store.animals, id: \.id) { animal in
                    animalTile(animal)
                }
            }
        }
    }

    private var emptyState: some View {
        VStack(spacing: 10) {
            Text(store.loadErrorMessage ?? AnimalsLogic.animalsEmptyMessage)
                .font(.system(size: 13))
                .foregroundStyle(store.loadErrorMessage == nil ? Theme.inkMuted : Theme.danger)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
            Button {
                Task { await store.refresh(using: model) }
            } label: {
                Text(AnimalsLogic.animalsRetryButtonTitle)
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundStyle(Theme.ink)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 8)
                    .background(Capsule().fill(Theme.surfaceSoft))
                    .overlay(Capsule().stroke(Theme.border, lineWidth: 1))
            }
            .buttonStyle(.plain)
            .disabled(store.isLoading)
            .accessibilityIdentifier("animals-retry")
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 16)
    }

    private func animalTile(_ animal: AnimalDTO) -> some View {
        let isPlaying = store.playingAnimalId == animal.id
        let isBusy = store.playingAnimalId != nil
        let subtitle = AnimalsLogic.tileSubtitle(animal: animal)
        return Button {
            Task { await store.play(animal: animal, using: model) }
        } label: {
            VStack(spacing: 4) {
                Text(animal.emoji)
                    .font(.system(size: 34))
                    .accessibilityHidden(true)
                Text(animal.name)
                    .font(.system(size: 14, weight: .bold))
                    .foregroundStyle(Theme.ink)
                    .lineLimit(1)
                    .minimumScaleFactor(0.8)
                Text(subtitle)
                    .font(.system(size: 11))
                    .foregroundStyle(Theme.inkMuted)
                    .lineLimit(1)
                    .minimumScaleFactor(0.8)
            }
            .frame(maxWidth: .infinity)
            .padding(.vertical, 14)
            .padding(.horizontal, 8)
            .background(
                RoundedRectangle(cornerRadius: 16, style: .continuous)
                    .fill(isPlaying ? Theme.accentSoft : Color(hex: 0xFFFDFA))
            )
            .overlay(
                RoundedRectangle(cornerRadius: 16, style: .continuous)
                    .stroke(isPlaying ? Theme.accent : Theme.border, lineWidth: 1.5)
            )
            .opacity(animal.available ? 1 : 0.45)
        }
        .buttonStyle(.plain)
        .disabled(!animal.available || isBusy)
        .accessibilityLabel("\(animal.name)，\(subtitle)")
        .accessibilityIdentifier("animal-tile-\(animal.id)")
    }
}
