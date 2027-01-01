import SwiftUI
import BaiMaoCore

/// 屏幕中间偏上的浮动音量条：图标、进度条、当前百分比与护耳上限提示。
struct VolumeHUDView: View {
    let percent: Int
    let capPercent: Int

    var body: some View {
        let ratio = HomePresentation.volumeRatio(percent: percent, capPercent: capPercent)
        VStack(spacing: 8) {
            Text("🔊")
                .font(.system(size: 15))
                .opacity(0.78)

            GeometryReader { geo in
                let height = geo.size.height
                let fillHeight = height * CGFloat(ratio)
                ZStack(alignment: .bottom) {
                    Capsule()
                        .fill(Theme.border)
                        .frame(width: 6, height: height)
                        .frame(maxWidth: .infinity, alignment: .center)
                    Capsule()
                        .fill(
                            LinearGradient(
                                colors: [Theme.accent, Color(hex: 0xF6B284)],
                                startPoint: .bottom,
                                endPoint: .top
                            )
                        )
                        .frame(width: 6, height: max(0, fillHeight))
                        .frame(maxWidth: .infinity, alignment: .center)
                    Circle()
                        .fill(Color.white)
                        .frame(width: 22, height: 22)
                        .overlay(Circle().stroke(Theme.accent, lineWidth: 2))
                        .shadow(color: Color(hex: 0x483422).opacity(0.22), radius: 4, y: 2)
                        .position(x: geo.size.width / 2, y: height - fillHeight)
                }
            }
            .frame(width: 24, height: 128)

            Text("\(percent)%")
                .font(.system(size: 12, weight: .bold))
                .foregroundStyle(Theme.inkMuted)
                .monospacedDigit()

            Text("护耳上限 \(capPercent)%")
                .font(.system(size: 9))
                .foregroundStyle(Theme.inkMuted.opacity(0.85))
                .lineLimit(1)
                .fixedSize()
        }
        .padding(.vertical, 14)
        .padding(.horizontal, 8)
        .frame(width: 68)
        .background(
            RoundedRectangle(cornerRadius: 34, style: .continuous)
                .fill(Color.white.opacity(0.92))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 34, style: .continuous)
                .stroke(Theme.border.opacity(0.9), lineWidth: 1)
        )
        .shadow(color: Color(hex: 0x483422).opacity(0.16), radius: 18, y: 12)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("音量")
        .accessibilityValue("\(percent)%")
        .accessibilityHint("护耳上限 \(capPercent)%")
    }
}
