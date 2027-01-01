import Foundation

/// 空响应占位类型：用于无返回体的 DELETE/PUT 等接口。
public struct EmptyResponse: Decodable, Equatable, Sendable {
    public init() {}
}

/// multipart 上传文件描述。
public struct UploadFile: Equatable, Sendable {
    public var filename: String
    public var data: Data
    public var mimeType: String

    public init(filename: String, data: Data, mimeType: String = "application/octet-stream") {
        self.filename = filename
        self.data = data
        self.mimeType = mimeType
    }
}

/// 统一错误模型，errorDescription 优先返回 FastAPI 的 detail。
public enum APIError: Error, LocalizedError {
    case invalidURL
    case transport(Error)
    case server(status: Int, detail: String)
    case decoding(Error)

    public var errorDescription: String? {
        switch self {
        case .invalidURL:
            return "服务器地址无效"
        case .transport(let error):
            return "网络请求失败：\(error.localizedDescription)"
        case .server(let status, let detail):
            return detail.isEmpty ? "服务返回错误（HTTP \(status)）" : detail
        case .decoding(let error):
            return "响应解析失败：\(error.localizedDescription)"
        }
    }

    public var serverStatus: Int? {
        if case .server(let status, _) = self { return status }
        return nil
    }
}

/// REST JSON 客户端：线程安全，可直接跨 actor 调用，支持 URLSession 注入与 multipart 上传。
public final class APIClient: @unchecked Sendable {
    public typealias BaseURLProvider = @Sendable () -> URL

    public static let defaultTimeout: TimeInterval = 30
    public static let transferTimeout: TimeInterval = 120

    private let baseURLProvider: BaseURLProvider
    private let session: URLSession
    private let decoder: JSONDecoder

    public init(
        baseURLProvider: @escaping BaseURLProvider,
        session: URLSession = .shared,
        decoder: JSONDecoder = JSONDecoder()
    ) {
        self.baseURLProvider = baseURLProvider
        self.session = session
        self.decoder = decoder
    }

    // MARK: - GET

    public func get<T: Decodable>(
        _ path: String,
        query: [String: String] = [:],
        timeout: TimeInterval? = nil
    ) async throws -> T {
        try await perform(method: "GET", path: path, query: query, bodyData: nil, contentType: nil, timeout: timeout)
    }

    // MARK: - POST

    public func post<T: Decodable>(
        _ path: String,
        query: [String: String] = [:],
        timeout: TimeInterval? = nil
    ) async throws -> T {
        try await perform(method: "POST", path: path, query: query, bodyData: nil, contentType: nil, timeout: timeout)
    }

    public func post<T: Decodable, B: Encodable>(
        _ path: String,
        body: B,
        query: [String: String] = [:],
        timeout: TimeInterval? = nil
    ) async throws -> T {
        let data = try encodeBody(body)
        return try await perform(method: "POST", path: path, query: query, bodyData: data, contentType: "application/json", timeout: timeout)
    }

    public func post<T: Decodable>(
        _ path: String,
        json: JSONValue,
        query: [String: String] = [:],
        timeout: TimeInterval? = nil
    ) async throws -> T {
        let data = try encodeBody(json)
        return try await perform(method: "POST", path: path, query: query, bodyData: data, contentType: "application/json", timeout: timeout)
    }

    // MARK: - PATCH

    public func patch<T: Decodable, B: Encodable>(
        _ path: String,
        body: B,
        query: [String: String] = [:],
        timeout: TimeInterval? = nil
    ) async throws -> T {
        let data = try encodeBody(body)
        return try await perform(method: "PATCH", path: path, query: query, bodyData: data, contentType: "application/json", timeout: timeout)
    }

    public func patch<T: Decodable>(
        _ path: String,
        json: JSONValue,
        query: [String: String] = [:],
        timeout: TimeInterval? = nil
    ) async throws -> T {
        let data = try encodeBody(json)
        return try await perform(method: "PATCH", path: path, query: query, bodyData: data, contentType: "application/json", timeout: timeout)
    }

    // MARK: - PUT

    public func put<T: Decodable, B: Encodable>(
        _ path: String,
        body: B,
        query: [String: String] = [:],
        timeout: TimeInterval? = nil
    ) async throws -> T {
        let data = try encodeBody(body)
        return try await perform(method: "PUT", path: path, query: query, bodyData: data, contentType: "application/json", timeout: timeout)
    }

    public func put<T: Decodable>(
        _ path: String,
        json: JSONValue,
        query: [String: String] = [:],
        timeout: TimeInterval? = nil
    ) async throws -> T {
        let data = try encodeBody(json)
        return try await perform(method: "PUT", path: path, query: query, bodyData: data, contentType: "application/json", timeout: timeout)
    }

    // MARK: - DELETE

    public func delete<T: Decodable>(
        _ path: String,
        query: [String: String] = [:],
        timeout: TimeInterval? = nil
    ) async throws -> T {
        try await perform(method: "DELETE", path: path, query: query, bodyData: nil, contentType: nil, timeout: timeout)
    }

    // MARK: - Multipart upload

    public func upload<T: Decodable>(
        _ path: String,
        fields: [String: String] = [:],
        files: [UploadFile],
        fieldName: String = "files",
        query: [String: String] = [:],
        timeout: TimeInterval? = nil
    ) async throws -> T {
        let result = buildMultipartBody(fields: fields, files: files, fieldName: fieldName)
        let data = try await performRaw(
            method: "POST",
            path: path,
            query: query,
            bodyData: result.body,
            contentType: "multipart/form-data; boundary=\(result.boundary)",
            timeout: timeout ?? Self.transferTimeout
        )
        return try decodeResponse(data)
    }

