"""手動で選んだプロジェクトステータスの保存。自動判定の結果は保存しない。"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .sources import parse_timestamp

STATUSES = {
    "consulting": "コンサル中",
    "development": "開発作業中",
    "modification": "改修中",
    "maintenance": "保守中",
    "on-hold": "保留中",
    "completed": "完了済み",
}
UNSET = "unset"  # 手動の設定がない、または記録がなく判定できない
UNSET_LABEL = "未設定"
AUTOMATIC_LABEL = "自動"
CLEARING_WORDS = (UNSET, UNSET_LABEL, "auto", AUTOMATIC_LABEL)


@dataclass(frozen=True)
class ManualStatus:
    status: str
    since: float = 0  # 選んだ時刻。記録がなければ 0


class StatusError(Exception):
    """利用者に伝えて終了すべき、ステータス関連の問題。"""


def label(status: str) -> str:
    return STATUSES.get(status, UNSET_LABEL)


def parse_status(text: str) -> str:
    wanted = text.strip().lower()
    if wanted in CLEARING_WORDS:
        return UNSET
    for key, name in STATUSES.items():
        if wanted in (key, name, name.removesuffix("中")):
            return key
    choices = "、".join(f"{name} ({key})" for key, name in STATUSES.items())
    raise StatusError(
        f"ステータス「{text}」は使えません。次から選んでください: "
        f"{choices}。自動判定に戻すには {AUTOMATIC_LABEL} (auto)"
    )


def default_path() -> Path:
    override = os.environ.get("ASD_DATA_DIR")
    folder = Path(override) if override else Path(__file__).resolve().parent.parent / "data"
    return folder / "project-status.json"


class StatusStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> dict[str, ManualStatus]:
        """プロジェクトのパス → 手動で選んだステータス。"""
        return {
            path: ManualStatus(entry["status"], parse_timestamp(entry.get("updated_at")))
            for path, entry in self._read().items()
        }

    def set(self, project: str, status: str) -> None:
        entries = self._read()
        if status == UNSET:
            entries.pop(project, None)
        else:
            now = datetime.now().astimezone().isoformat(timespec="seconds")
            entries[project] = {"status": status, "updated_at": now}
        self._write(entries)

    def _read(self) -> dict[str, dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as error:
            raise StatusError(
                f"{self.path} を読めません ({error})。内容を直すか、別の場所へ移してください"
            ) from error
        entries = data.get("projects") if isinstance(data, dict) else None
        if not isinstance(entries, dict) or not all(
            isinstance(e, dict) and e.get("status") in STATUSES for e in entries.values()
        ):
            raise StatusError(
                f"{self.path} の形式が正しくありません。内容を直すか、別の場所へ移してください"
            )
        return entries

    def _write(self, entries: dict[str, dict]) -> None:
        body = json.dumps(
            {"version": 1, "projects": entries}, ensure_ascii=False, indent=2
        )
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            # 途中で中断しても既存の設定を壊さないよう、別名で書いてから置き換える。
            with tempfile.NamedTemporaryFile(
                "w", encoding="utf-8", dir=self.path.parent, suffix=".tmp", delete=False
            ) as stream:
                stream.write(body + "\n")
            os.replace(stream.name, self.path)
        except OSError as error:
            raise StatusError(
                f"{self.path} に保存できません ({error})。"
                "書き込み権限を確認するか、ASD_DATA_DIR で保存先を変えてください"
            ) from error
