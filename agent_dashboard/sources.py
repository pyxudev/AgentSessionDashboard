"""Claude Code CLI とデスクトップアプリが残すファイルの読み取り(読み取り専用)。

どちらの形式も非公開で、バージョン更新で変わり得る。そのため欠けた項目や
未知の値はエラーにせず「不明」として扱い、読めなかった事実だけを警告に残す。
"""

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

CONTEXT_USAGE_KEYS = (
    "input_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
)
NOTICE_TEXTS = {
    "unreadable": "{path} を読めないため無視しました ({detail})",
    "bad_lines": "{path} の {detail} 行は JSON として読めず、除外しました",
    "missing_home": "{path} がありません。CLAUDE_CONFIG_DIR で場所を指定できます",
}
EDIT_TOOLS = ("Edit", "MultiEdit", "NotebookEdit", "Write")
SUBAGENT_TAIL_BYTES = 256 * 1024
# 件数・容量の大半を占め、集計に使わない行。JSON を解析せずに読み飛ばす。
SKIPPED_LINE_PREFIXES = (
    b'{"type":"api-request',
    b'{"type":"call-started"',
    b'{"type":"file-history',
)


def claude_home() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def desktop_home() -> Path:
    override = os.environ.get("ASD_DESKTOP_DIR")
    if override:
        return Path(override)
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Claude"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "Claude"


def as_dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def as_list(value: Any) -> list:
    return value if isinstance(value, list) else []


def as_text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def as_number(value: Any) -> float:
    is_number = isinstance(value, (int, float)) and not isinstance(value, bool)
    return value if is_number else 0


@dataclass
class Notice:
    """読み取り時の警告。Web 画面が翻訳できるよう、文章ではなく種類で持つ。"""

    code: str
    path: str
    detail: str = ""

    def __str__(self) -> str:
        return NOTICE_TEXTS[self.code].format(path=self.path, detail=self.detail)


def unreadable(path: Path, error: Exception) -> Notice:
    return Notice("unreadable", str(path), type(error).__name__)


