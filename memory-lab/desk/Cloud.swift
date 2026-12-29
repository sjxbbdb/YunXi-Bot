// Provider boundary for the independent workbench. No endpoint or HTTP headers from the UI.
// The provisioning action consumes stdin once and never prints, replaces, or exports a key.
import Foundation

typealias Object = [String: Any]

struct CloudFailure: Error {
  let message: String
  init(_ message: String) { self.message = message }
}

private func fail(_ explanation: String) -> Never {
  FileHandle.standardError.write(Data((explanation + "\n").utf8))
  exit(1)
}

private func valid(_ key: String) -> Bool {
  (16...4096).contains(key.utf8.count) && key.utf8.allSatisfy { (33...126).contains($0) }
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

private let quotaTypes = [
  "credit_balance_exhausted": "余额耗尽 / Credit balance exhausted",
  "organization_spend_limit_exceeded": "达到组织支出上限 / Organization spend limit reached",
  "project_spend_limit_exceeded": "达到项目支出上限 / Project spend limit reached",
  "api_key_spend_limit_exceeded": "达到 API 密钥支出上限 / API key spend limit reached",
  "organization_usage_limit_exceeded": "达到组织用量上限 / Organization usage limit reached",
  "slow_down": "请求速率提升过快 / Slow down",
  "rate_limit_exceeded": "达到请求速率限制 / Rate limit reached",
  "insufficient_quota": "可用额度不足 / Insufficient quota",
]

private func retryAfterSeconds(_ raw: String?, now: Date) -> Double? {
  guard let value = raw?.trimmingCharacters(in: .whitespaces), !value.isEmpty,
    value.utf8.count <= 100
  else { return nil }
  if value.utf8.allSatisfy({ (48...57).contains($0) }), let seconds = UInt64(value) {
    return Double(seconds)
  }
  let formatter = DateFormatter()
  formatter.locale = Locale(identifier: "en_US_POSIX")
  formatter.timeZone = TimeZone(secondsFromGMT: 0)
  for format in ["EEE, dd MMM yyyy HH:mm:ss 'GMT'", "EEEE, dd-MMM-yy HH:mm:ss 'GMT'", "EEE MMM d HH:mm:ss yyyy"] {
    formatter.dateFormat = format
    if let date = formatter.date(from: value) {
      return max(0, ceil(date.timeIntervalSince(now)))
    }
  }
  return nil
}

func serviceFailure(_ response: HTTPURLResponse, result: Object, now: Date = Date()) -> String {
  let status = response.statusCode
  let error = result["error"] as? Object
  let code = error?["code"] as? String ?? ""
  let type = error?["type"] as? String ?? ""
  if status == 429 {
    let known = quotaTypes[code] != nil ? code : type
    let label = quotaTypes[known]
    let detail = label == nil ? "" : " · \(known)"
    let title = label ?? "服务限制请求 / Request limited"
    let wait = retryAfterSeconds(response.value(forHTTPHeaderField: "Retry-After"), now: now)
    let hint = wait.map { " 服务建议等待 \(String(format: "%.0f", $0)) 秒（Retry-After）。" } ?? ""
    return "模型服务拒绝请求（HTTP 429\(detail)）。\(title)。\(hint)未自动重试。"
  }
  let allowed = [
    "model_not_found", "invalid_api_key", "unsupported_parameter", "invalid_request_error",
    "permission_denied", "invalid_value", "server_is_overloaded",
  ]
  let param = error?["param"] as? String ?? ""
  let parameters = [
    "model", "input", "instructions", "max_output_tokens", "text.format", "text.format.type",
    "reasoning.effort", "reasoning_effort", "thinking", "thinking.type", "max_tokens",
  ]
  let detail = allowed.contains(code) ? " · " + code : ""
  let hint = parameters.contains(param) ? " " + param : ""
  return "模型服务拒绝请求（HTTP \(status)\(detail)\(hint)）。"
}

private func modelResult(_ data: Data, response: URLResponse, openAI: Bool) throws -> Object {
  guard let response = response as? HTTPURLResponse else {
    throw CloudFailure("模型连接失败，请检查网络。")
  }
  let result = (try? JSONSerialization.jsonObject(with: data)) as? Object ?? [:]
  guard response.statusCode == 200 else { throw CloudFailure(serviceFailure(response, result: result)) }
  let content: String?
  if openAI {
    guard result["status"] as? String == "completed" else {
      throw CloudFailure("模型回复未完成，未执行操作。")
    }
    content =
      (result["output"] as? [Object])?.filter { $0["type"] as? String == "message" }
      .flatMap { $0["content"] as? [Object] ?? [] }.first(where: {
        $0["type"] as? String == "output_text"
      })?["text"] as? String
  } else {
    let choice = (result["choices"] as? [Object])?.first
    guard choice?["finish_reason"] as? String == "stop" else {
      throw CloudFailure("模型回复未完成，未执行操作。")
    }
    content = (choice?["message"] as? Object)?["content"] as? String
  }
  guard let content = content, content.utf8.count <= 16000,
    let output = try? JSONSerialization.jsonObject(with: Data(content.utf8)) as? Object
  else { throw CloudFailure("模型回复格式不符合约定，未执行操作。") }
  return [
    "answer": output, "model": result["model"] as? String ?? "",
    "usage": result["usage"] as? Object ?? [:],
  ]
}

final class CloudConnector {
  private let send: (URLRequest) async throws -> (Data, URLResponse)

  init(send: @escaping (URLRequest) async throws -> (Data, URLResponse)) {
    self.send = send
  }

  func complete(_ input: Data) async throws -> Object {
    guard let args = (try? JSONSerialization.jsonObject(with: input)) as? [String: String],
      let provider = args["provider"], ["openai", "deepseek"].contains(provider),
      let model = args["model"], let task = args["instructions"], let text = args["input"],
      model.range(of: "^[a-zA-Z0-9._:-]{1,100}$", options: .regularExpression) != nil,
      text.utf8.count <= 100000
    else { throw CloudFailure("模型请求格式无效。") }
    let effort = args["effort"] ?? "default"
    guard ModelCatalog.supports(provider: provider, model: model, effort: effort) else {
      throw CloudFailure("模型服务不支持该模型或推理等级。")
    }
    let openAI = provider == "openai"
    let key = args["key"] ?? ""
    guard (openAI && key.isEmpty) || valid(key) else {
      throw CloudFailure("该服务尚未设置有效密钥，请在模型设置中填写。")
    }
    let thinking = effort != "default" && effort != "disabled"
    let maxTokens = ["low": 4000, "medium": 8000, "high": 16000, "xhigh": 24000, "max": 32000][effort] ?? 1400
    var body: Object
    if openAI {
      body = [
        "model": model, "store": false, "instructions": task, "input": text,
        "max_output_tokens": maxTokens, "text": ["format": ["type": "json_object"]],
      ]
      if thinking { body["reasoning"] = ["effort": effort] }
    } else {
      body = [
        "model": model,
        "messages": [["role": "system", "content": task], ["role": "user", "content": text]],
        "max_tokens": maxTokens, "response_format": ["type": "json_object"],
        "thinking": ["type": thinking ? "enabled" : "disabled"],
      ]
      if thinking { body["reasoning_effort"] = effort }
    }
    guard let url = URL(string: openAI
      ? "https://api.openai.com/v1/responses" : "https://api.deepseek.com/chat/completions")
    else { throw CloudFailure("服务地址错误。") }
    var request = URLRequest(url: url)
    request.httpMethod = "POST"
    if !key.isEmpty { request.setValue("Bearer " + key, forHTTPHeaderField: "Authorization") }
    request.setValue("application/json", forHTTPHeaderField: "Content-Type")
    request.httpBody = try JSONSerialization.data(withJSONObject: body)
    do {
      let (data, response) = try await send(request)
      return try modelResult(data, response: response, openAI: openAI)
    } catch let error as CloudFailure {
      throw error
    } catch let error as URLError where error.code == .timedOut {
      throw CloudFailure("模型请求超时，未执行操作。")
    } catch {
      throw CloudFailure("模型连接失败，请检查网络。")
    }
  }

  func sessionReply(_ input: Data) async -> Object {
    do { return try await complete(input) }
    catch let error as CloudFailure { return ["serviceError": error.message] }
    catch { return ["serviceError": "无法处理模型服务请求。"] }
  }
}

#if !CLOUD_OFFLINE_TEST
// Keep the saved secret on the far side of the pipe. Only an explicit local
// settings action can send the separate authorization frame.
private final class SavedOpenAI {
  static let executable = URL(fileURLWithPath: CommandLine.arguments[0])
    .standardizedFileURL.deletingLastPathComponent().appendingPathComponent("YunXiOpenAI")
  private let process = Process(), incoming = Pipe(), outgoing = Pipe()

  init() throws {
    process.executableURL = Self.executable
    process.arguments = ["--session"]
    process.standardInput = incoming
    process.standardOutput = outgoing
    process.standardError = FileHandle.nullDevice
    try process.run()
  }
  deinit {
    try? incoming.fileHandleForWriting.close()
    if process.isRunning { process.terminate() }
  }
  func exchange(_ data: Data) throws -> Object {
    guard process.isRunning else { throw CloudFailure("密钥连接器已退出，请重启工作台。") }
    try incoming.fileHandleForWriting.write(contentsOf: data + Data([10]))
    var received = Data()
    while received.last != 10 {
      let part = outgoing.fileHandleForReading.availableData
      guard !part.isEmpty, received.count + part.count < 510000 else {
        throw CloudFailure("无法读取密钥连接器的响应，请重启工作台。")
      }
      received.append(part)
    }
    guard let reply = try JSONSerialization.jsonObject(with: received) as? Object else {
      throw CloudFailure("密钥连接器返回异常。")
    }
    return reply
  }
  func send(_ request: URLRequest) throws -> (Data, URLResponse) {
    guard let url = request.url, url.absoluteString == "https://api.openai.com/v1/responses",
      let data = request.httpBody else { throw CloudFailure("未配置此服务的密钥。") }
    let reply = try exchange(data)
    if reply["blocked"] as? Bool == true {
      throw CloudFailure("钥匙串尚未授权。请到模型设置点「授权已存密钥」，或手动填写 OpenAI API 密钥。")
    }
    if let failure = reply["failure"] as? String {
      if failure == "timeout" { throw URLError(.timedOut) }
      if failure == "network" { throw URLError(.cannotConnectToHost) }
      throw CloudFailure("模型服务回复格式异常。")
    }
    let headers = (reply["wait"] as? String).map { ["Retry-After": $0] }
    guard let status = reply["status"] as? Int, let body = reply["body"] as? Object,
      let http = HTTPURLResponse(url: url, statusCode: status, httpVersion: nil, headerFields: headers)
    else { throw CloudFailure("模型服务回复格式异常。") }
    return (try JSONSerialization.data(withJSONObject: body), http)
  }
}

@main enum Cloud {
  static func main() async throws {
    let mode = CommandLine.arguments.dropFirst().first
    if let mode, ["--available", "--enroll", "--check"].contains(mode) {
      let helper = Process()
      helper.executableURL = SavedOpenAI.executable
      helper.arguments = [mode]
      try helper.run()
      helper.waitUntilExit()
      exit(helper.terminationStatus)
    } else {
      var stored: SavedOpenAI?
      func saved() throws -> SavedOpenAI {
        if let stored { return stored }
        let created = try SavedOpenAI()
        stored = created
        return created
      }
      let config = URLSessionConfiguration.ephemeral
      config.httpShouldSetCookies = false
      config.urlCache = nil
      config.timeoutIntervalForResource = 60
      let session = URLSession(configuration: config, delegate: NoRedirect(), delegateQueue: nil)
      defer { session.finishTasksAndInvalidate() }
      let connector = CloudConnector(send: { request in
        if request.value(forHTTPHeaderField: "Authorization") == nil {
          return try saved().send(request)
        }
        return try await session.data(for: request)
      })
      if mode == "--session" {
        while let line = readLine() {
          if line == #"{"authorize":true}"# {
            let data = try? saved().exchange(Data(line.utf8))
            try emit(["authorized": data?["authorized"] as? Bool == true])
          } else {
            try emit(await connector.sessionReply(Data(line.utf8)))
          }
        }
      } else {
        do {
          try emit(await connector.complete(FileHandle.standardInput.readDataToEndOfFile()))
        } catch let error as CloudFailure {
          fail(error.message)
        } catch {
          fail("无法处理模型服务请求。")
        }
      }
    }
  }

  private static func emit(_ value: Object) throws {
    let bytes = try JSONSerialization.data(withJSONObject: value)
    FileHandle.standardOutput.write(bytes + Data([10]))
  }
}
#endif
