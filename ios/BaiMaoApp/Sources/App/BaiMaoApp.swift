import SwiftUI
import BaiMaoCore

@main
struct BaiMaoApp: App {
    @State private var model = AppModel()
    @Environment(\.scenePhase) private var scenePhase

    var body: some Scene {
        WindowGroup {
            RootView()
                .environment(model)
                .task {
                    model.bootstrap()
                }
                .onChange(of: scenePhase) { oldPhase, newPhase in
                    switch newPhase {
                    case .background:
                        Task { @MainActor in
                            await model.session.appDidEnterBackground()
                        }
                    case .active:
                        guard oldPhase == .background else { break }
                        Task { @MainActor in
                            await model.session.appDidBecomeActive()
                        }
                    default:
                        break
                    }
                }
        }
    }
}
