"""Lexical scanner, safe partial previewer, and JSON truncation repair engine."""
import json
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple


class ArgBufferError(ValueError):
    """Raised when streaming buffer input cannot be initialized or repaired as JSON."""


@dataclass(frozen=True)
class LexicalState:
    """Snapshot of the incremental JSON lexical scanner."""

    in_string: bool
    escape_next: bool
    unicode_escape_remaining: int
    container_stack: Tuple[str, ...]
    bytes_buffered: int

    def to_dict(self) -> Dict[str, Any]:
        return {
            "in_string": self.in_string,
            "escape_next": self.escape_next,
            "unicode_escape_remaining": self.unicode_escape_remaining,
            "container_stack": list(self.container_stack),
            "bytes_buffered": self.bytes_buffered,
        }


@dataclass(frozen=True)
class RepairResult:
    """Outcome of repairing and parsing a buffered JSON tool-argument stream."""

    valid: bool
    was_repaired: bool
    parsed: Any
    repaired_json: str
    closed_delimiters: Tuple[str, ...]
    completed_keys_before_repair: Tuple[str, ...]
    state: LexicalState

    def to_dict(self) -> Dict[str, Any]:
        return {
            "valid": self.valid,
            "was_repaired": self.was_repaired,
            "parsed": self.parsed,
            "repaired_json": self.repaired_json,
            "closed_delimiters": list(self.closed_delimiters),
            "completed_keys_before_repair": list(self.completed_keys_before_repair),
            "state": self.state.to_dict(),
        }


class StreamingArgBuffer:
    """Buffers incremental tool-call JSON fragments with lexical tracking and repair."""

    def __init__(self, max_bytes: int = 1_048_576) -> None:
        if max_bytes < 16:
            raise ArgBufferError("max_bytes must be >= 16")
        self._max_bytes = max_bytes
        self._chunks: List[str] = []
        self._size: int = 0
        self._in_string: bool = False
        self._escape_next: bool = False
        self._unicode_rem: int = 0
        self._stack: List[str] = []

    def feed(self, chunk: str) -> LexicalState:
        """Append a streaming text fragment and advance lexical state."""
        if not isinstance(chunk, str):
            raise ArgBufferError("chunk must be a str")
        if self._size + len(chunk) > self._max_bytes:
            raise ArgBufferError(f"Buffer exceeded max_bytes={self._max_bytes}")
        self._chunks.append(chunk)
        self._size += len(chunk)

        for ch in chunk:
            if self._in_string:
                if self._unicode_rem > 0:
                    if ch in "0123456789abcdefABCDEF":
                        self._unicode_rem -= 1
                    else:
                        self._unicode_rem = 0
                    continue
                if self._escape_next:
                    self._escape_next = False
                    if ch == "u":
                        self._unicode_rem = 4
                    continue
                if ch == "\\":
                    self._escape_next = True
                elif ch == '"':
                    self._in_string = False
            else:
                if ch == '"':
                    self._in_string = True
                elif ch in "{[":
                    self._stack.append(ch)
                elif ch == "}" and self._stack and self._stack[-1] == "{":
                    self._stack.pop()
                elif ch == "]" and self._stack and self._stack[-1] == "[":
                    self._stack.pop()

        return self.state()

    def raw_text(self) -> str:
        return "".join(self._chunks)

    def state(self) -> LexicalState:
        return LexicalState(
            in_string=self._in_string,
            escape_next=self._escape_next,
            unicode_escape_remaining=self._unicode_rem,
            container_stack=tuple(self._stack),
            bytes_buffered=self._size,
        )

    def preview(self) -> Dict[str, Any]:
        """Return safely parsed completed top-level key-value pairs so far."""
        raw = self.raw_text().lstrip()
        if not raw or not raw.startswith("{"):
            return {}
        try:
            obj = json.loads(raw)
            return obj if isinstance(obj, dict) else {}
        except json.JSONDecodeError:
            pass

        # Extract completed top-level entries up to last safe comma/value boundary
        res = self.repair()
        if isinstance(res.parsed, dict):
            # If currently mid-string or mid-value on the very last key, only include keys
            # whose values were already complete if we want strict finished keys, or keep repaired
            return dict(res.parsed)
        return {}

    def repair(self) -> RepairResult:
        """Repair any truncated JSON tail and return validated parsed data."""
        raw = self.raw_text().strip()
        cur_state = self.state()
        if not raw:
            raise ArgBufferError("Cannot repair empty buffer")

        try:
            parsed_exact = json.loads(raw)
            keys = tuple(parsed_exact.keys()) if isinstance(parsed_exact, dict) else ()
            return RepairResult(
                valid=True,
                was_repaired=False,
                parsed=parsed_exact,
                repaired_json=raw,
                closed_delimiters=(),
                completed_keys_before_repair=keys,
                state=cur_state,
            )
        except json.JSONDecodeError:
            pass

        repaired = _repair_text(raw)
        try:
            parsed = json.loads(repaired)
        except json.JSONDecodeError as exc:
            raise ArgBufferError(f"Unable to repair JSON stream: {exc}") from exc

        # Determine delimiters closed by comparing stacks
        closed: List[str] = []
        for opener in reversed(cur_state.container_stack):
            closed.append("}" if opener == "{" else "]")
        completed_keys = _extract_completed_top_level_keys(raw)
        return RepairResult(
            valid=True,
            was_repaired=True,
            parsed=parsed,
            repaired_json=repaired,
            closed_delimiters=tuple(closed),
            completed_keys_before_repair=completed_keys,
            state=cur_state,
        )


