import Foundation

/// 行内 Markdown 节点；仅承载结构化文本，原文 HTML 标签一律作为普通文本保留。
public enum MarkdownInline: Equatable, Sendable {
    case text(String)
    case bold([MarkdownInline])
    case italic([MarkdownInline])
    case strikethrough([MarkdownInline])
    case code(String)
    case link(text: [MarkdownInline], url: String)
}

/// 块级 Markdown 节点，可直接驱动 SwiftUI `Text` / 自定义视图。
public enum MarkdownBlock: Equatable, Sendable {
    case paragraph(lines: [[MarkdownInline]])
    case heading(level: Int, content: [MarkdownInline])
    case list(ordered: Bool, items: [[MarkdownInline]])
    case quote(lines: [[MarkdownInline]])
    case codeBlock(language: String?, code: String)
    case horizontalRule
}

/// 离线安全 Markdown 解析：对齐 app/web/js/markdown.js 的常用子集，不解释任何原始 HTML。
public enum MarkdownLite {
    /// 解析 Markdown 文本为块级结构；空/纯空白返回空数组。
    public static func parse(_ source: String?) -> [MarkdownBlock] {
        guard let source else { return [] }
        let normalized = source
            .replacingOccurrences(of: "\r\n", with: "\n")
            .replacingOccurrences(of: "\r", with: "\n")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        guard !normalized.isEmpty else { return [] }

        let lines = normalized.components(separatedBy: "\n")
        var blocks: [MarkdownBlock] = []
        var paragraphLines: [[MarkdownInline]] = []
        var listOrdered: Bool?
        var listItems: [[MarkdownInline]] = []
        var quoteLines: [[MarkdownInline]] = []

        func flushParagraph() {
            guard !paragraphLines.isEmpty else { return }
            blocks.append(.paragraph(lines: paragraphLines))
            paragraphLines.removeAll()
        }
        func flushList() {
            guard let ordered = listOrdered, !listItems.isEmpty else {
                listOrdered = nil
                listItems.removeAll()
                return
            }
            blocks.append(.list(ordered: ordered, items: listItems))
            listOrdered = nil
            listItems.removeAll()
        }
        func flushQuote() {
            guard !quoteLines.isEmpty else { return }
            blocks.append(.quote(lines: quoteLines))
            quoteLines.removeAll()
        }
        func flushAll() {
            flushParagraph()
            flushList()
            flushQuote()
        }

        var index = 0
        while index < lines.count {
            let line = lines[index]

            if let fence = fenceLanguage(line) {
                flushAll()
                let language = fence.isEmpty ? nil : fence
                var codeLines: [String] = []
                index += 1
                while index < lines.count, !isFenceClose(lines[index]) {
                    codeLines.append(lines[index])
                    index += 1
                }
                blocks.append(.codeBlock(language: language, code: codeLines.joined(separator: "\n")))
                if index < lines.count {
                    index += 1
                }
                continue
            }

            if line.trimmingCharacters(in: .whitespaces).isEmpty {
                flushAll()
                index += 1
                continue
            }

            if let heading = parseHeading(line) {
                flushAll()
                blocks.append(.heading(level: heading.level, content: parseInline(heading.text)))
                index += 1
                continue
            }

            if let quoteText = parseQuote(line) {
                flushParagraph()
                flushList()
                quoteLines.append(parseInline(quoteText))
                index += 1
                continue
            }
            flushQuote()

            if let item = parseListItem(line) {
                flushParagraph()
                let ordered = item.ordered
                if let current = listOrdered, current != ordered {
                    flushList()
                }
                listOrdered = ordered
                listItems.append(parseInline(item.text))
                index += 1
                continue
            }
            flushList()

            if isHorizontalRule(line) {
                flushParagraph()
                blocks.append(.horizontalRule)
                index += 1
                continue
            }

            paragraphLines.append(parseInline(line.trimmingCharacters(in: .whitespaces)))
            index += 1
        }
        flushAll()
        return blocks
    }

