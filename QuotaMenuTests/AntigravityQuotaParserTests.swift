import Foundation
import XCTest

final class AntigravityQuotaParserTests: XCTestCase {
    private func bucket(_ id: String, _ period: String, _ fraction: Any) -> [String: Any] {
        ["bucketId": id, "window": period, "remainingFraction": fraction]
    }

    private func group(_ name: String, _ buckets: [[String: Any]]) -> [String: Any] {
        ["displayName": name, "buckets": buckets]
    }

    private func parse(_ groups: [Any]) -> [QuotaWindow] {
        AntigravityQuotaParser.parseWindows(body: ["groups": groups], accountName: "synthetic")
    }

    func testTwoGroupsHaveIndependentFiveHourAndWeeklyMeters() {
        let windows = parse([
            group("Claude and GPT models", [bucket("claude-weekly", "weekly", 1), bucket("claude-five-hour", "5h", 1)]),
            group("Gemini Models", [bucket("gemini-weekly", "weekly", 0.92), bucket("gemini-five-hour", "5h", 0.7)]),
        ])
        XCTAssertEqual(windows.map(\.group), ["Gemini 模型", "Gemini 模型", "Claude 和 GPT 模型", "Claude 和 GPT 模型"])
        XCTAssertEqual(windows.map(\.label), ["5小时限额", "周限额", "5小时限额", "周限额"])
        XCTAssertEqual(windows.map(\.remainingPercent), [70, 92, 100, 100])
        XCTAssertEqual(windows.map(\.showsQuotaAvailable), [false, false, true, true])
        XCTAssertEqual(Set(windows.map(\.id)).count, 4)
        XCTAssertTrue(AntigravityQuotaParser.hasGemini(windows: windows))
    }

    func testSnakeCaseAndFractionRepresentations() {
        let windows = parse([["display_name": "Gemini Models", "buckets": [
            ["bucket_id": "gemini-five-hour", "window": "five_hour", "remaining_fraction": "70%", "reset_time": "2027-01-01T10:00:00Z"],
            ["bucket_id": "gemini-weekly", "window": "week", "remaining_fraction": "0.92"],
        ]]])
        XCTAssertEqual(windows.map(\.remainingPercent), [70, 92])
        XCTAssertEqual(windows[0].resetAt, "2027-01-01T10:00:00Z")
        XCTAssertNil(windows[1].resetAt)
    }

    func testMissingOrInvalidFractionsDoNotBecomeFullOrEmptyMeters() {
        let bad: [Any] = [NSNull(), true, "", "abc", Double.nan, Double.infinity, [], [:]]
        for value in bad {
            XCTAssertTrue(parse([group("Gemini Models", [bucket("gemini-five-hour", "5h", value)])]).isEmpty)
        }
        XCTAssertTrue(parse([NSNull(), "bad", ["displayName": "Gemini Models", "buckets": "bad"]]).isEmpty)
        XCTAssertTrue(parse([group("Gemini Models", [["bucketId": "gemini-weekly", "window": "weekly"]])]).isEmpty)
        XCTAssertTrue(AntigravityQuotaParser.parseWindows(body: ["models": [:]], accountName: "synthetic").isEmpty)
    }

    func testClampsWithoutInventingWeeklyWindow() {
        let windows = parse([group("Gemini Models", [bucket("gemini-five-hour", "5h", -0.1)])])
        XCTAssertEqual(windows.count, 1)
        XCTAssertEqual(windows[0].remainingPercent, 0)
        XCTAssertEqual(windows[0].usedPercent, 100)
        XCTAssertFalse(windows[0].showsQuotaAvailable)
        XCTAssertEqual(parse([group("Gemini Models", [bucket("gemini-weekly", "weekly", 1.1)])])[0].remainingPercent, 100)
    }

