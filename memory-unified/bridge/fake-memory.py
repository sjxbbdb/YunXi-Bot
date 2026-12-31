"""Offline protocol fixture. It keeps its state inside a single test process."""
import json
import sys

pending = None
stored = None
for line in sys.stdin:
    request = json.loads(line)
    result = {"ok": True, "reply": "", "pending": None}
    operation = request["op"]
    if request["session"] != "desk":
        raise ValueError("Unexpected isolated session")
    if operation == "chat":
        prompt = request["text"]
        if prompt == "__fixture_disconnect__":
            sys.exit(1)
        if prompt.startswith("记住我喜欢"):
            pending = prompt.removeprefix("记住")
            result.update(reply="请核对本次记忆。", pending={
                "token": "fixture-once", "action": "add", "before": "", "after": pending,
            })
        elif prompt == "我喜欢什么？":
            result["reply"] = stored or "目前没有已确认的记忆。"
        else:
            result["reply"] = "收到：" + prompt
    elif operation in ("approve", "deny") and pending and request["token"] == "fixture-once":
        if operation == "approve":
            stored = pending
            result["reply"] = "已保存：" + stored
        else:
            result["reply"] = "已拒绝本次记忆。"
        pending = None
    else:
        result = {"ok": False, "error": "无效确认"}
    print(json.dumps(result, ensure_ascii=False), flush=True)
