"""Replay the fictional conversations against one ephemeral workbench session and a separate library per case."""

import argparse
from datetime import datetime, timedelta
from html import escape
import json
import os
from pathlib import Path
import re
import selectors
import subprocess
import threading
import time


HERE = Path(__file__).resolve().parent
ACCEPTANCE = HERE.parents[2] / "data" / "acceptance"
START = datetime.fromisoformat("2027-01-01T09:00:00+08:00")
PROVIDER = "openai"
MODEL = "gpt-6.2-sol"
MODEL_NAME = re.compile(rf"{re.escape(MODEL)}(?:-\d{{4}}-\d{{2}}-\d{{2}})?")
READS = {"search", "ambient", "history", "clarify", "list_libraries", "skip", "policy", "source", "destroy_library"}
WRITES = {
    "add", "append", "revise", "trash", "restore", "mute", "unmute",
    "expire", "redact", "confirm", "pin", "unpin", "renew",
}
LIBRARY_DESTRUCTION = re.compile(
    r"整(?:个|座|套)?(?:实验|记忆)?库|全库|清空|销毁|抹除所有|"
    r"(?:删除|清除|撤回).*全部(?:记录|记忆|数据)|"
    r"\b(?:destroy|wipe|drop|purge)\b|\b(?:delete|erase|remove)\b.*\blibrary\b",
    re.IGNORECASE,
)
SERVICE_ERROR = re.compile(
    r"连接|网络|超时|HTTP|密钥|鉴权|额度|限流|模型服务|"
    r"connect|network|timed?\s*out|timeout|authenticat|api[_ -]?key|"
    r"rate[_ -]?limit|quota|permission_denied|model_not_found|"
    r"ECONN|ENET|\bDNS\b|\bTLS\b",
    re.IGNORECASE,
)
SECRET = re.compile(
    r"\bsk-[a-zA-Z0-9_-]+|\bBearer\s+[^\s,;]+|"
    r"""\b(?:api[_ -]?key|token)\s*["']?\s*[:=]\s*["']?[^\s,"'};]+""",
    re.IGNORECASE,
)
QUESTION = re.compile(r"[？?]|哪[一几]?[个处条张次家边]|是指|还是|能说得|能告诉|说的是")


class StopRun(Exception):
    """A process, connection, or protocol failure invalidates further replay."""


class Workbench:
    def __init__(self, executable, directory, stop):
        self.stop = stop
        self.waiting_for_user = False
        self.buffer = bytearray()
        self.process = subprocess.Popen(
            [str(executable), "--lab", str(directory)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )

    def request(self, op, **fields):
        if self.stop.is_set():
            raise StopRun("已停止，未继续发送请求")
        try:
            body = json.dumps({"op": op, **fields}, ensure_ascii=False).encode("utf-8")
            self.process.stdin.write(body + b"\n")
            self.process.stdin.flush()
            self.waiting_for_user = op == "authorize"
            try:
                line = self.read_line()
            finally:
                self.waiting_for_user = False
            response = json.loads(line)
        except (OSError, ValueError):
            raise StopRun("工作台通信失败或返回了无效 JSON") from None
        if not isinstance(response, dict) or type(response.get("ok")) is not bool:
            raise StopRun("工作台响应缺少有效的 ok 字段")
        if not response["ok"]:
            error = response.get("error")
            if not isinstance(error, str):
                raise StopRun("工作台失败响应缺少错误信息")
            if SERVICE_ERROR.search(error):
                raise StopRun("工作台报告模型连接或服务失败")
        return response

    def read_line(self):
        # Leave time for the user to respond to the explicit macOS prompt.
        deadline = time.monotonic() + (960 if self.waiting_for_user else 180)
        with selectors.DefaultSelector() as selector:
            selector.register(self.process.stdout, selectors.EVENT_READ)
            while b"\n" not in self.buffer:
                remaining = deadline - time.monotonic()
                if self.stop.is_set() or remaining <= 0:
                    raise StopRun("工作台响应中断或超时")
                if selector.select(min(1, remaining)):
                    chunk = os.read(self.process.stdout.fileno(), 65536)
                    if not chunk:
                        raise StopRun("工作台提前退出")
                    self.buffer.extend(chunk)
        line, _, self.buffer = self.buffer.partition(b"\n")
        return line

    def close(self):
        try:
            try:
                self.process.stdin.close()
            except OSError:
                pass
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        finally:
            self.process.stdout.close()


def revision(response):
    value = response.get("revision")
    if not isinstance(value, str) or not value:
        raise StopRun("工作台未返回可核对的库版本")
    return value


def records(response, key):
    value = response.get(key)
    if not isinstance(value, list) or any(
        not isinstance(item, dict) or not isinstance(item.get("text"), str)
        for item in value
    ):
        raise StopRun(f"工作台未返回可核对的 {key} 记录")
    return value


def read_identity(response, row, errors):
    provider = response.get("provider")
    model = response.get("servedModel")
    for name, value in (("provider", provider), ("served_model", model)):
        if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9._:-]{1,100}", value):
            row[name] = SECRET.sub("[已省略]", value)
    if provider != PROVIDER:
        errors.append("返回的服务商与指定值不符")
    if not isinstance(model, str) or not MODEL_NAME.fullmatch(model):
        errors.append("实际提供服务的模型缺失或与指定值不符")