    public func uploadData(
        _ path: String,
        fields: [String: String] = [:],
        files: [UploadFile],
        fieldName: String = "files",
        query: [String: String] = [:],
        timeout: TimeInterval? = nil
    ) async throws -> Data {
        let result = buildMultipartBody(fields: fields, files: files, fieldName: fieldName)
        return try await performRaw(
            method: "POST",
            path: path,
            query: query,
            bodyData: result.body,
            contentType: "multipart/form-data; boundary=\(result.boundary)",
            timeout: timeout ?? Self.transferTimeout
        )
    }

    // MARK: - Long-running transfer

    public func transfer<T: Decodable, B: Encodable>(
        _ path: String,
        body: B,
        query: [String: String] = [:],
        timeout: TimeInterval = APIClient.transferTimeout
    ) async throws -> T {
        let data = try encodeBody(body)
        return try await perform(method: "POST", path: path, query: query, bodyData: data, contentType: "application/json", timeout: timeout)
    }

    // MARK: - Request building

    public func makeURL(path: String, query: [String: String] = [:]) throws -> URL {
        let base = baseURLProvider()
        guard var components = URLComponents(url: base, resolvingAgainstBaseURL: false) else {
            throw APIError.invalidURL
        }
        components.path = ServerConfig.appendPath(basePath: components.path, path: path)
        if !query.isEmpty {
            components.queryItems = query.keys.sorted().map { key in
                URLQueryItem(name: key, value: query[key])
            }
        }
        guard let url = components.url else {
            throw APIError.invalidURL
        }
        return url
    }

    public func buildMultipartBody(
        fields: [String: String],
        files: [UploadFile],
        fieldName: String = "files"
    ) -> (body: Data, boundary: String) {
        let boundary = "BaiMaoBoundary-\(UUID().uuidString)"
        var body = Data()

        func appendText(_ text: String) {
            body.append(Data(text.utf8))
        }

        for key in fields.keys.sorted() {
            appendText("--\(boundary)\r\n")
            appendText("Content-Disposition: form-data; name=\"\(key)\"\r\n\r\n")
            appendText(fields[key] ?? "")
            appendText("\r\n")
        }
        for file in files {
            appendText("--\(boundary)\r\n")
            appendText("Content-Disposition: form-data; name=\"\(fieldName)\"; filename=\"\(file.filename)\"\r\n")
            appendText("Content-Type: \(file.mimeType)\r\n\r\n")
            body.append(file.data)
            appendText("\r\n")
        }
        appendText("--\(boundary)--\r\n")
        return (body, boundary)
    }

    // MARK: - Execution

    private func perform<T: Decodable>(
        method: String,
        path: String,
        query: [String: String],
        bodyData: Data?,
        contentType: String?,
        timeout: TimeInterval?
    ) async throws -> T {
        let data = try await performRaw(
            method: method,
            path: path,
            query: query,
            bodyData: bodyData,
            contentType: contentType,
            timeout: timeout
        )
        return try decodeResponse(data)
    }

    private func performRaw(
        method: String,
        path: String,
        query: [String: String],
        bodyData: Data?,
        contentType: String?,
        timeout: TimeInterval?
    ) async throws -> Data {
        let url = try makeURL(path: path, query: query)
        var request = URLRequest(url: url)
        request.httpMethod = method
        request.timeoutInterval = timeout ?? Self.defaultTimeout
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if let bodyData {
            request.httpBody = bodyData
            request.setValue(contentType ?? "application/json", forHTTPHeaderField: "Content-Type")
        }

        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: request)
        } catch {
            if error is CancellationError {
                throw APIError.transport(error)
            }
            throw APIError.transport(error)
        }

        guard let http = response as? HTTPURLResponse else {
            throw APIError.transport(URLError(.badServerResponse))
        }
        guard (200..<300).contains(http.statusCode) else {
            let detail = APIClient.extractDetail(from: data, status: http.statusCode)
            throw APIError.server(status: http.statusCode, detail: detail)
        }
        return data
    }

    private func decodeResponse<T: Decodable>(_ data: Data) throws -> T {
        if T.self == EmptyResponse.self {
            return EmptyResponse() as! T
        }
        do {
            return try decoder.decode(T.self, from: data)
        } catch {
            throw APIError.decoding(error)
        }
    }

    private func encodeBody<T: Encodable>(_ body: T) throws -> Data {
        do {
            return try JSONEncoder().encode(body)
        } catch {
            throw APIError.decoding(error)
        }
    }

    /// 解析 FastAPI 错误体：支持 {"detail": "..."}、{"detail": [{"msg": ...}]} 以及纯文本。
    public static func extractDetail(from data: Data, status: Int) -> String {
        if let root = JSONValue.parse(data), let detail = root["detail"] {
            switch detail {
            case .string(let text):
                if !text.isEmpty { return text }
            case .array(let items):
                let messages = items.compactMap { item -> String? in
                    if let msg = item["msg"]?.stringValue, !msg.isEmpty { return msg }
                    if let text = item.stringValue, !text.isEmpty { return text }
                    return nil
                }
                if !messages.isEmpty {
                    return messages.joined(separator: "；")
                }
            default:
                break
            }
        }
        let text = String(data: data, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        if !text.isEmpty { return text }
        return "HTTP \(status)"
    }
}
