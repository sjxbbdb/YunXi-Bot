import AppKit
import WebKit

@main
final class Workbench: NSObject, NSApplicationDelegate, WKScriptMessageHandlerWithReply,
  WKNavigationDelegate
{
  private var window: NSWindow!
  private var browser: WKWebView!
  private var manager: Manager!
  private var audit: URL?
  private let serial = DispatchQueue(label: "ai.yunxi.memorylab.serial")
  private let bundle = Bundle.main
  static func main() {
    let app = NSApplication.shared
    let delegate = Workbench()
    app.delegate = delegate
    app.setActivationPolicy(.regular)
    withExtendedLifetime(delegate) { app.run() }
  }
  func applicationDidFinishLaunching(_ notification: Notification) {
    do {
      let home = bundle.bundleURL.deletingLastPathComponent()
      let lab = home.deletingLastPathComponent().deletingLastPathComponent()
      let testArgs = CommandLine.arguments
      var data = lab.appendingPathComponent("data")
      if testArgs.count == 3, testArgs[1] == "--check-window" {
        let folder = URL(fileURLWithPath: testArgs[2]).standardizedFileURL.resolvingSymlinksInPath()
        let root = lab.deletingLastPathComponent().appendingPathComponent("data/acceptance")
          .resolvingSymlinksInPath()
        guard folder.path.hasPrefix(root.path + "/"),
          try FileManager.default.contentsOfDirectory(atPath: folder.path).isEmpty
        else { exit(2) }
        audit = folder
        data = folder.appendingPathComponent("books")
      }
      manager = try Manager(home: home, data: data, lab: audit != nil)
      guard let page = bundle.url(forResource: "index", withExtension: "html") else {
        throw Failure("缺少界面文件。")
      }
      let html = try String(contentsOf: page, encoding: .utf8)
      let configuration = WKWebViewConfiguration()
      configuration.websiteDataStore = .nonPersistent()
      configuration.preferences.javaScriptCanOpenWindowsAutomatically = false
      configuration.userContentController.addScriptMessageHandler(
        self, contentWorld: .page, name: "desk")
      browser = WKWebView(frame: .zero, configuration: configuration)
      browser.navigationDelegate = self
      window = NSWindow(
        contentRect: NSRect(x: 0, y: 0, width: 1220, height: 790),
        styleMask: [.titled, .resizable, .closable, .miniaturizable], backing: .buffered,
        defer: false)
      window.title = "记忆工作台"
      window.contentMinSize = NSSize(width: 1010, height: 640)
      window.isReleasedWhenClosed = false
      window.contentView = browser
      window.center()
      if audit == nil { window.setFrameAutosaveName("memory-desk-window") }
      installMenus()
      window.makeKeyAndOrderFront(nil)
      NSApp.activate(ignoringOtherApps: true)
      browser.loadHTMLString(html, baseURL: nil)
    } catch {
      let alert = NSAlert()
      alert.messageText = "工作台启动失败"
      alert.informativeText = (error as? Failure)?.message ?? "请检查程序资源和记忆库目录权限。"
      alert.runModal()
      NSApp.terminate(nil)
    }
  }
  func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
  // Only the bundled, top-level page may talk to the manager. The page has no network privileges.
  func webView(
    _ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
    decisionHandler: @escaping (WKNavigationActionPolicy) -> Void
  ) {
    decisionHandler(
      navigationAction.request.url?.absoluteString == "about:blank"
        && navigationAction.targetFrame?.isMainFrame == true ? .allow : .cancel)
  }
  func userContentController(
    _ userContentController: WKUserContentController, didReceive message: WKScriptMessage,
    replyHandler: @escaping (Any?, String?) -> Void
  ) {
    guard message.frameInfo.isMainFrame, message.webView === browser,
      let fields = message.body as? Fields
    else {
      replyHandler(nil, "请求来源或格式无效")
      return
    }
    serial.async { [self] in
      let result = manager.handle(fields)
      DispatchQueue.main.async { replyHandler(result, nil) }
    }
  }
  func installMenus() {
    let bar = NSMenu()
    func menu(_ title: String) -> NSMenu {
      let entry = NSMenuItem()
      bar.addItem(entry)
      let m = NSMenu(title: title)
      entry.submenu = m
      return m
    }
    func add(_ m: NSMenu, _ title: String, _ action: String, _ key: String, _ ui: String? = nil) {
      let i = m.addItem(withTitle: title, action: NSSelectorFromString(action), keyEquivalent: key)
      if let ui = ui {
        i.target = self
        i.representedObject = ui
      }
    }
    let app = menu("记忆工作台")
    add(app, "关于记忆工作台", "orderFrontStandardAboutPanel:", "")
    add(app, "模型设置…", "invoke:", ",", "[data-view=settings]")
    app.addItem(.separator())
    add(app, "隐藏记忆工作台", "hide:", "h")
    add(app, "退出记忆工作台", "terminate:", "q")
    let file = menu("文件")
    add(file, "新建记忆库…", "invoke:", "n", "#new-library")
    add(file, "刷新", "invoke:", "r", "#reload")
    add(file, "关闭窗口", "performClose:", "w")
    let edit = menu("编辑")
    for (t, a, k) in [
      ("撤销", "undo:", "z"), ("重做", "redo:", "Z"), ("剪切", "cut:", "x"), ("复制", "copy:", "c"),
      ("粘贴", "paste:", "v"), ("全选", "selectAll:", "a"),
    ] { add(edit, t, a, k) }
    let view = menu("显示")
    add(view, "对话", "invoke:", "1", "[data-view=chat]")
    add(view, "记忆记录", "invoke:", "2", "[data-view=records]")
    add(view, "回收站", "invoke:", "3", "[data-view=bin]")
    add(view, "模型设置", "invoke:", "4", "[data-view=settings]")
    let win = menu("窗口")
    add(win, "最小化", "performMiniaturize:", "m")
    add(win, "缩放", "performZoom:", "")
    NSApp.windowsMenu = win
    let help = menu("帮助")
    let guide = help.addItem(
      withTitle: "工作台使用与权限说明", action: #selector(openGuide), keyEquivalent: "?")
    guide.target = self
    NSApp.mainMenu = bar
  }
  @objc func invoke(_ item: NSMenuItem) {
    if let selector = item.representedObject as? String {
      browser.evaluateJavaScript("document.querySelector('\(selector)')?.click()")
    }
  }
  @objc func openGuide() {
    let lab = bundle.bundleURL.deletingLastPathComponent().deletingLastPathComponent()
      .deletingLastPathComponent()
    NSWorkspace.shared.open(lab.appendingPathComponent("desk/README.md"))
  }
  func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
    guard let dir = audit else { return }
    // Real WebKit and real CLI, isolated fixtures only. No API calls in the UI smoke test.
    let script = """
      const delay = () => new Promise(r=>setTimeout(r,75));
      async function check(f,t) { for(let n=0;n<100;n++){if(f())return;await delay()}throw Error(t); }
      const el=id=>document.getElementById(id);
      const click=id=>el(id).click();
      await check(()=>!el('new-library').disabled,'bridge');
      click('new-library');
      el('dialog-input').value='桌面模拟';
      click('dialog-submit');
      await check(()=>el('libraries').innerText.includes('桌面模拟'),'create');
      document.querySelector('[data-view=records]').click();
      click('new-record');
      el('dialog-text').value='茶杯放在书架旁';
      click('dialog-submit');
      await check(()=>!el('approve-op').disabled&&document.body.innerText.includes('茶杯放在书架旁'),'pending');
      click('approve-op');
      await check(()=>el('record-count').innerText.includes('1'),'approval');
      const nav=view=>document.querySelector('[data-view='+view+']').click();
      const action=label=>Array.from(el('record-actions').querySelectorAll('button')).find(b=>b.textContent===label);
      const prepared=()=>!el('approval').hidden && !el('approve-op').disabled;
      document.querySelector('#records .record').click();
      await check(()=>action('移入回收站')?.disabled===false,'read');
      action('移入回收站').click();
      await check(prepared,'preview-move');
      click('cancel-op');
      await check(()=>el('approval').hidden && action('移入回收站')?.disabled===false,'cancel');
      action('移入回收站').click();
      await check(prepared,'second-preview');
      click('approve-op');
      await check(()=>el('bin-count').textContent==='1' && el('record-count').textContent==='0','move');
      nav('bin');
      document.querySelector('#bin .record').click();
      await check(()=>el('record-facts').innerText.includes('移入回收站于'),'archive-time');
      action('恢复记忆').click();
      await check(prepared,'preview-restore');
      click('approve-op');
      await check(()=>el('bin-count').textContent==='0' && el('record-count').textContent==='1','restore');
      nav('settings');
      if(el('vault-note').hidden)throw Error('missing keychain help');
      const provider=el('provider');
      provider.value='deepseek';
      provider.dispatchEvent(new Event('change'));
      if(el('model').value!=='deepseek-flash'||!el('vault-note').hidden)throw Error('provider');
      provider.value='openai';
      provider.dispatchEvent(new Event('change'));
      nav('chat');
      const draft='工作台本机测试，不发送';
      el('chat-text').value=draft;
      click('model-chip');
      await check(()=>el('model-picker').open,'picker');
      const change=(id,value)=>{
        const node=el(id);
        node.value=value;
        if(node.value!==value)throw Error('option '+id);
        node.dispatchEvent(new Event('change'));
      };
      change('picker-provider','codex');
      change('picker-model','gpt-6.2-astra');
      change('picker-effort','high');
      click('picker-apply');
      await check(()=>!el('model-picker').open && el('effort').value==='high','apply-effort');
      if(el('model').value!=='gpt-6.2-astra'||el('chat-text').value!==draft)throw Error('draft');
      click('model-chip');
      await check(()=>el('model-picker').open,'reopen');
      change('picker-provider','openai');
      change('picker-model','gpt-6.2-sol');
      change('picker-effort','low');
      click('picker-close');
      if(el('model').value!=='gpt-6.2-astra')throw Error('cancel-model');
      nav('records');
      document.querySelector('#records .record').click();
      await check(()=>action('移入回收站')?.disabled===false,'restored-details');
      if(document.body.scrollWidth>innerWidth)throw Error('layout');
      return {width:document.body.scrollWidth,visible:innerWidth,count:el('record-count').innerText};
      """
    webView.callAsyncJavaScript(script, arguments: [:], in: nil, in: .page) { [self] result in
      let success: Bool
      switch result {
      case .success(let data):
        success = true
        print("OK", String(describing: data))
      case .failure(let error):
        success = false
        print(
          "ERROR", error.localizedDescription,
          (error as NSError).userInfo["WKJavaScriptExceptionMessage"] ?? "unknown")
      }
      webView.takeSnapshot(with: nil) { [self] image, _ in
        if let data = image?.tiffRepresentation, let bitmap = NSBitmapImageRep(data: data),
          let png = bitmap.representation(using: .png, properties: [:])
        {
          try? png.write(to: dir.appendingPathComponent("window.png"))
        }
        if !success { exit(1) }
        if let state = try? json(manager.handle(["op": "state"])) {
          try? state.write(
            to: dir.appendingPathComponent("state.json"), atomically: true, encoding: .utf8)
        }
        NSApp.terminate(nil)
      }
    }
  }
}
