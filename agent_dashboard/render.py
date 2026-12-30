"""端末向けの表示と JSON 出力。"""

from __future__ import annotations

import unicodedata
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from . import model
from .model import Project, Session
from .sources import Subagent, Work
from .status_store import AUTOMATIC_LABEL, UNSET, label

STATE_COLORS = {
    model.NEEDS_INPUT: "31",
    model.WORKING: "32",
    model.REVIEW: "33",
    model.IDLE: "36",
    model.DONE: "34",
}
STATUS_COLORS = {
    "consulting": "35",
    "development": "32",
    "modification": "33",
    "maintenance": "36",
    "on-hold": "90",
    "completed": "34",
}
STEP_MARKS = {"completed": "✔", "in_progress": "▶"}
WORK_MARKS = {model.DONE: "✔", model.WORKING: "▶", model.STOPPED: "■"}
WORKS_IN_DETAIL = 10
SESSIONS_PER_PROJECT = 5
CONTEXT_WARNING_RATIO = 0.8


def clean(text: str) -> str:
    """制御文字を除く。タイトルなどに含まれる端末制御を実行させないため。"""
    flat = " ".join(text.split())
    return "".join(c for c in flat if not unicodedata.category(c).startswith("C"))


def char_width(char: str) -> int:
    if unicodedata.combining(char):
        return 0
    return 2 if unicodedata.east_asian_width(char) in "WF" else 1


def text_width(text: str) -> int:
    return sum(map(char_width, text))


def fit(text: str, width: int) -> str:
    """表示幅に合わせて切り詰め、足りなければ空白で埋める。"""
    text = clean(text)
    if text_width(text) > width:
        kept, used = "", 0
        for char in text:
            if used + char_width(char) > width - 1:
                break
            kept += char
            used += char_width(char)
        text = kept + "…" if width > 0 else ""
    return text + " " * (width - text_width(text))


