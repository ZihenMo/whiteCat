import SwiftUI
import UIKit
import BaiMaoCore

/// 纯黑常驻底座模式：呼吸脉冲、状态标题、唤醒提示、最近一句；双击屏幕（<400ms）退出。
struct DockOverlay: View {
    @Environment(AppModel.self) private var model
    @State private var lastTapAt: Date = .distantPast

    var body: some View {
        let state = model.session.state
        let shouldAnimate = HomePresentation.shallAnimateOrb(state: state)
        let level = shouldAnimate ? clampLevel(state.audioLevel) : 0

        ZStack {
            Color.black.ignoresSafeArea()

            VStack(spacing: 16) {
                pulse(shouldAnimate: shouldAnimate, level: level)
                Text(HomePresentation.statusText(state: state))
                    .font(.system(size: 18, weight: .semibold))
                    .foregroundStyle(Color(hex: 0x777777))
                Text(HomePresentation.dockHint(wakeWord: state.settings.wakeWord))
                    .font(.system(size: 12))
                    .foregroundStyle(Color(hex: 0x444444))
                    .multilineTextAlignment(.center)
                Text(HomePresentation.dockTranscript(state: state))
                    .font(.system(size: 14))
                    .foregroundStyle(Color(hex: 0x888888))
                    .multilineTextAlignment(.center)
                    .frame(maxWidth: 300)
                    .frame(minHeight: 22)
            }
            .padding(24)
        }
        .contentShape(Rectangle())
        .onTapGesture {
            handleTap()
        }
        .onAppear {
            UIApplication.shared.isIdleTimerDisabled = true
        }
        .onDisappear {
            UIApplication.shared.isIdleTimerDisabled = false
        }
    }

    @ViewBuilder
    private func pulse(shouldAnimate: Bool, level: Double) -> some View {
        if shouldAnimate {
            Circle()
                .fill(Color(hex: 0x2F5B46))
                .frame(width: 24, height: 24)
                .scaleEffect(CGFloat(0.95 + level * 0.9))
                .opacity(min(1, 0.3 + level * 0.7))
                .frame(width: 60, height: 60)
        } else {
            TimelineView(.animation(minimumInterval: 1.0 / 30.0)) { context in
                let t = context.date.timeIntervalSinceReferenceDate
                let breath = 0.5 + 0.5 * sin(t * (2 * .pi / 3))
                Circle()
                    .fill(Color(hex: 0x2F5B46))
                    .frame(width: 24, height: 24)
                    .scaleEffect(CGFloat(0.9 + 0.25 * breath))
                    .opacity(0.25 + 0.6 * breath)
                    .frame(width: 60, height: 60)
            }
        }
    }

    private func handleTap() {
        let now = Date()
        if now.timeIntervalSince(lastTapAt) < 0.4 {
            lastTapAt = .distantPast
            let session = model.session
            // 退出 toast 与免提恢复由 SessionStore.exitDockMode 负责。
            Task { @MainActor in
                await session.exitDockMode()
            }
        } else {
            lastTapAt = now
        }
    }

    private func clampLevel(_ level: Double) -> Double {
        min(1, max(0, level.isFinite ? level : 0))
    }
}
