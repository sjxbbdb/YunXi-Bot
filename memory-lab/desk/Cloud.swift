// Provider boundary for the independent workbench. No endpoint or HTTP headers from the UI.
// The provisioning action consumes stdin once and never prints, replaces, or exports a key.
import Foundation
import Security

typealias Object = [String: Any]
func fail(_ explanation: String) -> Never {
  FileHandle.standardError.write(Data((explanation + "\n").utf8))
  exit(1)
}
let item: Object = [
  kSecClass as String: kSecClassGenericPassword,
  kSecAttrAccount as String: "experiment",
  kSecAttrService as String: "ai.yunxi.memorylab.openai",
]
func stored(read: Bool) -> Data? {
  var query = item
  query[kSecReturnData as String] = read
  query[kSecReturnAttributes as String] = !read
  query[kSecMatchLimit as String] = kSecMatchLimitOne
  var result: CFTypeRef?
  guard SecItemCopyMatching(query as CFDictionary, &result) == errSecSuccess else { return nil }
  return read ? result as? Data : Data()
}
func valid(_ key: String) -> Bool {
  (16...4096).contains(key.utf8.count) && key.utf8.allSatisfy { (33...126).contains($0) }
}
if CommandLine.arguments.dropFirst().first == "--available" {
  print(stored(read: false) == nil ? "absent" : "available")
  exit(0)
}
if CommandLine.arguments.dropFirst().first == "--enroll" {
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
  exit(0)
}
// The key lives only in this child process for the lifetime of a single window or lab run.
var sessionKey: String?
func complete(_ input: Data) throws {
  guard let args = (try? JSONSerialization.jsonObject(with: input)) as? [String: String],
    let provider = args["provider"], ["openai", "deepseek"].contains(provider),
    let model = args["model"],
    model.range(of: "^[a-zA-Z0-9._:-]{1,100}$", options: .regularExpression) != nil,
    let task = args["instructions"], let text = args["input"], text.utf8.count <= 100000
  else { fail("模型请求格式无效") }
  let openAI = provider == "openai"
  var key = args["key"] ?? ""
  if key.isEmpty && openAI {
    if sessionKey == nil, let saved = stored(read: true) {
      sessionKey = String(data: saved, encoding: .utf8)
    }
    key = sessionKey ?? ""
  }
  guard valid(key) else { fail("该服务尚未设置有效密钥，请在模型设置中填写。") }
  let body: Object
  if openAI {
    body = [
      "model": model, "store": false, "instructions": task, "input": text,
      "max_output_tokens": 1400, "text": ["format": ["type": "json_object"]],
    ]
  } else {
    body = [
      "model": model,
      "messages": [["role": "system", "content": task], ["role": "user", "content": text]],
      "max_tokens": 1400, "response_format": ["type": "json_object"],
      "thinking": ["type": "disabled"],
    ]
  }
  final class NoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(
      _ session: URLSession, task: URLSessionTask,
      willPerformHTTPRedirection response: HTTPURLResponse,
      newRequest request: URLRequest, completionHandler: @escaping @Sendable (URLRequest?) -> Void
    ) {
      completionHandler(nil)
    }
  }
  guard
    let url = URL(
      string: openAI
        ? "https://api.openai.com/v1/responses" : "https://api.deepseek.com/chat/completions")
  else { fail("服务地址错误") }
  var request = URLRequest(url: url)
  request.httpMethod = "POST"
  request.setValue("Bearer " + key, forHTTPHeaderField: "Authorization")
  request.setValue("application/json", forHTTPHeaderField: "Content-Type")
  request.httpBody = try JSONSerialization.data(withJSONObject: body)
  let config = URLSessionConfiguration.ephemeral
  config.httpShouldSetCookies = false
  config.urlCache = nil
  config.timeoutIntervalForResource = 60
  let session = URLSession(configuration: config, delegate: NoRedirect(), delegateQueue: nil)
  let done = DispatchSemaphore(value: 0)
  session.dataTask(with: request) { data, response, error in
    guard let code = (response as? HTTPURLResponse)?.statusCode, let data = data, error == nil
    else {
      fail("模型连接失败，请检查网络。")
    }
    let result = (try? JSONSerialization.jsonObject(with: data)) as? Object ?? [:]
    if code != 200 {
      let allowed = [
        "insufficient_quota", "model_not_found", "rate_limit_exceeded", "invalid_api_key",
        "unsupported_parameter", "invalid_request_error", "permission_denied", "invalid_value",
      ]
      let detail = (result["error"] as? Object)?["code"] as? String ?? ""
      let param = (result["error"] as? Object)?["param"] as? String ?? ""
      let hint =
        [
          "model", "input", "instructions", "max_output_tokens", "text.format", "text.format.type",
          "reasoning.effort",
        ].contains(param) ? " " + param : ""
      fail(
        "模型服务拒绝请求（HTTP \(code)" + (allowed.contains(detail) ? " · " + detail : "") + hint
          + "），未切换服务。")
    }
    let content: String?
    if openAI {
      guard result["status"] as? String == "completed" else { fail("回复未完成，未执行操作。") }
      content =
        (result["output"] as? [Object])?.filter { $0["type"] as? String == "message" }
        .flatMap { $0["content"] as? [Object] ?? [] }.first(where: {
          $0["type"] as? String == "output_text"
        })?["text"] as? String
    } else {
      let choice = (result["choices"] as? [Object])?.first
      guard choice?["finish_reason"] as? String == "stop" else { fail("回复未完成，未执行操作。") }
      content = (choice?["message"] as? Object)?["content"] as? String
    }
    guard let content = content, content.utf8.count <= 16000,
      let output = try? JSONSerialization.jsonObject(with: Data(content.utf8)) as? Object
    else { fail("模型回复格式不符合约定，未执行操作。") }
    let meta: Object = [
      "answer": output, "model": result["model"] as? String ?? "",
      "usage": result["usage"] as? Object ?? [:],
    ]
    guard let bytes = try? JSONSerialization.data(withJSONObject: meta) else { fail("无法解析模型回复。") }
    FileHandle.standardOutput.write(bytes + Data([10]))
    done.signal()
  }.resume()
  if done.wait(timeout: .now() + 65) == .timedOut { fail("模型请求超时，未执行操作。") }
  session.finishTasksAndInvalidate()
}
if CommandLine.arguments.dropFirst().first == "--session" {
  while let line = readLine() { try complete(Data(line.utf8)) }
} else {
  try complete(FileHandle.standardInput.readDataToEndOfFile())
}
