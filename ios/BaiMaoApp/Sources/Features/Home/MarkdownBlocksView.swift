import SwiftUI
import BaiMaoCore

/// 将 MarkdownLite 的块结构渲染为 SwiftUI Text；characterLimit 非 nil 时只显示前 N 个字符。
struct MarkdownBlocksView: View {
    let blocks: [MarkdownBlock]
    let characterLimit: Int?

    var body: some View {
        let visibleBlocks = visibleBlocks
        VStack(alignment: .leading, spacing: 6) {
            ForEach(Array(visibleBlocks.enumerated()), id: \.offset) { _, block in
                blockView(block)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private var visibleBlocks: [MarkdownBlock] {
        guard let characterLimit else { return blocks }
        return MarkdownLite.truncate(blocks, to: characterLimit)
    }

    @ViewBuilder
    private func blockView(_ block: MarkdownBlock) -> some View {
        switch block {
        case .paragraph(let lines):
            VStack(alignment: .leading, spacing: 2) {
                ForEach(Array(lines.enumerated()), id: \.offset) { _, line in
                    Text(attributed(line))
                        .font(.system(size: 14))
                        .foregroundStyle(Theme.ink)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
            }
        case .heading(let level, let content):
            Text(attributed(content))
                .font(.system(size: headingSize(level), weight: .bold))
                .foregroundStyle(Theme.ink)
                .frame(maxWidth: .infinity, alignment: .leading)
        case .list(let ordered, let items):
            VStack(alignment: .leading, spacing: 4) {
                ForEach(Array(items.enumerated()), id: \.offset) { index, item in
                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        Text(ordered ? "\(index + 1)." : "•")
                            .font(.system(size: 14, weight: .semibold))
                            .foregroundStyle(Theme.accentStrong)
                        Text(attributed(item))
                            .font(.system(size: 14))
                            .foregroundStyle(Theme.ink)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
            }
        case .quote(let lines):
            HStack(alignment: .top, spacing: 8) {
                RoundedRectangle(cornerRadius: 1.5)
                    .fill(Theme.border)
                    .frame(width: 3)
                VStack(alignment: .leading, spacing: 2) {
                    ForEach(Array(lines.enumerated()), id: \.offset) { _, line in
                        Text(attributed(line))
                            .font(.system(size: 13))
                            .foregroundStyle(Theme.inkMuted)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
            }
            .fixedSize(horizontal: false, vertical: true)
        case .codeBlock(_, let code):
            ScrollView(.horizontal, showsIndicators: false) {
                Text(code)
                    .font(.system(size: 12, design: .monospaced))
                    .foregroundStyle(Theme.ink)
                    .padding(8)
            }
            .background(RoundedRectangle(cornerRadius: 8).fill(Theme.surfaceSoft))
        case .horizontalRule:
            Divider().overlay(Theme.border)
        }
    }

    private func headingSize(_ level: Int) -> CGFloat {
        switch level {
        case 1: return 18
        case 2: return 16
        default: return 15
        }
    }

    private func attributed(_ inlines: [MarkdownInline]) -> AttributedString {
        var result = AttributedString()
        for inline in inlines {
            result.append(attributed(inline))
        }
        return result
    }

    private func attributed(_ inline: MarkdownInline) -> AttributedString {
        switch inline {
        case .text(let text):
            return AttributedString(text)
        case .code(let code):
            var attr = AttributedString(code)
            attr.font = .system(size: 13, design: .monospaced)
            attr.backgroundColor = Theme.accentSoft
            return attr
        case .bold(let children):
            var attr = attributed(children)
            var intent = attr.inlinePresentationIntent ?? InlinePresentationIntent()
            intent.insert(.stronglyEmphasized)
            attr.inlinePresentationIntent = intent
            return attr
        case .italic(let children):
            var attr = attributed(children)
            var intent = attr.inlinePresentationIntent ?? InlinePresentationIntent()
            intent.insert(.emphasized)
            attr.inlinePresentationIntent = intent
            return attr
        case .strikethrough(let children):
            var attr = attributed(children)
            var intent = attr.inlinePresentationIntent ?? InlinePresentationIntent()
            intent.insert(.strikethrough)
            attr.inlinePresentationIntent = intent
            return attr
        case .link(let text, let url):
            var attr = attributed(text)
            if let linkURL = URL(string: url) {
                attr.link = linkURL
                attr.foregroundColor = Theme.accentStrong
            }
            return attr
        }
    }
}
