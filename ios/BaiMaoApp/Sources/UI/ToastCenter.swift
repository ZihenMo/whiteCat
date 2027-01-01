import SwiftUI
import Observation

/// 全局底部胶囊 Toast 状态中心，供 013-019 各功能页复用。
@Observable
public final class ToastCenter {
    public private(set) var message: String?
    private var hideWorkItem: DispatchWorkItem?

    public init() {}

    public var isVisible: Bool {
        message != nil
    }

    public func show(_ message: String, duration: TimeInterval = 2.6) {
        runOnMain { [weak self] in
            self?.performShow(message, duration: duration)
        }
    }

    public func hide() {
        runOnMain { [weak self] in
            self?.performHide()
        }
    }

    private func performShow(_ message: String, duration: TimeInterval) {
        hideWorkItem?.cancel()
        self.message = message
        let workItem = DispatchWorkItem { [weak self] in
            self?.message = nil
            self?.hideWorkItem = nil
        }
        hideWorkItem = workItem
        DispatchQueue.main.asyncAfter(deadline: .now() + max(0.05, duration), execute: workItem)
    }

    private func performHide() {
        hideWorkItem?.cancel()
        hideWorkItem = nil
        message = nil
    }

    private func runOnMain(_ block: @escaping () -> Void) {
        if Thread.isMainThread {
            block()
        } else {
            DispatchQueue.main.async(execute: block)
        }
    }
}

public struct ToastOverlay: View {
    @Environment(AppModel.self) private var model

    public init() {}

    public var body: some View {
        if let message = model.toast.message {
            Text(message)
                .font(.system(size: 13, weight: .semibold))
                .foregroundStyle(.white)
                .multilineTextAlignment(.center)
                .padding(.horizontal, 16)
                .padding(.vertical, 9)
                .background(Theme.ink.opacity(0.92))
                .clipShape(Capsule())
                .shadow(color: .black.opacity(0.18), radius: 10, y: 8)
                .padding(.horizontal, 24)
                .padding(.bottom, 74)
                .transition(.opacity.combined(with: .move(edge: .bottom)))
                .animation(.easeInOut(duration: 0.2), value: message)
                .accessibilityIdentifier("toast")
        }
    }
}
