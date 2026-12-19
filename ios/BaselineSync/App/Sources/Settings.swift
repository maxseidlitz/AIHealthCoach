import BaselineCore
import Foundation
import Security

/// Server URL in the App Group UserDefaults (shared with the widget extension), ingest token in the
/// app-private Keychain. Neither value is ever logged or shown after entry.
/// Keychain: https://developer.apple.com/documentation/security/keychain-services
/// App Groups: https://developer.apple.com/documentation/xcode/configuring-app-groups
final class SettingsStore {
    private let defaults: UserDefaults
    /// Where M7 installs stored the URL; read once and moved to `defaults`.
    private let legacyDefaults: UserDefaults?
    private let urlKey = SharedSettings.serverURLKey
    private let service = "app.baseline.sync"
    private let account = "ingest-token"

    /// Without a working App Group the URL stays in the standard UserDefaults (the sync keeps working,
    /// only the widgets cannot see it).
    init(defaults: UserDefaults? = SharedSettings.sharedDefaults, legacyDefaults: UserDefaults = .standard) {
        if let defaults {
            self.defaults = defaults
            self.legacyDefaults = legacyDefaults
        } else {
            self.defaults = legacyDefaults
            self.legacyDefaults = nil
        }
    }

    /// The saved, still valid configuration (nil when not set up).
    func load() -> ServerConfig? {
        migrateLegacyURL()
        guard let url = defaults.string(forKey: urlKey), let token = readToken() else { return nil }
        return try? ServerConfig.validate(urlString: url, token: token)
    }

    func save(_ config: ServerConfig) throws {
        try writeToken(config.token)
        defaults.set(config.baseURL.absoluteString, forKey: urlKey)
        legacyDefaults?.removeObject(forKey: urlKey)
    }

    func clear() {
        defaults.removeObject(forKey: urlKey)
        legacyDefaults?.removeObject(forKey: urlKey)
        SecItemDelete(baseQuery() as CFDictionary)
    }

    /// Moves the URL from the standard UserDefaults (M7) into the App Group once.
    private func migrateLegacyURL() {
        guard let legacy = legacyDefaults, let old = legacy.string(forKey: urlKey) else { return }
        if defaults.string(forKey: urlKey) == nil {
            defaults.set(old, forKey: urlKey)
        }
        legacy.removeObject(forKey: urlKey)
    }

    // MARK: Keychain

    /// No access group: the item stays in the app's default (first) group, which is app-private
    /// (see the order of keychain-access-groups in App/Resources/Baseline.entitlements).
    private func baseQuery() -> [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: service,
         kSecAttrAccount as String: account]
    }

    private func readToken() -> String? {
        var query = baseQuery()
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var item: CFTypeRef?
        guard SecItemCopyMatching(query as CFDictionary, &item) == errSecSuccess,
              let data = item as? Data else { return nil }
        return String(data: data, encoding: .utf8)
    }

    private func writeToken(_ token: String) throws {
        let data = Data(token.utf8)
        // Add, or update in place if the item exists.
        var add = baseQuery()
        add[kSecValueData as String] = data
        // Readable after the first unlock (background delivery while locked), never migrated to other devices.
        add[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        var status = SecItemAdd(add as CFDictionary, nil)
        if status == errSecDuplicateItem {
            let attributes: [String: Any] = [
                kSecValueData as String: data,
                kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
            ]
            status = SecItemUpdate(baseQuery() as CFDictionary, attributes as CFDictionary)
        }
        guard status == errSecSuccess else { throw SettingsError.keychain }
    }
}

enum SettingsError: Error {
    case keychain
}
