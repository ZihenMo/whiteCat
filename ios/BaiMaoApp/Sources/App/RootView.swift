import SwiftUI

public struct RootView: View {
    @Environment(AppModel.self) private var model
    @State private var selection: AppTab = .home

    public init() {}

    public var body: some View {
        ZStack {
            Theme.background.ignoresSafeArea()
            TabView(selection: $selection) {
                HomeView()
                    .tabItem { Label("遥控台", systemImage: "dot.radiowaves.left.and.right") }
                    .tag(AppTab.home)
                LibraryView()
                    .tabItem { Label("磨耳朵", systemImage: "book.fill") }
                    .tag(AppTab.library)
                AnimalsView()
                    .tabItem { Label("动物园", systemImage: "pawprint.fill") }
                    .tag(AppTab.animals)
                MomentsView()
                    .tabItem { Label("留声机", systemImage: "sparkles") }
                    .tag(AppTab.moments)
                SettingsView()
                    .tabItem { Label("设置", systemImage: "gearshape.fill") }
                    .tag(AppTab.settings)
            }
            .tint(Theme.sage)
        }
        .overlay(alignment: .bottom) {
            ToastOverlay()
        }
        .preferredColorScheme(.light)
        .onAppear {
            _ = model.serverConfig
        }
    }
}

enum AppTab: Hashable {
    case home
    case library
    case animals
    case moments
    case settings
}
