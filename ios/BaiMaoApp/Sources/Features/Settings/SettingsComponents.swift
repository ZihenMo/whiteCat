import SwiftUI
import BaiMaoCore

/// 设置页卡片容器：白底、圆角、细边框，对齐 PWA `.card`。
struct SettingsCard<Content: View>: View {
    private let content: Content

    init(@ViewBuilder content: () -> Content) {
        self.content = content()
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            content
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            RoundedRectangle(cornerRadius: Theme.cornerRadius, style: .continuous)
                .fill(Theme.surface)
        )
        .overlay(
            RoundedRectangle(cornerRadius: Theme.cornerRadius, style: .continuous)
                .stroke(Theme.border, lineWidth: 1)
        )
    }
}

/// 卡片分组标题。
struct SettingsCardTitle: View {
    let title: String

    var body: some View {
        Text(title)
            .font(.system(size: 16, weight: .bold))
            .foregroundStyle(Theme.ink)
    }
}

/// 设置行的标题 + 说明文案。
struct SettingsRowText: View {
    let title: String
    var description: String? = nil

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(title)
                .font(.system(size: 14, weight: .semibold))
                .foregroundStyle(Theme.ink)
                .fixedSize(horizontal: false, vertical: true)
            if let description, !description.isEmpty {
                Text(description)
                    .font(.system(size: 12))
                    .foregroundStyle(Theme.inkMuted)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// 开关行：左侧标题/说明，右侧 Toggle；请求中或联动禁用时置灰。
struct SettingsToggleRow: View {
    let title: String
    var description: String? = nil
    @Binding var isOn: Bool
    var isDisabled: Bool = false

    var body: some View {
        HStack(alignment: .center, spacing: 14) {
            SettingsRowText(title: title, description: description)
            Toggle("", isOn: $isOn)
                .labelsHidden()
                .tint(Theme.sage)
                .disabled(isDisabled)
        }
        .opacity(isDisabled ? 0.5 : 1)
    }
}

/// 下拉选择行：左侧标题/说明，右侧菜单样式 Picker。
struct SettingsSelectRow<Value: Hashable>: View {
    let title: String
    var description: String? = nil
    let options: [SettingsOption<Value>]
    @Binding var selection: Value
    var isDisabled: Bool = false

    var body: some View {
        HStack(alignment: .center, spacing: 12) {
            SettingsRowText(title: title, description: description)
            Picker("", selection: $selection) {
                ForEach(options) { option in
                    Text(option.label).tag(option.value)
                }
            }
            .labelsHidden()
            .pickerStyle(.menu)
            .tint(Theme.ink)
            .disabled(isDisabled)
        }
        .opacity(isDisabled ? 0.5 : 1)
    }
}

/// 文本字段容器：标题 + 调用方提供的输入控件 + 可选提示。
struct SettingsFieldContainer<Content: View>: View {
    let title: String
    var hint: String?
    private let content: Content

    init(title: String, hint: String? = nil, @ViewBuilder content: () -> Content) {
        self.title = title
        self.hint = hint
        self.content = content()
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title)
                .font(.system(size: 13, weight: .semibold))
                .foregroundStyle(Theme.ink)
            content
            if let hint, !hint.isEmpty {
                Text(hint)
                    .font(.system(size: 11))
                    .foregroundStyle(Theme.inkMuted)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

extension View {
    /// 设置页文本输入框统一外观（浅底、圆角、细边框）。
    func settingsInputStyle() -> some View {
        self
            .font(.system(size: 14))
            .foregroundStyle(Theme.ink)
            .padding(.horizontal, 12)
            .padding(.vertical, 10)
            .background(
                RoundedRectangle(cornerRadius: 11, style: .continuous)
                    .fill(Theme.surfaceSoft)
            )
            .overlay(
                RoundedRectangle(cornerRadius: 11, style: .continuous)
                    .stroke(Theme.border, lineWidth: 1)
            )
    }
}

/// 小型胶囊按钮（状态卡「刷新」「编辑」）。
struct SettingsSmallButton: View {
    let title: String
    var isPrimary: Bool = false
    var isDisabled: Bool = false
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Text(title)
                .font(.system(size: 13, weight: .semibold))
                .foregroundStyle(isPrimary ? Color.white : Theme.ink)
                .padding(.horizontal, 12)
                .padding(.vertical, 7)
                .background(
                    RoundedRectangle(cornerRadius: 10, style: .continuous)
                        .fill(isPrimary ? Theme.accent : Theme.surfaceSoft)
                )
                .overlay(
                    RoundedRectangle(cornerRadius: 10, style: .continuous)
                        .stroke(isPrimary ? Color.clear : Theme.border, lineWidth: 1)
                )
                .opacity(isDisabled ? 0.55 : 1)
        }
        .buttonStyle(.plain)
        .disabled(isDisabled)
    }
}

/// 通栏主按钮（保存并重连、底座入口）。
struct SettingsPrimaryButton: View {
    let title: String
    var isDisabled: Bool = false
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Text(title)
                .font(.system(size: 15, weight: .semibold))
                .foregroundStyle(.white)
                .frame(maxWidth: .infinity, minHeight: 46)
                .background(
                    RoundedRectangle(cornerRadius: 14, style: .continuous)
                        .fill(Theme.accent)
                )
                .opacity(isDisabled ? 0.55 : 1)
        }
        .buttonStyle(.plain)
        .disabled(isDisabled)
    }
}

/// 状态圆点：online 绿 / warn 橙 / offline 灰红，对齐 PWA `.status-dot`。
struct SettingsStatusDot: View {
    let dot: StatusDot

    var body: some View {
        ZStack {
            if dot != .offline {
                Circle()
                    .fill(glowColor)
                    .frame(width: 14, height: 14)
            }
            Circle()
                .fill(color)
                .frame(width: 8, height: 8)
        }
        .frame(width: 14, height: 14)
    }

    private var color: Color {
        switch dot {
        case .online: return Theme.sage
        case .warn: return Color(hex: 0xD99A2B)
        case .offline: return Theme.danger
        }
    }

    private var glowColor: Color {
        dot == .online ? Theme.sageSoft : Color(hex: 0xFDF1DB)
    }
}

/// 引擎状态行：圆点 + 标签 + 值（+ 可选 detail 说明）。
struct SettingsStatusRow: View {
    let dot: StatusDot
    let label: String
    let value: String
    var detail: String? = nil

    var body: some View {
        HStack(alignment: .top, spacing: 8) {
            SettingsStatusDot(dot: dot)
                .padding(.top, 3)
            VStack(alignment: .leading, spacing: 2) {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(label)
                        .font(.system(size: 12))
                        .foregroundStyle(Theme.inkMuted)
                        .frame(width: 74, alignment: .leading)
                    Text(value)
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(Theme.ink)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if let detail, !detail.isEmpty {
                    Text(detail)
                        .font(.system(size: 11))
                        .foregroundStyle(Theme.inkMuted)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.leading, 82)
                }
            }
        }
    }
}
