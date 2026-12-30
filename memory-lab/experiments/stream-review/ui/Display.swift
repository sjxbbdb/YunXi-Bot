import AppKit
import QuartzCore

private struct Command: Decodable {
    let op: String
    let lane: Int?
    let id: String?
    let text: String?
}

private struct Lane {
    let id: String
    let prompt: String
    var reply = ""
    var emittedFirst = false
    var committed = false
    var revision = 0
}

private func timestamp() -> Double {
    Double(DispatchTime.now().uptimeNanoseconds) / 1_000_000
}

private func emit(_ event: String, id: String? = nil, ms: Double? = nil) {
    var payload: [String: Any] = ["event": event]
    payload["id"] = id
    payload["ms"] = ms
    guard var data = try? JSONSerialization.data(withJSONObject: payload) else { return }
    data.append(0x0A)
    FileHandle.standardOutput.write(data)
}

private final class StreamView: NSView {
    var lanes = Array<Lane?>(repeating: nil, count: 11)
    var drawn = Array<Int?>(repeating: nil, count: 11)
    var drawnText = Array<Int?>(repeating: nil, count: 11)
    override var isFlipped: Bool { true }

    private var rowHeight: CGFloat { (bounds.height - 78) / CGFloat(lanes.count) }

    func row(_ index: Int) -> NSRect {
        NSRect(x: 0, y: 78 + CGFloat(index) * rowHeight, width: bounds.width, height: rowHeight)
    }

    private func label(_ value: String, in rect: NSRect, font: NSFont, color: NSColor, lines: Int) -> Bool {
        guard rect.width > 0, rect.height > 0, !value.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            return false
        }
        let storage = NSTextStorage(string: value, attributes: [.font: font, .foregroundColor: color])
        let layout = NSLayoutManager()
        let container = NSTextContainer(containerSize: rect.size)
        container.lineFragmentPadding = 0
        container.maximumNumberOfLines = lines
        container.lineBreakMode = .byTruncatingTail
        layout.addTextContainer(container)
        storage.addLayoutManager(layout)
        let glyphs = layout.glyphRange(for: container)
        guard glyphs.length > 0 else { return false }
        layout.drawGlyphs(forGlyphRange: glyphs, at: rect.origin)
        return true
    }

    override func draw(_ dirtyRect: NSRect) {
        NSColor.windowBackgroundColor.setFill()
        dirtyRect.fill()
        let promptX: CGFloat = 46
        let replyX = max(229, floor(bounds.width * 0.32))
        if dirtyRect.minY < 78 {
            _ = label("云熙隔离流式测试", in: NSRect(x: 18, y: 11, width: bounds.width - 36, height: 28),
                      font: .boldSystemFont(ofSize: 20), color: .labelColor, lines: 1)
            _ = label("以下内容均为模拟样本", in: NSRect(x: 18, y: 39, width: bounds.width - 36, height: 17),
                      font: .systemFont(ofSize: 12), color: .secondaryLabelColor, lines: 1)
            _ = label("用户", in: NSRect(x: promptX, y: 60, width: 60, height: 16),
                      font: .boldSystemFont(ofSize: 12), color: .secondaryLabelColor, lines: 1)
            _ = label("云熙回复", in: NSRect(x: replyX, y: 60, width: 100, height: 16),
                      font: .boldSystemFont(ofSize: 12), color: .secondaryLabelColor, lines: 1)
        }
        for index in lanes.indices {
            let frame = row(index)
            guard frame.intersects(dirtyRect) else { continue }
            NSColor.separatorColor.setFill()
            NSRect(x: 16, y: frame.minY, width: frame.width - 32, height: 1).fill()
            let textY = frame.minY + 4
            let lineCount = max(1, min(3, Int((frame.height - 7) / 14)))
            let font = NSFont.systemFont(ofSize: 11)
            _ = label(String(index + 1), in: NSRect(x: 18, y: textY, width: 24, height: 16),
                      font: .monospacedDigitSystemFont(ofSize: 11, weight: .medium),
                      color: .secondaryLabelColor, lines: 1)
            drawn[index] = nil
            drawnText[index] = nil
            guard let lane = lanes[index] else { continue }
            _ = label(lane.prompt, in: NSRect(x: promptX, y: textY, width: replyX - promptX - 16, height: frame.height - 7),
                      font: font, color: .secondaryLabelColor, lines: lineCount)
            let textWasDrawn = label(lane.reply,
                                     in: NSRect(x: replyX, y: textY, width: frame.width - replyX - 18, height: frame.height - 7),
                                     font: font, color: .labelColor, lines: lineCount)
            drawn[index] = lane.revision
            if textWasDrawn { drawnText[index] = lane.revision }
        }
    }
}