    /// 仅允许 http / https / mailto scheme；其它 scheme 返回空串表示按纯文本处理。
    public static func safeHref(_ url: String) -> String {
        let clean = url.trimmingCharacters(in: .whitespacesAndNewlines)
        let lower = clean.lowercased()
        if lower.hasPrefix("http://") || lower.hasPrefix("https://") || lower.hasPrefix("mailto:") {
            return clean
        }
        return ""
    }

    /// 块结构对应的纯文本（等价 DOM textContent），用于计算渐进显示字符数与截断。
    public static func plainText(from blocks: [MarkdownBlock]) -> String {
        var result = ""
        for block in blocks {
            switch block {
            case .paragraph(let lines), .quote(let lines):
                for line in lines {
                    result += inlineText(line)
                }
            case .heading(_, let content):
                result += inlineText(content)
            case .list(_, let items):
                for item in items {
                    result += inlineText(item)
                }
            case .codeBlock(_, let code):
                result += code
            case .horizontalRule:
                break
            }
        }
        return result
    }

    /// 返回只保留前 `characterLimit` 个可见字符的块结构，用于回复渐进显示。
    public static func truncate(_ blocks: [MarkdownBlock], to characterLimit: Int) -> [MarkdownBlock] {
        guard characterLimit > 0 else { return [] }
        var remaining = characterLimit
        var result: [MarkdownBlock] = []

        for block in blocks {
            if remaining <= 0 { break }
            switch block {
            case .paragraph(let lines):
                var keptLines: [[MarkdownInline]] = []
                for line in lines {
                    if remaining <= 0 { break }
                    let truncated = truncateInlines(line, remaining: &remaining)
                    if !truncated.isEmpty { keptLines.append(truncated) }
                }
                if !keptLines.isEmpty { result.append(.paragraph(lines: keptLines)) }
            case .heading(let level, let content):
                let truncated = truncateInlines(content, remaining: &remaining)
                if !truncated.isEmpty { result.append(.heading(level: level, content: truncated)) }
            case .list(let ordered, let items):
                var keptItems: [[MarkdownInline]] = []
                for item in items {
                    if remaining <= 0 { break }
                    let truncated = truncateInlines(item, remaining: &remaining)
                    if !truncated.isEmpty { keptItems.append(truncated) }
                }
                if !keptItems.isEmpty { result.append(.list(ordered: ordered, items: keptItems)) }
            case .quote(let lines):
                var keptLines: [[MarkdownInline]] = []
                for line in lines {
                    if remaining <= 0 { break }
                    let truncated = truncateInlines(line, remaining: &remaining)
                    if !truncated.isEmpty { keptLines.append(truncated) }
                }
                if !keptLines.isEmpty { result.append(.quote(lines: keptLines)) }
            case .codeBlock(let language, let code):
                let take = String(code.prefix(remaining))
                remaining -= take.count
                if !take.isEmpty { result.append(.codeBlock(language: language, code: take)) }
            case .horizontalRule:
                result.append(.horizontalRule)
            }
        }
        return result
    }

    // MARK: - Block helpers

    private static func fenceLanguage(_ line: String) -> String? {
        let trimmed = line.trimmingCharacters(in: .whitespaces)
        guard trimmed.hasPrefix("```") else { return nil }
        let language = String(trimmed.dropFirst(3))
        guard language.allSatisfy(isFenceLanguageCharacter) else { return nil }
        return language
    }

    private static func isFenceClose(_ line: String) -> Bool {
        line.trimmingCharacters(in: .whitespaces) == "```"
    }

    private static func isFenceLanguageCharacter(_ character: Character) -> Bool {
        guard character.isASCII else { return false }
        return character.isLetter || character.isNumber || character == "_" || character == "+" || character == "-"
    }

    private static func parseHeading(_ line: String) -> (level: Int, text: String)? {
        var hashes = 0
        var index = line.startIndex
        while index < line.endIndex, line[index] == "#", hashes < 4 {
            hashes += 1
            index = line.index(after: index)
        }
        guard hashes > 0, index < line.endIndex, line[index].isWhitespace else { return nil }
        while index < line.endIndex, line[index].isWhitespace {
            index = line.index(after: index)
        }
        var content = String(line[index...]).trimmingCharacters(in: .whitespaces)
        while content.hasSuffix("#") {
            content.removeLast()
        }
        content = content.trimmingCharacters(in: .whitespaces)
        guard !content.isEmpty else { return nil }
        return (min(6, hashes), content)
    }

