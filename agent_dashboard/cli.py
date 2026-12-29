"""コマンドラインの入口。"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from dataclasses import replace
from pathlib import Path

from . import sources, web
from .model import ARCHIVED, ConfigError, Dashboard, Project, project_root
from .render import Renderer, project_json, status_text
from .status_store import (
    STATUSES,
    UNSET,
    StatusError,
    StatusStore,
    default_path,
    parse_status,
)

CLEAR_SCREEN = "\x1b[H\x1b[2J"


class SelectionError(Exception):
    """プロジェクトを 1 つに決められない。"""


def positive_seconds(text: str) -> float:
    try:
        seconds = float(text)
    except ValueError:
        seconds = 0
    if not 1 <= seconds <= 86400:
        raise argparse.ArgumentTypeError("1〜86400 の秒数を指定してください")
    return seconds


def port_number(text: str) -> int:
    if not text.isdecimal() or not 1024 <= int(text) <= 65535:
        raise argparse.ArgumentTypeError("1024〜65535 の番号を指定してください")
    return int(text)


def build_parser() -> argparse.ArgumentParser:
    filters = argparse.ArgumentParser(add_help=False)
    filters.add_argument(
        "--all", action="store_true", help="保管済みを含む全セッションを表示"
    )
    filters.add_argument(
        "--active", action="store_true", help="動きのあるプロジェクトだけを表示"
    )
    filters.add_argument("--status", help="このステータスのプロジェクトだけを表示")

    parser = argparse.ArgumentParser(
        prog="asd",
        description="Claude Code のセッションをプロジェクト別に表示します",
        epilog="ステータス: "
        + "、".join(f"{name} ({key})" for key, name in STATUSES.items()),
    )
    commands = parser.add_subparsers(dest="command")
    listing = commands.add_parser("list", parents=[filters], help="一覧 (省略時の動作)")
    listing.add_argument("--json", action="store_true", help="JSON で出力")
    watch = commands.add_parser("watch", parents=[filters], help="一覧を自動更新")
    watch.add_argument(
        "-n", "--interval", type=positive_seconds, default=5, help="更新間隔の秒数 (既定 5)"
    )
    show = commands.add_parser("show", help="プロジェクトの詳細")
    show.add_argument("project", help="名前、名前の一部、またはパス")
    show.add_argument("--json", action="store_true", help="JSON で出力")
    status = commands.add_parser("status", help="ステータスの確認と変更")
    status.add_argument("project", help="名前、名前の一部、またはパス")
    status.add_argument("value", nargs="?", help="新しいステータス。「自動」で自動判定に戻す (省略すると現在値)")
    browser = commands.add_parser("web", help="ブラウザー用の画面を起動")
    browser.add_argument(
        "--port", type=port_number, help="ポート番号 (省略すると空きを自動で選択)"
    )
    return parser


def select_project(projects: list[Project], query: str) -> Project:
    path = project_root(str(Path(query).expanduser().resolve()))
    exact = [p for p in projects if query == p.name] or [
        p for p in projects if path == p.path
    ]
    matches = exact or [p for p in projects if query.lower() in p.name.lower()]
    if len(matches) == 1:
        return matches[0]
    if matches:
        names = "、".join(p.name for p in matches)
        raise SelectionError(f"「{query}」に複数が該当します: {names}")
    if Path(path).is_dir():  # まだセッションのないプロジェクトも管理できるようにする
        return Project(path=path, name=Path(path).name, status=UNSET, sessions=[])
    raise SelectionError(
        f"「{query}」に該当するプロジェクトがありません。asd list --all で名前を確認してください"
    )


def filter_projects(
    projects: list[Project], show_all: bool, active: bool, status: str | None
) -> list[Project]:
    if status:
        wanted = parse_status(status)
        projects = [
            p for p in projects if (p.automatic if wanted == UNSET else p.status == wanted)
        ]
    if active:
        projects = [p for p in projects if p.is_active]
    if show_all:
        return projects
    visible = []
    for project in projects:
        kept = [s for s in project.sessions if s.state != ARCHIVED]
        if kept or not project.automatic:
            visible.append(replace(project, sessions=kept))
    return visible


def make_renderer() -> Renderer:
    return Renderer(
        width=shutil.get_terminal_size((120, 40)).columns,
        color=sys.stdout.isatty() and "NO_COLOR" not in os.environ,
        now=time.time(),
    )


def print_warnings(dashboard: Dashboard) -> None:
    for warning in dashboard.warnings:
        print(f"警告: {warning}", file=sys.stderr)


def print_json(value: object) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def run_list(args: argparse.Namespace, dashboard: Dashboard, store: StatusStore) -> None:
    projects = filter_projects(
        dashboard.projects(store.load()), args.all, args.active, args.status
    )
    if args.json:
        print_json([project_json(p) for p in projects])
    else:
        print(make_renderer().dashboard(projects, args.all))
    print_warnings(dashboard)


def run_watch(args: argparse.Namespace, dashboard: Dashboard, store: StatusStore) -> None:
    while True:
        projects = filter_projects(
            dashboard.projects(store.load()), args.all, args.active, args.status
        )
        screen = make_renderer().dashboard(projects, args.all)
        prefix = CLEAR_SCREEN if sys.stdout.isatty() else ""
        print(f"{prefix}{screen}\n\n{args.interval:g} 秒ごとに更新 (Ctrl+C で終了)", flush=True)
        print_warnings(dashboard)
        time.sleep(args.interval)


def run_show(args: argparse.Namespace, dashboard: Dashboard, store: StatusStore) -> None:
    project = select_project(dashboard.projects(store.load()), args.project)
    if args.json:
        print_json(project_json(project))
    else:
        print(make_renderer().project_detail(project))
    print_warnings(dashboard)


def run_status(args: argparse.Namespace, dashboard: Dashboard, store: StatusStore) -> None:
    new_status = parse_status(args.value) if args.value else None
    project = select_project(dashboard.projects(store.load()), args.project)
    if new_status is None:
        print(f"{project.name}: {status_text(project)}")
        return
    store.set(project.path, new_status)
    changed = select_project(dashboard.projects(store.load()), project.path)
    print(f"{project.name}: {status_text(project)} → {status_text(changed)}")


def run_web(args: argparse.Namespace, dashboard: Dashboard, store: StatusStore) -> None:
    web.serve(args.port, dashboard, store)


COMMANDS = {
    "list": run_list,
    "watch": run_watch,
    "show": run_show,
    "status": run_status,
    "web": run_web,
}


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    parser = build_parser()
    if not arguments or (arguments[0].startswith("-") and arguments[0] not in ("-h", "--help")):
        arguments = ["list", *arguments]
    args = parser.parse_args(arguments)
    dashboard = Dashboard(sources.claude_home(), sources.desktop_home())
    try:
        COMMANDS[args.command](args, dashboard, StatusStore(default_path()))
    except (StatusError, SelectionError, ConfigError, web.PortError) as error:
        print(f"エラー: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print()
    except BrokenPipeError:
        # head などが先に閉じた場合。終了時の再フラッシュで例外を出させない。
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return 0