def relative_time(timestamp: float, now: float) -> str:
    if not timestamp:
        return "不明"
    minutes = int(max(0, now - timestamp) // 60)
    if minutes < 1:
        return "たった今"
    if minutes < 60:
        return f"{minutes}分前"
    if minutes < 60 * 24:
        return f"{minutes // 60}時間前"
    return f"{minutes // (60 * 24)}日前"


def short_path(path: str) -> str:
    home = str(Path.home())
    return "~" + path[len(home) :] if path.startswith(home + "/") else path


def status_text(project: Project) -> str:
    is_judged = project.automatic and project.status != UNSET
    return label(project.status) + (f"・{AUTOMATIC_LABEL}" if is_judged else "")


def progress_text(session: Session) -> str:
    total = len(session.plan)
    if not total:
        return "計画なし"
    filled = session.plan_done * 5 // total
    return f"{'█' * filled}{'░' * (5 - filled)} {session.plan_done}/{total}"


def context_text(session: Session) -> str:
    ratio = session.context_ratio
    if ratio is None:
        return "—"
    return f"{ratio:.0%} ({session.context_tokens / 1000:.0f}k)"


class Renderer:
    def __init__(self, width: int, color: bool, now: float) -> None:
        self.width = max(width, 60)
        self.color = color
        self.now = now

    def dashboard(self, projects: list[Project], show_all: bool) -> str:
        sessions = [s for p in projects for s in p.sessions]
        counts = "  ".join(
            self._paint(f"{name} {count}", STATE_COLORS.get(state, "0"))
            for state, name in model.STATE_LABELS.items()
            if (count := sum(s.state == state for s in sessions))
        )
        clock = datetime.fromtimestamp(self.now).strftime("%Y-%m-%d %H:%M:%S")
        lines = [
            self._paint("Agent Session Dashboard", "1") + f"  {clock}",
            f"プロジェクト {len(projects)}  セッション {len(sessions)}  {counts}".rstrip(),
        ]
        if not projects:
            lines += ["", "表示できるプロジェクトがありません"]
        for project in projects:
            lines += ["", *self._project_block(project, show_all)]
        return "\n".join(lines)

    def project_detail(self, project: Project) -> str:
        lines = [self._heading(project), *self._overview(project)]
        if not project.sessions:
            lines.append("  セッションはありません")
        for session in project.sessions:
            lines += ["", *self._session_detail(session)]
        return "\n".join(lines)

    def _overview(self, project: Project) -> list[str]:
        lines = []
        if project.about:
            lines += [f"  {clean(line)}" for line in project.about.text.splitlines()]
        works = project.works
        if works:
            done = sum(state == model.DONE for _, state in works)
            lines += ["", f"  プロジェクト全体のプラン 完了 {done} / {len(works)} 件"]
            lines += [
                f"    {WORK_MARKS[state]} {fit(work_title(work), self.width - 20).rstrip()}"
                f"  {relative_time(work.updated, self.now)}"
                for work, state in works[:WORKS_IN_DETAIL]
            ]
            if len(works) > WORKS_IN_DETAIL:
                lines.append(f"    ほか {len(works) - WORKS_IN_DETAIL} 件")
        summary, _ = project.summary
        if summary:
            lines += ["", f"  直近の要約: {clean(summary)}"]
        return lines

    def _paint(self, text: str, code: str) -> str:
        return f"\x1b[{code}m{text}\x1b[0m" if self.color else text

    def _state(self, session: Session) -> str:
        name = model.STATE_LABELS[session.state] + (
            "" if session.state_verified else "?"
        )
        return self._paint(
            f"● {fit(name, 9)}", STATE_COLORS.get(session.state, "90")
        )

    def _context(self, session: Session) -> str:
        text = fit(context_text(session), 12)
        is_high = (session.context_ratio or 0) >= CONTEXT_WARNING_RATIO
        return self._paint(text, "31") if is_high else text

    def _heading(self, project: Project) -> str:
        status = self._paint(
            f"[{status_text(project)}]", STATUS_COLORS.get(project.status, "90")
        )
        name = self._paint(clean(project.name), "1")
        plain = f"■ {clean(project.name)} [{status_text(project)}]  "
        location = (
            f"{relative_time(project.last_activity, self.now)}  "
            f"{clean(short_path(project.path))}"
        )
        detail = fit(location, max(self.width - text_width(plain), 0)).rstrip()
        return f"■ {name} {status}  {self._paint(detail, '90')}"

    def _project_block(self, project: Project, show_all: bool) -> list[str]:
        shown = project.sessions if show_all else project.sessions[:SESSIONS_PER_PROJECT]
        lines = [self._heading(project)]
        lines += [self._session_row(session) for session in shown]
        hidden = len(project.sessions) - len(shown)
        if hidden:
            lines.append(self._paint(f"  ほか {hidden} 件 (--all で表示)", "90"))
        return lines

    def _session_row(self, session: Session) -> str:
        # 状態・進捗・コンテキスト・時刻の列と区切りを除いた残りを配分する。
        rest = self.width - 2 - 11 - 12 - 12 - 8 - 5 * 2
        title_width = max(rest * 3 // 5, 10)
        step_width = max(rest - title_width, 0)
        agents = session.active_subagents
        step = f"[子Agent {agents}] " if agents else ""
        step += session.needs_action or session.current_step
        columns = [
            self._state(session),
            fit(session.title, title_width),
            fit(progress_text(session), 12),
            self._context(session),
            fit(relative_time(session.last_activity, self.now), 8),
            fit(step, step_width),
        ]
        return ("  " + "  ".join(columns)).rstrip()

    def _session_detail(self, session: Session) -> list[str]:
        limit = f"{model.context_window(session.model) // 1000}k"
        facts = [
            ("種別", "デスクトップ" if session.source == "desktop" else "CLI"),
            ("起動", "起動中" if session.running else "終了"),
            ("モデル", session.model or "不明"),
            ("ブランチ", session.branch or "—"),
            ("コンテキスト", f"{context_text(session)} / 上限 {limit}"),
            ("自動・手動圧縮", f"{session.compactions} 回"),
            ("最終活動", relative_time(session.last_activity, self.now)),
            ("進捗", progress_text(session)),
        ]
        if session.subagents:
            facts.append(
                (
                    "子Agent",
                    f"実行中 {session.active_subagents} / 累計 {len(session.subagents)}",
                )
            )
        if session.needs_action:
            facts.append(("必要な対応", session.needs_action))
        if summary := session.latest_summary[0]:
            facts.append(("直近の要約", summary))
        lines = [f"  {self._state(session)} {self._paint(clean(session.title), '1')}"]
        lines.append(self._paint(f"    ID {clean(session.id)}", "90"))
        lines += [f"    {fit(name, 16)}{clean(value)}" for name, value in facts]
        lines += [
            f"      {STEP_MARKS.get(step.status, '・')} {clean(step.text)}"
            for step in session.plan
        ]
        if session.active_subagents:
            lines += [
                f"      ↳ {clean(agent.kind) or '不明'}: {clean(agent.description)}"
                for agent in session.subagents
                if session.is_subagent_active(agent)
            ]
        return lines


def work_title(work: Work) -> str:
    return work.title or (work.steps[0].text if work.steps else "")


def iso_time(timestamp: float) -> str | None:
    if not timestamp:
        return None
    return datetime.fromtimestamp(timestamp).astimezone().isoformat(timespec="seconds")


def subagent_json(session: Session, agent: Subagent) -> dict:
    if session.is_subagent_active(agent):
        state = "working"
    else:
        state = "done" if agent.finished else "interrupted"
    return {
        "kind": agent.kind or None,
        "description": agent.description or None,
        "state": state,
        "action": agent.last_action or None,
        "last_activity": iso_time(agent.last_activity),
    }


def session_json(session: Session) -> dict:
    return {
        "id": session.id,
        "title": session.title,
        "untitled": session.untitled,
        "source": session.source,
        "state": session.state,
        "state_verified": session.state_verified,
        "running": session.running,
        "model": session.model or None,
        "branch": session.branch or None,
        "last_activity": iso_time(session.last_activity),
        "context": {
            "tokens": session.context_tokens or None,
            "window": model.context_window(session.model),
            "compactions": session.compactions,
        },
        "progress": {
            "done": session.plan_done,
            "total": len(session.plan),
            "current": session.current_step or None,
            "action": session.current_action or None,
            "steps": [{"text": s.text, "status": s.status} for s in session.plan],
        },
        "subagents": {
            "active": session.active_subagents,
            "total": len(session.subagents),
            "items": [subagent_json(session, agent) for agent in session.subagents],
        },
        "needs_action": session.needs_action or None,
        "summary": session.latest_summary[0] or None,
    }


def work_json(work: Work, state: str) -> dict:
    return {
        "id": work.id,
        "title": work_title(work),
        "state": state,
        "started": iso_time(work.started),
        "updated": iso_time(work.updated),
        "recap": work.recap or None,
        "steps": [{"text": s.text, "status": s.status} for s in work.steps],
    }


def project_json(project: Project) -> dict:
    summary, summary_at = project.summary
    return {
        "name": project.name,
        # name は同名のプロジェクトを区別するため、親フォルダーが付くことがある。
        "title": Path(project.path).name or project.path,
        "path": project.path,
        "status": project.status,
        "status_label": label(project.status),
        "status_automatic": project.automatic,
        "about": asdict(project.about) if project.about else None,
        "summary": summary or None,
        "summary_at": iso_time(summary_at),
        "first_activity": iso_time(project.first_activity),
        "last_activity": iso_time(project.last_activity),
        "edited_files": len(project.edited_files),
        "works": [work_json(work, state) for work, state in project.works],
        "sessions": [session_json(session) for session in project.sessions],
    }
