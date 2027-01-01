import XCTest
@testable import BaiMaoCore

final class SettingsLogicTests: XCTestCase {
    // MARK: - Builders

    private func health(
        llm: EngineInfo = EngineInfo(),
        kws: EngineInfo = EngineInfo(),
        vad: EngineInfo = EngineInfo(),
        asr: EngineInfo = EngineInfo(),
        tts: EngineInfo = EngineInfo()
    ) -> HealthResponse {
        HealthResponse(
            engines: HealthEngines(kws: kws, vad: vad, asr: asr, tts: tts, llm: llm)
        )
    }

    private func settings(
        llmModel: String = "auto",
        resolvedOutputDevice: String = "",
        outputDeviceName: String = "",
        maxVolumeCap: Double = 0.7,
        ttsEngine: String = "qwen3",
        qwen3TtsVoice: String = "serena",
        poemTargetCharsPerSec: Double = 1.85,
        childAgeMonths: Int = 24
    ) -> SettingsDTO {
        SettingsDTO(
            childAgeMonths: childAgeMonths,
            outputDeviceName: outputDeviceName,
            resolvedOutputDevice: resolvedOutputDevice,
            maxVolumeCap: maxVolumeCap,
            llmModel: llmModel,
            ttsEngine: ttsEngine,
            qwen3TtsVoice: qwen3TtsVoice,
            poemTargetCharsPerSec: poemTargetCharsPerSec
        )
    }

    private func device(
        _ name: String,
        hostapi: String? = nil,
        isHfp: Bool? = nil,
        index: Int? = nil
    ) -> AudioDeviceDTO {
        AudioDeviceDTO(index: index, name: name, hostapi: hostapi, isHfpWarning: isHfp)
    }

    // MARK: - Status summary

    func testLLMStatusOnlineUsesConfiguredModelAndDetail() {
        let h = health(llm: EngineInfo(
            detail: "已加载 2 个模型",
            online: true,
            serverReachable: true,
            availableModels: ["first-model", "second-model"]
        ))
        let s = settings(llmModel: "qwen3-8b")
        let status = SettingsLogic.llmStatus(health: h, settings: s)
        XCTAssertEqual(status.dot, .online)
        XCTAssertEqual(status.value, "就绪 · qwen3-8b")
        XCTAssertEqual(status.detail, "已加载 2 个模型")
    }

    func testLLMStatusReachableWithoutModelIsWarn() {
        let h = health(llm: EngineInfo(
            detail: "服务已连接，但本地模型尚未加载",
            online: false,
            serverReachable: true,
            availableModels: []
        ))
        let status = SettingsLogic.llmStatus(health: h, settings: settings(llmModel: "auto"))
        XCTAssertEqual(status.dot, .warn)
        XCTAssertEqual(status.value, "模型未加载 · 自动探测")
        XCTAssertEqual(status.detail, "服务已连接，但本地模型尚未加载")
    }

    func testLLMStatusOfflineWhenServerUnreachable() {
        let h = health(llm: EngineInfo(detail: "LM Studio 服务未连接", online: false, serverReachable: false))
        let status = SettingsLogic.llmStatus(health: h, settings: settings(llmModel: "auto"))
        XCTAssertEqual(status.dot, .offline)
        XCTAssertEqual(status.value, "未连接 · 自动探测")
        XCTAssertEqual(status.detail, "LM Studio 服务未连接")
    }

    func testResolvedModelFallsBackToFirstAvailableModelWhenAutoOrEmpty() {
        let h = health(llm: EngineInfo(availableModels: ["qwen3-8b", "other"]))
        XCTAssertEqual(SettingsLogic.resolvedModel(settings: settings(llmModel: "auto"), health: h), "qwen3-8b")
        XCTAssertEqual(SettingsLogic.resolvedModel(settings: settings(llmModel: ""), health: h), "qwen3-8b")
        XCTAssertEqual(SettingsLogic.resolvedModel(settings: settings(llmModel: "  "), health: h), "qwen3-8b")
        XCTAssertEqual(SettingsLogic.resolvedModel(settings: settings(llmModel: "AUTO"), health: h), "qwen3-8b")
        XCTAssertEqual(SettingsLogic.resolvedModel(settings: settings(llmModel: "custom-model"), health: h), "custom-model")

        let noModels = health(llm: EngineInfo(availableModels: []))
        XCTAssertEqual(SettingsLogic.resolvedModel(settings: settings(llmModel: "auto"), health: noModels), "自动探测")
        let nilModels = health(llm: EngineInfo(availableModels: nil))
        XCTAssertEqual(SettingsLogic.resolvedModel(settings: settings(llmModel: "auto"), health: nilModels), "自动探测")
    }

