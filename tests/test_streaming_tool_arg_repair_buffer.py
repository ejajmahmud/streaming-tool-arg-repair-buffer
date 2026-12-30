import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from streaming_tool_arg_repair_buffer import (
    ArgBufferError,
    StreamingArgBuffer,
    repair_truncated_json,
)
from streaming_tool_arg_repair_buffer.cli import main


class TestStreamingToolArgRepairBuffer(unittest.TestCase):
    def test_valid_complete_stream_requires_no_repair(self):
        buf = StreamingArgBuffer()
        buf.feed('{"path": "a.py", ')
        buf.feed('"line": 12}')
        res = buf.repair()
        self.assertTrue(res.valid)
        self.assertFalse(res.was_repaired)
        self.assertEqual(res.parsed, {"path": "a.py", "line": 12})

    def test_repairs_mid_string_and_trailing_escape(self):
        res = repair_truncated_json('{"msg": "hello \\')
        self.assertTrue(res.valid)
        self.assertTrue(res.was_repaired)
        self.assertEqual(res.parsed, {"msg": "hello "})

    def test_repairs_dangling_colon_comma_and_nested_brackets(self):
        r1 = repair_truncated_json('{"items": [1, 2, {"a": ')
        self.assertEqual(r1.parsed, {"items": [1, 2, {"a": None}]})

        r2 = repair_truncated_json('{"a": 1, "b": 2,')
        self.assertEqual(r2.parsed, {"a": 1, "b": 2})

        r3 = repair_truncated_json('{"flag": tr')
        self.assertEqual(r3.parsed, {"flag": True})

    def test_repairs_key_without_colon_and_incomplete_unicode_escape(self):
        r1 = repair_truncated_json('{"a": 1, "orphan_key"')
        self.assertEqual(r1.parsed, {"a": 1, "orphan_key": None})

        r2 = repair_truncated_json('{"sym": "\\u00')
        self.assertTrue(r2.valid)
        self.assertIn("sym", r2.parsed)

    def test_preview_and_buffer_errors(self):
        buf = StreamingArgBuffer(max_bytes=128)
        buf.feed('{"repo": "ai-daily", "files": ["a.py"')
        prev = buf.preview()
        self.assertEqual(prev["repo"], "ai-daily")
        self.assertEqual(prev["files"], ["a.py"])

        with self.assertRaises(ArgBufferError):
            StreamingArgBuffer().repair()
        with self.assertRaises(ArgBufferError):
            buf.feed("x" * 200)

    def test_cli_demo_and_input_file(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["--demo", "--json"])
        self.assertEqual(rc, 0)
        out = json.loads(buf.getvalue())
        self.assertTrue(out["demo"])
        self.assertTrue(out["was_repaired"])
        self.assertEqual(out["parsed"]["command"], "pytest")

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "stream.json"
            p.write_text(json.dumps({"chunks": ['{"k": [10, 20']}), encoding="utf-8")
            out2 = io.StringIO()
            with redirect_stdout(out2):
                rc2 = main(["--input", str(p), "--json"])
            self.assertEqual(rc2, 0)
            self.assertEqual(json.loads(out2.getvalue())["parsed"], {"k": [10, 20]})


if __name__ == "__main__":
    unittest.main()