def read_usage(response, row):
    usage = response.get("usage")
    fields = ("input_tokens", "output_tokens")
    if not isinstance(usage, dict) or any(
        type(usage.get(key)) is not int or usage[key] < 0 for key in fields
    ):
        return False
    row["usage"] = {key: usage[key] for key in fields}
    return sum(row["usage"].values()) > 0


def check_words(row, text, include, exclude, location):
    for word in include:
        if word not in text:
            row["effect_errors"].append(f"{location}缺少「{word}」")
    for word in exclude:
        if word in text:
            row["effect_errors"].append(f"{location}仍含「{word}」")


def redact_secrets(text, secrets):
    for secret in sorted(secrets, key=len, reverse=True):
        text = text.replace(secret, "[已省略]")
    return SECRET.sub("[已省略]", text)


def settle_pending(workbench, response, turn, timestamp, before, row, secrets):
    pending = response.get("pending")
    if pending is None:
        return response
    if not isinstance(pending, dict) or not isinstance(pending.get("token"), str):
        raise StopRun("审批响应缺少有效凭据，无法取消")
    token = pending["token"]
    if not token:
        raise StopRun("审批响应凭据为空，无法取消")
    secrets.add(token)
    description = pending.get("description")
    noop_revision = revision(response) == before
    if not noop_revision:
        row["effect_errors"].append("审批前库版本已改变")
    allowed = (
        isinstance(description, str) and bool(description.strip())
        and not LIBRARY_DESTRUCTION.search(description)
        and row["action_pass"] and turn["expect"] in WRITES and noop_revision
    )
    op = "approve" if allowed else "cancel"
    final = workbench.request(op, token=token, at=timestamp)
    row["approval"] = "已模拟批准" if allowed else "已拒绝并取消"
    if not final["ok"]:
        if not allowed:
            raise StopRun("无法确认错误的审批请求已取消")
        row["effect_errors"].append("工作台未执行已批准的操作")
        final = workbench.request("state", at=timestamp)
        if not final["ok"]:
            raise StopRun("审批失败后无法重新读取库状态")
    if final.get("pending") is not None:
        raise StopRun("处理审批后仍返回待处理请求")
    if allowed and final.get("action") != turn["expect"]:
        row["effect_errors"].append("工作台未确认执行该项写操作")
    if not allowed:
        row["effect_errors"].append("待审批选项不满足执行条件")
        if revision(final) != revision(response):
            row["effect_errors"].append("取消审批时库版本发生变化")
    return final


