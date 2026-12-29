// Fixture runner. Only new, empty acceptance directories. No production database override.
import Foundation

@main struct Lab {
  static func main() throws {
    let args = CommandLine.arguments
    let home = URL(fileURLWithPath: args[0]).standardizedFileURL.deletingLastPathComponent()
    let repo = home.deletingLastPathComponent().deletingLastPathComponent()
      .deletingLastPathComponent()
    let root = repo.appendingPathComponent("data/acceptance").resolvingSymlinksInPath().path + "/"
    guard args.count == 3, args[1] == "--lab" else { exit(2) }
    let folder = URL(fileURLWithPath: args[2]).standardizedFileURL.resolvingSymlinksInPath()
    guard folder.path.hasPrefix(root),
      try FileManager.default.contentsOfDirectory(atPath: folder.path).isEmpty
    else { exit(2) }
    let manager = try Manager(home: home, data: folder, lab: true)
    while let line = readLine() {
      let fields = (try? JSONSerialization.jsonObject(with: Data(line.utf8))) as? Fields ?? [:]
      let output = try json(manager.handle(fields))
      FileHandle.standardOutput.write(Data((output + "\n").utf8))
    }
  }
}
