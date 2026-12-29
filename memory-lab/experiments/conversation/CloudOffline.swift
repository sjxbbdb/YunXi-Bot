import Foundation

private let fixtureKey = "offline-fixture-credential"
private let url = URL(string: "https://fixture.invalid")!

private func response(_ code: Int, headers: [String: String]? = nil) -> HTTPURLResponse {
  HTTPURLResponse(url: url, statusCode: code, httpVersion: "HTTP/1.1", headerFields: headers)!
}

private func input(provider: String, model: String, effort: String? = nil) throws -> Data {
  var request = [
    "provider": provider, "model": model, "instructions": "fixture", "input": "fixture",
    "key": provider == "deepseek" ? fixtureKey : "",
  ]
  request["effort"] = effort
  return try JSONSerialization.data(withJSONObject: request)
}

@main enum Offline {
  static func main() async throws {
    var requests: [URLRequest] = []
    var nextFailure: Int?
    let connector = CloudConnector(send: { request in
      requests.append(request)
      if nextFailure == 429 {
        let body = try JSONSerialization.data(withJSONObject: [
          "error": ["code": "project_spend_limit_exceeded", "type": "insufficient_quota",
                    "message": "private \(fixtureKey)"],
        ])
        return (body, response(429, headers: ["Retry-After": "30"]))
      }
      if nextFailure == -1 { throw URLError(.notConnectedToInternet) }
      if nextFailure == -2 { throw URLError(.timedOut) }
      let json = """
        {"status":"completed","model":"fixture","usage":{"input_tokens":8,"output_tokens":2},
         "output":[{"type":"message","content":[{"type":"output_text","text":"{}"}]}],
         "choices":[{"finish_reason":"stop","message":{"content":"{}","reasoning_content":"private"}}]}
        """
      return (Data(json.utf8), response(200))
    })
    func fixture(_ provider: String, _ model: String, _ effort: String?) async throws -> Object {
      let output = try await connector.complete(input(provider: provider, model: model, effort: effort))
      precondition(output["answer"] is Object && output["model"] as? String == "fixture")
      let request = requests.last!
      precondition(request.httpMethod == "POST")
      // Saved OpenAI requests reach the dedicated transport without a secret.
      let expected = provider == "openai" ? nil : "Bearer " + fixtureKey
      precondition(request.value(forHTTPHeaderField: "Authorization") == expected)
      precondition(request.url?.absoluteString == (provider == "openai"
        ? "https://api.openai.com/v1/responses" : "https://api.deepseek.com/chat/completions"))
      precondition(!String(decoding: request.httpBody!, as: UTF8.self).contains(fixtureKey))
      return try JSONSerialization.jsonObject(with: request.httpBody!) as! Object
    }
    let openAI = "gpt-6.2-sol"
    let deepSeek = "deepseek-flash"
    for effort in [nil, "default"] {
      let body = try await fixture("openai", openAI, effort)
      precondition(body["reasoning"] == nil && body["max_output_tokens"] as? Int == 1400)
    }
    for effort in ["low", "medium", "high", "xhigh", "max"] {
      let body = try await fixture("openai", openAI, effort)
      precondition((body["reasoning"] as? [String: String])?["effort"] == effort)
      precondition(body["max_output_tokens"] as! Int > 1400)
    }
    for effort in [nil, "default", "disabled"] {
      let body = try await fixture("deepseek", deepSeek, effort)
      precondition((body["thinking"] as? [String: String])?["type"] == "disabled")
      precondition(body["reasoning_effort"] == nil && body["max_tokens"] as? Int == 1400)
    }
    for effort in ["low", "high", "max"] {
      let body = try await fixture("deepseek", deepSeek, effort)
      precondition((body["thinking"] as? [String: String])?["type"] == "enabled")
      precondition(body["reasoning_effort"] as? String == effort)
      precondition(body["max_tokens"] as! Int > 1400)
    }
    let count = requests.count
    for payload in [
      try input(provider: "deepseek", model: deepSeek, effort: "xhigh"),
      try input(provider: "openai", model: "model with spaces"),
      try input(provider: "openai", model: "unknown-model", effort: "high"),
    ] {
      let rejected = await connector.sessionReply(payload)
      precondition(rejected["serviceError"] is String)
    }
    precondition(requests.count == count)

    let payload = try input(provider: "openai", model: openAI, effort: "high")
    for failure in [429, -1, -2] {
      nextFailure = failure
      let prior = requests.count
      let error = await connector.sessionReply(payload)
      let message = error["serviceError"] as? String ?? ""
      precondition(!message.isEmpty && !message.contains(fixtureKey))
      if failure == 429 {
        precondition(message.contains("HTTP 429 · project_spend_limit_exceeded"))
        precondition(message.contains("Project spend limit reached") && message.contains("Retry-After"))
        precondition(message.contains("等待 30 秒"))
      }
      precondition(requests.count == prior + 1)
    }
    nextFailure = nil
    _ = try await fixture("openai", openAI, "high")
    var manual = try JSONSerialization.jsonObject(with: payload) as! [String: String]
    manual["key"] = fixtureKey
    _ = try await connector.complete(JSONSerialization.data(withJSONObject: manual))
    precondition(requests.last?.value(forHTTPHeaderField: "Authorization") == "Bearer " + fixtureKey)
    precondition(!String(decoding: requests.last!.httpBody!, as: UTF8.self).contains(fixtureKey))
    let knownTypes = [
      "credit_balance_exhausted", "organization_spend_limit_exceeded", "project_spend_limit_exceeded",
      "api_key_spend_limit_exceeded", "organization_usage_limit_exceeded", "slow_down",
      "rate_limit_exceeded", "insufficient_quota",
    ]
    for type in knownTypes {
      let failure = serviceFailure(response(429), result: ["error": ["code": type]])
      precondition(failure.contains(type) && failure.contains(" / "))
    }
    let now = Date(timeIntervalSince1970: 1_784_809_800)
    let formatter = DateFormatter()
    formatter.locale = Locale(identifier: "en_US_POSIX")
    formatter.timeZone = TimeZone(secondsFromGMT: 0)
    formatter.dateFormat = "EEE, dd MMM yyyy HH:mm:ss 'GMT'"
    let retryDate = formatter.string(from: now.addingTimeInterval(45))
    let dateFailure = serviceFailure(response(429, headers: ["Retry-After": retryDate]), result: [:], now: now)
    precondition(dateFailure.contains("等待 45 秒"))
    let unknown = serviceFailure(response(429, headers: ["Retry-After": fixtureKey]),
      result: ["error": ["code": fixtureKey, "type": "insufficient_quota", "message": fixtureKey]])
    precondition(unknown.contains("insufficient_quota") && !unknown.contains(fixtureKey))
    print("离线核验通过：两服务的实际请求序列化、429 白名单与 Retry-After、限流与网络异常后同会话恢复。")
  }
}
