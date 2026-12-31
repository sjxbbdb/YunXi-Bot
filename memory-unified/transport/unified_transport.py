"""JSON-only model calls through the existing YunXiOpenAI executable."""

import json
import math
import os
import re
import pwd
import subprocess
from pathlib import Path


_HELPER = (
    Path(__file__).resolve().parents[2] / "memory-lab" / "target" / "desk" / "YunXiOpenAI"
)
_EFFORTS = {"default", "none", "low", "medium", "high", "xhigh", "max"}
_KINDS = {"route", "review", "reply"}
_ENVIRONMENT = ("HOME", "USER", "TMPDIR", "LANG")


class TransportError(RuntimeError):
    """The model call failed and supplied no validated result."""


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key] = value
    return result


def _finite_float(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("non-finite JSON number")
    return number


def _object(text):
    try:
        result = json.loads(
            text,
            object_pairs_hook=_unique_object,
            parse_float=_finite_float,
            parse_constant=_finite_float,
        )
    except (ValueError, RecursionError):
        raise TransportError("invalid model JSON object") from None
    if type(result) is not dict:
        raise TransportError("invalid model JSON object")
    return result


def _response_text(packet):
    if packet.get("blocked") is True:
        raise TransportError("YunXiOpenAI blocked by silent Keychain access")
    failure = packet.get("failure")
    if failure == "timeout":
        raise TransportError("OpenAI request timed out")
    if failure == "network":
        raise TransportError("OpenAI network request failed")
    if failure is not None:
        raise TransportError("YunXiOpenAI request or response format failed")
    status = packet.get("status")
    if type(status) is not int or not 100 <= status <= 599:
        raise TransportError("invalid YunXiOpenAI response status")
    if status != 200:
        raise TransportError(f"OpenAI rejected the request (HTTP {status})")

    body = packet.get("body")
    if type(body) is not dict or body.get("status") != "completed":
        raise TransportError("OpenAI response did not complete")
    output = body.get("output")
    if type(output) is not list:
        raise TransportError("missing OpenAI output")
    parts = []
    for item in output:
        if type(item) is not dict:
            raise TransportError("invalid OpenAI output item")
        if item.get("type") == "reasoning":
            continue
        if (item.get("type"), item.get("role"), item.get("status")) != (
            "message", "assistant", "completed"
        ):
            raise TransportError("unexpected OpenAI output item")
        content = item.get("content")
        if type(content) is not list:
            raise TransportError("invalid OpenAI message content")
        for part in content:
            if type(part) is not dict or part.get("type") != "output_text":
                raise TransportError("OpenAI returned a refusal or unsupported content")
            value = part.get("text")
            if type(value) is not str:
                raise TransportError("invalid OpenAI text")
            parts.append(value)
    text = "".join(parts)
    if not text or len(text) > 16000:
        raise TransportError("empty or oversized OpenAI text")
    return text


def _helper_env():
    env = {key: os.environ[key] for key in _ENVIRONMENT if key in os.environ}
    owner = os.environ.get('YUNXI_HELPER_HOME')
    if owner is not None:
        if owner != pwd.getpwuid(os.getuid()).pw_dir:
            raise TransportError('Invalid helper environment')
        env['HOME'] = owner
    return env

class Cloud:
    """Return the result of validator(model_object) or raise TransportError."""

    def __init__(
        self,
        model="gpt-6.2-sol",
        effort="default",
        *,
        max_output_tokens=1400,
        timeout=65,
    ):
        if not isinstance(model, str) or not re.fullmatch(r"[a-zA-Z0-9._:-]{1,100}", model):
            raise ValueError("invalid OpenAI model name")
        if not isinstance(effort, str) or effort not in _EFFORTS:
            raise ValueError("unsupported OpenAI reasoning effort")
        if type(max_output_tokens) is not int or not 1 <= max_output_tokens <= 32000:
            raise ValueError("invalid OpenAI output token limit")
        if type(timeout) not in (int, float) or not 0 < timeout <= 120:
            raise ValueError("invalid YunXiOpenAI request timeout")
        self.model = model
        self.effort = effort
        self.max_output_tokens = max_output_tokens
        self.timeout = timeout

    def __call__(self, kind, instructions, data, validator):
        if not isinstance(kind, str) or kind not in _KINDS:
            raise TransportError("unsupported model call phase")
        if not isinstance(instructions, str) or not instructions.strip() or not callable(validator):
            raise TransportError("model instructions and validator are required")
        try:
            payload = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            request = {
                "model": self.model,
                "store": False,
                "instructions": instructions,
                "input": "请仅输出 JSON。\n" + payload,
                "max_output_tokens": self.max_output_tokens,
                "text": {"format": {"type": "json_object"}},
            }
            if self.effort != "default":
                request["reasoning"] = {"effort": self.effort}
            frame = json.dumps(
                request, ensure_ascii=True, allow_nan=False, separators=(",", ":")
            ).encode("ascii") + b"\n"
        except (TypeError, ValueError, RecursionError):
            raise TransportError("invalid model request JSON") from None
        if len(frame) > 300000:
            raise TransportError("oversized YunXiOpenAI request")

        answer = _object(_response_text(self._exchange(frame)))
        try:
            checked = validator(answer)
        except Exception:
            raise TransportError("model response failed caller validation") from None
        if type(checked) is not dict:
            raise TransportError("model response validator must return a JSON object")
        return checked

    def _exchange(self, frame):
        if not _HELPER.is_file() or not os.access(_HELPER, os.X_OK):
            raise TransportError("YunXiOpenAI executable is unavailable")
        # The helper uses non-interactive Keychain lookup for ordinary frames.
        # A single frame, followed by EOF, keeps its session and secret ephemeral.
        env = _helper_env()
        try:
            process = subprocess.run(
                [_HELPER, "--session"],
                input=frame,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=env,
                timeout=self.timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise TransportError("YunXiOpenAI helper timed out") from None
        except OSError:
            raise TransportError("could not run YunXiOpenAI helper") from None
        output = process.stdout
        if process.returncode != 0:
            raise TransportError("YunXiOpenAI helper exited unsuccessfully")
        if not 1 <= len(output) <= 500000 or not output.endswith(b"\n") or output.count(b"\n") != 1:
            raise TransportError("invalid YunXiOpenAI response frame")
        try:
            decoded = output.decode("utf-8")
        except UnicodeError:
            raise TransportError("invalid YunXiOpenAI response encoding") from None
        return _object(decoded)

class SessionCloud(Cloud):
    """Single sequential JSONL connection per experiment. The helper alone owns its URLSession."""
    child=None
    usage=None
    def close(self):
        p,self.child=self.child,None
        if p is None:return
        try:
            p.stdin.close()
            p.wait(timeout=1.5)
        except (OSError,subprocess.TimeoutExpired):
            p.kill()
            p.wait()
        finally:
            p.stdout.close()

    def _exchange(self,frame):
        import selectors,time
        if not self.child:
            self.child=subprocess.Popen([_HELPER,'--session'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,env=_helper_env(),bufsize=0)
        p=self.child
        try:
            if p.poll() is not None:raise TransportError('Helper unavailable')
            deadline=time.monotonic()+self.timeout
            data=bytearray()
            with selectors.DefaultSelector() as sel:
                for stream in [p.stdin,p.stdout]:os.set_blocking(stream.fileno(),False)
                sel.register(p.stdin,selectors.EVENT_WRITE)
                while frame:
                    if not sel.select(max(0,deadline-time.monotonic())):raise TransportError('Request timed out')
                    n=os.write(p.stdin.fileno(),frame[:4096])
                    if n<=0:raise TransportError('Helper disconnected')
                    frame=frame[n:]
                sel.unregister(p.stdin)
                sel.register(p.stdout,selectors.EVENT_READ)
                while b'\n' not in data:
                    if not sel.select(max(0,deadline-time.monotonic())):raise TransportError('Request timed out')
                    part=os.read(p.stdout.fileno(),65536)
                    if not part:raise TransportError('Helper disconnected')
                    data.extend(part)
                    if len(data)>500000:raise TransportError('Invalid response length')
            if not data.endswith(b'\n') or data.count(b'\n')!=1:raise TransportError('Invalid response frame')
            packet=_object(data.decode('utf8'))
            usage=(packet.get('body') or {}).get('usage',{})
            self.usage={k:v for k,v in usage.items() if k in ('input_tokens','output_tokens') and type(v)==int}
            return packet
        except (ValueError,OSError,TransportError):
            self.close()
            raise TransportError('Helper connection failed or timed out') from None
