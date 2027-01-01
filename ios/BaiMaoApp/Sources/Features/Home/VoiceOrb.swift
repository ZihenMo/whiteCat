import SwiftUI
import BaiMaoCore

/// 贴底超大语音主按钮：三层声波环、按住说话手势（不丢抬起事件）与唤醒扩散动画。
struct VoiceOrb: View {
    @Environment(AppModel.self) private var model
    let state: SessionState

    @State private var isPressing = false
    @State private var pressBeginTask: Task<Void, Never>?
    @GestureState private var gestureActive = false
    @State private var wakePulse: CGFloat = 0
    @State private var wakeBounceScale: CGFloat = 1
    @State private var wakeGlow: CGFloat = 0
    @State private var wakeAnimationID = 0

    private let stageSize: CGFloat = 300
    private let orbSize: CGFloat = 256

    var body: some View {
        let content = HomePresentation.orbContent(state: state)
        let listening = HomePresentation.listeningFlag(state: state)
        let thinking = HomePresentation.isThinkingForLayout(state: state)
        let speaking = HomePresentation.isSpeakingFlag(state: state)
        let level = HomePresentation.shallAnimateOrb(state: state) ? clampLevel(state.audioLevel) : 0
        let handsFree = state.handsFreeWake && !state.pttHolding

        ZStack {
            ringLayer(level: level, listening: listening, thinking: thinking, speaking: speaking)
            orbButton(content: content, listening: listening, handsFree: handsFree, level: level)
        }
        .frame(width: stageSize, height: stageSize)
        .onChange(of: gestureActive) { _, active in
            if !active, isPressing {
                endPress()
            }
        }
        .onChange(of: state.wakeAnimationToken) { _, _ in
            triggerWakeAnimation()
        }
        .onDisappear {
            if isPressing {
                endPress()
            }
        }
    }

    // MARK: - Rings

    @ViewBuilder
    private func ringLayer(level: Double, listening: Bool, thinking: Bool, speaking: Bool) -> some View {
        ZStack {
            if listening {
                listeningRing(opacity: 0.32 + level * 0.68, scale: 1.01 + level * 0.32)
                listeningRing(opacity: 0.20 + level * 0.60, scale: 1.08 + level * 0.50)
                listeningRing(opacity: 0.12 + level * 0.50, scale: 1.15 + level * 0.68)
            } else if thinking || speaking {
                TimelineView(.animation) { context in
                    let t = context.date.timeIntervalSinceReferenceDate
                    let pulse = 0.5 + 0.5 * sin(t * 2 * .pi / 1.5)
                    Circle()
                        .stroke(Theme.accent.opacity(0.55), lineWidth: 2.5)
                        .padding(8)
                        .scaleEffect(CGFloat(0.98 + 0.20 * pulse))
                        .opacity(0.35 + 0.40 * pulse)
                }
            }

            if wakePulse > 0 {
                Circle()
                    .stroke(Theme.accent.opacity(0.92), lineWidth: 3.5)
                    .padding(8)
                    .scaleEffect(0.96 + wakePulse * 0.62)
                    .opacity(Double(max(0, 1 - wakePulse)))
            }
        }
        .allowsHitTesting(false)
    }

    private func listeningRing(opacity: Double, scale: Double) -> some View {
        ZStack {
            Circle()
                .fill(
                    RadialGradient(
                        colors: [Theme.danger.opacity(0.14), .clear],
                        center: .center,
                        startRadius: 0,
                        endRadius: 142
                    )
                )
            Circle()
                .stroke(Theme.danger.opacity(0.55), lineWidth: 2.5)
        }
        .padding(8)
        .scaleEffect(CGFloat(scale))
        .opacity(opacity)
    }

    // MARK: - Orb

