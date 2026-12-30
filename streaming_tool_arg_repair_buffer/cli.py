"""CLI entrypoint for streaming-tool-arg-repair-buffer."""
import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from .core import ArgBufferError, StreamingArgBuffer, repair_from_payload


def _demo_payload() -> Dict[str, Any]:
    return {
        "chunks": [
            '{"command": "pytest", ',
            '"args": ["-q", "tests/test_auth.py"], ',
            '"timeout_sec": 30, ',
            '"note": "verify OAuth\\nPKCE',
        ]
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="streaming-tool-arg-repair-buffer",
        description="Buffer streaming JSON tool-call chunks and repair truncated payloads.",
    )
    parser.add_argument("--demo", action="store_true", help="Run built-in truncated tool-call stream demo")
    parser.add_argument("--input", type=str, help="Path to JSON file with 'chunks' or 'raw'")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    if args.demo:
        buf = StreamingArgBuffer()
        for c in _demo_payload()["chunks"]:
            buf.feed(c)
        res = buf.repair()
        if args.json:
            print(json.dumps({"demo": True, **res.to_dict()}, indent=2))
        else:
            print(f"valid={res.valid} repaired={res.was_repaired} parsed={json.dumps(res.parsed)}")
        return 0

    if not args.input:
        parser.error("Provide --input <path> or --demo")

    try:
        payload = json.loads(Path(args.input).read_text(encoding="utf-8"))
        res = repair_from_payload(payload)
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError, ArgBufferError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(res.to_dict(), indent=2))
    else:
        print(f"valid={res.valid} repaired={res.was_repaired} closed={list(res.closed_delimiters)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
