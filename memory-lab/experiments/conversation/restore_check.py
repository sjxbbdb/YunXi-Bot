"""Check the distinction between recording time and archive time using fresh fictional books."""
import argparse
from datetime import timedelta
import json
from pathlib import Path
import threading

from run import ACCEPTANCE, HERE, MODEL, MODEL_NAME, START, Workbench


def check(desk, provider, number, days, expected):
    name = f"暂存{number}"
    clock = START

    def call(op, **fields):
        result = desk.request(op, at=clock.isoformat(), **fields)
        if not result["ok"]:
            raise RuntimeError("工作台拒绝操作")
        return result

    def write(op, **fields):
        p = call(op, **fields)["pending"]
        return call("approve", token=p["token"])

    call("create", library=name)
    ids = []
    notes = ["去看纸灯展那天，我跟阿栎在雾鹭桥南头碰面。", "去看花灯展那天，我跟阿禾在柳溪桥西头碰面。"]
    for note in notes[:len(days)]:
        ids.append(write("add", text=note)["records"][-1]["id"])
    for day in sorted(set(days)):
        for index, when in enumerate(days):
            if when == day:
                clock = START + timedelta(days=day)
                write("trash", target=ids[index])
    clock = START + timedelta(days=2, minutes=6)
    # Clear the recent-selection hint. The model has to use actual data from the bin.
    before = call("switch", library=name)
    assert [row["trashedAt"] for row in before["bin"]] == [
        (START + timedelta(days=day)).isoformat() for day in days
    ]
    phrase = json.loads((HERE / "cases.json").read_text())[0]["turns"][-1]["say"]
    response = call("chat", text=phrase)
    ok = (response["provider"] == provider and response["revision"] == before["revision"]
          and response.get("usage", {}).get("calls", 0) > 0)
    if provider == "openai":
        ok = ok and bool(MODEL_NAME.fullmatch(response.get("servedModel", "")))
    preview = response.get("pending", {})
    description = preview.get("description", "")
    if expected is None:
        ok = ok and response.get("action") == "clarify" and not preview
    else:
        ok = ok and response.get("action") == "restore" and notes[expected] in description
    final = response
    if preview:
        final = call("approve" if ok else "cancel", token=preview["token"])
    actual = [row["id"] for row in final["records"]]
    ok = (ok and actual == ([] if expected is None else [ids[expected]])
          and [row["id"] for row in final["bin"]] == [v for i, v in enumerate(ids) if i != expected])
    return {"case": number, "input": phrase, "recorded_at": str(START),
            "archived_at": [r["trashedAt"] for r in before["bin"]],
            "provider": provider, "requested_model": MODEL, "served_model": response.get("servedModel"),
            "action": response.get("action"), "preview": description,
            "reply": final.get("reply"), "usage": response["usage"], "pass": ok}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--provider", choices=["codex", "openai"], required=True)
    args = parser.parse_args()
    out = args.directory.resolve()
    if ACCEPTANCE.resolve() not in out.parents or out.exists():
        parser.error("请在仓库 data/acceptance 下指定一个新目录。")
    out.mkdir(mode=0o700)
    books = out / "books"
    books.mkdir(mode=0o700)
    desk = Workbench(HERE.parents[1] / "target/desk/tester", books, threading.Event())
    result = []
    try:
        assert desk.request("configure", provider=args.provider, model=MODEL)["ok"]
        for index, (days, expected) in enumerate([([1], 0), ([1, 0], 0), ([1, 1], None)], 1):
            row = check(desk, args.provider, index, days, expected)
            result.append(row)
            print(index, row["action"], row["pass"], flush=True)
            (out / "checks.json").write_text(json.dumps(result, ensure_ascii=False, indent=2))
    finally:
        desk.close()
    return int(not all(row["pass"] for row in result))


if __name__ == "__main__":
    raise SystemExit(main())
