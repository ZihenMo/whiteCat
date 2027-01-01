import XCTest
@testable import BaiMaoCore

final class JSONValueTests: XCTestCase {
    private func decode(_ json: String) throws -> JSONValue {
        try JSONDecoder().decode(JSONValue.self, from: Data(json.utf8))
    }

    func testDecodeNestedObjectAndArray() throws {
        let json = """
        {
          "name": "白猫",
          "age": 3,
          "ready": true,
          "nothing": null,
          "tags": ["儿童", "语音", 1],
          "nested": {"server": {"host": "win-desk.local", "port": 8686}}
        }
        """
        let value = try decode(json)
        XCTAssertEqual(value["name"]?.stringValue, "白猫")
        XCTAssertEqual(value["age"]?.intValue, 3)
        XCTAssertEqual(value["age"]?.doubleValue, 3)
        XCTAssertEqual(value["ready"]?.boolValue, true)
        XCTAssertEqual(value["nothing"], .null)
        XCTAssertTrue(value["nothing"]?.isNull == true)
        XCTAssertEqual(value["tags"]?[0]?.stringValue, "儿童")
        XCTAssertEqual(value["tags"]?[2]?.intValue, 1)
        XCTAssertEqual(value["nested"]?["server"]?["host"]?.stringValue, "win-desk.local")
        XCTAssertEqual(value["nested"]?["server"]?["port"]?.intValue, 8686)
    }

    func testMissingFieldsAndOutOfRangeIndexReturnNil() throws {
        let value = try decode(#"{"a": 1}"#)
        XCTAssertNil(value["missing"])
        XCTAssertNil(value["a"]?["nested"])
        XCTAssertNil(value[0])
        XCTAssertNil(value["a"]?[2])
        XCTAssertNil(value.arrayValue)
    }

    func testRoundTripEncodingDecoding() throws {
        let original = JSONValue.object([
            "string": .string("你好"),
            "number": .number(42.5),
            "bool": .bool(false),
            "null": .null,
            "array": .array([.number(1), .string("two"), .bool(true)]),
            "object": .object(["key": .string("value")]),
        ])
        let encoded = try JSONEncoder().encode(original)
        let decoded = try JSONDecoder().decode(JSONValue.self, from: encoded)
        XCTAssertEqual(decoded, original)
    }

    func testDecodeStrongTypedValue() throws {
        struct Server: Codable, Equatable {
            let host: String
            let port: Int
        }
        let value = try decode(#"{"host": "win-desk.local", "port": 8686}"#)
        XCTAssertEqual(value.decode(Server.self), Server(host: "win-desk.local", port: 8686))
        XCTAssertNil(value.decode([String].self))
    }

    func testParseInvalidReturnsNil() {
        XCTAssertNil(JSONValue.parse(text: "{not json"))
        XCTAssertNil(JSONValue.parse(Data([0xFF, 0xFE])))
        XCTAssertEqual(JSONValue.parse(text: #"[1, 2, 3]"#)?.arrayValue?.count, 3)
    }

    func testBoolIsNotDecodedAsNumber() throws {
        let value = try decode(#"{"flag": true, "one": 1}"#)
        XCTAssertNil(value["flag"]?.intValue)
        XCTAssertEqual(value["flag"]?.boolValue, true)
        XCTAssertNil(value["one"]?.boolValue)
        XCTAssertEqual(value["one"]?.intValue, 1)
    }
}
