"""Minimal in-memory JSON-lines fixture for BackendCheck."""

import json
import sys


def respond(request, pending):
    if request.get("session") != "ui":
        return {"ok": False, "error": "invalid session"}, pending
    op = request.get("op")
    if op == "chat" and request == {"op": "chat", "session": "ui", "text": "虚构茶杯"}:
        pending = {"token": "fake-token", "action": "add", "before": "", "after": "虚构茶杯"}
        return {
            "ok": True,
            "reply": "请确认记忆",
            "pending": pending,
            "ms": 123.4,
            "calls": 0,
            "route": "direct",
        }, pending
    if op in ("approve", "deny") and pending is not None and request == {
        "op": op, "session": "ui", "token": pending["token"]
    }:
        return {"ok": True, "reply": op, "pending": None}, None
    return {"ok": False, "error": "unknown request"}, pending


pending = None
for line in sys.stdin:
    result, pending = respond(json.loads(line), pending)
    print(json.dumps(result), flush=True)