def _scan_lexical(text: str) -> Tuple[bool, bool, int, List[str]]:
    in_string = False
    escape_next = False
    unicode_rem = 0
    stack: List[str] = []
    for ch in text:
        if in_string:
            if unicode_rem > 0:
                if ch in "0123456789abcdefABCDEF":
                    unicode_rem -= 1
                else:
                    unicode_rem = 0
                continue
            if escape_next:
                escape_next = False
                if ch == "u":
                    unicode_rem = 4
                continue
            if ch == "\\":
                escape_next = True
            elif ch == '"':
                in_string = False
        else:
            if ch == '"':
                in_string = True
            elif ch in "{[":
                stack.append(ch)
            elif ch == "}" and stack and stack[-1] == "{":
                stack.pop()
            elif ch == "]" and stack and stack[-1] == "[":
                stack.pop()
    return in_string, escape_next, unicode_rem, stack


def _extract_completed_top_level_keys(raw: str) -> Tuple[str, ...]:
    """Extract top-level keys followed by a complete value and comma."""
    stripped = raw.lstrip()
    if not stripped.startswith("{"):
        return ()
    keys: List[str] = []
    in_str = False
    esc = False
    depth = 0
    buf: List[str] = []
    after_top_comma = True
    expecting_key = False
    for ch in stripped:
        if in_str:
            buf.append(ch)
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
                if expecting_key and depth == 1:
                    try:
                        keys.append(json.loads("".join(buf)))
                    except json.JSONDecodeError:
                        pass
                    expecting_key = False
                buf.clear()
            continue
        if ch == '"':
            in_str = True
            buf = ['"']
            if depth == 1 and after_top_comma:
                expecting_key = True
                after_top_comma = False
        elif ch in "{[":
            depth += 1
            if ch == "{" and depth == 1:
                after_top_comma = True
        elif ch in "}]":
            depth = max(0, depth - 1)
        elif ch == "," and depth == 1:
            after_top_comma = True
    # Last key might be incomplete if no trailing comma or closing brace; keep all except unclosed tail
    try:
        parsed = json.loads(_repair_text(raw))
        if isinstance(parsed, dict):
            return tuple(k for k in keys if k in parsed)
    except json.JSONDecodeError:
        pass
    return tuple(keys)


def _repair_text(raw: str) -> str:
    s = raw.rstrip()
    in_str, esc, uni_rem, stack = _scan_lexical(s)

    if in_str:
        if esc:
            s = s[:-1]
        elif uni_rem > 0:
            s = s + ("0" * uni_rem)
        s = s + '"'

    # Trim whitespace and inspect structural tail outside string
    s = s.rstrip()
    in_str, _, _, stack = _scan_lexical(s)

    # Handle truncated literal tokens (true/false/null) or incomplete numeric exponent/decimal
    completed_lit = False
    for lit in ("true", "false", "null"):
        for prefix_len in range(1, len(lit)):
            frag = lit[:prefix_len]
            if s.endswith(frag) and (len(s) == prefix_len or s[-prefix_len - 1] in "[:, \t\n\r"):
                s = s + lit[prefix_len:]
                completed_lit = True
                break
        if completed_lit:
            break

    if not completed_lit and (
        re.search(r"(?:^|[:,\[ \t\n\r])-$", s)
        or re.search(r"\d(?:\.|[eE][+-]?)$", s)
    ):
        s = s + "0"

    # If ends with colon (key without value), append null
    s = s.rstrip()
    if s.endswith(":"):
        s = s + "null"
    elif s.endswith(","):
        s = s[:-1].rstrip()

    # If inside an object and the last token is a standalone key string with no colon
    _, _, _, stack = _scan_lexical(s)
    if stack and stack[-1] == "{" and s.endswith('"'):
        # Check if that string is a key (preceded by '{' or ',') rather than a value (preceded by ':')
        probe = s[:-1]
        # Walk backwards skipping string content
        idx = len(s) - 2
        while idx >= 0:
            if s[idx] == '"' and (idx == 0 or s[idx - 1] != "\\"):
                break
            idx -= 1
        before = s[:idx].rstrip()
        if before.endswith(("{", ",")):
            s = s + ":null"

    _, _, _, stack = _scan_lexical(s)
    for opener in reversed(stack):
        s += "}" if opener == "{" else "]"
    return s


def repair_truncated_json(text: str) -> RepairResult:
    """Convenience helper to repair a single truncated JSON string."""
    buf = StreamingArgBuffer()
    buf.feed(text)
    return buf.repair()


def repair_from_payload(payload: Dict[str, Any]) -> RepairResult:
    """Feed streaming chunks from a JSON payload and return RepairResult."""
    if not isinstance(payload, dict):
        raise ArgBufferError("Payload must be a JSON object")
    chunks = payload.get("chunks")
    if isinstance(chunks, list):
        buf = StreamingArgBuffer()
        for ch in chunks:
            buf.feed(str(ch))
        return buf.repair()
    if "raw" in payload:
        return repair_truncated_json(str(payload["raw"]))
    raise ArgBufferError("Payload must contain 'chunks' list or 'raw' string")