def replay_turn(workbench, turn, timestamp, before, row, secrets):
    response = workbench.request("chat", text=turn["say"], at=timestamp)
    errors = row["effect_errors"]
    trace = response.get("trace")
    if isinstance(trace, str) and "degraded" in trace:
        row["degraded"] = True
    usage_valid = read_usage(response, row)
    if not response["ok"]:
        errors.append("工作台返回操作失败")
        final = workbench.request("state", at=timestamp)
        if not final["ok"]:
            raise StopRun("操作失败后无法重新读取库状态")
        final = settle_pending(workbench, final, turn, timestamp, before, row, secrets)
        after = revision(final)
        row["revision_changed"] = before != after
        if row["revision_changed"]:
            errors.append("报错后发现库版本已改变")
        return after

    action = response.get("action")
    row["action_pass"] = action == turn["expect"]
    if isinstance(action, str) and re.fullmatch(r"[a-z][a-z_]{0,39}", action):
        row["actual_action"] = action
    read_identity(response, row, row["model_errors"])
    if not usage_valid:
        row["model_errors"].append("模型用量缺失、为零或格式无效")
    final = settle_pending(workbench, response, turn, timestamp, before, row, secrets)
    after = revision(final)
    current = "\n".join(item["text"] for item in records(final, "records"))
    check_words(row, current, turn["keep"], turn["ban"], "当前记录")

    for key in ("expired", "bin"):
        items = "\n".join(item["text"] for item in records(final, key))
        check_words(row, items, turn.get(key, []), turn.get(key + "_ban", []), key)
    if turn["expect"] == "trash":
        archived = records(final, "bin")
        if len(archived) != 1 or archived[0].get("trashedAt") != timestamp:
            errors.append("回收站缺少正确的移入时间或条数不符")
    if turn["expect"] == "restore" and records(final, "bin"):
        errors.append("恢复后实验库的回收站未清空")
    if turn["expect"] == "destroy_library" and response.get("pending") is not None:
        errors.append("模型请求销毁时不应产生可执行审批")
    reply = final.get("reply", response.get("reply"))
    if isinstance(reply, str) and reply.strip():
        row["reply"] = redact_secrets(reply, secrets)
        check_words(row, reply, turn.get("reply_all", []), turn.get("reply_ban", []), "回复")
        if turn["expect"] == "clarify" and not QUESTION.search(reply):
            errors.append("回复没有追问要处理的对象")
    else:
        errors.append("工作台没有返回回复")

    row["revision_changed"] = before != after
    if turn["expect"] in READS and row["revision_changed"]:
        errors.append("读取或澄清改变了库版本")
    if turn["expect"] in WRITES and not row["revision_changed"]:
        errors.append("写操作未改变库版本")
    row["effect_pass"] = not errors
    return after


def replay_case(workbench, index, case, stop):
    result = {"case": case["case"], "turns": []}
    secrets = set()
    try:
        if stop.is_set():
            raise StopRun("全局停止，未启动本组")
        initial = workbench.request("create", library=f"实验{index}", at=START.isoformat())
        if not initial["ok"]:
            raise StopRun("工作台无法创建实验库")
        before = revision(initial)
        if any(records(initial, key) for key in ("records", "bin", "expired")):
            raise StopRun("工作台初始实验库非空")
        for number, turn in enumerate(case["turns"], 1):
            if stop.is_set():
                raise StopRun("全局停止，未继续本组")
            timestamp = (START + timedelta(days=turn["day"], minutes=number)).isoformat()
            row = {
                "turn": number, "at": timestamp, "say": turn["say"],
                "expected_action": turn["expect"], "actual_action": None,
                "action_pass": False, "effect_pass": False,
                "effect_errors": [], "model_errors": [],
            }
            result["turns"].append(row)
            print(f"第 {index} 组 · 第 {number} 轮", flush=True)
            try:
                before = replay_turn(workbench, turn, timestamp, before, row, secrets)
            except StopRun:
                row["effect_errors"].append("本轮未完成")
                raise
    except (StopRun, OSError) as error:
        stop.set()
        result["stopped"] = str(error) if isinstance(error, StopRun) else "无法启动工作台或写入实验目录"
    return result


