import Foundation
import CoreFoundation

/// Parses the grouped Antigravity quota response without networking or UI dependencies.
enum AntigravityQuotaParser {
    static func parseWindows(body: [String: Any], accountName: String) -> [QuotaWindow] {
        guard let groups = body["groups"] as? [Any] else { return [] }
        var windows: [QuotaWindow] = []
        var seen = Set<String>()

        for value in groups {
            guard let group = value as? [String: Any],
                  let name = text(group, keys: ["displayName", "display_name"]),
                  let buckets = group["buckets"] as? [Any] else { continue }
            let groupID = stableID(name)
            guard !groupID.isEmpty else { continue }
            let groupLabel: String
            switch groupID {
            case "gemini-models": groupLabel = "Gemini 模型"
            case "claude-and-gpt-models": groupLabel = "Claude 和 GPT 模型"
            default: groupLabel = name
            }

            for value in buckets {
                guard let bucket = value as? [String: Any],
                      let bucketID = text(bucket, keys: ["bucketId", "bucket_id"]),
                      let fraction = remainingFraction(bucket["remainingFraction"] ?? bucket["remaining_fraction"]) else { continue }
                let id = "\(accountName):antigravity:\(groupID):\(bucketID)"
                guard seen.insert(id).inserted else { continue }
                let window = text(bucket, keys: ["window"])
                // A structured window wins over presentation text and opaque bucket IDs.
                let kind = window.flatMap(windowLabel) ?? (window == nil ? windowLabel(bucketID) : nil)
                let label = kind ?? text(bucket, keys: ["displayName", "display_name", "description", "window"]) ?? bucketID
                let remaining = (fraction * 1000).rounded() / 10
                windows.append(QuotaWindow(
                    id: id, label: label,
                    usedPercent: ((100 - remaining) * 10).rounded() / 10,
                    remainingPercent: remaining,
                    resetAt: text(bucket, keys: ["resetTime", "reset_time"]), detail: nil,
                    group: groupLabel, showsQuotaAvailable: fraction == 1
                ))
            }
        }
        return mergeWindows(existing: [], incoming: windows)
    }

    /// Preserve the first complete value for each ID, then keep each group's rows together.
    static func mergeWindows(existing: [QuotaWindow], incoming: [QuotaWindow]) -> [QuotaWindow] {
        var seen = Set<String>()
        var keys: [String] = []
        var groups: [String: [QuotaWindow]] = [:]
        for window in existing + incoming where seen.insert(window.id).inserted {
            let key = groupKey(window)
            if groups[key] == nil { keys.append(key) }
            groups[key, default: []].append(window)
        }
        keys = keys.enumerated().sorted {
            let left = groupRank(groups[$0.element]!.first!)
            let right = groupRank(groups[$1.element]!.first!)
            return left == right ? $0.offset < $1.offset : left < right
        }.map(\.element)

        return keys.flatMap { key -> [QuotaWindow] in
            let rows = groups[key] ?? []
            let exhaustedWeekly = rows.contains { $0.label == "周限额" && ($0.remainingPercent.map { $0 <= 0 } ?? false) }
            return rows.enumerated().sorted {
                let left = windowRank($0.element.label)
                let right = windowRank($1.element.label)
                return left == right ? $0.offset < $1.offset : left < right
            }.map { entry in
                let window = entry.element
                guard exhaustedWeekly, window.label == "5小时限额", window.showsQuotaAvailable else { return window }
                return QuotaWindow(
                    id: window.id, label: window.label,
                    usedPercent: window.usedPercent, remainingPercent: window.remainingPercent,
                    resetAt: window.resetAt, detail: window.detail,
                    group: window.group, showsQuotaAvailable: false
                )
            }
        }
    }

    static func hasGemini(windows: [QuotaWindow]) -> Bool {
        windows.contains { window in
            if window.id.lowercased().contains(":gemini-models:") || window.group == "Gemini 模型" { return true }
            return bucketID(window.id).lowercased().hasPrefix("gemini")
        }
    }

