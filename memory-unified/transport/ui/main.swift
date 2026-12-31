import AppKit

final class ChatWindow: NSObject, NSApplicationDelegate, NSWindowDelegate {
    private let server: URL
    private let window = NSWindow(
        contentRect: NSRect(x: 0, y: 0, width: 640, height: 560),
        styleMask: [.titled, .closable, .resizable, .miniaturizable],
        backing: .buffered, defer: false
    )
    private let mode = NSPopUpButton()
    private let privacy = NSTextField(wrappingLabelWithString: "")
    private let transcript = NSTextView.scrollableTextView()
    private let status = NSTextField(labelWithString: "")
    private let composer = NSTextField()
    private let send = NSButton(title: "发送", target: nil, action: nil)
    private let preview = NSTextView.scrollableTextView()
    private let approve = NSButton(title: "确认写入", target: nil, action: nil)
    private let deny = NSButton(title: "拒绝", target: nil, action: nil)
    private var approvalPanel: NSStackView!
    private var backend: Backend?
    private var provider = Provider.offline
    private var pending: Pending?
    private var busy = false

    init(server: URL) { self.server = server }

    func applicationDidFinishLaunching(_ notification: Notification) {
        window.delegate = self
        window.title = "云熙 · 记忆整合实验"
        window.minSize = NSSize(width: 480, height: 480)
        configureLayout()
        activate(.offline)
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApplication.shared.activate(ignoringOtherApps: true)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func windowWillClose(_ notification: Notification) { backend?.stop() }

    func applicationWillTerminate(_ notification: Notification) { backend?.stop() }

    private func configureLayout() {
        mode.addItems(withTitles: [Provider.offline.title, Provider.openai.title])
        mode.target = self
        mode.action = #selector(changeProvider)
        let selector = row([NSTextField(labelWithString: "模型"), mode])

        privacy.textColor = .secondaryLabelColor
        privacy.font = .systemFont(ofSize: 12)
        status.textColor = .secondaryLabelColor
        status.font = .systemFont(ofSize: 12)
        status.lineBreakMode = .byTruncatingTail

        if let text = transcript.documentView as? NSTextView {
            text.isEditable = false
            text.isRichText = false
            text.textContainerInset = NSSize(width: 12, height: 10)
            text.font = .systemFont(ofSize: 14)
        }
        transcript.borderType = .bezelBorder

        composer.placeholderString = "输入一条虚构消息"
        composer.target = self
        composer.action = #selector(sendChat)
        send.target = self
        send.action = #selector(sendChat)
        let entry = row([composer, send])
        send.setContentHuggingPriority(.required, for: .horizontal)
        send.setContentCompressionResistancePriority(.required, for: .horizontal)

        let title = NSTextField(labelWithString: "待确认的记忆改动")
        title.font = .systemFont(ofSize: 13, weight: .semibold)
        if let text = preview.documentView as? NSTextView {
            text.isEditable = false
            text.isRichText = false
            text.textContainerInset = NSSize(width: 7, height: 5)
            text.font = .systemFont(ofSize: 13)
        }
        preview.borderType = .bezelBorder
        approve.target = self
        approve.action = #selector(approveChange)
        deny.target = self
        deny.action = #selector(denyChange)
        approvalPanel = NSStackView(views: [title, preview, row([deny, approve])])
        approvalPanel.orientation = .vertical
        approvalPanel.alignment = .leading
        approvalPanel.spacing = 6

        let main = NSStackView(views: [selector, privacy, transcript, status, approvalPanel, entry])
        main.orientation = .vertical
        main.alignment = .leading
        main.spacing = 10
        main.translatesAutoresizingMaskIntoConstraints = false
        let surface = NSView()
        surface.addSubview(main)
        window.contentView = surface
        NSLayoutConstraint.activate([
            main.leadingAnchor.constraint(equalTo: surface.leadingAnchor, constant: 20),
            main.trailingAnchor.constraint(equalTo: surface.trailingAnchor, constant: -20),
            main.topAnchor.constraint(equalTo: surface.topAnchor, constant: 18),
            main.bottomAnchor.constraint(equalTo: surface.bottomAnchor, constant: -18),
            privacy.widthAnchor.constraint(equalTo: main.widthAnchor),
            transcript.widthAnchor.constraint(equalTo: main.widthAnchor),
            transcript.heightAnchor.constraint(greaterThanOrEqualToConstant: 130),
            status.widthAnchor.constraint(equalTo: main.widthAnchor),
            approvalPanel.widthAnchor.constraint(equalTo: main.widthAnchor),
            preview.widthAnchor.constraint(equalTo: approvalPanel.widthAnchor),
            preview.heightAnchor.constraint(equalToConstant: 80),
            entry.widthAnchor.constraint(equalTo: main.widthAnchor),
        ])
    }

    private func row(_ views: [NSView]) -> NSStackView {
        let stack = NSStackView(views: views)
        stack.orientation = .horizontal
        stack.alignment = .centerY
        stack.spacing = 8
        return stack
    }

    private func activate(_ selection: Provider) {
        backend?.stop()
        backend = nil
        provider = selection
        pending = nil
        composer.stringValue = ""
        (transcript.documentView as? NSTextView)?.string = ""
        mode.selectItem(withTitle: selection.title)
        privacy.stringValue = selection == .offline
            ? "模拟库 · 离线规则演示 · 任务仅使用示例库存，未连接日常数据。"
            : "模拟库 · 对话和候选记忆会发给 OpenAI，任务仅使用示例库存。"
        do {
            backend = try Backend(server: server, provider: selection)
            status.stringValue = "可以试试「记住，我的露营灯放在玄关的红箱子里。」"
        } catch {
            status.stringValue = "无法启动隔离实验，请检查 Node 和 Python。"
        }
        updateControls()
        window.makeFirstResponder(composer)
    }

    @objc private func changeProvider() {
        let next: Provider = mode.indexOfSelectedItem == 0 ? .offline : .openai
        mode.selectItem(withTitle: provider.title)
        guard next != provider, pending == nil, !busy else { return }
        let alert = NSAlert()
        alert.messageText = "切换到\(next.title)？"
        let scope = "切换会清空本窗口的对话和输入。两种模式使用各自的实验记忆库。"
        alert.informativeText = next == .openai
            ? "你的消息和必要的候选记忆会发送给 OpenAI。请只用虚构资料。\n\n" + scope
            : scope
        alert.addButton(withTitle: next == .openai ? "同意并切换" : "切换")
        alert.addButton(withTitle: "取消")
        if alert.runModal() == .alertFirstButtonReturn { activate(next) }
    }

    @objc private func sendChat() {
        let text = composer.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
        guard backend != nil, pending == nil, !busy, !text.isEmpty else { return }
        composer.stringValue = ""
        append("你", message: text)
        request(.chat(text))
    }

    @objc private func approveChange() { decide(.approve) }

    @objc private func denyChange() { decide(.deny) }

    private func decide(_ choice: Decision) {
        guard let pending, !busy else { return }
        request(.decide(choice, token: pending.token))
    }

    private func request(_ request: Request) {
        guard let backend else { return }
        busy = true
        status.stringValue = "等候实验后端回复…"
        updateControls()
        backend.send(request) { [weak self] result in
            self?.receive(result, for: request)
        }
    }

    private func receive(_ result: Result<Reply, Error>, for request: Request) {
        busy = false
        switch result {
        case .failure:
            backend?.stop()
            backend = nil
            status.stringValue = "连接已中断。请重新打开窗口查看实验库的状态。"
        case .success(let response) where !response.ok:
            if request.op != "chat" { pending = nil }
            status.stringValue = response.error ?? "后端拒绝了请求。"
        case .success(let response):
            if let reply = response.reply, !reply.isEmpty { append("云熙", message: reply) }
            pending = response.pending
            status.stringValue = timing(response, op: request.op)
        }
        updateControls()
        if composer.isEnabled { window.makeFirstResponder(composer) }
    }

    private func timing(_ response: Reply, op: String) -> String {
        var fields = [String]()
        if op == "approve" { fields.append("改动已确认") }
        if op == "deny" { fields.append("已拒绝改动") }
        if let ms = response.ms, ms.isFinite, ms >= 0 {
            fields.append(ms < 1000 ? String(format: "%.0f 毫秒", ms) : String(format: "%.2f 秒", ms / 1000))
        }
        if let calls = response.calls, calls >= 0 { fields.append("模型调用 \(calls) 次") }
        if let route = response.route {
            let paths = ["plain":"普通聊天", "review":"复核记忆", "direct":"直接引用", "preview":"等待确认", "worker":"模拟只读任务", "summary":"整理摘要", "source":"回查原话", "history":"版本历史", "explicit":"明确查询", "denied":"已取消", "text_only":"仅处理当前文本", "clarify":"需要澄清", "skip":"跳过记忆"]
            if let label = paths[route] { fields.append(label) }
        }
        return fields.joined(separator: " · ")
    }

    private func updateControls() {
        let ready = backend != nil && !busy
        mode.isEnabled = !busy && pending == nil
        composer.isEnabled = ready && pending == nil
        send.isEnabled = composer.isEnabled
        approve.isEnabled = ready && pending != nil
        deny.isEnabled = approve.isEnabled
        approvalPanel.isHidden = pending == nil
        guard let text = preview.documentView as? NSTextView else { return }
        if let pending {
            let kinds = [
                "add": "新增", "revise": "更正", "append": "补充", "mute": "禁提",
                "unmute": "恢复主动提及", "trash": "移入回收站", "restore": "恢复",
                "redact": "撤回整条及历史版本", "expire": "设定期限", "renew": "续期",
            ]
            let label = kinds[pending.action] ?? pending.action
            let before = pending.before.flatMap { $0.isEmpty ? nil : $0 } ?? "（空）"
            let after = pending.after.flatMap { $0.isEmpty ? nil : $0 } ?? "（空）"
            let contents = "\(label)\n之前  \(before)\n之后  \(after)"
            if text.string != contents {
                text.string = contents
                text.scrollRangeToVisible(NSRange(location: 0, length: 0))
            }
        } else {
            text.string = ""
        }
    }

    private func append(_ speaker: String, message: String) {
        guard let text = transcript.documentView as? NSTextView else { return }
        let entry = NSAttributedString(
            string: "\(speaker)\n\(message)\n\n",
            attributes: [.font: NSFont.systemFont(ofSize: 14), .foregroundColor: NSColor.labelColor]
        )
        text.textStorage?.append(entry)
        text.scrollToEndOfDocument(nil)
    }
}

guard CommandLine.arguments.count == 2 else { exit(2) }
let app = NSApplication.shared
let server = URL(fileURLWithPath: CommandLine.arguments[1])
let delegate = ChatWindow(server: server)
app.setActivationPolicy(.regular)
app.delegate = delegate
app.run()