    func testLLMStatusConvenienceOverloadUsesHealthConfiguredModel() {
        let h = health(llm: EngineInfo(
            online: true,
            serverReachable: true,
            availableModels: ["loaded-model"],
            configuredModel: "configured-model"
        ))
        let status = SettingsLogic.llmStatus(health: h)
        XCTAssertEqual(status.dot, .online)
        XCTAssertEqual(status.value, "就绪 · configured-model")

        let autoHealth = health(llm: EngineInfo(
            online: true,
            serverReachable: true,
            availableModels: ["loaded-model"],
            configuredModel: "auto"
        ))
        XCTAssertEqual(SettingsLogic.llmStatus(health: autoHealth).value, "就绪 · loaded-model")
    }

    func testWakeVadStatusCombinations() {
        let both = SettingsLogic.wakeVadStatus(health: health(
            kws: EngineInfo(ready: true),
            vad: EngineInfo(ready: true)
        ))
        XCTAssertEqual(both.dot, .online)
        XCTAssertEqual(both.value, "KWS 就绪 · VAD 就绪")

        let kwsDown = SettingsLogic.wakeVadStatus(health: health(
            kws: EngineInfo(ready: false),
            vad: EngineInfo(ready: true)
        ))
        XCTAssertEqual(kwsDown.dot, .offline)
        XCTAssertEqual(kwsDown.value, "KWS 待就绪 · VAD 就绪")

        let vadDown = SettingsLogic.wakeVadStatus(health: health(
            kws: EngineInfo(ready: true),
            vad: EngineInfo(ready: false)
        ))
        XCTAssertEqual(vadDown.dot, .online)
        XCTAssertEqual(vadDown.value, "KWS 就绪 · VAD 待就绪")

        let bothDown = SettingsLogic.wakeVadStatus(health: health())
        XCTAssertEqual(bothDown.dot, .offline)
        XCTAssertEqual(bothDown.value, "KWS 待就绪 · VAD 待就绪")
    }

    func testASRStatusReadyAndPending() {
        let ready = SettingsLogic.asrStatus(health: health(asr: EngineInfo(ready: true)))
        XCTAssertEqual(ready.dot, .online)
        XCTAssertEqual(ready.value, "就绪 · SenseVoice")

        let pending = SettingsLogic.asrStatus(health: health(asr: EngineInfo(ready: false)))
        XCTAssertEqual(pending.dot, .offline)
        XCTAssertEqual(pending.value, "待就绪 · SenseVoice")
    }

    func testTTSStatusPrefersEngineNameThenSettingsEngineThenFallback() {
        let named = SettingsLogic.ttsStatus(
            health: health(tts: EngineInfo(ready: true, name: "qwen3_api")),
            settings: settings(ttsEngine: "qwen3")
        )
        XCTAssertEqual(named.dot, .online)
        XCTAssertEqual(named.value, "qwen3_api · 就绪")

        let fromSettings = SettingsLogic.ttsStatus(
            health: health(tts: EngineInfo(ready: false, name: "")),
            settings: settings(ttsEngine: "cosyvoice")
        )
        XCTAssertEqual(fromSettings.dot, .offline)
        XCTAssertEqual(fromSettings.value, "cosyvoice · 待就绪")

        let fallback = SettingsLogic.ttsStatus(
            health: health(tts: EngineInfo(ready: false, name: nil)),
            settings: settings(ttsEngine: "")
        )
        XCTAssertEqual(fallback.dot, .offline)
        XCTAssertEqual(fallback.value, "TTS · 待就绪")
    }

