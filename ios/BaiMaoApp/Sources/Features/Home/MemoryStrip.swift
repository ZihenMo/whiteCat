import SwiftUI
import BaiMaoCore

/// 短期记忆条：显示 working_memory 摘要，为空隐藏。
struct MemoryStrip: View {
    let state: SessionState

    var body: some View {
        if let text = HomePresentation.memoryStripText(state: state) {
            Text(text)
                .font(.system(size: 13))
                .foregroundStyle(Color(hex: 0x6B6257))
                .multilineTextAlignment(.center)
                .padding(.horizontal, 14)
                .padding(.vertical, 8)
                .background(
                    Capsule()
                        .fill(Color.white.opacity(0.72))
                        .overlay(Capsule().stroke(Theme.accent.opacity(0.22), lineWidth: 1))
                        .allowsHitTesting(false)
                )
                .frame(maxWidth: 560)
                .allowsHitTesting(false)
        }
    }
}
