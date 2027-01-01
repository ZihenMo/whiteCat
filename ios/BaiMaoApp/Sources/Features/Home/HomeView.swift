import SwiftUI
import UIKit
import BaiMaoCore

/// 遥控台：顶部状态栏 + 播报条 + 贴底语音主按钮 + 歌词/记忆条 + 音量手势 HUD + 纯黑底座模式。
struct HomeView: View {
    @Environment(AppModel.self) private var model
    @State private var speechDock = SpeechDockController()
    @State private var volumeController = HomeVolumeController()
    @State private var handlerID: UUID?

    var body: some View {
        let state = model.session.state
        GeometryReader { geometry in
            ZStack(alignment: .top) {
                Theme.background.ignoresSafeArea()

                // 空白区域纵向滑动调音量；主按钮与按钮控件自身手势优先。
                Color.clear
                    .contentShape(Rectangle())
                    .ignoresSafeArea()
                    .gesture(volumeGesture(screenHeight: geometry.size.height))

                VStack(spacing: 0) {
                    VStack(spacing: 10) {
                        HomeTopBar()
                        SpeechDockView(controller: speechDock)
                    }
                    .padding(.horizontal, 14)
                    .padding(.top, 4)

                    Spacer(minLength: 0)

                    VStack(spacing: 10) {
                        VoiceOrb(state: state)
                        LyricsStrip(playback: state.playback)
                        MemoryStrip(state: state)
                    }
                    .padding(.horizontal, 12)
                    .padding(.bottom, 8)
                }

                volumeHUDOverlay(geometry: geometry)
            }
        }
        .background(Theme.background.ignoresSafeArea())
        .fullScreenCover(isPresented: dockBinding) {
            DockOverlay()
        }
        .onAppear {
            handleAppear()
        }
        .onDisappear {
            handleDisappear()
        }
        .onChange(of: model.session.state.playback) { _, playback in
            volumeController.syncFromPlayback(playback)
        }
        .onChange(of: model.session.state.isDockActive) { _, active in
            UIApplication.shared.isIdleTimerDisabled = active
        }
    }

    // MARK: - Overlays

    private var dockBinding: Binding<Bool> {
        Binding(
            get: { model.session.state.isDockActive },
            set: { newValue in
                guard !newValue, model.session.state.isDockActive else { return }
                let session = model.session
                Task { @MainActor in
                    await session.exitDockMode()
                }
            }
        )
    }

    private func volumeHUDOverlay(geometry: GeometryProxy) -> some View {
        VolumeHUDView(
            percent: volumeController.percent,
            capPercent: volumeController.capPercent
        )
        .opacity(volumeController.isVisible ? 1 : 0)
        .scaleEffect(volumeController.isVisible ? 1 : 0.92)
        .position(x: geometry.size.width / 2, y: geometry.size.height * 0.32)
        .allowsHitTesting(false)
        .animation(.easeOut(duration: 0.16), value: volumeController.isVisible)
    }

    // MARK: - Volume gesture

    private func volumeGesture(screenHeight: CGFloat) -> some Gesture {
        DragGesture(minimumDistance: 6, coordinateSpace: .global)
            .onChanged { value in
                volumeController.dragChanged(
                    startLocation: value.startLocation,
                    currentLocation: value.location,
                    playback: model.session.state.playback,
                    screenHeight: Double(screenHeight)
                )
            }
            .onEnded { value in
                volumeController.dragEnded(currentLocation: value.location)
            }
    }

    // MARK: - Lifecycle

    private func handleAppear() {
        volumeController.configure(api: model.api, toast: model.toast)
        volumeController.syncFromPlayback(model.session.state.playback)
        speechDock.syncFromState(model.session.state)
        UIApplication.shared.isIdleTimerDisabled = model.session.state.isDockActive

        guard handlerID == nil else { return }
        let dock = speechDock
        handlerID = model.session.addEventHandler { message, state in
            dock.handle(message: message, state: state)
        }
    }

    private func handleDisappear() {
        if let id = handlerID {
            model.session.removeEventHandler(id)
            handlerID = nil
        }
        speechDock.cancelTimers()
        volumeController.cancelDragAndTimers()
        UIApplication.shared.isIdleTimerDisabled = false
    }
}