private final class DisplayController {
    let panel: NSPanel
    let view: StreamView
    private var revision = 0

    init() {
        let screen = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 900, height: 675)
        let width = min(screen.width - 28, 980)
        let height = min(screen.height - 48, 647)
        let frame = NSRect(x: screen.midX - width / 2, y: screen.midY - height / 2, width: width, height: height)
        panel = NSPanel(contentRect: frame, styleMask: [.titled, .nonactivatingPanel], backing: .buffered, defer: false)
        panel.title = "云熙 · 隔离流式测试"
        panel.hidesOnDeactivate = false
        panel.isReleasedWhenClosed = false
        panel.animationBehavior = .none
        view = StreamView(frame: NSRect(origin: .zero, size: frame.size))
        panel.contentView = view
        panel.orderFrontRegardless()
        panel.displayIfNeeded()
        CATransaction.flush()
    }

    func process(_ command: Command) {
        if command.op == "quit" {
            NSApplication.shared.terminate(nil)
            return
        }
        guard let index = command.lane, view.lanes.indices.contains(index),
              let id = command.id, !id.isEmpty else { return }

        switch command.op {
        case "send":
            let sent = timestamp()
            view.lanes[index] = Lane(id: id, prompt: command.text ?? "")
            view.setNeedsDisplay(view.row(index))
            emit("sent", id: id, ms: sent)
        case "cancel":
            guard view.lanes[index]?.id == id else { return }
            view.lanes[index] = nil
            view.setNeedsDisplay(view.row(index))
            emit("cancelled", id: id, ms: timestamp())
        case "partial", "commit":
            guard var lane = view.lanes[index], lane.id == id, !lane.committed else { return }
            lane.reply = command.text ?? lane.reply
            lane.committed = command.op == "commit"
            revision += 1
            lane.revision = revision
            view.lanes[index] = lane
            view.setNeedsDisplay(view.row(index))

            let wantsFirst = !lane.emittedFirst && !lane.reply.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            guard wantsFirst || lane.committed else { return }
            panel.displayIfNeeded()
            if panel.isVisible && view.drawn[index] != lane.revision {
                view.display(view.row(index))
            }
            CATransaction.flush()
            guard panel.isVisible, view.drawn[index] == lane.revision else { return }
            let displayed = timestamp()
            if wantsFirst && view.drawnText[index] == lane.revision {
                lane.emittedFirst = true
                view.lanes[index] = lane
                emit("first", id: id, ms: displayed)
            }
            if lane.committed {
                emit("complete", id: id, ms: displayed)
            }
        default:
            break
        }
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
private let controller = DisplayController()
emit("ready")
DispatchQueue.global(qos: .userInitiated).async {
    let decoder = JSONDecoder()
    while let line = readLine() {
        guard let command = try? decoder.decode(Command.self, from: Data(line.utf8)) else { continue }
        DispatchQueue.main.async { controller.process(command) }
        if command.op == "quit" { return }
    }
    DispatchQueue.main.async { NSApplication.shared.terminate(nil) }
}
app.run()
