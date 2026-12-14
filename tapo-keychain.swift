import Foundation
import Security

let item: [String: Any] = [
    kSecClass as String: kSecClassGenericPassword,
    kSecAttrService as String: "Tapo Voltage Monitor",
    kSecAttrAccount as String: "TP-Link login"
]

func requireSuccess(_ status: OSStatus) {
    guard status == errSecSuccess else {
        if status != errSecItemNotFound {
            let message = SecCopyErrorMessageString(status, nil) as String? ?? String(status)
            FileHandle.standardError.write(Data(("Keychain: " + message + "\n").utf8))
        }
        exit(1)
    }
}

switch CommandLine.arguments.dropFirst().first {
case "read":
    var query = item
    query[kSecReturnData as String] = true
    var result: CFTypeRef?
    requireSuccess(SecItemCopyMatching(query as CFDictionary, &result))
    guard let data = result as? Data else { exit(1) }
    FileHandle.standardOutput.write(data)
case "save":
    let data = FileHandle.standardInput.readDataToEndOfFile()
    guard !data.isEmpty else { exit(1) }
    let attributes = [kSecValueData as String: data]
    let status = SecItemUpdate(item as CFDictionary, attributes as CFDictionary)
    if status == errSecItemNotFound {
        requireSuccess(SecItemAdd(item.merging(attributes) { _, new in new } as CFDictionary, nil))
    } else {
        requireSuccess(status)
    }
default:
    exit(2)
}
