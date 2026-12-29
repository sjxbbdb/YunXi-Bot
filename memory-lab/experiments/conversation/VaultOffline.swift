import Foundation

@main enum VaultOffline {
  static func main() async throws {
    let fixture = "offline-vault-credential"
    let body: Object = [
      "model": "fixture", "input": "test", "instructions": "fixture", "store": false,
      "max_output_tokens": 1400, "text": ["format": ["type": "json_object"]],
    ]
    var reads: [Bool] = []
    var sent = 0
    var grant = false
    let vault = StoredSession { interactive in
      reads.append(interactive)
      return interactive && grant ? Data(fixture.utf8) : nil
    }
    var nextStatus = 200
    func send(_ request: URLRequest) async throws -> (Data, URLResponse) {
      sent += 1
      precondition(request.httpMethod == "POST")
      precondition(request.url?.absoluteString == "https://api.openai.com/v1/responses")
      precondition(request.value(forHTTPHeaderField: "Authorization") == "Bearer " + fixture)
      precondition(!String(decoding: request.httpBody!, as: UTF8.self).contains(fixture))
      if nextStatus == -1 { throw URLError(.notConnectedToInternet) }
      if nextStatus == -2 { throw URLError(.timedOut) }
      let result: Object = [
        "status": "completed", "model": "fixture", "input": fixture,
        "error": ["code": "rate_limit_exceeded", "message": fixture],
      ]
      return (try JSONSerialization.data(withJSONObject: result),
        HTTPURLResponse(url: request.url!, statusCode: nextStatus, httpVersion: nil,
                        headerFields: ["Retry-After": "30"])!)
    }
    for extra in [["url":"https://fixture.invalid"], ["key": "fake"], ["authorize":"yes"]] {
      let invalid = await vault.handle(body.merging(extra) { _, new in new }, send: send)
      precondition(invalid["failure"] as? String == "format")
    }
    precondition(reads.isEmpty && sent == 0)
    for _ in 0..<3 {
      let reply = await vault.handle(body, send: send)
      precondition(reply["blocked"] as? Bool == true)
    }
    precondition(reads == [false] && sent == 0)
    let denied = await vault.handle(["authorize": true], send: send)
    precondition(denied["authorized"] as? Bool == false)
    _ = await vault.handle(body, send: send)
    precondition(reads == [false, true] && sent == 0)
    grant = true
    let auth = await vault.handle(["authorize": true], send: send)
    precondition(auth["authorized"] as? Bool == true)
    for status in [200,429,-1,-2,200] {
      nextStatus = status
      let reply = await vault.handle(body, send: send)
      precondition(!String(describing: reply).contains(fixture))
      if status == 429 { precondition(reply["wait"] as? String == "30") }
      if status > 0 { precondition(reply["status"] as? Int == status) }
      else { precondition(reply["failure"] as? String == (status == -2 ? "timeout" : "network")) }
    }
    precondition(sent == 5 && reads == [false, true, true])
    // An already authorized client reads once, including across service errors.
    var keyReads = 0
    let trusted = StoredSession { interactive in
      precondition(!interactive)
      keyReads += 1
      return Data(fixture.utf8)
    }
    for status in [200, 429, -1, -2, 200] {
      nextStatus = status
      let result = await trusted.handle(body, send: send)
      precondition(result["blocked"] == nil && keyReads == 1)
    }
    precondition(sent == 10)
  }
}
