import XCTest
@testable import BaiMaoCore

final class PCMConversionTests: XCTestCase {
    func testEqualRateScalesAndClamps() {
        let input: [Float] = [0, 0.5, -0.5, 1, -1, 2, -2]
        let output = PCMConversion.downsampleToInt16(input, inputRate: 16000)
        XCTAssertEqual(output, [0, 16383, -16384, 32767, -32768, 32767, -32768])
    }

    func testEqualRateNegativeTinyTruncatesTowardZero() {
        XCTAssertEqual(PCMConversion.downsampleToInt16([-0.00001], inputRate: 16000), [0])
    }

    func testDownsample48kTo16kAveragesWindows() {
        let input: [Float] = [0.75, -0.25, 0.25, -0.5, 0.5, 0.0]
        let output = PCMConversion.downsampleToInt16(input, inputRate: 48000)
        XCTAssertEqual(output.count, 2)
        XCTAssertEqual(output[0], 8191)
        XCTAssertEqual(output[1], 0)
    }

    func testDownsampleClampsWindowAverage() {
        let loudPositive = PCMConversion.downsampleToInt16([2, 2, 2], inputRate: 48000)
        XCTAssertEqual(loudPositive, [32767])
        let loudNegative = PCMConversion.downsampleToInt16([-2, -2, -2], inputRate: 48000)
        XCTAssertEqual(loudNegative, [-32768])
    }

    func testDownsample44k1To16kOutputLengthAndWindowAverage() {
        let ratio = 44100.0 / 16000.0
        let constant = [Float](repeating: 0.5, count: 1000)
        let output = PCMConversion.downsampleToInt16(constant, inputRate: 44100)
        XCTAssertEqual(output.count, Int(floor(1000.0 / ratio)))
        XCTAssertEqual(output.count, 362)
        XCTAssertTrue(output.allSatisfy { $0 == 16383 })

        let ramp: [Float] = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0]
        let rampOutput = PCMConversion.downsampleToInt16(ramp, inputRate: 44100)
        XCTAssertEqual(rampOutput.count, Int(floor(10.0 / ratio)))
        let nextOffset = Int((1.0 * ratio).rounded())
        let window = ramp[0..<nextOffset]
        let average = window.reduce(0.0) { $0 + Double($1) } / Double(window.count)
        XCTAssertEqual(rampOutput[0], Int16(average * Double(0x7fff)))
    }

    func testDownsampleTooShortReturnsEmpty() {
        XCTAssertEqual(PCMConversion.downsampleToInt16([0.5], inputRate: 48000), [])
        XCTAssertEqual(PCMConversion.downsampleToInt16([0.5], inputRate: 0), [])
    }

    func testPCM16DataLittleEndian() {
        let samples: [Int16] = [1, -1, 258, -32768, 32767]
        let data = PCMConversion.pcm16Data(samples)
        XCTAssertEqual(
            [UInt8](data),
            [0x01, 0x00, 0xff, 0xff, 0x02, 0x01, 0x00, 0x80, 0xff, 0x7f]
        )
        XCTAssertEqual(PCMConversion.pcm16Data([]), Data())
    }

    func testNormalizedLevelSilenceAndThreshold() {
        XCTAssertEqual(PCMConversion.normalizedLevel([]), 0)
        XCTAssertEqual(PCMConversion.normalizedLevel([Float](repeating: 0, count: 2048)), 0)
        XCTAssertEqual(PCMConversion.normalizedLevel([Float](repeating: 0.002, count: 2048)), 0)
        XCTAssertEqual(
            PCMConversion.normalizedLevel([Float](repeating: 0.0022, count: 2048)),
            0,
            accuracy: 1e-4
        )
    }

    func testNormalizedLevelMatchesJSPowerCurve() {
        let amplitude: Float = 0.05
        let samples = [Float](repeating: amplitude, count: 2048)
        let expectedRMS = Double(amplitude)
        let expected = min(1, pow(max(0, (expectedRMS - 0.0022) * 20.0), 0.60))
        XCTAssertEqual(PCMConversion.normalizedLevel(samples), expected, accuracy: 1e-9)
        XCTAssertEqual(PCMConversion.normalizedLevel([Float](repeating: 1.0, count: 2048)), 1, accuracy: 1e-12)
    }

    func testNormalizedLevelUsesFourSampleStrideAndLengthDenominator() {
        let samples: [Float] = [0.2, 0.0, 0.0, 0.0, 0.0]
        let first = Double(samples[0])
        let rms = sqrt((first * first) / (Double(samples.count) / 4.0))
        let expected = min(1, pow(max(0, (rms - 0.0022) * 20.0), 0.60))
        XCTAssertEqual(PCMConversion.normalizedLevel(samples), expected, accuracy: 1e-9)
    }
}
