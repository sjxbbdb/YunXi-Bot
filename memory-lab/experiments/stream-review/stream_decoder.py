"""Incremental decoder for a JSON object containing use and reply."""

import json
from string import hexdigits


class ReplyDecoder:
    """Expose decoded reply text as early as the schema and use decision allow."""

    _WHITESPACE = " \t\r\n"
    _KEYS = {"use", "reply"}
    _ESCAPES = {
        '"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f",
        "n": "\n", "r": "\r", "t": "\t",
    }

    def __init__(self, allow_evidence: bool):
        self._allow_evidence = allow_evidence
        self._chunks: list[str] = []
        self._state = "object"
        self._keys: set[str] = set()
        self._key = ""
        self._use: bool | None = None
        self._pending_use = False
        self._boolean_tail = ""
        self._chars: list[str] = []
        self._reply: list[str] = []
        self._escape = ""
        self._hex = ""
        self._high_surrogate: int | None = None
        self._failed = False

    def feed(self, delta: str) -> str:
        """Return the cumulative displayable prefix after processing delta."""
        if self._failed:
            raise ValueError("reply decoding already failed")
        if not isinstance(delta, str):
            self._failed = True
            raise ValueError("reply delta must be text")
        self._chunks.append(delta)
        try:
            for char in delta:
                self._consume(char)
        except ValueError:
            self._failed = True
            raise
        return "".join(self._reply) if self._use is not None else ""

    def finish(self, final: str) -> dict:
        """Accept only a complete object matching the exact streamed text."""
        if self._failed or self._state != "done" or "".join(self._chunks) != final:
            self._failed = True
            raise ValueError("final reply differs from the complete streamed object")
        result = {"use": self._use, "reply": "".join(self._reply)}
        if json.loads(final) != result:
            self._failed = True
            raise ValueError("final reply differs from incrementally decoded fields")
        return result

    def _consume(self, char: str) -> None:
        if self._state in ("key_string", "reply_string"):
            self._consume_string(char)
            return
        if self._state == "boolean":
            if not self._boolean_tail.startswith(char):
                raise ValueError("use must be a JSON boolean")
            self._boolean_tail = self._boolean_tail[1:]
            if not self._boolean_tail:
                self._state = "separator"
            return
        if char in self._WHITESPACE:
            return

        if self._state == "object" and char == "{":
            self._state = "key"
        elif self._state == "key" and char == '"':
            self._chars = []
            self._state = "key_string"
        elif self._state == "colon" and char == ":":
            self._state = "value"
        elif self._state == "value":
            self._start_value(char)
        elif self._state == "separator":
            self._close_member(char)
        else:
            raise ValueError("unexpected data in reply object")

    def _start_value(self, char: str) -> None:
        if self._key == "reply" and char == '"':
            self._chars = self._reply
            self._state = "reply_string"
        elif self._key == "use" and char in ("t", "f"):
            if char == "t" and not self._allow_evidence:
                raise ValueError("use requires available evidence")
            self._boolean_tail = "rue" if char == "t" else "alse"
            self._pending_use = char == "t"
            self._state = "boolean"
        else:
            raise ValueError("invalid field value in reply object")

    def _close_member(self, char: str) -> None:
        if char == "}" and self._keys == self._KEYS:
            self._state = "done"
        elif char == "," and self._keys != self._KEYS:
            self._state = "key"
        else:
            raise ValueError("reply object requires exactly use and reply")
        if self._key == "use":
            self._use = self._pending_use

    def _consume_string(self, char: str) -> None:
        if self._escape == "hex":
            if char not in hexdigits:
                raise ValueError("invalid Unicode escape")
            self._hex += char
            if len(self._hex) == 4:
                self._escape = ""
                self._append_codepoint(int(self._hex, 16))
        elif self._escape == "slash":
            if char == "u":
                self._hex = ""
                self._escape = "hex"
            elif char in self._ESCAPES and self._high_surrogate is None:
                self._escape = ""
                self._append(self._ESCAPES[char])
            else:
                raise ValueError("invalid JSON string escape")
        elif char == "\\":
            self._escape = "slash"
        elif self._high_surrogate is not None:
            raise ValueError("high surrogate requires a low surrogate")
        elif char == '"':
            self._close_string()
        elif ord(char) < 0x20 or 0xD800 <= ord(char) <= 0xDFFF:
            raise ValueError("invalid unescaped character in JSON string")
        else:
            self._append(char)

    def _append_codepoint(self, codepoint: int) -> None:
        if self._high_surrogate is not None:
            if not 0xDC00 <= codepoint <= 0xDFFF:
                raise ValueError("high surrogate requires a low surrogate")
            codepoint = (
                0x10000 + ((self._high_surrogate - 0xD800) << 10) + codepoint - 0xDC00
            )
            self._high_surrogate = None
        elif 0xD800 <= codepoint <= 0xDBFF:
            self._high_surrogate = codepoint
            return
        elif 0xDC00 <= codepoint <= 0xDFFF:
            raise ValueError("low surrogate requires a high surrogate")
        self._append(chr(codepoint))

    def _append(self, char: str) -> None:
        self._chars.append(char)
        if self._state == "reply_string" and len(self._reply) > 300:
            raise ValueError("reply exceeds 300 characters")

    def _close_string(self) -> None:
        if self._state == "key_string":
            self._key = "".join(self._chars)
            if self._key not in self._KEYS or self._key in self._keys:
                raise ValueError("unexpected or repeated field in reply object")
            self._keys.add(self._key)
            self._state = "colon"
        else:
            if not self._reply:
                raise ValueError("reply is empty")
            self._state = "separator"
