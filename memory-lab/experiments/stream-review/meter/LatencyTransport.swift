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

final class Clocked: NSObject, URLSessionTaskDelegate, @unchecked Sendable {
  private let guardLock = NSLock()
  private var values: Object = [:]
  func timing() -> Object { guardLock.lock();defer {guardLock.unlock()};return values }
  func urlSession(_ session: URLSession, task: URLSessionTask,
    willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest,
    completionHandler: @escaping @Sendable (URLRequest?) -> Void) { completionHandler(nil) }
  func urlSession(_ session: URLSession,task: URLSessionTask,didFinishCollecting m: URLSessionTaskMetrics) {
    guard let t=m.transactionMetrics.last else {return}
    guardLock.lock();defer {guardLock.unlock()}
    values["reused"]=t.isReusedConnection
    values["transactions"]=m.transactionMetrics.count
    func field(_ k:String,_ s:Date?,_ e:Date?) {
      if let s,let e,e>=s {values[k]=1000*e.timeIntervalSince(s)}
    }
    field("dns",t.domainLookupStartDate,t.domainLookupEndDate)
    field("connect",t.connectStartDate,t.connectEndDate)
    field("tls",t.secureConnectionStartDate,t.secureConnectionEndDate)
    field("server_wait",t.requestEndDate,t.responseStartDate)
    field("download",t.responseStartDate,t.responseEndDate)
  }
}
func tick()->Double { Double(DispatchTime.now().uptimeNanoseconds)/1e6 }
@main enum Measurement {
  static func session()->URLSession {
    let c=URLSessionConfiguration.ephemeral
    c.httpShouldSetCookies=false;c.urlCredentialStorage=nil;c.urlCache=nil
    c.timeoutIntervalForResource=60
    return URLSession(configuration:c,delegate:NoRedirect(),delegateQueue:nil)
  }
  static func emit(_ obj:Object) {
    guard let data=try? JSONSerialization.data(withJSONObject:obj) else {return}
    FileHandle.standardOutput.write(data+Data([10]))
  }
  static func main() async {
    guard CommandLine.arguments.dropFirst().first=="--measure" else {return}
    let vault=StoredSession { lookup(interactive:$0) }
    let auth=tick()
    guard vault.obtain(interactive:true) else {emit(["ready":false]);return}
    emit(["ready":true,"authMS":tick()-auth])
    let persistent=session()
    defer {persistent.invalidateAndCancel()}
    while let line=readLine() {
      guard let args=try? JSONSerialization.jsonObject(with:Data(line.utf8)) as? Object,
        let input=args["request"] as? Object, input["model"] as? String=="gpt-6.2-sol",
        input["authorize"]==nil, let cold=args["cold"] as? Bool,let stream=args["stream"] as? Bool
        else {emit(["failure":"invalid"]);continue}
      let conn=cold ? session():persistent
      defer {if cold {conn.finishTasksAndInvalidate()}}
      let metric=Clocked()
      var more:Object=[:]
      var out=await vault.handle(input) { req in
        var request=req
        if stream {
          var data=input;data["stream"]=true
          request.httpBody=try JSONSerialization.data(withJSONObject:data)
        }
        let start=tick()
        let (bytes,response)=try await conn.bytes(for:request,delegate:metric)
        more["headers"]=tick()-start
        if !stream || (response as? HTTPURLResponse)?.statusCode != 200 {
          var result=Data()
          for try await b in bytes {
            if result.count >= 500000 {throw URLError(.dataLengthExceedsMaximum)}
            result.append(b)
          }
          more["body"]=tick()-start
          return (result,response)
        }
        var final:Data?
        var partial=""
        for try await line in bytes.lines {
          guard line.hasPrefix("data: "),let event=try? JSONSerialization.jsonObject(with:Data(line.dropFirst(6).utf8)) as? Object else {continue}
          if event["type"] as? String=="response.output_text.delta",let s=event["delta"] as? String,!s.isEmpty {
            if more["first_delta"]==nil {more["first_delta"]=tick()-start}
            partial+=s
            if more["first_text"]==nil,let colon=partial.firstIndex(of:":") {
              let suffix=partial[partial.index(after:colon)...].drop(while:{$0==" " || $0=="\""})
              if let c=suffix.first,c != "\\",c != "}" {more["first_text"]=tick()-start}
            }
          }
          if event["type"] as? String=="response.completed",let obj=event["response"] as? Object {
            more["complete"]=tick()-start
            final=try JSONSerialization.data(withJSONObject:obj)
          }
        }
        more["body"]=tick()-start
        guard let data=final else {throw URLError(.cannotParseResponse)}
        return (data,response)
      }
      out["timing"]=metric.timing().merging(more){_,b in b}
      emit(out)
    }
  }
}