def read_json(path: Path, warnings: list[Notice]) -> dict:
    try:
        return as_dict(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return {}  # 一覧取得から読み取りまでの間にセッションが終了した
    except (OSError, ValueError) as error:
        warnings.append(unreadable(path, error))
        return {}


def parse_timestamp(value: Any) -> float:
    try:
        return datetime.fromisoformat(as_text(value)).timestamp()
    except ValueError:
        return 0


def describe_action(block: dict) -> str:
    """ツール呼び出しを短い説明にする。引数の本文は秘密を含み得るので使わない。"""
    args = as_dict(block.get("input"))
    name = as_text(block.get("name")).rpartition("__")[2]
    detail = as_text(args.get("description")) or Path(as_text(args.get("file_path"))).name
    return f"{name}: {detail}" if detail else name


@dataclass
class PlanStep:
    text: str
    status: str = "pending"


@dataclass
class Work:
    """1 つの依頼に対して立てた計画と、その結果。"""

    id: str
    title: str
    started: float
    updated: float
    steps: list[PlanStep] = field(default_factory=list)
    recap: str = ""
    closed: bool = False

    @property
    def is_done(self) -> bool:
        return all(step.status == "completed" for step in self.steps)


class Plan:
    """作業計画ツールの呼び出しを順に適用し、依頼ごとの計画を復元する。"""

    def __init__(self) -> None:
        self.works: list[Work] = []
        self.recap = ""
        self.recap_at = 0.0
        self.is_recap_latest = False  # 結果の後に、次の依頼が来ていない
        # taskId は依頼をまたぐ通し番号なので、作業ごとの手順とは別に対応を持つ。
        self._tasks: list[tuple[Work, PlanStep]] = []
        self._has_new_request = False

    def note_request(self) -> None:
        """利用者の新しい依頼。次に立てる計画は、前の計画の修正ではない。"""
        self._has_new_request = True
        self.is_recap_latest = False
        if self.works and self.works[-1].is_done:
            self.works[-1].closed = True

    def apply(self, tool: str, args: dict, call_id: str = "", timestamp: float = 0) -> None:
        if tool.endswith("ccd_turn__update_plan"):
            self._update_plan(args, call_id, timestamp)
        elif tool.endswith("ccd_turn__wrap_up"):
            self._wrap_up(args, timestamp)
        elif tool == "TodoWrite":
            self._replace(as_list(args.get("todos")), "", call_id, timestamp)
        elif tool == "TaskCreate":
            self._create_task(args, call_id, timestamp)
        elif tool == "TaskUpdate":
            self._update_task(args, timestamp)

    @property
    def steps(self) -> list[PlanStep]:
        """最新の計画の手順。"""
        return self.works[-1].steps if self.works else []

    @property
    def done(self) -> int:
        return sum(step.status == "completed" for step in self.steps)

    @property
    def current(self) -> str:
        for wanted in ("in_progress", "pending"):
            for step in self.steps:
                if step.status == wanted:
                    return step.text
        return ""

    def _touch(self, work: Work, timestamp: float) -> None:
        """計画が進んだ。依頼の後でも、最新の計画が進んだなら、その続きをしている。"""
        if not work.closed:
            work.updated = timestamp
        if self.works and work is self.works[-1]:
            self._has_new_request = False

    def _replace(self, items: list, title: str, call_id: str, timestamp: float) -> None:
        if not items:
            return  # 一覧の片付け。済んだ作業の記録は残す。
        steps = [
            PlanStep(as_text(i.get("content")), as_text(i.get("status")) or "pending")
            for i in map(as_dict, items)
        ]
        latest = self.works[-1] if self.works else None
        is_same_list = [s.text for s in self.steps] == [s.text for s in steps]
        if latest and not latest.closed and (is_same_list or not self._has_new_request):
            latest.steps = steps
            latest.title = title or latest.title
        else:
            latest = Work(call_id, title, timestamp, timestamp, steps)
            self.works.append(latest)
        self._touch(latest, timestamp)

    def _wrap_up(self, args: dict, timestamp: float) -> None:
        recap = as_text(args.get("recap"))
        if recap:
            self.recap, self.recap_at = recap, timestamp
            self.is_recap_latest = True
        # 新しい依頼の後に計画が進んでいなければ、前の計画の結果ではない。
        if self.works and not self.works[-1].closed and not self._has_new_request:
            latest = self.works[-1]
            latest.recap, latest.updated, latest.closed = recap, timestamp, True
            for step in latest.steps:
                step.status = "completed"

    def _step(self, number: Any) -> PlanStep | None:
        index = parse_index(number)
        return self.steps[index] if 0 <= index < len(self.steps) else None

    def _update_plan(self, args: dict, call_id: str, timestamp: float) -> None:
        self._replace(as_list(args.get("items")), as_text(args.get("intro")), call_id, timestamp)
        before = [step.status for step in self.steps]
        for number in as_list(args.get("done")):
            if step := self._step(number):
                step.status = "completed"
        if args.get("advance") is True:
            self._advance()
        if step := self._step(args.get("start")):
            step.status = "in_progress"
        if before != [step.status for step in self.steps]:
            self._touch(self.works[-1], timestamp)

    def _advance(self) -> None:
        for step in self.steps:
            if step.status == "in_progress":
                step.status = "completed"
                break
        for step in self.steps:
            if step.status == "pending":
                step.status = "in_progress"
                break

    def _create_task(self, args: dict, call_id: str, timestamp: float) -> None:
        latest = self.works[-1] if self.works else None
        continues = latest and self._tasks and self._tasks[-1][0] is latest
        if not continues or latest.closed or self._has_new_request:
            latest = Work(call_id, "", timestamp, timestamp)
            self.works.append(latest)
        step = PlanStep(as_text(args.get("subject")))
        latest.steps.append(step)
        self._tasks.append((latest, step))
        self._touch(latest, timestamp)

    def _update_task(self, args: dict, timestamp: float) -> None:
        index = parse_index(args.get("taskId"))
        status = as_text(args.get("status"))
        if status and 0 <= index < len(self._tasks):
            work, step = self._tasks[index]
            step.status = status
            if status == "deleted":
                work.steps = [s for s in work.steps if s is not step]
                if not work.steps:
                    self.works = [w for w in self.works if w is not work]
            self._touch(work, timestamp)


def parse_index(number: Any) -> int:
    """1 から始まる番号を添字にする。番号でなければ -1。"""
    try:
        return int(number) - 1
    except (TypeError, ValueError):
        return -1


def is_request(row: dict) -> bool:
    """利用者が書いた依頼か。ツールの結果や自動の通知も同じ type で記録される。"""
    if row.get("isMeta") is True or row.get("isCompactSummary") is True:
        return False
    if as_text(as_dict(row.get("origin")).get("kind")) not in ("", "human"):
        return False
    content = as_dict(row.get("message")).get("content")
    if isinstance(content, str):
        return bool(content.strip())
    return any(as_dict(b).get("type") == "text" for b in as_list(content))


class Transcript:
    """1 セッション分の JSONL。追記分だけを読むので、繰り返し更新しても軽い。"""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.session_id = path.stem
        self._reset()

    def _reset(self) -> None:
        self._offset = 0
        self.plan = Plan()
        self.title = ""
        self.model = ""
        self.branch = ""
        self.entrypoint = ""
        self.context_tokens = 0
        self.compactions = 0
        self.last_action = ""
        self.last_activity = 0.0
        self.first_activity = 0.0
        self.last_edit = 0.0
        self.edited_files: set[str] = set()
        self.last_cwd = ""
        self._launch_cwd = ""
        self.bad_lines = 0

    @property
    def cwd(self) -> str:
        return self._launch_cwd or self.last_cwd

    def refresh(self) -> None:
        if self.path.stat().st_size < self._offset:
            self._reset()
        with self.path.open("rb") as stream:
            stream.seek(self._offset)
            for line in stream:
                if not line.endswith(b"\n"):
                    break  # 書き込み途中の行は次回に読む
                self._offset += len(line)
                self._feed(line)

    def _feed(self, line: bytes) -> None:
        if line.startswith(SKIPPED_LINE_PREFIXES) or not line.strip():
            return
        try:
            row = as_dict(json.loads(line))
        except ValueError:
            self.bad_lines += 1
            return
        if row.get("isSidechain") is True:
            return
        self._note_common(row)
        kind = row.get("type")
        if kind == "assistant":
            self._note_assistant(
                as_dict(row.get("message")), parse_timestamp(row.get("timestamp"))
            )
        elif kind == "user" and is_request(row):
            self.plan.note_request()
        elif kind == "custom-title":
            self.title = as_text(row.get("customTitle")) or self.title
        elif kind == "relocated":
            self._note_cwd(as_text(row.get("relocatedCwd")))
        elif kind == "system" and row.get("subtype") == "compact_boundary":
            meta = as_dict(row.get("compactMetadata"))
            self.compactions += 1
            self.context_tokens = int(as_number(meta.get("postTokens")))

    def _note_common(self, row: dict) -> None:
        self._note_cwd(as_text(row.get("cwd")))
        self.branch = as_text(row.get("gitBranch")) or self.branch
        self.entrypoint = as_text(row.get("entrypoint")) or self.entrypoint
        if row.get("type") in ("user", "assistant"):
            timestamp = parse_timestamp(row.get("timestamp"))
            self.last_activity = max(self.last_activity, timestamp)
            self.first_activity = self.first_activity or timestamp

    def _note_cwd(self, cwd: str) -> None:
        if not cwd:
            return
        self.last_cwd = cwd
        # 記録上の cwd は会話中の cd で変わる。保存先フォルダー名は起動フォルダーの
        # パスから作られるので、それと一致する cwd をプロジェクトの場所とみなす。
        if re.sub(r"[^A-Za-z0-9]", "-", cwd) == self.path.parent.name:
            self._launch_cwd = cwd

    def _note_assistant(self, message: dict, timestamp: float) -> None:
        usage = as_dict(message.get("usage"))
        tokens = int(sum(as_number(usage.get(key)) for key in CONTEXT_USAGE_KEYS))
        if tokens:  # API エラー時の合成メッセージは 0 なので採用しない
            self.context_tokens = tokens
            self.model = as_text(message.get("model")) or self.model
        for block in map(as_dict, as_list(message.get("content"))):
            if block.get("type") == "tool_use":
                self.last_action = describe_action(block)
                name, args = as_text(block.get("name")), as_dict(block.get("input"))
                self.plan.apply(name, args, as_text(block.get("id")), timestamp)
                path = as_text(args.get("file_path")) or as_text(args.get("notebook_path"))
                if name in EDIT_TOOLS and self._is_project_file(path):
                    self.last_edit = max(self.last_edit, timestamp)
                    self.edited_files.add(path)

    def _is_project_file(self, path: str) -> bool:
        """メモや一時ファイルなど、プロジェクトの外への書き込みを除く。"""
        return bool(self.cwd) and Path(path).is_relative_to(self.cwd)


@dataclass
class Subagent:
    kind: str
    description: str
    finished: bool
    last_activity: float = 0
    last_action: str = ""


def read_last_action(path: Path) -> str:
    """記録の末尾だけを読み、最後のツール呼び出しを返す。"""
    with path.open("rb") as stream:
        size = stream.seek(0, os.SEEK_END)
        stream.seek(max(0, size - SUBAGENT_TAIL_BYTES))
        lines = stream.read().splitlines()
    for line in reversed(lines):
        try:
            row = as_dict(json.loads(line))
        except ValueError:
            continue  # 切り出しの先頭や、書き込み途中の行
        for block in map(as_dict, as_list(as_dict(row.get("message")).get("content"))):
            if block.get("type") == "tool_use":
                return describe_action(block)
    return ""


def read_subagents(transcript: Path, warnings: list[Notice]) -> list[Subagent]:
    folder = transcript.with_suffix("") / "subagents"
    agents = []
    for path in sorted(folder.rglob("agent-*.meta.json")):
        meta = read_json(path, warnings)
        finished = meta.get("finished") is True
        log = path.with_name(path.name.removesuffix(".meta.json") + ".jsonl")
        try:
            last_activity = log.stat().st_mtime
            last_action = "" if finished else read_last_action(log)
        except OSError:  # 起動直後で、記録がまだ作られていない
            last_activity, last_action = path.stat().st_mtime, ""
        agents.append(
            Subagent(
                kind=as_text(meta.get("agentType")),
                description=as_text(meta.get("description")),
                finished=finished,
                last_activity=last_activity,
                last_action=last_action,
            )
        )
    return agents


@dataclass
class LiveProcess:
    session_id: str
    cwd: str
    status: str
    name: str
    entrypoint: str
    waiting_for: str
    started_at: float
    updated_at: float
    verified: bool  # False: 別の PID 名前空間のため生存確認ができない


def process_is_alive(pid: int, start_time: str, domain: str) -> bool | None:
    """生存していれば True、終了済みなら False、確認できなければ None。"""
    try:
        own_namespace = os.readlink("/proc/self/ns/pid")
    except OSError:
        own_namespace = ""
    if own_namespace and "pid:[" in domain and not domain.endswith(own_namespace):
        return None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return True  # macOS など /proc がない環境
    # PID の再利用を見分ける。プロセス名に空白や括弧が入り得るので最後の ")" で区切る。
    actual_start = stat.rpartition(")")[2].split()[19]
    return not start_time or actual_start == start_time


def read_live_processes(home: Path, warnings: list[Notice]) -> dict[str, LiveProcess]:
    live: dict[str, LiveProcess] = {}
    # 同じフォルダーの *.key は接続用トークンなので、対象は *.json に限る。
    for path in sorted((home / "sessions").glob("*.json")):
        row = read_json(path, warnings)
        pid = int(as_number(row.get("pid")))
        session_id = as_text(row.get("sessionId"))
        if pid <= 0 or not session_id:
            continue
        alive = process_is_alive(
            pid, str(row.get("procStart") or ""), as_text(row.get("pidDomain"))
        )
        if alive is False:
            continue
        process = LiveProcess(
            session_id=session_id,
            cwd=as_text(row.get("cwd")),
            status=as_text(row.get("status")),
            name=as_text(row.get("name")),
            entrypoint=as_text(row.get("entrypoint")),
            waiting_for=as_text(row.get("waitingFor")),
            started_at=as_number(row.get("startedAt")) / 1000,
            updated_at=as_number(row.get("statusUpdatedAt")) / 1000,
            verified=alive is True,
        )
        known = live.get(session_id)
        if known is None or process.updated_at > known.updated_at:
            live[session_id] = process
    return live


@dataclass
class DesktopSession:
    session_id: str
    cwd: str
    title: str
    model: str
    archived: bool
    last_activity: float
    category: str
    summary: str
    needs_action: str
    prior_ids: list[str] = field(default_factory=list)


def read_desktop_sessions(home: Path, warnings: list[Notice]) -> list[DesktopSession]:
    sessions = []
    for path in sorted((home / "claude-code-sessions").rglob("local_*.json")):
        row = read_json(path, warnings)
        session_id = as_text(row.get("cliSessionId"))
        if not session_id:
            continue
        # 要約は返答ごとに作られる。最新の返答に対するものでなければ判定に使わない。
        is_current = row.get("postTurnSummaryFor") == row.get("lastAssistantUuid")
        summary = as_dict(row.get("postTurnSummary")) if is_current else {}
        recap = as_text(as_dict(row.get("turnWrapUp")).get("description"))
        sessions.append(
            DesktopSession(
                session_id=session_id,
                cwd=as_text(row.get("originCwd")) or as_text(row.get("cwd")),
                title=as_text(row.get("title")),
                model=as_text(row.get("model")),
                archived=row.get("isArchived") is True,
                last_activity=as_number(row.get("lastActivityAt")) / 1000,
                category=as_text(summary.get("status_category")),
                summary=recap or as_text(summary.get("status_detail")),
                needs_action=as_text(summary.get("needs_action")),
                prior_ids=[
                    i for i in as_list(row.get("priorCliSessionIds")) if as_text(i)
                ],
            )
        )
    return sessions