    // MARK: - Output devices

    func testOutputOptionsPrefersWasapiExclusivelyAndHidesHostApiTag() {
        let devices = AudioDevicesResponse(outputs: [
            device("Speakers", hostapi: "MME", index: 0),
            device("Speakers", hostapi: "Windows WASAPI", index: 1),
            device("Headphones", hostapi: "Windows DirectSound", index: 2),
            device("USB DAC", hostapi: "Windows WASAPI", index: 3),
        ])
        let result = SettingsLogic.outputOptions(
            devices: devices,
            settings: settings(resolvedOutputDevice: "usb dac")
        )

        XCTAssertFalse(result.showHostApiTag)
        XCTAssertEqual(result.matchedName, "USB DAC")
        XCTAssertEqual(result.options.map(\.value), ["", "Speakers", "USB DAC"])
        XCTAssertEqual(result.options.map(\.label), ["系统默认输出", "Speakers", "USB DAC"])
        XCTAssertEqual(result.options.map(\.isSelected), [false, false, true])
    }

    func testOutputOptionsFallsBackToNonWasapiWithHostApiTagAndDedupeRank() {
        let devices = AudioDevicesResponse(outputs: [
            device("Speakers", hostapi: "MME", index: 0),
            device("Speakers", hostapi: "Windows DirectSound", index: 1),
            device("Headphones", hostapi: "MME", index: 2),
            device("NoHost", hostapi: nil, index: 3),
        ])
        let result = SettingsLogic.outputOptions(
            devices: devices,
            settings: settings(resolvedOutputDevice: "speakers")
        )

        XCTAssertTrue(result.showHostApiTag)
        XCTAssertEqual(result.matchedName, "Speakers")
        XCTAssertEqual(result.options.map(\.value), ["", "Speakers", "Headphones", "NoHost"])
        XCTAssertEqual(result.options.map(\.label), [
            "系统默认输出",
            "Speakers [Windows DirectSound]",
            "Headphones [MME]",
            "NoHost",
        ])
        XCTAssertEqual(result.options.map(\.isSelected), [false, true, false, false])
    }

    func testOutputOptionsKeepsFirstWhenHostRankEqual() {
        let devices = AudioDevicesResponse(outputs: [
            device("Speakers", hostapi: "Windows WASAPI", index: 1),
            device("Speakers", hostapi: "WASAPI Alt", index: 2),
            device("Speakers", hostapi: "MME", index: 3),
        ])
        let result = SettingsLogic.outputOptions(devices: devices, settings: settings())
        XCTAssertEqual(result.options.filter { $0.value == "Speakers" }.count, 1)
        XCTAssertEqual(result.options.filter { $0.value == "Speakers" }.first?.label, "Speakers")
    }

    func testOutputOptionsFiltersHfpMapperDriverAndBlankNames() {
        let devices = AudioDevicesResponse(outputs: [
            device("Headset HFP", hostapi: "Windows WASAPI", isHfp: true, index: 0),
            device("声音映射器 (Realtek)", hostapi: "MME", index: 1),
            device("主声音驱动程序", hostapi: "MME", index: 2),
            device("   ", hostapi: "MME", index: 3),
            device("Real Speakers", hostapi: "MME", index: 4),
        ])
        let result = SettingsLogic.outputOptions(
            devices: devices,
            settings: settings(resolvedOutputDevice: "Headset HFP")
        )
        XCTAssertEqual(result.options.map(\.value), ["", "Real Speakers"])
        XCTAssertEqual(result.options.map(\.isSelected), [true, false])
        XCTAssertNil(result.matchedName)
    }

