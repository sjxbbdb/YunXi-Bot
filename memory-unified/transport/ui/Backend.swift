import Darwin
import Foundation

enum Provider: String {
    case offline, openai

    var title: String {
        switch self {
        case .offline: return "离线演示"
        case .openai: return "OpenAI 直连"
        }
    }

    var book: String { "try_memory_unified_ui_" + rawValue }
}

struct Request: Encodable {
    let op: String
    let text: String?
    let token: String?
    let session = "ui"

    static func chat(_ text: String) -> Request {
        Request(op: "chat", text: text, token: nil)
    }

    static func decide(_ action: Decision, token: String) -> Request {
        Request(op: action.rawValue, text: nil, token: token)
    }
}

enum Decision: String {
    case approve, deny
}

struct Pending: Decodable {
    let token: String
    let action: String
    let before: String?
    let after: String?
}

struct Reply: Decodable {
    let ok: Bool
    let reply: String?
    let pending: Pending?
    let ms: Double?
    let calls: Int?
    let route: String?
    let error: String?
}

enum BackendError: Error {
    case stopped, invalidFrame
}

final class Backend {
    static func tool(_ name: String) throws -> URL {
        for base in ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"] {
            let url = URL(fileURLWithPath: base).appendingPathComponent(name)
            if FileManager.default.isExecutableFile(atPath: url.path) { return url }
        }
        throw BackendError.stopped
    }

    private let process = Process()
    private let requestPipe = Pipe()
    private let responsePipe = Pipe()
    private let queue = DispatchQueue(label: "yunxi.memory-lab.chat")
    private var buffered = Data()

    init(executable: URL, arguments: [String], cwd: URL) throws {
        guard fcntl(requestPipe.fileHandleForWriting.fileDescriptor, F_SETNOSIGPIPE, 1) == 0 else {
            throw BackendError.stopped
        }
        process.executableURL = executable
        process.arguments = arguments
        process.currentDirectoryURL = cwd
        process.standardInput = requestPipe
        process.standardOutput = responsePipe
        process.standardError = FileHandle.nullDevice
        let environment = ProcessInfo.processInfo.environment
        process.environment = environment.filter { ["HOME", "USER", "TMPDIR", "LANG"].contains($0.key) }
        try process.run()
    }

    convenience init(server: URL, provider: Provider) throws {
        try self.init(
            executable: Backend.tool("node"),
            arguments: [server.path, provider.book, provider.rawValue],
            cwd: server.deletingLastPathComponent()
        )
    }

    func send(_ request: Request, completion: @escaping (Result<Reply, Error>) -> Void) {
        queue.async {
            let result = Result { try self.exchange(request) }
            DispatchQueue.main.async { completion(result) }
        }
    }

    func stop() {
        if process.isRunning { process.terminate() }
    }

    deinit { stop() }

    private func exchange(_ request: Request) throws -> Reply {
        guard process.isRunning else { throw BackendError.stopped }
        let encoded = try JSONEncoder().encode(request)
        try requestPipe.fileHandleForWriting.write(contentsOf: encoded + Data([10]))

        while buffered.firstIndex(of: 10) == nil {
            let part = responsePipe.fileHandleForReading.availableData
            guard !part.isEmpty else { throw BackendError.stopped }
            buffered.append(part)
            guard buffered.count <= 262144 else { throw BackendError.invalidFrame }
        }
        guard let end = buffered.firstIndex(of: 10) else { throw BackendError.invalidFrame }
        let frame = Data(buffered[..<end])
        buffered.removeSubrange(...end)
        return try JSONDecoder().decode(Reply.self, from: frame)
    }
}