    private static func parseQuote(_ line: String) -> String? {
        var index = line.startIndex
        while index < line.endIndex, line[index].isWhitespace {
            index = line.index(after: index)
        }
        guard index < line.endIndex, line[index] == ">" else { return nil }
        index = line.index(after: index)
        if index < line.endIndex, line[index] == " " {
            index = line.index(after: index)
        }
        return String(line[index...])
    }

    private static func parseListItem(_ line: String) -> (ordered: Bool, text: String)? {
        var index = line.startIndex
        while index < line.endIndex, line[index].isWhitespace {
            index = line.index(after: index)
        }
        guard index < line.endIndex else { return nil }

        let first = line[index]
        if first == "-" || first == "*" || first == "+" {
            let afterMarker = line.index(after: index)
            guard afterMarker < line.endIndex, line[afterMarker].isWhitespace else { return nil }
            let text = String(line[afterMarker...]).trimmingCharacters(in: .whitespaces)
            guard !text.isEmpty else { return nil }
            return (false, text)
        }

        var cursor = index
        while cursor < line.endIndex, line[cursor].isNumber {
            cursor = line.index(after: cursor)
        }
        guard cursor > index else { return nil }
        guard cursor < line.endIndex, line[cursor] == "." || line[cursor] == ")" else { return nil }
        let afterMarker = line.index(after: cursor)
        guard afterMarker < line.endIndex, line[afterMarker].isWhitespace else { return nil }
        let text = String(line[afterMarker...]).trimmingCharacters(in: .whitespaces)
        guard !text.isEmpty else { return nil }
        return (true, text)
    }

    private static func isHorizontalRule(_ line: String) -> Bool {
        let trimmed = line.trimmingCharacters(in: .whitespaces)
        guard trimmed.count >= 3 else { return false }
        guard let first = trimmed.first, first == "-" || first == "*" || first == "_" else { return false }
        return trimmed.allSatisfy { $0 == first }
    }

    // MARK: - Inline parsing

    private static func parseInline(_ raw: String) -> [MarkdownInline] {
        let chars = Array(raw)
        var out: [MarkdownInline] = []
        var buffer = ""
        var index = 0

        func flushBuffer() {
            guard !buffer.isEmpty else { return }
            out.append(.text(buffer))
            buffer.removeAll(keepingCapacity: true)
        }

        while index < chars.count {
            let character = chars[index]

            if character == "`" {
                if let end = findClosing(chars, marker: ["`"], contentStart: index + 1, forbidMarkerInContent: true) {
                    flushBuffer()
                    out.append(.code(String(chars[(index + 1)..<end])))
                    index = end + 1
                    continue
                }
                buffer.append(character)
                index += 1
                continue
            }

            if character == "[" {
                if let link = parseLink(chars, start: index) {
                    flushBuffer()
                    out.append(link.inline)
                    index = link.end
                    continue
                }
                buffer.append(character)
                index += 1
                continue
            }

            if character == "*" || character == "_" || character == "~" {
                // 双字符强调/删除线优先（** / __ / ~~）。
                if index + 1 < chars.count, chars[index + 1] == character {
                    if let end = findClosing(chars, marker: [character, character], contentStart: index + 2) {
                        let content = String(chars[(index + 2)..<end])
                        if !content.isEmpty {
                            flushBuffer()
                            let inner = parseInline(content)
                            if character == "~" {
                                out.append(.strikethrough(inner))
                            } else {
                                out.append(.bold(inner))
                            }
                            index = end + 2
                            continue
                        }
                    }
                }
                // 单字符斜体：要求前一个字符不是同 marker，内容中不含同 marker，避免把未闭合的 ** 拆成斜体。
                let previousIsSameMarker = index > 0 && chars[index - 1] == character
                if !previousIsSameMarker, character == "*" || character == "_" {
                    if let end = findClosing(chars, marker: [character], contentStart: index + 1, forbidMarkerInContent: true) {
                        let content = String(chars[(index + 1)..<end])
                        if !content.isEmpty {
                            flushBuffer()
                            out.append(.italic(parseInline(content)))
                            index = end + 1
                            continue
                        }
                    }
                }
                buffer.append(character)
                index += 1
                continue
            }

            buffer.append(character)
            index += 1
        }
        flushBuffer()
        return out
    }

