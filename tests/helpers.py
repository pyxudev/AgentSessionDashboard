"""テスト用の架空の Claude フォルダーを作る。"""

import json
import re
import tempfile
import unittest
from pathlib import Path

TIME = "2026-01-02T03:04:05Z"


def assistant(tokens=0, tools=(), **extra):
    return {
        "type": "assistant",
        "timestamp": TIME,
        "message": {
            "model": "claude-test",
            "usage": {"input_tokens": 1, "cache_read_input_tokens": tokens - 1}
            if tokens
            else {},
            "content": [
                {"type": "tool_use", "name": name, "input": args} for name, args in tools
            ],
        },
        **extra,
    }


class FakeHomeTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.claude = self.root / "claude"
        self.desktop = self.root / "desktop"
        (self.claude / "sessions").mkdir(parents=True)

    def write_transcript(self, session_id, cwd, rows, folder_cwd=None):
        name = re.sub(r"[^A-Za-z0-9]", "-", folder_cwd or cwd)
        path = self.claude / "projects" / name / f"{session_id}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        first = {"type": "user", "timestamp": TIME, "cwd": cwd, "entrypoint": "cli"}
        path.write_text("".join(json.dumps(r) + "\n" for r in [first, *rows]))
        return path

    def write_live(self, session_id, pid, **extra):
        row = {"sessionId": session_id, "pid": pid, "status": "busy", **extra}
        (self.claude / "sessions" / f"{pid}.json").write_text(json.dumps(row))

    def write_desktop(self, session_id, cwd, **extra):
        path = self.desktop / "claude-code-sessions" / "a" / f"local_{session_id}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"cliSessionId": session_id, "originCwd": cwd, **extra}))
