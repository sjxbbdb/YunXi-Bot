# 云熙桌面对话与记忆实验桥接

这个目录使用日用云熙的 DSH 插件源码副本。副本保留面板服务注册、`/yunxi-bridge/send`、普通聊天与后台工作分流、已授权的只读记录工具和面板确认协议。测试宿主以进程内请求驱动面板 HTTP 处理函数，模拟 DSH 的本机所有者和只读 Worker。它使用合成清单，真实插件校验清单结果，合成 Worker 以工具回执代替模型回复。桌面窗口、Electron 和真实 DSH 服务没有启动。

## 运行

从本目录执行。

```sh
node --test panel.test.mjs
node panel.mjs memory-demo --fixture
node panel.mjs memory-demo
```

第一条执行离线协议和面板测试。第二条连接内置合成后端，第三条连接同一实验目录下的 `runtime/server.py`。宿主默认使用 `offline`，可由启动者显式设置 `YUNXI_ISOLATED_PROVIDER=openai`。面板输入不能改变后端或提供者。后端子进程只继承桥接指定的最小环境，使用独立 HOME。桥接不会启动旧聊天后端、人格模型、听说服务、日历或电脑工具。每次启动创建独立的 `panel-*` 来存放合成工作数据与日志。

标准输入每行一个面板事件，标准输出每行一个面板快照。

```json
{"event":"send","text":"今天的晚霞像橘子汽水"}
{"event":"send","text":"帮我查一下库存.json 里第二件是什么"}
{"event":"work-result"}
{"event":"send","text":"记住我喜欢乌梅汁"}
```

批准或拒绝时，使用最近输出的 `memoryReview.ticket` 提交独立事件，把 `decision` 设为 `approve` 或 `deny`。`send` 接受普通聊天文字。它不能代替确认卡动作。过期卡、非所有者、隐藏或来自普通 Web 页面的确认都会被拒绝。确认发出后消耗一次性票据，连接中断时显示结果未获确认。

```json
{"event":"memory-click","ticket":"当前卡片的票据","decision":"approve"}
```

给自动验收使用的模块入口是 `createPanel({ book, fake })`。它暴露 `send(text)`、`decision(ticket, decision)`、`state()`、`workResult()` 和 `close()`。