    func testOutputOptionsMatchingPrefersExactOverPartialAndResolvedOverConfigured() {
        let devices = AudioDevicesResponse(outputs: [
            device("My Speaker", hostapi: "Windows WASAPI"),
            device("Speaker", hostapi: "Windows WASAPI"),
        ])
        let exact = SettingsLogic.outputOptions(
            devices: devices,
            settings: settings(resolvedOutputDevice: "speaker")
        )
        XCTAssertEqual(exact.matchedName, "Speaker")
        XCTAssertEqual(exact.options.filter(\.isSelected).map(\.value), ["Speaker"])

        let partial = SettingsLogic.outputOptions(
            devices: devices,
            settings: settings(resolvedOutputDevice: "", outputDeviceName: "my speak")
        )
        XCTAssertEqual(partial.matchedName, "My Speaker")

        let resolvedWins = SettingsLogic.outputOptions(
            devices: devices,
            settings: settings(resolvedOutputDevice: "speaker", outputDeviceName: "my speaker")
        )
        XCTAssertEqual(resolvedWins.matchedName, "Speaker")
    }

    func testOutputOptionsTargetEmptySelectsSystemDefaultAndEmptyDevicesReturnDefaultOnly() {
        let devices = AudioDevicesResponse(outputs: [device("Speaker", hostapi: "Windows WASAPI")])
        let noTarget = SettingsLogic.outputOptions(devices: devices, settings: settings())
        XCTAssertNil(noTarget.matchedName)
        XCTAssertEqual(noTarget.options.map(\.isSelected), [true, false])

        let empty = SettingsLogic.outputOptions(devices: AudioDevicesResponse(), settings: settings())
        XCTAssertEqual(empty.options.count, 1)
        XCTAssertEqual(empty.options[0].value, "")
        XCTAssertEqual(empty.options[0].label, "系统默认输出")
        XCTAssertTrue(empty.options[0].isSelected)
        XCTAssertNil(empty.matchedName)
        XCTAssertTrue(empty.showHostApiTag)
    }

    func testHostRankIsCaseInsensitive() {
        XCTAssertEqual(SettingsLogic.hostRank("windows wasapi"), 3)
        XCTAssertEqual(SettingsLogic.hostRank("DirectSound"), 2)
        XCTAssertEqual(SettingsLogic.hostRank("mme"), 1)
        XCTAssertEqual(SettingsLogic.hostRank("WDM-KS"), 0)
        XCTAssertEqual(SettingsLogic.hostRank(nil), 0)
    }

    // MARK: - Option lists

    func testTimeoutOptionsAlwaysSortedAndAppendCustomCurrent() {
        let base = SettingsLogic.timeoutOptions(current: 60)
        XCTAssertEqual(base.map(\.value), [0, 30, 60, 90, 120])
        XCTAssertEqual(base.map(\.label), [
            "持续（仅前台）", "30 秒", "60 秒", "90 秒", "120 秒"
        ])

        let custom = SettingsLogic.timeoutOptions(current: 45)
        XCTAssertEqual(custom.map(\.value), [0, 30, 45, 60, 90, 120])
        XCTAssertEqual(custom.first(where: { $0.value == 45 })?.label, "45 秒")
    }

    func testThinkingBudgetOptionsAppendCustomAndSort() {
        let base = SettingsLogic.thinkingBudgetOptions(current: 128)
        XCTAssertEqual(base.map(\.value), [64, 128, 192, 256])
        XCTAssertEqual(base.map(\.label), [
            "简短（约 64 token）",
            "适中（约 128 token）",
            "较深入（约 192 token）",
            "充分（约 256 token）",
        ])

        let custom = SettingsLogic.thinkingBudgetOptions(current: 100)
        XCTAssertEqual(custom.map(\.value), [64, 100, 128, 192, 256])
        XCTAssertEqual(custom.first(where: { $0.value == 100 })?.label, "约 100 token")
    }

