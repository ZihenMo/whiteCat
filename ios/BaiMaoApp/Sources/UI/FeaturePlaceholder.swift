import SwiftUI

/// 本票各 Tab 占位内容；后续功能票替换为真实页面。
public struct FeaturePlaceholder: View {
    public let title: String
    public let message: String
    public let symbol: String

    public init(title: String, message: String, symbol: String) {
        self.title = title
        self.message = message
        self.symbol = symbol
    }

    public var body: some View {
        ZStack {
            Theme.background.ignoresSafeArea()
            VStack(spacing: Theme.spacingM) {
                Image(systemName: symbol)
                    .font(.system(size: 44, weight: .semibold))
                    .foregroundStyle(Theme.sage)
                Text(title)
                    .font(.title2.weight(.semibold))
                    .foregroundStyle(Theme.ink)
                Text(message)
                    .font(.subheadline)
                    .foregroundStyle(Theme.inkMuted)
            }
            .padding(Theme.spacingL)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .navigationTitle(title)
    }
}
