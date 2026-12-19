import BaselineCore
import Foundation
import Security

/// Settings shared between the app and the widget extension (compiled into both targets).
///
/// - Server URL: UserDefaults of the App Group
///   (https://developer.apple.com/documentation/xcode/configuring-app-groups,
///   https://developer.apple.com/documentation/foundation/userdefaults/init(suitename:)).
/// - Widget token: Keychain item in a shared access group
///   (https://developer.apple.com/documentation/security/sharing-access-to-keychain-items-among-a-collection-of-apps).
/// - Last summary: `SnapshotStore` file in the App Group container
///   (https://developer.apple.com/documentation/foundation/filemanager/containerurl(forsecurityapplicationgroupidentifier:)).
///
/// The group identifiers come from Info.plist (`BaselineAppGroup`, `BaselineKeychainGroup`), which are filled
/// from the build settings `BASELINE_APP_GROUP` / `BASELINE_KEYCHAIN_GROUP` in project.yml (docs/setup-widgets.md).
/// Never log URL, token or snapshot content.
enum SharedSettings {
    static let serverURLKey = "baseline.server_url"
    static let keychainService = "app.baseline.sync"
    static let widgetTokenAccount = "widget-token"

    /// App Group identifier, e.g. `group.app.baseline.sync`.
    static var appGroupID: String? {
        infoString("BaselineAppGroup")
    }

    /// Keychain access group incl. team prefix, e.g. `ABCDE12345.app.baseline.sync.shared`.
    static var keychainAccessGroup: String? {
        infoString("BaselineKeychainGroup")
    }

    /// Shared UserDefaults; `nil` if the App Group is missing (entitlement not set up).
    static var sharedDefaults: UserDefaults? {
        guard let id = appGroupID else { return nil }
        return UserDefaults(suiteName: id)
    }

    /// Server URL string as entered in the app (validated again on every use).
    static func serverURLString() -> String? {
        sharedDefaults?.string(forKey: serverURLKey)
    }

    /// URL + widget token, or `nil` when either is missing or invalid.
    static func widgetConfig() -> WidgetConfig? {
        guard let url = serverURLString(), let token = WidgetTokenStore.read() else { return nil }
        return try? WidgetConfig.validate(urlString: url, token: token)
    }

    /// Snapshot file in the App Group container; `nil` without App Group.
    static func snapshotStore() -> SnapshotStore? {
        guard let id = appGroupID,
              let container = FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: id)
        else { return nil }
        return SnapshotStore(directory: container.appendingPathComponent("Widgets", isDirectory: true))
    }

    private static func infoString(_ key: String) -> String? {
        guard let value = Bundle.main.object(forInfoDictionaryKey: key) as? String else { return nil }
        let trimmed = value.trimmingCharacters(in: .whitespacesAndNewlines)
        // An unexpanded "$(...)" means the build setting was missing.
        return trimmed.isEmpty || trimmed.contains("$(") ? nil : trimmed
    }
}

/// Widget token (ADR 0009) in the shared Keychain access group, readable by the widget extension.
/// Keychain services: https://developer.apple.com/documentation/security/keychain-services
enum WidgetTokenStore {
    enum StoreError: Error {
        case noAccessGroup
        case keychain
    }

    private static func baseQuery() -> [String: Any]? {
        guard let group = SharedSettings.keychainAccessGroup else { return nil }
        return [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: SharedSettings.keychainService,
            kSecAttrAccount as String: SharedSettings.widgetTokenAccount,
            // https://developer.apple.com/documentation/security/ksecattraccessgroup
            kSecAttrAccessGroup as String: group,
        ]
    }

    static func read() -> String? {
        guard var query = baseQuery() else { return nil }
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var item: CFTypeRef?
        guard SecItemCopyMatching(query as CFDictionary, &item) == errSecSuccess,
              let data = item as? Data else { return nil }
        return String(data: data, encoding: .utf8)
    }

    static func write(_ token: String) throws {
        guard let query = baseQuery() else { throw StoreError.noAccessGroup }
        let data = Data(token.utf8)
        // Widgets refresh while the iPhone is locked: readable after the first unlock, never leaves this device.
        // https://developer.apple.com/documentation/security/ksecattraccessibleafterfirstunlockthisdeviceonly
        var add = query
        add[kSecValueData as String] = data
        add[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        var status = SecItemAdd(add as CFDictionary, nil)
        if status == errSecDuplicateItem {
            let attributes: [String: Any] = [
                kSecValueData as String: data,
                kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
            ]
            status = SecItemUpdate(query as CFDictionary, attributes as CFDictionary)
        }
        guard status == errSecSuccess else { throw StoreError.keychain }
    }

    static func delete() {
        guard let query = baseQuery() else { return }
        SecItemDelete(query as CFDictionary)
    }
}
