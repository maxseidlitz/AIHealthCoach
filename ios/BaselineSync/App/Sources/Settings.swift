import BaselineCore
import Foundation
import Security

/// Server URL in UserDefaults, token in the Keychain.
/// Neither value is ever logged or shown after entry.
/// Keychain: https://developer.apple.com/documentation/security/keychain-services
final class SettingsStore {
    private let defaults: UserDefaults
    private let urlKey = "baseline.server_url"
    private let service = "app.baseline.sync"
    private let account = "ingest-token"

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
    }

    /// The saved, still valid configuration (nil when not set up).
    func load() -> ServerConfig? {
        guard let url = defaults.string(forKey: urlKey), let token = readToken() else { return nil }
        return try? ServerConfig.validate(urlString: url, token: token)
    }

    func save(_ config: ServerConfig) throws {
        try writeToken(config.token)
        defaults.set(config.baseURL.absoluteString, forKey: urlKey)
    }

    func clear() {
        defaults.removeObject(forKey: urlKey)
        SecItemDelete(baseQuery() as CFDictionary)
    }

    // MARK: Keychain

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