    func testMergeRetainsFirstDuplicateAndSortsGroups() {
        let first = parse([group("Claude and GPT models", [bucket("claude-weekly", "weekly", 0.5)])])
        let second = parse([
            group("Claude and GPT models", [bucket("claude-weekly", "weekly", 0.1), bucket("claude-five-hour", "5h", 0.7)]),
            group("Gemini Models", [bucket("gemini-weekly", "weekly", 0.92)]),
        ])
        XCTAssertFalse(AntigravityQuotaParser.hasGemini(windows: first))
        let merged = AntigravityQuotaParser.mergeWindows(existing: first, incoming: second)
        XCTAssertEqual(merged.map(\.remainingPercent), [92, 70, 50])
        XCTAssertEqual(merged.map(\.group), ["Gemini 模型", "Claude 和 GPT 模型", "Claude 和 GPT 模型"])
    }

    func testWeeklyExhaustionSuppressesFiveHourAvailableAfterMerge() {
        let first = parse([group("Claude and GPT models", [bucket("claude-five-hour", "5h", 1)])])
        XCTAssertTrue(first[0].showsQuotaAvailable)
        let second = parse([group("Claude and GPT models", [bucket("claude-weekly", "weekly", 0)])])
        let merged = AntigravityQuotaParser.mergeWindows(existing: first, incoming: second)
        XCTAssertEqual(merged.map(\.remainingPercent), [100, 0])
        XCTAssertFalse(merged[0].showsQuotaAvailable)
    }

    func testUnknownGroupsAndWindowsArePreservedAndDeduplicated() {
        let windows = parse([group("Future Models", [
            bucket("future", "experimental", 0.5), bucket("future", "experimental", 0.1),
        ])])
        XCTAssertEqual(windows.count, 1)
        XCTAssertEqual(windows[0].group, "Future Models")
        XCTAssertEqual(windows[0].label, "experimental")
        XCTAssertEqual(windows[0].remainingPercent, 50)
    }

    func testPlanPrefersPaidTierAndHandlesUnknownOrMissing() {
        XCTAssertEqual(AntigravityQuotaParser.parsePlan(body: [
            "currentTier": ["id": "free-tier"], "paidTier": ["id": "g1-ultra-lite-tier"],
        ]), "Ultra Lite")
        for (id, label) in [("free-tier", "Free"), ("g1-pro-tier", "Pro"), ("g1-ultra-tier", "Ultra")] {
            XCTAssertEqual(AntigravityQuotaParser.parsePlan(body: ["current_tier": ["id": id]]), label)
        }
        XCTAssertEqual(AntigravityQuotaParser.parsePlan(body: ["paid_tier": ["id": "new-tier", "name": "New Plan"]]), "New Plan")
        XCTAssertEqual(AntigravityQuotaParser.parsePlan(body: ["currentTier": ["id": "new-tier"]]), "new-tier")
        XCTAssertEqual(AntigravityQuotaParser.parsePlan(body: ["currentTier": ["id": "free-tier"], "paidTier": ["name": "Missing ID"]]), "Free")
        XCTAssertNil(AntigravityQuotaParser.parsePlan(body: [:]))
    }

    func testProjectMetadataSourcesAndAuthFileDecoding() throws {
        XCTAssertEqual(AntigravityQuotaParser.projectID(body: ["project_id": "top", "metadata": ["projectId": "nested"]]), "top")
        for container in ["metadata", "attributes", "installed", "web"] {
            XCTAssertEqual(AntigravityQuotaParser.projectID(body: [container: ["projectId": "nested"]]), "nested")
        }
        let data = Data(#"{"name":"synthetic","provider":"antigravity","attributes":{"gemini_virtual_project":"test-project"}}"#.utf8)
        let file = try JSONDecoder().decode(AuthFile.self, from: data)
        XCTAssertEqual(AntigravityQuotaParser.projectID(body: file.projectMetadata.mapValues { $0.value }), "test-project")
        XCTAssertNil(AntigravityQuotaParser.projectID(body: ["projectId": " "]))
    }
}
