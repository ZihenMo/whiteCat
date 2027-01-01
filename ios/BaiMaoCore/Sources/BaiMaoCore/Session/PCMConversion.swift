import Foundation

/// 与 app/web/js/audio_capture.js 一致的 16kHz 单声道 Int16 PCM 转换与电平计算。
public enum PCMConversion {
    public static let targetSampleRate: Double = 16000

    /// 将 Float32 采样转换为 Int16：已 16k 时逐样本缩放，否则按 JS 窗口平均下采样。
    public static func downsampleToInt16(
        _ samples: [Float],
        inputRate: Double,
        targetRate: Double = PCMConversion.targetSampleRate
    ) -> [Int16] {
        guard inputRate > 0, targetRate > 0 else { return [] }

        if inputRate == targetRate {
            var output = [Int16]()
            output.reserveCapacity(samples.count)
            for sample in samples {
                output.append(quantize(Double(sample)))
            }
            return output
        }

        let ratio = inputRate / targetRate
        let outputLength = Int(floor(Double(samples.count) / ratio))
        guard outputLength > 0 else { return [] }

        var output = [Int16](repeating: 0, count: outputLength)
        var offsetResult = 0
        var offsetBuffer = 0
        while offsetResult < outputLength {
            let nextOffsetBuffer = Int((Double(offsetResult + 1) * ratio).rounded())
            var accum = 0.0
            var count = 0
            var index = offsetBuffer
            while index < nextOffsetBuffer && index < samples.count {
                accum += Double(samples[index])
                count += 1
                index += 1
            }
            let sample = count > 0 ? accum / Double(count) : 0
            output[offsetResult] = quantize(sample)
            offsetResult += 1
            offsetBuffer = nextOffsetBuffer
        }
        return output
    }

    /// 小端序连续字节：每个 Int16 先低字节后高字节。
    public static func pcm16Data(_ samples: [Int16]) -> Data {
        var data = Data(capacity: samples.count * 2)
        for sample in samples {
            let value = UInt16(bitPattern: sample)
            data.append(UInt8(value & 0xff))
            data.append(UInt8((value >> 8) & 0xff))
        }
        return data
    }

    /// 对齐 JS RMS 公式：每 4 个样本取 1 个计算平方和，分母为 count / 4。
    public static func normalizedLevel(_ samples: [Float]) -> Double {
        guard !samples.isEmpty else { return 0 }
        var sumSquares = 0.0
        var index = 0
        while index < samples.count {
            let value = Double(samples[index])
            sumSquares += value * value
            index += 4
        }
        let rms = sqrt(sumSquares / (Double(samples.count) / 4.0))
        let boosted = max(0, (rms - 0.0022) * 20.0)
        return min(1, pow(boosted, 0.60))
    }

    private static func quantize(_ raw: Double) -> Int16 {
        let clamped = max(-1, min(1, raw))
        let scaled = clamped < 0 ? clamped * Double(0x8000) : clamped * Double(0x7fff)
        return Int16(scaled)
    }
}