    func testPoemPaceOptionsToleranceAndAppendCustom() {
        let base = SettingsLogic.poemPaceOptions(current: 1.85)
        XCTAssertEqual(base.map(\.value), [1.7, 1.85, 2.0])
        XCTAssertEqual(base.map(\.label), [
            "慢读启蒙（1.7 字/秒）",
            "舒缓适中（1.85 字/秒）",
            "偏快自然（2.0 字/秒）",
        ])

        let tolerant = SettingsLogic.poemPaceOptions(current: 1.852)
        XCTAssertEqual(tolerant.count, 3)

        let custom = SettingsLogic.poemPaceOptions(current: 1.9)
        XCTAssertEqual(custom.map(\.value), [1.7, 1.85, 1.9, 2.0])
        XCTAssertEqual(custom.first(where: { $0.value == 1.9 })?.label, "1.9 字/秒")

        let whole = SettingsLogic.poemPaceOptions(current: 2.5)
        XCTAssertEqual(whole.first(where: { $0.value == 2.5 })?.label, "2.5 字/秒")

        let nonFinite = SettingsLogic.poemPaceOptions(current: .nan)
        XCTAssertEqual(nonFinite.map(\.value), [1.7, 1.85, 2.0])
    }

    func testTTSEngineAndVoiceOptionsAndVisibility() {
        XCTAssertEqual(SettingsLogic.ttsEngineOptions.map(\.value), ["qwen3", "qwen3_api", "cosyvoice", "system"])
        XCTAssertEqual(SettingsLogic.ttsEngineOptions.map(\.label), [
            "Qwen3-TTS-0.6B 本机进程内（Windows GPU）",
            "Qwen3-TTS 局域网/本地 API（Mac 推荐）",
            "CosyVoice2 本地服务（克隆家长声线）",
            "系统自带语音（兜底）",
        ])
        XCTAssertEqual(SettingsLogic.resolvedTTSEngine(""), "qwen3")
        XCTAssertEqual(SettingsLogic.resolvedTTSEngine("unknown"), "qwen3")
        XCTAssertEqual(SettingsLogic.resolvedTTSEngine(" qwen3_api "), "qwen3_api")

        XCTAssertEqual(SettingsLogic.qwen3VoiceOptions.map(\.value), [
            "serena", "vivian", "sohee", "uncle_fu", "dylan", "eric"
        ])
        XCTAssertEqual(SettingsLogic.qwen3VoiceOptions.map(\.label), [
            "Serena（温柔舒缓女声）",
            "Vivian（清亮灵动女声）",
            "Sohee（柔和温婉女声）",
            "Uncle Fu（醇厚沉稳男声）",
            "Dylan（自然阳光男声）",
            "Eric（亲切活泼男声）",
        ])
        XCTAssertEqual(SettingsLogic.resolvedQwen3Voice(""), "serena")
        XCTAssertEqual(SettingsLogic.resolvedQwen3Voice("VIVIAN"), "vivian")
        XCTAssertEqual(SettingsLogic.resolvedQwen3Voice("unknown"), "serena")
        XCTAssertEqual(SettingsLogic.resolvedQwen3Voice(" uncle_fu "), "uncle_fu")

        XCTAssertTrue(SettingsLogic.showQwen3APIURL(ttsEngine: "qwen3_api"))
        XCTAssertFalse(SettingsLogic.showQwen3APIURL(ttsEngine: "qwen3"))
        XCTAssertFalse(SettingsLogic.showQwen3APIURL(ttsEngine: "cosyvoice"))
        XCTAssertFalse(SettingsLogic.showQwen3APIURL(ttsEngine: "system"))

        XCTAssertTrue(SettingsLogic.showQwen3Voice(ttsEngine: "qwen3"))
        XCTAssertTrue(SettingsLogic.showQwen3Voice(ttsEngine: "qwen3_api"))
        XCTAssertFalse(SettingsLogic.showQwen3Voice(ttsEngine: "cosyvoice"))
        XCTAssertFalse(SettingsLogic.showQwen3Voice(ttsEngine: "system"))
        XCTAssertFalse(SettingsLogic.showQwen3Voice(ttsEngine: ""))
    }

    // MARK: - Patch construction & conversions

    func testDeepThinkingPatchInvertsEnabled() {
        XCTAssertEqual(SettingsLogic.deepThinkingPatch(enabled: true), ["llm_disable_thinking": .bool(false)])
        XCTAssertEqual(SettingsLogic.deepThinkingPatch(enabled: false), ["llm_disable_thinking": .bool(true)])
    }

