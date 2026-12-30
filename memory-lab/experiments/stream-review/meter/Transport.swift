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

final class StoredSession: @unchecked Sendable {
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

  // Read-only after the one interactive load, before workers start.
  func mayEmit(_ text:String)->Bool {
    guard let key=saved else {return false}
    return !text.contains(key)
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
  static let mutex=NSLock()
  static func emit(_ obj:Object) {
    guard let data=try? JSONSerialization.data(withJSONObject:obj,options:.withoutEscapingSlashes) else {return}
    mutex.lock();defer {mutex.unlock()}
    FileHandle.standardOutput.write(data+Data([10]))
  }
  static func run(_ input:Object,_ stream:Bool,_ id:String,_ conn:URLSession,_ vault:StoredSession) async {
    let metric=Clocked()
    var more:Object=[:]
    var result=await vault.handle(input) { req in
      var request=req
      if stream {
        var data=input;data["stream"]=true
        request.httpBody=try JSONSerialization.data(withJSONObject:data)
        request.setValue("text/event-stream", forHTTPHeaderField:"Accept")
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
      var content=""
      var count=0
      for try await line in bytes.lines {
        if !line.hasPrefix("data:") {continue}
        let data=line.dropFirst(5).drop(while:{$0==" "})
        if data=="[DONE]" {break}
        guard data.utf8.count<500000,let event=try JSONSerialization.jsonObject(with:Data(data.utf8)) as? Object,
          let kind=event["type"] as? String else {throw URLError(.cannotParseResponse)}
        if kind=="response.output_text.delta", let delta=event["delta"] as? String, !delta.isEmpty {
          let at=tick()
          if count==0 {more["first_delta"]=at-start}
          content+=delta
          guard content.utf8.count<=24000, vault.mayEmit(content),final==nil else {throw URLError(.cannotParseResponse)}
          count+=1
          emit(["id":id,"event":"delta","at":at,"seq":count,"delta":delta])
        }
        if kind=="response.completed",let obj=event["response"] as? Object {
          more["completed_at"]=tick()
          guard obj["status"] as? String=="completed",count>0 else {throw URLError(.cannotParseResponse)}
          final=try JSONSerialization.data(withJSONObject:obj)
          break
        }
        if ["response.incomplete","response.failed","error","response.refusal.delta"].contains(kind) {
          throw URLError(.cannotParseResponse)
        }
      }
      more["body"]=tick()-start;more["fragments"]=count
      guard let data=final else {throw URLError(.cannotParseResponse)}
      return (data,response)
    }
    result["timing"]=metric.timing().merging(more){_,b in b}
    result["event"]="end";result["id"]=id
    emit(result)
  }
  static func main() {
    guard CommandLine.arguments.dropFirst().first=="--stream" else {return}
    let vault=StoredSession {lookup(interactive:$0)}
    guard vault.obtain(interactive:true) else {emit(["ready":false]);return}
    let pending=DispatchGroup()
    let sessions=(0..<11).map{ _ in session() }
    let permits=(0..<11).map{_ in DispatchSemaphore(value:1)}
    emit(["ready":true,"at":tick()])
    while let line=readLine() {
      guard let args=try? JSONSerialization.jsonObject(with:Data(line.utf8)) as? Object,
        let id=args["id"] as? String, id.range(of:"^[a-zA-Z0-9_-]{1,80}$",options:.regularExpression) != nil,
        let lane=args["lane"] as? Int, sessions.indices.contains(lane),
        let input=args["request"] as? Object, input["model"] as? String=="gpt-6.2-sol",
        input["authorize"]==nil, input["max_output_tokens"] as? Int==720,
        let stream=args["stream"] as? Bool
      else {emit(["event":"error","failure":"invalid"]);continue}
      pending.enter()
      let ticket=permits[lane]
      ticket.wait()
      let conn=sessions[lane]
      Task.detached {
        defer {ticket.signal();pending.leave()}
        await run(input,stream,id,conn,vault)
      }
    }
    pending.wait()
    sessions.forEach{$0.finishTasksAndInvalidate()}
  }
}