    private func orbButton(content: OrbContent, listening: Bool, handsFree: Bool, level: Double) -> some View {
        let baseScale: CGFloat
        if listening {
            baseScale = 0.96 + CGFloat(level) * 0.05
        } else if handsFree {
            baseScale = 1 + CGFloat(level) * 0.055
        } else {
            baseScale = 1
        }

        let colors: [Color]
        let shadowColor: Color
        if listening {
            colors = [Color(hex: 0xF07979), Color(hex: 0xD95353), Color(hex: 0xBA3B3B)]
            shadowColor = Theme.danger.opacity(0.34)
        } else if handsFree {
            colors = [Color(hex: 0x6EB193), Color(hex: 0x4D8B6F), Color(hex: 0x3B7359)]
            shadowColor = Theme.sage.opacity(0.32)
        } else {
            colors = [Color(hex: 0xF6B284), Color(hex: 0xE57F47), Color(hex: 0xD16830)]
            shadowColor = Color(hex: 0xE27A44).opacity(0.34)
        }

        return VStack(spacing: 10) {
            Text(content.icon)
                .font(.system(size: 58))
            Text(content.label)
                .font(.system(size: 20, weight: .heavy))
                .lineLimit(1)
                .minimumScaleFactor(0.75)
            Text(content.sub)
                .font(.system(size: 13))
                .multilineTextAlignment(.center)
                .lineLimit(2)
                .minimumScaleFactor(0.85)
                .opacity(0.9)
        }
        .foregroundStyle(.white)
        .padding(20)
        .frame(width: orbSize, height: orbSize)
        .background(
            Circle()
                .fill(
                    RadialGradient(
                        colors: colors,
                        center: UnitPoint(x: 0.32, y: 0.28),
                        startRadius: 0,
                        endRadius: orbSize * 0.72
                    )
                )
                .shadow(color: shadowColor, radius: 17, y: 12)
        )
        .scaleEffect(baseScale * wakeBounceScale)
        .shadow(color: Theme.accent.opacity(0.65 * wakeGlow), radius: 18)
        .contentShape(Circle())
        .gesture(orbGesture)
        .accessibilityElement(children: .combine)
        .accessibilityLabel("\(content.label)，\(content.sub)")
    }

    // MARK: - Press gesture

    private var orbGesture: some Gesture {
        DragGesture(minimumDistance: 0)
            .updating($gestureActive) { _, active, _ in
                active = true
            }
            .onChanged { _ in
                beginPressIfNeeded()
            }
            .onEnded { _ in
                endPress()
            }
    }

    private func beginPressIfNeeded() {
        guard !isPressing else { return }
        isPressing = true
        let session = model.session
        pressBeginTask = Task { @MainActor in
            await session.orbPressBegan()
        }
    }

    private func endPress() {
        guard isPressing else { return }
        isPressing = false
        let session = model.session
        let beginTask = pressBeginTask
        pressBeginTask = nil
        // 串行等待按下流程进入状态后再松开，避免极快点按时松开先于按下执行。
        Task { @MainActor in
            await beginTask?.value
            await session.orbPressEnded()
        }
    }

    // MARK: - Wake animation

    private func triggerWakeAnimation() {
        wakeAnimationID += 1
        let id = wakeAnimationID
        wakePulse = 0
        wakeBounceScale = 1
        wakeGlow = 1
        withAnimation(.easeOut(duration: 1.25)) {
            wakePulse = 1
        }
        withAnimation(.easeOut(duration: 0.26)) {
            wakeBounceScale = 1.08
        }
        Task { @MainActor in
            try? await Task.sleep(nanoseconds: 260_000_000)
            guard id == wakeAnimationID else { return }
            withAnimation(.easeOut(duration: 0.49)) {
                wakeBounceScale = 1
                wakeGlow = 0
            }
            try? await Task.sleep(nanoseconds: 1_140_000_000)
            guard id == wakeAnimationID else { return }
            withAnimation(.linear(duration: 0)) {
                wakePulse = 0
            }
        }
    }

    private func clampLevel(_ level: Double) -> Double {
        min(1, max(0, level.isFinite ? level : 0))
    }
}
