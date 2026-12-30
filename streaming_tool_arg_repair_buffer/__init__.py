"""Streaming Tool Arg Repair Buffer for incremental JSON tool-call streams."""
from .core import (
    ArgBufferError,
    LexicalState,
    RepairResult,
    StreamingArgBuffer,
    repair_from_payload,
    repair_truncated_json,
)

__version__ = "0.1.0"
__all__ = [
    "ArgBufferError",
    "LexicalState",
    "RepairResult",
    "StreamingArgBuffer",
    "repair_from_payload",
    "repair_truncated_json",
]
