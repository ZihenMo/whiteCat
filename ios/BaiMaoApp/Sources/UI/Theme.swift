import SwiftUI

/// PWA 设计色板与布局常量（对齐 app/web/styles/main.css 的 :root 变量）。
public enum Theme {
    public static let background = Color(hex: 0xFCF9F3)
    public static let surface = Color(hex: 0xFFFFFF)
    public static let surfaceSoft = Color(hex: 0xF6EFE4)
    public static let border = Color(hex: 0xEAE0D2)
    public static let ink = Color(hex: 0x2F2A26)
    public static let inkMuted = Color(hex: 0x7B7066)
    public static let accent = Color(hex: 0xE88D5A)
    public static let accentStrong = Color(hex: 0xD4743F)
    public static let accentSoft = Color(hex: 0xFDF0E6)
    public static let sage = Color(hex: 0x4D8B6F)
    public static let sageSoft = Color(hex: 0xE9F4EE)
    public static let danger = Color(hex: 0xD95B5B)
    public static let dangerSoft = Color(hex: 0xFDECEC)

    public static let cornerRadius: CGFloat = 18
    public static let spacingS: CGFloat = 8
    public static let spacingM: CGFloat = 16
    public static let spacingL: CGFloat = 24
}

public extension Color {
    init(hex: UInt32, alpha: Double = 1) {
        let red = Double((hex >> 16) & 0xFF) / 255
        let green = Double((hex >> 8) & 0xFF) / 255
        let blue = Double(hex & 0xFF) / 255
        self.init(.sRGB, red: red, green: green, blue: blue, opacity: alpha)
    }
}
