"""読み取った情報をセッションとプロジェクトにまとめる。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from . import sources
from .sources import DesktopSession, LiveProcess, PlanStep, Subagent, Transcript
from .status_store import UNSET

WORKING, NEEDS_INPUT, REVIEW, IDLE, DONE, STOPPED, ARCHIVED = (
    "working",
    "needs_input",
    "review",
    "idle",
    "done",
    "stopped",
    "archived",
)
# 一覧での並び順を兼ねる。
STATE_LABELS = {
    NEEDS_INPUT: "要対応",
    WORKING: "作業中",
    REVIEW: "確認待ち",
    IDLE: "待機中",
    DONE: "応答完了",
    STOPPED: "停止",
    ARCHIVED: "保管済み",
}
ACTIVE_STATES = (NEEDS_INPUT, WORKING, REVIEW, IDLE)
SUMMARY_STATES = {"blocked": NEEDS_INPUT, "review_ready": REVIEW, "completed": DONE}

DEFAULT_CONTEXT_WINDOW = 1_000_000
HAIKU_CONTEXT_WINDOW = 200_000


class ConfigError(Exception):
    """環境変数の指定誤り。"""


def context_window(model: str) -> int:
    override = os.environ.get("ASD_CONTEXT_WINDOW")
    if override:
        if not override.isdecimal() or int(override) == 0:
            raise ConfigError(
                f"ASD_CONTEXT_WINDOW={override} は使えません。200000 のような正の整数にしてください"
            )
        return int(override)
    return HAIKU_CONTEXT_WINDOW if "haiku" in model else DEFAULT_CONTEXT_WINDOW


@dataclass
class Session:
    id: str
    project_path: str
    title: str
    source: str
    state: str
    state_verified: bool = True
    running: bool = False
    model: str = ""
    branch: str = ""
    last_activity: float = 0
    context_tokens: int = 0
    compactions: int = 0
    plan: list[PlanStep] = field(default_factory=list)
    plan_done: int = 0
    current_step: str = ""
    summary: str = ""
    needs_action: str = ""
    subagents: list[Subagent] = field(default_factory=list)

    @property
    def context_ratio(self) -> float | None:
        if not self.context_tokens:
            return None
        return self.context_tokens / context_window(self.model)

    @property
    def active_subagents(self) -> int:
        # 親が動いていなければ、未完了の記録は中断された残りとみなす。
        if self.state != WORKING:
            return 0
        return sum(not agent.finished for agent in self.subagents)


@dataclass
class Project:
    path: str
    name: str
    status: str
    sessions: list[Session]

    @property
    def last_activity(self) -> float:
        return max((s.last_activity for s in self.sessions), default=0)

    @property
    def is_active(self) -> bool:
        return any(s.state in ACTIVE_STATES for s in self.sessions)


def project_root(cwd: str) -> str:
    """Claude Code が作る worktree は元のプロジェクトに含める。"""
    return cwd.partition("/.claude/worktrees/")[0].rstrip("/") or cwd


def decide_state(live: LiveProcess | None, desktop: DesktopSession | None) -> str:
    if live and live.status == "busy":
        return WORKING
    if live and live.status == "waiting":
        return NEEDS_INPUT
    if desktop and desktop.archived:
        return ARCHIVED
    if desktop and desktop.category in SUMMARY_STATES:
        return SUMMARY_STATES[desktop.category]
    return IDLE if live else STOPPED


def build_session(
    session_id: str,
    transcript: Transcript | None,
    live: LiveProcess | None,
    desktop: DesktopSession | None,
    subagents: list[Subagent],
) -> Session:
    cwd = (
        (desktop.cwd if desktop else "")
        or (transcript.cwd if transcript else "")
        or (live.cwd if live else "")
        or (transcript.path.parent.name if transcript else "不明")
    )
    title = (
        (desktop.title if desktop else "")
        or (transcript.title if transcript else "")
        or (live.name if live else "")
        or f"(無題 {session_id[:8]})"
    )
    entrypoint = (transcript.entrypoint if transcript else "") or (
        live.entrypoint if live else ""
    )
    is_desktop = desktop is not None or entrypoint == "claude-desktop"
    session = Session(
        id=session_id,
        project_path=project_root(cwd),
        title=title,
        source="desktop" if is_desktop else "cli",
        state=decide_state(live, desktop),
        state_verified=live is None or live.verified,
        running=live is not None,
        subagents=subagents,
    )
    if desktop:
        session.model = desktop.model
        session.last_activity = desktop.last_activity
        session.summary = desktop.summary
        if session.state != WORKING:
            session.needs_action = desktop.needs_action
    if transcript:
        session.model = transcript.model or session.model
        session.branch = transcript.branch
        session.last_activity = max(session.last_activity, transcript.last_activity)
        session.context_tokens = transcript.context_tokens
        session.compactions = transcript.compactions
        session.plan = transcript.plan.steps
        session.plan_done = transcript.plan.done
        session.current_step = transcript.plan.current
    if live:
        session.last_activity = max(session.last_activity, live.updated_at)
        if live.status == "waiting":
            session.needs_action = live.waiting_for or session.needs_action
    return session


def display_names(paths: list[str]) -> dict[str, str]:
    """通常は末尾のフォルダー名。重複するものだけ親フォルダーを付ける。"""
    names = [Path(path).name or path for path in paths]
    return {
        path: name if names.count(name) == 1 else f"{Path(path).parent.name}/{name}"
        for path, name in zip(paths, names)
    }


class Dashboard:
    """集計の入口。インスタンスを使い回すと、会話記録は追記分だけを読む。"""

    def __init__(self, claude_home: Path, desktop_home: Path) -> None:
        self.claude_home = claude_home
        self.desktop_home = desktop_home
        self.warnings: list[str] = []
        self._transcripts: dict[Path, Transcript] = {}

    def projects(self, statuses: dict[str, str]) -> list[Project]:
        self.warnings = []
        if not self.claude_home.is_dir():
            self.warnings.append(
                f"{self.claude_home} がありません。CLAUDE_CONFIG_DIR で場所を指定できます"
            )
        grouped: dict[str, list[Session]] = {path: [] for path in statuses}
        for session in self._sessions():
            grouped.setdefault(session.project_path, []).append(session)
        names = display_names(list(grouped))
        order = list(STATE_LABELS)
        projects = [
            Project(
                path=path,
                name=names[path],
                status=statuses.get(path, UNSET),
                sessions=sorted(
                    sessions, key=lambda s: (order.index(s.state), -s.last_activity)
                ),
            )
            for path, sessions in grouped.items()
        ]
        return sorted(projects, key=lambda p: p.last_activity, reverse=True)

    def _sessions(self) -> list[Session]:
        live = sources.read_live_processes(self.claude_home, self.warnings)
        desktop_rows = sources.read_desktop_sessions(self.desktop_home, self.warnings)
        desktop = {row.session_id: row for row in desktop_rows}
        transcripts = self._refresh_transcripts()
        # アプリの 1 セッションが会話 ID を切り替えた場合、古い ID は同じ作業の過去分。
        superseded = {i for row in desktop_rows for i in row.prior_ids} - set(desktop)
        ids = (set(transcripts) | set(live) | set(desktop)) - superseded
        return [
            build_session(
                session_id,
                transcripts.get(session_id),
                live.get(session_id),
                desktop.get(session_id),
                sources.read_subagents(transcripts[session_id].path, self.warnings)
                if session_id in transcripts
                else [],
            )
            for session_id in sorted(ids)
        ]

    def _refresh_transcripts(self) -> dict[str, Transcript]:
        latest: dict[str, Transcript] = {}
        for path in (self.claude_home / "projects").glob("*/*.jsonl"):
            transcript = self._transcripts.setdefault(path, Transcript(path))
            try:
                transcript.refresh()
            except OSError as error:
                self.warnings.append(
                    f"{path} を読めないため無視しました ({type(error).__name__})"
                )
                continue
            if transcript.bad_lines:
                self.warnings.append(
                    f"{path} の {transcript.bad_lines} 行は JSON として読めず、除外しました"
                )
            known = latest.get(transcript.session_id)
            if known is None or transcript.last_activity > known.last_activity:
                latest[transcript.session_id] = transcript
        return latest
