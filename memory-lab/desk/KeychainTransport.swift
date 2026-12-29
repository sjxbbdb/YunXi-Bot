// Only this program uses the saved OpenAI credential. Its signature does not
// depend on the model list, app, memory policies, or provider adapter.
// The caller can request a JSON response, never a secret or arbitrary URL.
import Foundation
import Security

typealias Object = [String: Any]

private func fail(_ explanation: String) -> Never {
  FileHandle.standardError.write(Data((explanation + "\n").utf8))
  exit(1)
}

private let item: Object = [
  kSecClass as String: kSecClassGenericPassword,
  kSecAttrAccount as String: "experiment",
  kSecAttrService as String: "ai.yunxi.memorylab.openai",
]

private func valid(_ key: String) -> Bool {
  (16...4096).contains(key.utf8.count) && key.utf8.allSatisfy { (33...126).contains($0) }
}

private func enroll() {
  let input = FileHandle.standardInput.readDataToEndOfFile()
  guard
    let key = String(data: input, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines),
    valid(key), key.hasPrefix("sk-proj-"), key.count >= 60
  else { fail("未收到有效项目密钥，未写入") }
  var entry = item
  entry[kSecAttrLabel as String] = "记忆工作台 · OpenAI 测试"
  entry[kSecValueData as String] = Data(key.utf8)
  entry[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
  guard SecItemAdd(entry as CFDictionary, nil) == errSecSuccess else { fail("钥匙串写入失败或已有同名项目，未覆盖") }
  print("saved")
}

private final class NoRedirect: NSObject, URLSessionTaskDelegate {
  func urlSession(
    _ session: URLSession, task: URLSessionTask,
    willPerformHTTPRedirection response: HTTPURLResponse,
    newRequest request: URLRequest, completionHandler: @escaping @Sendable (URLRequest?) -> Void
  ) {
    completionHandler(nil)
  }
}

private func lookup(metadata: Bool = false, interactive: Bool = false) -> Data? {
  guard YunXiKeychainInteraction(interactive) == errSecSuccess else { return nil }
  defer { _ = YunXiKeychainInteraction(false) }
  var query = item
  query[kSecReturnData as String] = !metadata
  query[kSecReturnAttributes as String] = metadata
  query[kSecMatchLimit as String] = kSecMatchLimitOne
  if !interactive { query[kSecUseAuthenticationUI as String] = YunXiNoKeychainUI() }
  var result: CFTypeRef?
  guard SecItemCopyMatching(query as CFDictionary, &result) == errSecSuccess else { return nil }
  return metadata ? Data() : result as? Data
}

final class StoredSession {
  private let read: (Bool) -> Data?
  private var saved: String?
  private var tried = false

  init(read: @escaping (Bool) -> Data?) { self.read = read }

  func obtain(interactive: Bool) -> Bool {
    if saved != nil { return true }
    guard interactive || !tried else { return false }
    tried = true
    guard let data = read(interactive), let key = String(data: data, encoding: .utf8),
      valid(key)
    else { return false }
    saved = key
    return true
  }

  func handle(_ input: Object, send: (URLRequest) async throws -> (Data, URLResponse)) async -> Object {
    if input.count == 1, input["authorize"] as? Bool == true {
      return ["authorized": obtain(interactive: true)]
    }
    let allowed: Set<String> = [
      "model", "store", "instructions", "input", "max_output_tokens", "text", "reasoning",
    ]
    guard Set(input.keys).isSubset(of: allowed),
      let model = input["model"] as? String,
      model.range(of: "^[a-zA-Z0-9._:-]{1,100}$", options: .regularExpression) != nil,
      input["input"] is String, input["instructions"] is String,
      input["store"] as? Bool == false, let limit = input["max_output_tokens"] as? Int,
      (1...32000).contains(limit),
      let data = try? JSONSerialization.data(withJSONObject: input), data.count <= 300000,
      let url = URL(string: "https://api.openai.com/v1/responses")
    else { return ["failure": "format"] }
    guard obtain(interactive: false), let key = saved else { return ["blocked": true] }
    var request = URLRequest(url: url)
    request.httpMethod = "POST"
    request.setValue("Bearer " + key, forHTTPHeaderField: "Authorization")
    request.setValue("application/json", forHTTPHeaderField: "Content-Type")
    request.httpBody = data
    do {
      let (bytes, response) = try await send(request)
      guard let http = response as? HTTPURLResponse else { return ["failure": "network"] }
      let body = (try? JSONSerialization.jsonObject(with: bytes)) as? Object ?? [:]
      var reply: Object = ["status": http.statusCode]
      if http.statusCode == 200 {
        // Do not forward service-echoed request fields or headers.
        reply["body"] = body.filter { ["status", "output", "model", "usage"].contains($0.key) }
      } else {
        let error = body["error"] as? Object ?? [:]
        reply["body"] = ["error": error.filter { ["code", "param", "type"].contains($0.key) }]
        if let wait = http.value(forHTTPHeaderField: "Retry-After"), wait.utf8.count <= 100 {
          reply["wait"] = wait
        }
      }
      guard let encoded = try? JSONSerialization.data(withJSONObject: reply, options: .withoutEscapingSlashes),
        !String(decoding: encoded, as: UTF8.self).contains(key), encoded.count < 500000
      else { return ["failure": "format"] }
      return reply
    } catch let error as URLError where error.code == .timedOut {
      return ["failure": "timeout"]
    } catch { return ["failure": "network"] }
  }
}

#if !VAULT_OFFLINE_TEST
@main enum KeychainTransport {
  static func main() async throws {
    let mode = CommandLine.arguments.dropFirst().first
    if mode == "--available" {
      print(lookup(metadata: true) == nil ? "absent" : "available")
      return
    }
    if mode == "--enroll" { enroll(); return }
    let vault = StoredSession { lookup(interactive: $0) }
    if mode == "--check" {
      print(vault.obtain(interactive: false) ? "ready" : "blocked")
      return
    }
    guard mode == "--session" else { exit(2) }
    let config = URLSessionConfiguration.ephemeral
    config.httpShouldSetCookies = false
    config.urlCredentialStorage = nil
    config.urlCache = nil
    config.timeoutIntervalForResource = 60
    let session = URLSession(configuration: config, delegate: NoRedirect(), delegateQueue: nil)
    defer { session.finishTasksAndInvalidate() }
    while let line = readLine() {
      let input = (try? JSONSerialization.jsonObject(with: Data(line.utf8))) as? Object ?? [:]
      let reply = await vault.handle(input) { try await session.data(for: $0) }
      let data = try JSONSerialization.data(withJSONObject: reply)
      try FileHandle.standardOutput.write(contentsOf: data + Data([10]))
    }
  }
}
#endif
