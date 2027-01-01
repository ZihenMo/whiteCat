import SwiftUI
import BaiMaoCore

/// 顶部播报条：听到 / 已唤醒 / 思考 / 回复（Markdown 渐进显示）/ 异常提示。
struct SpeechDockView: View {
    let controller: SpeechDockController

    var body: some View {
        Group {
            if controller.content.isVisible {
                card
                    .transition(.opacity.combined(with: .move(edge: .top)))
            }
        }
        .animation(.easeInOut(duration: 0.22), value: controller.content.isVisible)
    }

    private var card: some View {
        let content = controller.content
        return VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                Text(content.tag)
                    .font(.system(size: 12, weight: .bold))
                    .foregroundStyle(content.isHeardStyle ? Theme.sage : Theme.accentStrong)
                    .padding(.horizontal, 9)
                    .padding(.vertical, 2)
                    .background(
                        Capsule().fill(content.isHeardStyle ? Theme.sageSoft : Theme.accentSoft)
                    )
                    .allowsHitTesting(false)

                EqualizerView(isActive: content.isSpeaking)
                    .allowsHitTesting(false)

                Text(content.status)
                    .font(.system(size: 12))
                    .foregroundStyle(Theme.inkMuted)
                    .lineLimit(1)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .allowsHitTesting(false)

                Button {
                    controller.hide()
                } label: {
                    Text("×")
                        .font(.system(size: 20))
                        .foregroundStyle(Theme.inkMuted)
                        .frame(width: 32, height: 32)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("收起消息")
            }

            if !content.heardLine.isEmpty {
                Text("听到：“\(content.heardLine)”")
                    .font(.system(size: 12))
                    .foregroundStyle(Theme.inkMuted)
                    .lineLimit(2)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .allowsHitTesting(false)
            }

            if content.isReply {
                ScrollView(.vertical, showsIndicators: false) {
                    MarkdownBlocksView(blocks: content.blocks, characterLimit: controller.revealLimit)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                .frame(maxHeight: 195)
            } else {
                Text(content.bodyText)
                    .font(.system(size: 14))
                    .foregroundStyle(Theme.ink)
                    .lineSpacing(4)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .fixedSize(horizontal: false, vertical: true)
                    .allowsHitTesting(false)
            }
        }
        .padding(.horizontal, 12)
        .padding(.top, 10)
        .padding(.bottom, 12)
        .background(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .fill(Color(hex: 0xFFFDFA))
                .shadow(color: .black.opacity(0.07), radius: 10, y: 5)
                .allowsHitTesting(false)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .stroke(Theme.border, lineWidth: 1)
                .allowsHitTesting(false)
        )
    }
}

/// 播报中的五条音柱，对齐 PWA .speech-eq 动画。
private struct EqualizerView: View {
    let isActive: Bool

    var body: some View {
        if isActive {
            TimelineView(.animation(minimumInterval: 1.0 / 30.0)) { context in
                bars(time: context.date.timeIntervalSinceReferenceDate)
            }
            .frame(width: 28, height: 18)
        } else {
            bars(time: nil)
                .frame(width: 28, height: 18)
                .opacity(0.3)
        }
    }

    private func bars(time: TimeInterval?) -> some View {
        HStack(alignment: .center, spacing: 2) {
            ForEach(0..<5, id: \.self) { index in
                Capsule()
                    .fill(Theme.accent)
                    .frame(width: 3, height: barHeight(index: index, time: time))
            }
        }
    }

    private func barHeight(index: Int, time: TimeInterval?) -> CGFloat {
        guard let time else { return 4 }
        let wave = abs(sin(time * 6.0 + Double(index) * 0.9))
        return 4 + 12 * CGFloat(wave)
    }
}
