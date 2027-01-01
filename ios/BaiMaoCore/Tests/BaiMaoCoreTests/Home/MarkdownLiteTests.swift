import XCTest
@testable import BaiMaoCore

final class MarkdownLiteTests: XCTestCase {
    func testEmptyInputReturnsNoBlocks() {
        XCTAssertEqual(MarkdownLite.parse(nil), [])
        XCTAssertEqual(MarkdownLite.parse(""), [])
        XCTAssertEqual(MarkdownLite.parse("   \n\t \n"), [])
    }

    func testParagraphBoldItalicAndCode() {
        let blocks = MarkdownLite.parse("**粗体** 和 *斜体* 以及 `code`")
        XCTAssertEqual(blocks, [
            .paragraph(lines: [[
                .bold([.text("粗体")]),
                .text(" 和 "),
                .italic([.text("斜体")]),
                .text(" 以及 "),
                .code("code"),
            ]]),
        ])
    }

    func testUnderscoreBoldItalicAndStrikethrough() {
        let blocks = MarkdownLite.parse("__粗__ _斜_ ~~删~~")
        XCTAssertEqual(blocks, [
            .paragraph(lines: [[
                .bold([.text("粗")]),
                .text(" "),
                .italic([.text("斜")]),
                .text(" "),
                .strikethrough([.text("删")]),
            ]]),
        ])
    }

    func testNestedBoldItalicDoesNotCrash() {
        let blocks = MarkdownLite.parse("**粗体 *斜体* 结束**")
        XCTAssertEqual(blocks, [
            .paragraph(lines: [[
                .bold([
                    .text("粗体 "),
                    .italic([.text("斜体")]),
                    .text(" 结束"),
                ]),
            ]]),
        ])
    }

    func testHeadingsLevels() {
        let blocks = MarkdownLite.parse("# 一级\n## 二级\n### 三级\n#### 四级")
        XCTAssertEqual(blocks, [
            .heading(level: 1, content: [.text("一级")]),
            .heading(level: 2, content: [.text("二级")]),
            .heading(level: 3, content: [.text("三级")]),
            .heading(level: 4, content: [.text("四级")]),
        ])
    }

    func testUnorderedAndOrderedLists() {
        let unordered = MarkdownLite.parse("- 项目一\n* 项目二\n+ 项目三")
        XCTAssertEqual(unordered, [
            .list(ordered: false, items: [[.text("项目一")], [.text("项目二")], [.text("项目三")]]),
        ])
        let ordered = MarkdownLite.parse("1. 第一\n2) 第二")
        XCTAssertEqual(ordered, [
            .list(ordered: true, items: [[.text("第一")], [.text("第二")]]),
        ])
        let mixed = MarkdownLite.parse("- 无序\n1. 有序")
        XCTAssertEqual(mixed, [
            .list(ordered: false, items: [[.text("无序")]]),
            .list(ordered: true, items: [[.text("有序")]]),
        ])
    }

    func testParagraphsAndLineBreaks() {
        let blocks = MarkdownLite.parse("第一行\r\n第二行\r\n\r\n第二段")
        XCTAssertEqual(blocks, [
            .paragraph(lines: [[.text("第一行")], [.text("第二行")]]),
            .paragraph(lines: [[.text("第二段")]]),
        ])
    }

    func testQuoteCodeFenceAndHorizontalRule() {
        XCTAssertEqual(MarkdownLite.parse("> 引用一\n> 引用二"), [
            .quote(lines: [[.text("引用一")], [.text("引用二")]]),
        ])
        XCTAssertEqual(MarkdownLite.parse("```swift\nlet x = 1\n```"), [
            .codeBlock(language: "swift", code: "let x = 1"),
        ])
        XCTAssertEqual(MarkdownLite.parse("```\n无语言\n```"), [
            .codeBlock(language: nil, code: "无语言"),
        ])
        XCTAssertEqual(MarkdownLite.parse("---"), [.horizontalRule])
    }

    func testSafeLinksOnlyAllowHttpHttpsMailto() {
        XCTAssertEqual(MarkdownLite.safeHref("https://example.com/a"), "https://example.com/a")
        XCTAssertEqual(MarkdownLite.safeHref("HTTP://example.com"), "HTTP://example.com")
        XCTAssertEqual(MarkdownLite.safeHref("  mailto:test@example.com  "), "mailto:test@example.com")
        XCTAssertEqual(MarkdownLite.safeHref("javascript:alert(1)"), "")
        XCTAssertEqual(MarkdownLite.safeHref("data:text/html,x"), "")
        XCTAssertEqual(MarkdownLite.safeHref("ftp://example.com"), "")
        XCTAssertEqual(MarkdownLite.safeHref("//example.com"), "")
        XCTAssertEqual(MarkdownLite.safeHref("http:foo"), "")

        XCTAssertEqual(MarkdownLite.parse("[官网](https://example.com)"), [
            .paragraph(lines: [[.link(text: [.text("官网")], url: "https://example.com")]]),
        ])
        XCTAssertEqual(MarkdownLite.parse("[写信](mailto:a@b.com)"), [
            .paragraph(lines: [[.link(text: [.text("写信")], url: "mailto:a@b.com")]]),
        ])
    }

