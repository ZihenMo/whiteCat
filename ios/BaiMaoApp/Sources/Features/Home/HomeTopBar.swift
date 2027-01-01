import SwiftUI
import BaiMaoCore

/// 顶部状态栏：品牌标题、输出设备、连接点、可停止状态胶囊、刷新/重连按钮。
struct HomeTopBar: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        let state = model.session.state
        let pill = HomePresentation.statePill(state: state)
        HStack(spacing: 10) {
            HStack(spacing: 10) {
                Image(systemName: "cat.fill")
                    .font(.system(size: 21, weight: .semibold))
                    .foregroundStyle(Theme.accent)
                    .frame(width: 38, height: 38)
                    .background(Circle().fill(Theme.accentSoft))
                    .allowsHitTesting(false)

                VStack(alignment: .leading, spacing: 1) {
                    Text(HomePresentation.roleTitle(role: state.settings.roleName))
                        .font(.system(size: 16, weight: .bold))
                        .foregroundStyle(Theme.ink)
                        .lineLimit(1)
                    Text(HomePresentation.outputSubtitle(device: state.playback.outputDevice))
                        .font(.system(size: 12))
                        .foregroundStyle(Theme.inkMuted)
                        .lineLimit(1)
                }
                .allowsHitTesting(false)
            }

            Spacer(minLength: 4)

            HStack(spacing: 8) {
                connectionDot(online: state.wsOnline)
                pillButton(pill: pill)
                reloadButton
            }
        }
    }

    private func connectionDot(online: Bool) -> some View {
        ZStack {
            if online {
                Circle()
                    .fill(Theme.sageSoft)
                    .frame(width: 17, height: 17)
            }
            Circle()
                .fill(online ? Theme.sage : Theme.danger.opacity(0.65))
                .frame(width: 9, height: 9)
        }
        .frame(width: 17, height: 17)
        .allowsHitTesting(false)
        .accessibilityLabel(online ? "实时连接正常" : "实时连接断开")
    }

    private func pillButton(pill: StatePillPresentation) -> some View {
        Button {
            handlePillTap(pill)
        } label: {
            HStack(spacing: 4) {
                Text(pill.label)
                if pill.stoppable {
                    Text("■").font(.system(size: 7))
                }
            }
            .font(.system(size: 12, weight: .semibold))
            .foregroundStyle(pillColors(pill.styleClass).foreground)
            .padding(.horizontal, 11)
            .padding(.vertical, 5)
            .background(Capsule().fill(pillColors(pill.styleClass).background))
            .overlay(
                Capsule().stroke(
                    Theme.accentStrong.opacity(pill.stoppable ? 0.34 : 0),
                    lineWidth: 1.5
                )
            )
        }
        .buttonStyle(.plain)
        .disabled(!pill.stoppable)
        .accessibilityLabel(HomePresentation.pillAccessibilityLabel(state: model.session.state))
    }

    private var reloadButton: some View {
        Button {
            model.toast.show(HomePresentation.reconnectingToast, duration: 2.0)
            model.session.reconnect()
        } label: {
            Image(systemName: "arrow.clockwise")
                .font(.system(size: 14, weight: .semibold))
                .foregroundStyle(Theme.ink)
                .frame(width: 32, height: 32)
                .background(Circle().fill(Theme.surface))
                .overlay(Circle().stroke(Theme.border, lineWidth: 1))
        }
        .buttonStyle(.plain)
        .accessibilityLabel("刷新页面与配置")
    }

    private func handlePillTap(_ pill: StatePillPresentation) {
        guard pill.stoppable else { return }
        let session = model.session
        // 成功 toast“已停止”与失败错误提示均由 SessionStore.toggleInterrupt 统一弹出。
        Task { @MainActor in
            await session.toggleInterrupt()
        }
    }

    private func pillColors(_ styleClass: String) -> (foreground: Color, background: Color) {
        switch styleClass {
        case "playing":
            return (Theme.sage, Theme.sageSoft)
        case "speaking", "processing":
            return (Theme.accentStrong, Theme.accentSoft)
        case "listening", "recording":
            return (Theme.danger, Theme.dangerSoft)
        default:
            return (Theme.inkMuted, Theme.surfaceSoft)
        }
    }
}