    static func parsePlan(body: [String: Any]) -> String? {
        let paid = dictionary(body, keys: ["paidTier", "paid_tier"])
        let current = dictionary(body, keys: ["currentTier", "current_tier"])
        let tier = paid.flatMap { text($0, keys: ["id"]) == nil ? nil : $0 } ?? current
        guard let tier else { return nil }
        let id = text(tier, keys: ["id"])
        switch id {
        case "free-tier": return "Free"
        case "g1-pro-tier": return "Pro"
        case "g1-ultra-tier": return "Ultra"
        case "g1-ultra-lite-tier": return "Ultra Lite"
        default: return text(tier, keys: ["name"]) ?? id
        }
    }

    static func projectID(body: [String: Any]) -> String? {
        if let id = text(body, keys: ["project_id", "projectId"]) { return id }
        for key in ["metadata", "attributes", "installed", "web"] {
            if let container = body[key] as? [String: Any],
               let id = text(container, keys: ["project_id", "projectId", "gemini_virtual_project"]) { return id }
        }
        return nil
    }

    private static func remainingFraction(_ value: Any?) -> Double? {
        // NSNumber also represents JSON booleans; exclude those before numeric bridging.
        if let number = value as? NSNumber, CFGetTypeID(number) == CFBooleanGetTypeID() { return nil }
        let fraction: Double?
        if let number = value as? NSNumber {
            fraction = number.doubleValue
        } else if let string = value as? String {
            let trimmed = string.trimmingCharacters(in: .whitespacesAndNewlines)
            if trimmed.hasSuffix("%") {
                fraction = Double(trimmed.dropLast().trimmingCharacters(in: .whitespacesAndNewlines)).map { $0 / 100 }
            } else {
                fraction = Double(trimmed)
            }
        } else {
            fraction = nil
        }
        guard let fraction, fraction.isFinite else { return nil }
        return min(1, max(0, fraction))
    }

    private static func text(_ body: [String: Any], keys: [String]) -> String? {
        for key in keys {
            if let value = body[key] as? String {
                let trimmed = value.trimmingCharacters(in: .whitespacesAndNewlines)
                if !trimmed.isEmpty { return trimmed }
            }
        }
        return nil
    }

    private static func dictionary(_ body: [String: Any], keys: [String]) -> [String: Any]? {
        for key in keys {
            if let dictionary = body[key] as? [String: Any] { return dictionary }
        }
        return nil
    }

    private static func stableID(_ name: String) -> String {
        name.lowercased().components(separatedBy: CharacterSet.alphanumerics.inverted)
            .filter { !$0.isEmpty }.joined(separator: "-")
    }

    private static func windowLabel(_ value: String) -> String? {
        let key = stableID(value)
        for (aliases, label) in [
            (["5h", "five-hour"], "5小时限额"),
            (["weekly", "week"], "周限额"),
            (["daily", "day"], "日限额"),
            (["monthly", "month"], "月限额"),
        ] {
            if aliases.contains(where: { key == $0 || key.hasSuffix("-" + $0) }) { return label }
        }
        return nil
    }

    private static func groupKey(_ window: QuotaWindow) -> String {
        if let marker = window.id.range(of: ":antigravity:", options: .backwards) {
            let tail = window.id[marker.upperBound...]
            if let separator = tail.firstIndex(of: ":") {
                return String(window.id[..<marker.upperBound]) + tail[..<separator]
            }
        }
        return window.group.map { "group:" + $0 } ?? window.id
    }

    private static func bucketID(_ id: String) -> String {
        if let marker = id.range(of: ":antigravity:", options: .backwards) {
            let tail = id[marker.upperBound...]
            if let separator = tail.firstIndex(of: ":") { return String(tail[tail.index(after: separator)...]) }
        }
        return id.split(separator: ":").last.map(String.init) ?? id
    }

    private static func groupRank(_ window: QuotaWindow) -> Int {
        if window.group == "Gemini 模型" || window.id.contains(":gemini-models:") { return 0 }
        if window.group == "Claude 和 GPT 模型" || window.id.contains(":claude-and-gpt-models:") { return 1 }
        return 2
    }

    private static func windowRank(_ label: String) -> Int {
        switch label {
        case "5小时限额": return 0
        case "周限额": return 1
        default: return 2
        }
    }
}