    func testUnsafeSchemeLinkRendersAsPlainTextWithoutLinkNode() {
        let source = "[点击](javascript:alert(1))"
        let blocks = MarkdownLite.parse(source)
        XCTAssertEqual(MarkdownLite.plainText(from: blocks), source)
        XCTAssertFalse(containsLink(blocks), "危险 scheme 不得生成 link 节点")

        let ftpSource = "[下载](ftp://example.com/file)"
        let ftpBlocks = MarkdownLite.parse(ftpSource)
        XCTAssertEqual(MarkdownLite.plainText(from: ftpBlocks), ftpSource)
        XCTAssertFalse(containsLink(ftpBlocks))
    }

    func testRawHTMLTagsStayLiteralText() {
        let source = "<script>alert(1)</script>"
        let blocks = MarkdownLite.parse(source)
        XCTAssertEqual(blocks, [.paragraph(lines: [[.text(source)]])])
        XCTAssertEqual(MarkdownLite.plainText(from: blocks), source)

        let mixed = "<b>不是粗体</b> 但 **这是粗体**"
        let mixedBlocks = MarkdownLite.parse(mixed)
        XCTAssertEqual(mixedBlocks, [
            .paragraph(lines: [[
                .text("<b>不是粗体</b> 但 "),
                .bold([.text("这是粗体")]),
            ]]),
        ])
    }

    func testUnclosedMarkersDoNotCrashAndStayText() {
        for source in ["**粗体", "*斜体", "`代码", "[文本](https://example.com", "~~删除", "_斜", "[空]()"] {
            let blocks = MarkdownLite.parse(source)
            XCTAssertEqual(MarkdownLite.plainText(from: blocks), source, "未闭合/畸形标记应原样保留：\(source)")
            XCTAssertFalse(containsLink(blocks), "畸形链接不应生成 link：\(source)")
        }
    }

    func testPlainTextMatchesVisibleCharacters() {
        let blocks = MarkdownLite.parse("**你好**世界\n\n`代码`")
        XCTAssertEqual(MarkdownLite.plainText(from: blocks), "你好世界代码")
    }

    func testTruncateKeepsFormattingForVisiblePrefix() {
        let blocks = MarkdownLite.parse("**你好**世界")
        XCTAssertEqual(MarkdownLite.truncate(blocks, to: 0), [])
        XCTAssertEqual(MarkdownLite.truncate(blocks, to: -3), [])

        let two = MarkdownLite.truncate(blocks, to: 2)
        XCTAssertEqual(MarkdownLite.plainText(from: two), "你好")
        XCTAssertEqual(two, [.paragraph(lines: [[.bold([.text("你好")])]])])

        let three = MarkdownLite.truncate(blocks, to: 3)
        XCTAssertEqual(MarkdownLite.plainText(from: three), "你好世")
        XCTAssertEqual(three, [.paragraph(lines: [[.bold([.text("你好")]), .text("世")]])])

        let full = MarkdownLite.truncate(blocks, to: 999)
        XCTAssertEqual(MarkdownLite.plainText(from: full), "你好世界")
    }

    func testTruncateSpansMultipleBlocksAndListsAndLinks() {
        let blocks = MarkdownLite.parse("- 第一\n- 第二\n\n[链接](https://example.com)")
        let plain = MarkdownLite.plainText(from: blocks)
        XCTAssertEqual(plain, "第一第二链接")

        let limited = MarkdownLite.truncate(blocks, to: 4)
        XCTAssertEqual(MarkdownLite.plainText(from: limited), "第一第二")

        let linkOnly = MarkdownLite.truncate(blocks, to: 5)
        XCTAssertEqual(MarkdownLite.plainText(from: linkOnly), "第一第二链")
        if case .paragraph(let lines) = linkOnly.last,
           case .link(let text, let url)? = lines.first?.first {
            XCTAssertEqual(text, [.text("链")])
            XCTAssertEqual(url, "https://example.com")
        } else {
            XCTFail("截断后应保留链接节点与可见前缀")
        }
    }

    // MARK: - Helpers

    private func containsLink(_ blocks: [MarkdownBlock]) -> Bool {
        for block in blocks {
            switch block {
            case .paragraph(let lines), .quote(let lines):
                if lines.contains(where: { $0.contains(where: isLink) }) { return true }
            case .heading(_, let content):
                if content.contains(where: isLink) { return true }
            case .list(_, let items):
                if items.contains(where: { $0.contains(where: isLink) }) { return true }
            case .codeBlock, .horizontalRule:
                break
            }
        }
        return false
    }

    private func isLink(_ inline: MarkdownInline) -> Bool {
        switch inline {
        case .link:
            return true
        case .bold(let children), .italic(let children), .strikethrough(let children):
            return children.contains(where: isLink)
        case .text, .code:
            return false
        }
    }
}
