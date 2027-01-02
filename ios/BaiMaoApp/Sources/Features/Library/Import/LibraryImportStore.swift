import Foundation
import Observation
import BaiMaoCore

/// 磨耳朵导入区状态与操作：B 站搜索候选缓存、粘贴链接导入、多文件上传与扫描本地目录。
/// 所有失败通过全局 Toast 显式中文提示，成功后刷新曲库。
@MainActor
@Observable
final class LibraryImportStore {
    // MARK: - State

    var biliQuery: String = ""
    var biliCategory: String = LibraryImportLogic.defaultImportCategory
    var isSearching: Bool = false
    var candidates: [BilibiliCandidateDTO] = []
    var importingCandidateIndex: Int? = nil
    var importURLText: String = ""
    var isImportingURL: Bool = false
    var uploadCategory: String = LibraryImportLogic.defaultImportCategory
    var uploadToWeekly: Bool = true
    var isUploading: Bool = false
    var isScanning: Bool = false

    @ObservationIgnored private weak var model: AppModel?
    @ObservationIgnored private weak var libraryStore: LibraryStore?

    // MARK: - Attach

    func attach(model: AppModel, libraryStore: LibraryStore) {
        self.model = model
        self.libraryStore = libraryStore
    }

    // MARK: - Bilibili search

    /// 搜索 B 站儿童音频候选：空 query 直接提示；成功写入 candidates，空结果提示过滤为空。
    func search() async {
        guard !isSearching else { return }
        let query = biliQuery.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !query.isEmpty else {
            model?.toast.show(LibraryImportLogic.missingQueryToast)
            return
        }
        guard let model else { return }
        isSearching = true
        defer { isSearching = false }
        model.toast.show(LibraryImportLogic.searchProgressToast)
        let category = biliCategory
        do {
            let fetched = try await model.api.searchBilibiliCandidates(query: query, category: category)
            candidates = fetched
            if let message = LibraryImportLogic.searchCandidatesToast(count: fetched.count) {
                model.toast.show(message)
            }
        } catch {
            model.toast.show(errorText(error, fallback: "搜索失败"), duration: 4.0)
        }
    }

    // MARK: - Candidate import

    /// 将候选缓存入库并加入本周清单；成功后清空候选并刷新曲库。
    func importCandidate(at index: Int) async {
        guard candidates.indices.contains(index), importingCandidateIndex == nil else { return }
        guard let model else { return }
        let candidate = candidates[index]
        let title = LibraryImportLogic.candidateImportTitle(candidate: candidate, query: biliQuery)
        let category = biliCategory
        importingCandidateIndex = index
        defer { importingCandidateIndex = nil }
        do {
            _ = try await model.api.importTrackURL(
                url: candidate.url,
                title: title,
                category: category,
                addToWeekly: true
            )
            model.toast.show(LibraryImportLogic.candidateImportSuccessToast())
            candidates = []
            await refreshLibrary()
        } catch {
            model.toast.show(errorText(error, fallback: "导入失败"), duration: 4.0)
        }
    }

    // MARK: - Direct URL import

    /// 粘贴链接导入：空链接提示；成功后清空输入、toast 标题并刷新曲库。
    func importDirectURL() async {
        guard !isImportingURL else { return }
        guard let request = LibraryImportLogic.directImportRequest(url: importURLText, category: biliCategory) else {
            model?.toast.show(LibraryImportLogic.missingURLToast)
            return
        }
        guard let model else { return }
        isImportingURL = true
        defer { isImportingURL = false }
        model.toast.show(LibraryImportLogic.directImportProgressToast)
        do {
            let track = try await model.api.importTrackURL(
                url: request.url,
                title: request.title,
                category: request.category,
                addToWeekly: request.addToWeekly
            )
            importURLText = ""
            model.toast.show(LibraryImportLogic.directImportSuccessToast(title: track.title))
            await refreshLibrary()
        } catch {
            model.toast.show(errorText(error, fallback: "导入失败"), duration: 4.0)
        }
    }

    // MARK: - Upload

    /// 多文件上传：过滤不支持的扩展名，后台读取文件数据后 multipart 上传。
    func uploadFiles(_ urls: [URL]) async {
        guard let model, !isUploading, !urls.isEmpty else { return }
        let validURLs = LibraryImportLogic.allowedAudioURLs(from: urls)
        guard !validURLs.isEmpty else {
            let invalidName = urls.first?.lastPathComponent ?? ""
            model.toast.show(LibraryImportLogic.unsupportedUploadFormatToast(filename: invalidName))
            return
        }
        isUploading = true
        defer { isUploading = false }
        model.toast.show(LibraryImportLogic.uploadFilesDescription(count: validURLs.count))
        let category = uploadCategory
        let addToWeekly = uploadToWeekly
        do {
            let parts = try await Self.readUploadedFileParts(from: validURLs)
            guard !parts.isEmpty else {
                let name = validURLs.first?.lastPathComponent ?? ""
                model.toast.show(LibraryImportLogic.unsupportedUploadFormatToast(filename: name))
                return
            }
            let response = try await model.api.uploadTracks(
                files: parts,
                category: category,
                addToWeekly: addToWeekly
            )
            if response.created.isEmpty {
                if let firstError = response.errors.first, !firstError.error.isEmpty {
                    model.toast.show(firstError.error, duration: 4.0)
                    return
                }
            }
            model.toast.show(LibraryImportLogic.uploadSuccessToast(createdCount: response.created.count))
            if !response.created.isEmpty {
                await refreshLibrary()
            }
        } catch {
            model.toast.show(errorText(error, fallback: "上传失败"), duration: 4.0)
        }
    }

    /// 文件选择器失败回调：用户取消不提示，其它错误显式 toast。
    func handleFileImportFailure(_ error: Error) {
        if error is CancellationError { return }
        let nsError = error as NSError
        if nsError.domain == NSCocoaErrorDomain && nsError.code == NSUserCancelledError { return }
        model?.toast.show("选择文件失败，请重试", duration: 4.0)
    }

    // MARK: - Scan local

    /// 扫描后端本地目录并刷新曲库。
    func scanLocal() async {
        guard let model, !isScanning else { return }
        isScanning = true
        defer { isScanning = false }
        do {
            let added = try await model.api.scanLocalTracks()
            model.toast.show(LibraryImportLogic.scanSuccessToast(added: added))
            await refreshLibrary()
        } catch {
            model.toast.show(errorText(error, fallback: "扫描失败"), duration: 4.0)
        }
    }

    // MARK: - Helpers

    private func refreshLibrary() async {
        guard let libraryStore else { return }
        await libraryStore.refresh()
    }

    private static func readUploadedFileParts(from urls: [URL]) async throws -> [UploadedFilePart] {
        try await Task.detached(priority: .userInitiated) { () throws -> [UploadedFilePart] in
            try LibraryImportLogic.uploadedFileParts(from: urls) { url in
                let scoped = url.startAccessingSecurityScopedResource()
                defer {
                    if scoped { url.stopAccessingSecurityScopedResource() }
                }
                return try Data(contentsOf: url)
            }
        }.value
    }

    private func errorText(_ error: Error, fallback: String) -> String {
        if let apiError = error as? APIError {
            if case .transport = apiError {
                return "网络请求失败，请检查与白猫服务的连接"
            }
            if let description = apiError.errorDescription, !description.isEmpty {
                return description
            }
            return fallback
        }
        if let localized = error as? LocalizedError,
           let description = localized.errorDescription,
           !description.isEmpty {
            return description
        }
        return fallback
    }
}
