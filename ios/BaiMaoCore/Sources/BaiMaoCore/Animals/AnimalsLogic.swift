import Foundation

/// 动物园页纯逻辑：网格副标题、游戏徽标/横幅/状态文案、家长顺序与对齐 PWA 的说明文案。
public enum AnimalsLogic {
    // MARK: - Titles & descriptions

    public static let gameTitle = "🎲 听声猜动物（随机 2～3 种 · 间隔 5 秒）"
    public static let gameDescriptionText = "点击下方或直接语音说“猜动物 / 玩猜动物游戏”，音箱会柔和随机播放 2～3 种动物原声（每段 6～8 秒，中间停顿 5 秒留给宝宝和大人猜），播完温和揭晓并自动停止。"
    public static let gameStartButtonTitle = "🎲 随机放 2～3 种动物声音"
    public static let gameStartingButtonTitle = "正在准备..."
    public static let gameStopButtonTitle = "⏹️ 停止播放"
    public static let gameStoppingButtonTitle = "正在停止..."
    public static let parentOrderTitle = "👀 家长查看本轮动物顺序"
    public static let soundboardDescription = "点击任意动物柔和播放真实原声；也可以直接语音说“学大象叫”“小狗怎么叫”。"
    public static let gameStatusDefault = "正在播放动物声音..."
    public static let gameStopToast = "已停止动物声音播放"

    // MARK: - Error & state copy

    public static let gameStartFailure = "启动动物游戏失败"
    public static let gameStopFailure = "停止动物声音播放失败"
    public static let playAnimalFailure = "播放动物声音失败"
    public static let playAnimalFileMissingMessage = "本地尚未下载该动物原声文件"
    public static let animalsLoadFailure = "加载动物列表失败"
    public static let noAnimalSFXMessage = "本地还没有准备好动物原声文件，请先下载动物音效包哦"
    public static let animalsLoadingText = "正在加载动物原声..."
    public static let animalsEmptyMessage = "暂无动物原声数据"
    public static let animalsRetryButtonTitle = "重新加载"
    public static let unavailableSubtitle = "未下载"

    // MARK: - Grid

    public static func availableAnimals(_ animals: [AnimalDTO]) -> [AnimalDTO] {
        animals.filter(\.available)
    }

    public static func availableCount(_ animals: [AnimalDTO]) -> Int {
        availableAnimals(animals).count
    }

    public static func tileSubtitle(animal: AnimalDTO) -> String {
        guard animal.available else { return unavailableSubtitle }
        return "\(animal.soundWord) · \(durationText(animal.durationSec))s"
    }

    /// 对齐 JS `${a.duration_sec}s`：最多保留两位小数并去掉多余的 0 与小数点。
    public static func durationText(_ seconds: Double) -> String {
        guard seconds.isFinite, seconds > 0 else { return "0" }
        let rounded = (seconds * 100).rounded() / 100
        var text = String(format: "%.2f", locale: Locale(identifier: "en_US_POSIX"), rounded)
        while text.hasSuffix("0") { text.removeLast() }
        if text.hasSuffix(".") { text.removeLast() }
        return text
    }

    public static func soundboardTitle(availableCount: Int) -> String {
        "🐾 真实动物原声点播（\(availableCount) 种 · 6～8秒淡入淡出）"
    }

    /// PWA 文案不含角色名，参数保留以匹配调用契约。
    public static func soundboardDescriptionText(role _: String? = nil) -> String {
        soundboardDescription
    }

    // MARK: - Game presentation

    public static func gameBadgeText(game: AnimalGameState) -> String? {
        guard game.active else { return nil }
        return "播放中 \(max(1, game.currentIndex + 1)) / \(game.total)"
    }

    public static func gameBannerEmoji(game: AnimalGameState) -> String {
        game.phase == "waiting" ? "⏳👂" : "🔊🐾"
    }

    public static func gameStatusText(game: AnimalGameState) -> String {
        game.statusText.isEmpty ? gameStatusDefault : game.statusText
    }

    /// 非 active 时仅 phase == "done" 且 status_text 非空才显示结果横幅。
    public static func gameDoneBannerText(game: AnimalGameState) -> String? {
        guard !game.active, game.phase == "done", !game.statusText.isEmpty else { return nil }
        return game.statusText
    }

    public static func parentOrderItems(game: AnimalGameState) -> [String] {
        game.animals.enumerated().map { index, animal in
            "\(index + 1). \(animal.emoji) \(animal.name)"
        }
    }

    /// 游戏状态优先使用会话层（init / animal_game_state）；WS 离线或尚未初始化时用 REST 兜底。
    public static func resolvedGame(
        session: AnimalGameState,
        fallback: AnimalGameState?,
        wsOnline: Bool
    ) -> AnimalGameState {
        guard let fallback else { return session }
        if !wsOnline { return fallback }
        return session == AnimalGameState() ? fallback : session
    }
}
