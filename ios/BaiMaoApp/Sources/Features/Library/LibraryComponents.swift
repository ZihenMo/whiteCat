import SwiftUI
import BaiMaoCore

/// 磨耳朵页面通用卡片容器（白底、描边、圆角，对齐 PWA card）。
struct LibraryCard<Content: View>: View {
    private let content: () -> Content

    init(@ViewBuilder content: @escaping () -> Content) {
        self.content = content
    }

    var body: some View {
        content()
            .padding(Theme.spacingM)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Theme.surface)
            .clipShape(RoundedRectangle(cornerRadius: Theme.cornerRadius, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: Theme.cornerRadius, style: .continuous)
                    .stroke(Theme.border, lineWidth: 1)
            )
    }
}

/// 列表行内小按钮样式（对齐 PWA .btn.sm）。
enum LibraryActionKind {
    case primary
    case sage
    case plain
    case danger

    var foreground: Color {
        switch self {
        case .primary: return Theme.accentStrong
        case .sage: return Theme.sage
        case .plain: return Theme.ink
        case .danger: return Theme.danger
        }
    }

    var background: Color {
        switch self {
        case .primary: return Theme.accentSoft
        case .sage: return Theme.sageSoft
        case .plain: return Theme.surfaceSoft
        case .danger: return Theme.dangerSoft
        }
    }

    var border: Color {
        switch self {
        case .primary: return Theme.accent.opacity(0.35)
        case .sage: return Theme.sage.opacity(0.35)
        case .plain: return Theme.border
        case .danger: return Theme.danger.opacity(0.35)
        }
    }
}

struct LibraryActionButton: View {
    let title: String
    var kind: LibraryActionKind = .plain
    var disabled: Bool = false
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Text(title)
                .font(.system(size: 12, weight: .semibold))
                .foregroundStyle(kind.foreground)
                .padding(.horizontal, 10)
                .padding(.vertical, 6)
                .background(kind.background)
                .clipShape(Capsule())
                .overlay(Capsule().stroke(kind.border, lineWidth: 1))
                .opacity(disabled ? 0.45 : 1)
        }
        .buttonStyle(.plain)
        .disabled(disabled)
    }
}

/// 分类 / 音频 / 主听 / 已缓存等标签 badge。
struct LibraryTagBadge: View {
    let text: String
    var background: Color = Theme.surfaceSoft
    var foreground: Color = Theme.inkMuted

    var body: some View {
        Text(text)
            .font(.system(size: 11, weight: .semibold))
            .foregroundStyle(foreground)
            .padding(.horizontal, 7)
            .padding(.vertical, 3)
            .background(background)
            .clipShape(RoundedRectangle(cornerRadius: 6, style: .continuous))
            .lineLimit(1)
    }

    static func category(_ category: String) -> LibraryTagBadge {
        let text = LibraryLogic.categoryLabel(category)
        switch category {
        case "poem":
            return LibraryTagBadge(text: text, background: Color(hex: 0xEAF1FB), foreground: Color(hex: 0x3C6BB0))
        case "story":
            return LibraryTagBadge(text: text, background: Color(hex: 0xF3ECFA), foreground: Color(hex: 0x7A5AA6))
        case "music":
            return LibraryTagBadge(text: text, background: Theme.accentSoft, foreground: Theme.accentStrong)
        default:
            return LibraryTagBadge(text: text, background: Theme.sageSoft, foreground: Theme.sage)
        }
    }

    static func weekly() -> LibraryTagBadge {
        LibraryTagBadge(text: "主听", background: Theme.accentSoft, foreground: Theme.accentStrong)
    }

    static func plain(_ text: String) -> LibraryTagBadge {
        LibraryTagBadge(text: text)
    }
}

/// 分类 pill tabs（全部 / 儿歌 / 诗词 / 故事 / 歌曲）。
struct LibraryPillTabs: View {
    let tabs: [LibraryCategory]
    let selected: String
    let onSelect: (String) -> Void

    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                ForEach(tabs, id: \.rawValue) { tab in
                    Button {
                        onSelect(tab.rawValue)
                    } label: {
                        Text(tab.label)
                            .font(.system(size: 13, weight: .semibold))
                            .foregroundStyle(selected == tab.rawValue ? Color.white : Theme.inkMuted)
                            .padding(.horizontal, 12)
                            .padding(.vertical, 6)
                            .background(selected == tab.rawValue ? Theme.sage : Theme.surfaceSoft)
                            .clipShape(Capsule())
                    }
                    .buttonStyle(.plain)
                }
            }
        }
    }
}