    func testVolumeCapPercentAndValueClampAndDefaults() {
        XCTAssertEqual(SettingsLogic.volumeCapPercent(fromSettings: settings(maxVolumeCap: 0.7)), 70)
        XCTAssertEqual(SettingsLogic.volumeCapPercent(fromSettings: settings(maxVolumeCap: 0)), 70)
        XCTAssertEqual(SettingsLogic.volumeCapPercent(fromSettings: settings(maxVolumeCap: 0.65)), 65)
        XCTAssertEqual(SettingsLogic.volumeCapPercent(fromSettings: settings(maxVolumeCap: 0.855)), 86)
        XCTAssertEqual(SettingsLogic.volumeCapPercent(fromSettings: settings(maxVolumeCap: 1.5)), 100)
        XCTAssertEqual(SettingsLogic.volumeCapPercent(fromSettings: settings(maxVolumeCap: 0.1)), 20)
        XCTAssertEqual(SettingsLogic.volumeCapPercent(fromSettings: settings(maxVolumeCap: .nan)), 70)

        XCTAssertEqual(SettingsLogic.volumeCapValue(percent: 70), 0.7, accuracy: 0.0001)
        XCTAssertEqual(SettingsLogic.volumeCapValue(percent: 20), 0.2, accuracy: 0.0001)
        XCTAssertEqual(SettingsLogic.volumeCapValue(percent: 100), 1.0, accuracy: 0.0001)
        XCTAssertEqual(SettingsLogic.volumeCapValue(percent: 10), 0.2, accuracy: 0.0001)
        XCTAssertEqual(SettingsLogic.volumeCapValue(percent: 150), 1.0, accuracy: 0.0001)
    }

    func testNumericValueParsersAndChildAgeClamp() {
        XCTAssertEqual(SettingsLogic.thinkingBudgetValue("192"), 192)
        XCTAssertEqual(SettingsLogic.thinkingBudgetValue(" 256 "), 256)
        XCTAssertEqual(SettingsLogic.thinkingBudgetValue("abc"), 128)
        XCTAssertEqual(SettingsLogic.thinkingBudgetValue("  "), 128)
        XCTAssertEqual(SettingsLogic.thinkingBudgetValue(200), 200)

        XCTAssertEqual(SettingsLogic.poemPaceValue("1.7"), 1.7, accuracy: 0.0001)
        XCTAssertEqual(SettingsLogic.poemPaceValue(" 2.1 "), 2.1, accuracy: 0.0001)
        XCTAssertEqual(SettingsLogic.poemPaceValue("abc"), 1.85, accuracy: 0.0001)
        XCTAssertEqual(SettingsLogic.poemPaceValue("0"), 1.85, accuracy: 0.0001)
        XCTAssertEqual(SettingsLogic.poemPaceValue("-1"), 1.85, accuracy: 0.0001)
        XCTAssertEqual(SettingsLogic.poemPaceValue(Double.nan), 1.85, accuracy: 0.0001)
        XCTAssertEqual(SettingsLogic.poemPaceValue(1.9), 1.9, accuracy: 0.0001)

        XCTAssertEqual(SettingsLogic.childAgeValue("24"), 24)
        XCTAssertEqual(SettingsLogic.childAgeValue(" 36 "), 36)
        XCTAssertEqual(SettingsLogic.childAgeValue("3"), 6)
        XCTAssertEqual(SettingsLogic.childAgeValue("200"), 96)
        XCTAssertEqual(SettingsLogic.childAgeValue("-5"), 6)
        XCTAssertEqual(SettingsLogic.childAgeValue("abc"), 24)
        XCTAssertEqual(SettingsLogic.childAgeValue(""), 24)
        XCTAssertEqual(SettingsLogic.childAgeValue(100), 96)
        XCTAssertEqual(SettingsLogic.clampedChildAge(6), 6)
        XCTAssertEqual(SettingsLogic.clampedChildAge(96), 96)
    }