    private static func findClosing(
        _ chars: [Character],
        marker: [Character],
        contentStart: Int,
        forbidMarkerInContent: Bool = false
    ) -> Int? {
        guard !marker.isEmpty, contentStart <= chars.count else { return nil }
        let markerCount = marker.count
        var index = contentStart
        while index <= chars.count - markerCount {
            if Array(chars[index..<(index + markerCount)]) == marker {
                // 闭合标记必须位于内容之后，保证内容非空。
                if index > contentStart {
                    if forbidMarkerInContent {
                        let content = chars[contentStart..<index]
                        if content.contains(marker[0]) {
                            index += 1
                            continue
                        }
                    }
                    return index
                }
            }
            index += 1
        }
        return nil
    }

    private static func parseLink(_ chars: [Character], start: Int) -> (inline: MarkdownInline, end: Int)? {
        guard start < chars.count, chars[start] == "[" else { return nil }
        var index = start + 1
        var labelChars: [Character] = []
        while index < chars.count, chars[index] != "]", chars[index] != "\n" {
            labelChars.append(chars[index])
            index += 1
        }
        guard index < chars.count, chars[index] == "]", !labelChars.isEmpty else { return nil }
        let label = String(labelChars)
        index += 1
        guard index < chars.count, chars[index] == "(" else { return nil }
        index += 1
        var urlChars: [Character] = []
        while index < chars.count, chars[index] != ")", chars[index] != "\n", !chars[index].isWhitespace {
            urlChars.append(chars[index])
            index += 1
        }
        guard index < chars.count, chars[index] == ")" else { return nil }
        let url = String(urlChars)
        let original = String(chars[start...index])
        let href = safeHref(url)
        if href.isEmpty {
            // 不安全 scheme 按纯文本保留整段原文，不生成链接节点。
            return (.text(original), index + 1)
        }
        return (.link(text: [.text(label)], url: href), index + 1)
    }

    // MARK: - Truncate helpers

    private static func inlineText(_ inlines: [MarkdownInline]) -> String {
        var result = ""
        for inline in inlines {
            switch inline {
            case .text(let text):
                result += text
            case .code(let code):
                result += code
            case .bold(let children), .italic(let children), .strikethrough(let children):
                result += inlineText(children)
            case .link(let text, _):
                result += inlineText(text)
            }
        }
        return result
    }

    private static func truncateInlines(_ inlines: [MarkdownInline], remaining: inout Int) -> [MarkdownInline] {
        var out: [MarkdownInline] = []
        for inline in inlines {
            if remaining <= 0 { break }
            switch inline {
            case .text(let text):
                let take = String(text.prefix(remaining))
                remaining -= take.count
                if !take.isEmpty { out.append(.text(take)) }
            case .code(let code):
                let take = String(code.prefix(remaining))
                remaining -= take.count
                if !take.isEmpty { out.append(.code(take)) }
            case .bold(let children):
                let inner = truncateInlines(children, remaining: &remaining)
                if !inner.isEmpty { out.append(.bold(inner)) }
            case .italic(let children):
                let inner = truncateInlines(children, remaining: &remaining)
                if !inner.isEmpty { out.append(.italic(inner)) }
            case .strikethrough(let children):
                let inner = truncateInlines(children, remaining: &remaining)
                if !inner.isEmpty { out.append(.strikethrough(inner)) }
            case .link(let text, let url):
                let inner = truncateInlines(text, remaining: &remaining)
                if !inner.isEmpty { out.append(.link(text: inner, url: url)) }
            }
        }
        return out
    }
}
