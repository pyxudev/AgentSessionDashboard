"""読み取った情報をセッションとプロジェクトにまとめる。"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import sources
from .about import About, read_about
from .sources import (
    DesktopSession,
    LiveProcess,
    Notice,
    PlanStep,
    Subagent,
    Transcript,
    Work,
)
from .status_store import UNSET, ManualStatus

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

ON_HOLD_AFTER_DAYS = 7

UNTITLED_PREFIX = "(無題 "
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
    untitled: bool = False
    state_verified: bool = True
    running: bool = False
    process_started: float = 0
    model: str = ""
    branch: str = ""
    last_activity: float = 0
    first_activity: float = 0
    last_edit: float = 0
    edited_files: set[str] = field(default_factory=set)
    works: list[Work] = field(default_factory=list)
    recap: str = ""
    recap_at: float = 0
    is_recap_latest: bool = False
    context_tokens: int = 0
    compactions: int = 0
    plan: list[PlanStep] = field(default_factory=list)
    plan_done: int = 0
    current_step: str = ""
    current_action: str = ""
    summary: str = ""
    needs_action: str = ""
    subagents: list[Subagent] = field(default_factory=list)

    @property
    def latest_summary(self) -> tuple[str, float]:
        """直近の (要約, 時刻)。アプリの要約は最新の応答に対する短いもの。"""
        if self.recap and (self.is_recap_latest or not self.summary):
            return self.recap, self.recap_at
        return self.summary, self.last_activity

    @property
    def context_ratio(self) -> float | None:
        if not self.context_tokens:
            return None
        return self.context_tokens / context_window(self.model)

    @property
    def active_subagents(self) -> int:
        return sum(map(self.is_subagent_active, self.subagents))

    def is_subagent_active(self, agent: Subagent) -> bool:
        # 子はバックグラウンドで動くため、親が待機中でも作業していることがある。
        # 今のプロセスの起動前で止まった未完了の記録は、中断された残りとみなす。
        return (
            self.running
            and not agent.finished
            and agent.last_activity >= self.process_started
        )


@dataclass
class Project:
    path: str
    name: str
    status: str
    sessions: list[Session]
    automatic: bool = True
    about: About | None = None

    @property
    def first_activity(self) -> float:
        return min((s.first_activity for s in self.sessions if s.first_activity), default=0)

    @property
    def edited_files(self) -> set[str]:
        return set().union(*(s.edited_files for s in self.sessions))

    @property
    def works(self) -> list[tuple[Work, str]]:
        """全セッションの (作業, 状態)。新しい順。"""
        found: dict[str, tuple[Work, str]] = {}
        for session in self.sessions:
            for work in session.works:
                latest = session.works[-1]
                # Task 系では、次の依頼の計画を立てた後に、前の計画へ戻ることがある。
                is_resumed = work.updated > latest.started and not work.is_done
                is_current = not work.closed and (work is latest or is_resumed)
                if is_current and session.state in (WORKING, NEEDS_INPUT):
                    state = WORKING
                else:
                    state = DONE if work.is_done else STOPPED
                # 分岐したセッションは元の記録を複製するため、同じ呼び出しは 1 件にする。
                known = found.get(work.id)
                if not known or work.updated > known[0].updated:
                    found[work.id] = (work, state)
        return sorted(found.values(), key=lambda pair: pair[0].started, reverse=True)

    @property
    def summary(self) -> tuple[str, float]:
        """直近の (要約, 時刻)。"""
        found = [s.latest_summary for s in self.sessions if s.latest_summary[0]]
        return max(found, key=lambda pair: pair[1], default=("", 0))

    @property
    def last_activity(self) -> float:
        return max((s.last_activity for s in self.sessions), default=0)

    @property
    def is_active(self) -> bool:
        return any(s.state in ACTIVE_STATES for s in self.sessions)


def project_root(cwd: str) -> str:
    """Claude Code が作る worktree は元のプロジェクトに含める。"""
    return cwd.partition("/.claude/worktrees/")[0].rstrip("/") or cwd


def decide_status(
    manual: ManualStatus | None, sessions: list[Session], now: float
) -> tuple[str, bool]:
    """(ステータス, 自動で決めたか)。

    保守中と完了済みは記録から分からないため、自動では付けない。
    """
    last_activity = max((s.last_activity for s in sessions), default=0)
    last_edit = max((s.last_edit for s in sessions), default=0)
    is_reopened = (
        manual is not None
        and manual.status == "completed"
        and 0 < manual.since < last_edit
    )
    if manual and not is_reopened:
        return manual.status, False
    if not last_activity:
        return UNSET, True
    if now - last_activity >= ON_HOLD_AFTER_DAYS * 24 * 60 * 60:
        return "on-hold", True
    if is_reopened:
        return "modification", True
    return "development" if last_edit else "consulting", True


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
    earlier: list[Transcript],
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
        or f"{UNTITLED_PREFIX}{session_id[:8]})"
    )
    entrypoint = (transcript.entrypoint if transcript else "") or (
        live.entrypoint if live else ""
    )
    is_desktop = desktop is not None or entrypoint == "claude-desktop"
    session = Session(
        id=session_id,
        project_path=project_root(cwd),
        title=title,
        untitled=title.startswith(UNTITLED_PREFIX),
        source="desktop" if is_desktop else "cli",
        state=decide_state(live, desktop),
        state_verified=live is None or live.verified,
        running=live is not None,
        process_started=live.started_at if live else 0,
        subagents=subagents,
    )
    # 会話 ID を切り替えた場合は、切り替える前の記録も同じ作業として数える。
    history = [*earlier, *([transcript] if transcript else [])]
    for part in history:
        session.last_edit = max(session.last_edit, part.last_edit)
        session.edited_files |= part.edited_files
        session.works += part.plan.works
        session.is_recap_latest = part.plan.is_recap_latest
        if part.plan.recap_at >= session.recap_at:
            session.recap, session.recap_at = part.plan.recap, part.plan.recap_at
    session.first_activity = min(
        (part.first_activity for part in history if part.first_activity), default=0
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
        if session.state == WORKING:
            session.current_action = transcript.last_action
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
        self.warnings: list[Notice] = []
        self._transcripts: dict[Path, Transcript] = {}

    def projects(self, manual: dict[str, ManualStatus]) -> list[Project]:
        self.warnings = []
        if not self.claude_home.is_dir():
            self.warnings.append(Notice("missing_home", str(self.claude_home)))
        grouped: dict[str, list[Session]] = {path: [] for path in manual}
        for session in self._sessions():
            grouped.setdefault(session.project_path, []).append(session)
        names = display_names(list(grouped))
        order = list(STATE_LABELS)
        now = time.time()
        projects = []
        for path, sessions in grouped.items():
            status, automatic = decide_status(manual.get(path), sessions, now)
            sessions.sort(key=lambda s: (order.index(s.state), -s.last_activity))
            about = read_about(Path(path), self.warnings)
            projects.append(
                Project(path, names[path], status, sessions, automatic, about)
            )
        return sorted(projects, key=lambda p: p.last_activity, reverse=True)

    def _sessions(self) -> list[Session]:
        live = sources.read_live_processes(self.claude_home, self.warnings)
        desktop_rows = sources.read_desktop_sessions(self.desktop_home, self.warnings)
        desktop = {row.session_id: row for row in desktop_rows}
        transcripts = self._refresh_transcripts()
        # アプリの 1 セッションが会話 ID を切り替えた場合、古い ID は同じ作業の過去分。
        superseded = {i for row in desktop_rows for i in row.prior_ids} - set(desktop)
        earlier = {
            row.session_id: [
                transcripts[i]
                for i in row.prior_ids
                if i in transcripts and i != row.session_id
            ]
            for row in desktop_rows
        }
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
                earlier.get(session_id, []),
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
                self.warnings.append(sources.unreadable(path, error))
                continue
            if transcript.bad_lines:
                self.warnings.append(
                    Notice("bad_lines", str(path), str(transcript.bad_lines))
                )
            known = latest.get(transcript.session_id)
            if known is None or transcript.last_activity > known.last_activity:
                latest[transcript.session_id] = transcript
        return latest