    func testMergeSettingsAppliesPartialFieldsAndPreservesOthers() {
        let current = SettingsDTO(
            roleName: "白猫",
            wakeWord: "白猫白猫",
            maxVolumeCap: 0.7,
            ttsEngine: "qwen3",
            raw: .object(["existing": .bool(true)])
        )
        let updated = JSONValue.object([
            "role_name": .string("小白"),
            "continuous_conversation_enabled": .bool(false),
            "max_volume_cap": .number(0.9),
            "child_age_months": .number(36),
            "tts_engine": .string("qwen3_api"),
        ])

        let merged = SettingsLogic.mergeSettings(current: current, updated: updated)
        XCTAssertEqual(merged.roleName, "小白")
        XCTAssertFalse(merged.continuousConversationEnabled)
        XCTAssertEqual(merged.maxVolumeCap, 0.9, accuracy: 0.0001)
        XCTAssertEqual(merged.childAgeMonths, 36)
        XCTAssertEqual(merged.ttsEngine, "qwen3_api")
        // 未在 patch 中的字段保持原值。
        XCTAssertEqual(merged.wakeWord, "白猫白猫")
        XCTAssertEqual(merged.ttsEngine, "qwen3_api")
        XCTAssertEqual(merged.qwen3TtsVoice, current.qwen3TtsVoice)
        // raw 合并旧键与新键。
        XCTAssertEqual(merged.raw["existing"]?.boolValue, true)
        XCTAssertEqual(merged.raw["role_name"]?.stringValue, "小白")

        let ignored = SettingsLogic.mergeSettings(current: current, updated: .string("bad"))
        XCTAssertEqual(ignored, current)
        let emptyObject = SettingsLogic.mergeSettings(current: current, updated: .object([:]))
        XCTAssertEqual(emptyObject, current)
    }

    // MARK: - Toast & copy

    func testToastCopyMatchesPWA() {
        XCTAssertEqual(SettingsLogic.autoSavedToast, "已自动保存")
        XCTAssertEqual(SettingsLogic.saveFailedFallback, "保存失败")
        XCTAssertEqual(SettingsLogic.statusRefreshedToast, "状态已刷新")
        XCTAssertEqual(SettingsLogic.serverUpdatedToast, "服务器地址已更新，正在重新连接...")
        XCTAssertEqual(SettingsLogic.dockButtonTitle, "启动纯黑桌面收音底座模式")

        XCTAssertEqual(
            SettingsLogic.testLLMToast(TestLLMResponse(
                online: true,
                sampleReply: "你好呀",
                latencyMs: 123
            )),
            "连通成功（123ms）：你好呀"
        )
        XCTAssertEqual(
            SettingsLogic.testLLMToast(TestLLMResponse(online: true)),
            "连通成功（0ms）："
        )
        XCTAssertEqual(
            SettingsLogic.testLLMToast(TestLLMResponse(online: false, error: "服务已连接，但本地模型尚未加载")),
            "服务已连接，但本地模型尚未加载"
        )
        XCTAssertEqual(
            SettingsLogic.testLLMToast(TestLLMResponse(online: false, error: nil)),
            "连接失败"
        )
        XCTAssertEqual(
            SettingsLogic.testLLMToast(TestLLMResponse(online: false, error: "")),
            "连接失败"
        )

        XCTAssertEqual(
            SettingsLogic.testTTSToast(TestTTSResponse(
                engine: "qwen3_api",
                actualDetail: "Qwen3-TTS API (CUDA)",
                elapsedMs: 800
            )),
            "试听成功：Qwen3-TTS API (CUDA) (800ms)"
        )
        XCTAssertEqual(
            SettingsLogic.testTTSToast(TestTTSResponse(engine: "qwen3", elapsedMs: 320)),
            "试听成功：qwen3 (320ms)"
        )
        XCTAssertEqual(
            SettingsLogic.testTTSToast(TestTTSResponse()),
            "试听成功： (0ms)"
        )
        XCTAssertEqual(
            SettingsLogic.testTSToast(TestTTSResponse(engine: "system", elapsedMs: 5)),
            "试听成功：system (5ms)"
        )
    }