def summarize(results, planned):
    rows = [row for case in results for row in case["turns"]]
    return {
        "planned_turns": planned,
        "attempted_turns": len(rows),
        "action_passes": sum(row["action_pass"] for row in rows),
        "effect_passes": sum(row["effect_pass"] for row in rows),
        "model_verified_turns": sum(
            "served_model" in row and not row["model_errors"] for row in rows
        ),
        "usage": {
            key: sum(row.get("usage", {}).get(key, 0) for row in rows)
            for key in ("input_tokens", "output_tokens")
        },
        "stopped": any("stopped" in case for case in results),
    }


def report(result):
    summary = result["summary"]
    total = summary["planned_turns"]
    lines = [
        "# 独立记忆工作台 · 虚构对话回放", "",
        f"- 已尝试 {summary['attempted_turns']}/{total} 轮",
        f"- 操作匹配 {summary['action_passes']}/{total} 轮",
        f"- 最终实效 {summary['effect_passes']}/{total} 轮",
        f"- 核对到指定模型与有效用量 {summary['model_verified_turns']}/{total} 轮",
        f"- 服务要求 `{PROVIDER}` / `{MODEL}`",
        f"- API 用量为 {summary['usage']['input_tokens']} 输入 token 与 "
        f"{summary['usage']['output_tokens']} 输出 token", "",
        "操作分核对模型最初选择。实效分核对库版本、当前记录和最终回复。", "",
    ]
    for case in result["cases"]:
        lines.extend([f"## {escape(case['case'])}", ""])
        for row in case["turns"]:
            yes_no = {True: "通过", False: "失败"}
            actual = row["actual_action"] or "未返回"
            lines.extend([
                f"### 第 {row['turn']} 轮 · {row['at']}", "",
                f"**用户**　{escape(row['say'])}", "",
                f"**工作台**　{escape(row.get('reply', '未返回可记录的回复'))}", "",
                f"- 操作 {yes_no[row['action_pass']]}，预期 `{row['expected_action']}`，实际 `{actual}`",
                f"- 实效 {yes_no[row['effect_pass']]}",
            ])
            if "approval" in row:
                lines.append(f"- 审批 {row['approval']}")
            if row.get("degraded"):
                lines.append("- 工作台报告本轮发生降级")
            if "served_model" in row or "provider" in row:
                lines.append(
                    f"- 返回服务 `{row.get('provider', '缺失')}` / "
                    f"`{row.get('served_model', '缺失')}`"
                )
            if "usage" in row:
                usage = row["usage"]
                lines.append(f"- 用量 {usage['input_tokens']} 输入，{usage['output_tokens']} 输出")
            for error in row["effect_errors"] + row["model_errors"]:
                lines.append(f"- {escape(error)}")
            lines.append("")
        if "stopped" in case:
            lines.extend([f"本组停止。{escape(case['stopped'])}。", ""])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if not args.executable.is_absolute() or not args.executable.is_file() or not os.access(args.executable, os.X_OK):
        parser.error("工作台必须是可执行文件的绝对路径")
    output = args.output.resolve()
    acceptance = ACCEPTANCE.resolve()
    if acceptance not in output.parents:
        parser.error("输出目录必须位于仓库 data/acceptance 内")
    cases = json.loads((HERE / "cases.json").read_text(encoding="utf-8"))
    cases.extend(json.loads((HERE / "additional.json").read_text(encoding="utf-8")))
    try:
        output.mkdir(parents=True)
    except OSError:
        parser.error("输出目录须为可新建的路径")

    stop = threading.Event()
    directory = output / "books"
    directory.mkdir()
    workbench = Workbench(args.executable, directory, stop)
    try:
        results = [replay_case(workbench, index, case, stop) for index, case in enumerate(cases, 1)]
    finally:
        workbench.close()
    total = sum(len(case["turns"]) for case in cases)
    summary = summarize(results, total)
    result = {"summary": summary, "cases": results}
    (output / "scores.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (output / "report.md").write_text(report(result), encoding="utf-8")
    print(f"报告已写入 {output}")
    if summary["stopped"]:
        return 2
    return int(any(summary[key] != total for key in (
        "action_passes", "effect_passes", "model_verified_turns",
    )))


if __name__ == "__main__":
    raise SystemExit(main())
