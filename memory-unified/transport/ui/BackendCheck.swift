import Foundation

enum CheckError: Error {
    case timeout, unexpectedReply
}

@main
struct BackendCheck {
    static func main() throws {
        let fixture = URL(fileURLWithPath: CommandLine.arguments[1])
        let backend = try Backend(
            executable: Backend.tool("python3"),
            arguments: ["-B", fixture.path],
            cwd: fixture.deletingLastPathComponent()
        )
        defer { backend.stop() }
        guard Provider.offline.book != Provider.openai.book,
              Provider.offline.book.hasPrefix("try_"), Provider.openai.book.hasPrefix("try_")
        else { throw CheckError.unexpectedReply }

        let chat = try wait(backend, .chat("虚构茶杯"))
        guard chat.ok, chat.reply == "请确认记忆", chat.ms == 123.4, chat.calls == 0,
              chat.route == "direct", let pending = chat.pending,
              pending.action == "add", pending.before == "", pending.after == "虚构茶杯"
        else { throw CheckError.unexpectedReply }

        let wrong = try wait(backend, .decide(.approve, token: "wrong"))
        guard !wrong.ok, wrong.error == "unknown request" else { throw CheckError.unexpectedReply }
        let deny = try wait(backend, .decide(.deny, token: pending.token))
        guard deny.ok, deny.reply == "deny", deny.pending == nil else { throw CheckError.unexpectedReply }

        let next = try wait(backend, .chat("虚构茶杯"))
        guard let approvedToken = next.pending?.token else { throw CheckError.unexpectedReply }
        let approve = try wait(backend, .decide(.approve, token: approvedToken))
        guard approve.ok, approve.reply == "approve", approve.pending == nil else { throw CheckError.unexpectedReply }

        print("Swift JSON-lines fake backend checks passed")
    }

    private static func wait(_ backend: Backend, _ request: Request) throws -> Reply {
        var result: Result<Reply, Error>?
        backend.send(request) { result = $0 }
        let deadline = Date().addingTimeInterval(3)
        while result == nil && Date() < deadline {
            RunLoop.current.run(until: Date().addingTimeInterval(0.01))
        }
        guard let result else { throw CheckError.timeout }
        return try result.get()
    }
}