    func testDockDescriptionAndServerInfoText() {
        XCTAssertEqual(
            SettingsLogic.dockDescription(wakeWord: "小白小白"),
            "将闲置手机插电放在桌面，开启后屏幕保持常亮并实时把 16kHz 音频推给 PC 跑“小白小白”全天候唤醒。"
        )
        XCTAssertEqual(
            SettingsLogic.dockDescription(wakeWord: ""),
            "将闲置手机插电放在桌面，开启后屏幕保持常亮并实时把 16kHz 音频推给 PC 跑“白猫白猫”全天候唤醒。"
        )

        XCTAssertEqual(
            SettingsLogic.serverInfoText(version: "1.0.0", lanIp: "192.168.1.20"),
            "版本 1.0.0 · 局域网 IP 192.168.1.20"
        )
        XCTAssertEqual(SettingsLogic.serverInfoText(version: "1.0.0", lanIp: ""), "版本 1.0.0")
        XCTAssertEqual(SettingsLogic.serverInfoText(version: nil, lanIp: "192.168.1.20"), "局域网 IP 192.168.1.20")
        XCTAssertNil(SettingsLogic.serverInfoText(version: nil, lanIp: nil))
        XCTAssertNil(SettingsLogic.serverInfoText(version: " ", lanIp: ""))

        XCTAssertEqual(SettingsLogic.wsStatusText(online: true), "WebSocket 已连接")
        XCTAssertEqual(SettingsLogic.wsStatusText(online: false), "WebSocket 未连接")
    }

    func testKeyCopyConstantsMatchPWA() {
        XCTAssertEqual(SettingsLogic.serverCardTitle, "🔗 白猫服务连接")
        XCTAssertEqual(SettingsLogic.serverAddressPlaceholder, "http://win-desk.local:8686")
        XCTAssertEqual(SettingsLogic.serverApplyButtonTitle, "保存并重连")
        XCTAssertEqual(SettingsLogic.serverDescription, "原生 App 通过家庭内网 HTTP 8686 直连白猫服务（默认 http://win-desk.local:8686），无需安装根证书")
        XCTAssertEqual(SettingsLogic.statusCardTitle, "本地引擎状态")
        XCTAssertEqual(SettingsLogic.continuousEnabledTitle, "开启连续对话")
        XCTAssertEqual(SettingsLogic.continuousEnabledDescription, "唤醒或点按说完后继续聆听；说“退下吧”会关闭本模式并回到待唤醒")
        XCTAssertEqual(SettingsLogic.deepThinkingDescription, "开启后模型先推理再回答，时间推算和复杂问题更准；思考内容不会念出来，关闭响应更快")
        XCTAssertEqual(SettingsLogic.localMicKeywordTitle, "本地无线麦关键词（未接留空）")
        XCTAssertEqual(SettingsLogic.localMicKeywordPlaceholder, "例如：Wireless Mic / USB")
        XCTAssertEqual(SettingsLogic.autoSaveClipsDescription, "宝宝开口匹配古诗时自动保存 WAV")
        XCTAssertEqual(SettingsLogic.bilibiliDescription, "本地未命中时自动搜索并缓存 B 站儿童音频")
        XCTAssertEqual(SettingsLogic.dockSectionTitle, "旧手机纯黑常驻底座")
        XCTAssertEqual(SettingsLogic.advancedSheetTitle, "高级设置")
        XCTAssertEqual(SettingsLogic.llmModelHint, "填 auto 可自动探测已加载模型")
        XCTAssertEqual(SettingsLogic.qwen3ApiUrlPlaceholder, "http://127.0.0.1:50080")
        XCTAssertEqual(SettingsLogic.qwen3ApiUrlHint, "在 GPU 机器运行 python -m app.ai.tts.server --host 0.0.0.0 --port 50080")
        XCTAssertEqual(SettingsLogic.testConnectionButtonTitle, "测试连接")
        XCTAssertEqual(SettingsLogic.auditionButtonTitle, "试听")
        XCTAssertEqual(SettingsLogic.doneButtonTitle, "完成")
    }
}
