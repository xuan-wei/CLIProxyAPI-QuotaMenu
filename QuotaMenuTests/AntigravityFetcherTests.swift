import Foundation
import XCTest

private final class QuotaMockProtocol: URLProtocol {
    static var handler: ((URLRequest) throws -> [String: Any])?
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        do {
            guard let handler = Self.handler else { throw URLError(.badServerResponse) }
            let body = try handler(request)
            let data = try JSONSerialization.data(withJSONObject: body)
            let response = HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil,
                                           headerFields: ["Content-Type": "application/json"])!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: data)
            client?.urlProtocolDidFinishLoading(self)
        } catch { client?.urlProtocol(self, didFailWithError: error) }
    }
    override func stopLoading() {}
}

final class AntigravityFetcherTests: XCTestCase {
    private var session: URLSession!
    private var summaries: [String] = []
    private var downloaded = false

    override func setUp() {
        super.setUp()
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [QuotaMockProtocol.self]
        session = URLSession(configuration: configuration)
    }

    override func tearDown() {
        session.invalidateAndCancel()
        QuotaMockProtocol.handler = nil
        super.tearDown()
    }

    private func requestBody(_ request: URLRequest) throws -> [String: Any] {
        var data = request.httpBody ?? Data()
        if data.isEmpty, let stream = request.httpBodyStream {
            stream.open()
            defer { stream.close() }
            var buffer = [UInt8](repeating: 0, count: 4096)
            while stream.hasBytesAvailable {
                let count = stream.read(&buffer, maxLength: buffer.count)
                if count <= 0 { break }
                data.append(contentsOf: buffer.prefix(count))
            }
        }
        return try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
    }

    private func summary(_ group: String, _ bucket: String, _ fraction: Double) -> [String: Any] {
        ["groups": [["displayName": group, "buckets": [
            ["bucketId": bucket, "window": "weekly", "remainingFraction": fraction],
        ]]]]
    }

    private func installHandler(missingProject: Bool = false, downloadProject: Bool = false,
                                subscriptionFails: Bool = false, allQuotaFail: Bool = false) {
        QuotaMockProtocol.handler = { [self] request in
            XCTAssertEqual(request.value(forHTTPHeaderField: "Authorization"), "Bearer synthetic-key")
            if request.url!.path.hasSuffix("/auth-files") {
                var file: [String: Any] = ["name": "synthetic", "provider": "antigravity", "auth_index": "0"]
                if !missingProject && !downloadProject { file["project_id"] = "synthetic-project" }
                return ["files": [file]]
            }
            if request.url!.path.hasSuffix("/download") {
                downloaded = true
                return missingProject ? [:] : ["installed": ["project_id": "synthetic-project"]]
            }
            let body = try requestBody(request)
            let url = try XCTUnwrap(body["url"] as? String)
            let headers = try XCTUnwrap(body["header"] as? [String: String])
            XCTAssertEqual(headers["Authorization"], "Bearer $TOKEN$")
            XCTAssertEqual(headers["User-Agent"], "antigravity/hub/2.23.0 darwin/arm64")
            let payload = try XCTUnwrap(body["data"] as? String)
            let json = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(payload.utf8)) as? [String: Any])
            if url.hasSuffix(":loadCodeAssist") {
                XCTAssertEqual((json["metadata"] as? [String: String])?["ideType"], "ANTIGRAVITY")
                return subscriptionFails ? ["status_code": 503] : [
                    "status_code": 200, "body": ["paidTier": ["id": "g1-ultra-lite-tier"]],
                ]
            }
            XCTAssertTrue(url.hasSuffix(":retrieveUserQuotaSummary"))
            XCTAssertEqual(json["project"] as? String, "synthetic-project")
            summaries.append(url)
            if allQuotaFail { return ["status_code": 503] }
            if summaries.count == 1 {
                return ["status_code": 200, "body": summary("Claude and GPT models", "claude-weekly", 1)]
            }
            if summaries.count == 2 { return ["status_code": 503] }
            return ["status_code": 200, "body": ["body": summary("Gemini Models", "gemini-weekly", 0.92)]]
        }
    }

    func testPartialEndpointsAreMergedAndPaidPlanIsLoaded() async throws {
        installHandler()
        let fetcher = QuotaFetcher(session: session)
        let items = await fetcher.refreshAll(site: Site(name: "Synthetic", url: "https://example.invalid"), key: "synthetic-key")
        let item = try XCTUnwrap(items.first)
        XCTAssertFalse(item.isError)
        XCTAssertEqual(item.plan, "Ultra Lite")
        XCTAssertEqual(item.windows.map(\.remainingPercent), [92, 100])
        XCTAssertEqual(summaries.count, 3)
        XCTAssertFalse(downloaded)
    }

    func testSubscriptionFailureDoesNotHideQuotaAndDownloadFallbackWorks() async throws {
        installHandler(downloadProject: true, subscriptionFails: true)
        let items = await QuotaFetcher(session: session).refreshAll(
            site: Site(name: "Synthetic", url: "https://example.invalid"), key: "synthetic-key")
        let item = try XCTUnwrap(items.first)
        XCTAssertFalse(item.isError)
        XCTAssertNil(item.plan)
        XCTAssertEqual(item.windows.count, 2)
        XCTAssertTrue(downloaded)
    }

    func testMissingProjectDoesNotUseSomeoneElsesHardcodedProject() async throws {
        installHandler(missingProject: true)
        let items = await QuotaFetcher(session: session).refreshAll(
            site: Site(name: "Synthetic", url: "https://example.invalid"), key: "synthetic-key")
        XCTAssertEqual(items.first?.error, "Missing project ID")
        XCTAssertTrue(summaries.isEmpty)
    }

    func testFailedSummaryDoesNotBecomeSuccessfulEmptyQuota() async throws {
        installHandler(allQuotaFail: true)
        let items = await QuotaFetcher(session: session).refreshAll(
            site: Site(name: "Synthetic", url: "https://example.invalid"), key: "synthetic-key")
        XCTAssertEqual(items.first?.isError, true)
        XCTAssertEqual(items.first?.error, "HTTP 503")
        XCTAssertEqual(summaries.count, 3)
    }
}
