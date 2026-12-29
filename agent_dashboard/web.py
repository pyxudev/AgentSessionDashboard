"""ブラウザー用ダッシュボードのサーバー。この PC からの接続だけを受け付ける。"""

from __future__ import annotations

import errno
import json
import socket
import threading
import time
from dataclasses import asdict
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .model import STATE_LABELS, ConfigError, Dashboard
from .render import iso_time, project_json
from .status_store import STATUSES, UNSET, StatusError, StatusStore

HOST = "127.0.0.1"
CANDIDATE_PORTS = range(8765, 8865)
MAX_BODY_BYTES = 10_000
LISTEN_STATE = "0A"
WEB_ROOT = Path(__file__).resolve().parent / "web"
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/i18n.js": ("i18n.js", "text/javascript; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
    "connect-src 'self'; img-src data:; base-uri 'none'; form-action 'none'; "
    "frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


def page_version() -> str:
    """画面のファイルを変えると変わる値。開いたままの古い画面に読み込み直させる。"""
    return str(max((WEB_ROOT / name).stat().st_mtime_ns for name, _ in STATIC_FILES.values()))


class PortError(Exception):
    """待ち受けに使えるポートがない。"""


class RequestError(Exception):
    """code は画面側で表示言語の文章に置き換える (web/i18n.js の error.*)。"""

    def __init__(self, status: HTTPStatus, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


def listening_ports() -> set[int]:
    """使用中の TCP ポート。/proc がない環境では空になり、接続確認だけで判断する。"""
    ports = set()
    for table in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            rows = Path(table).read_text(encoding="ascii").splitlines()[1:]
        except OSError:
            continue
        for columns in map(str.split, rows):
            if columns[3] == LISTEN_STATE:
                ports.add(int(columns[1].rpartition(":")[2], 16))
    return ports


def answers(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.3)
        return probe.connect_ex((HOST, port)) == 0


class DashboardServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port: int, dashboard: Dashboard, store: StatusStore) -> None:
        super().__init__((HOST, port), Handler)
        self.dashboard = dashboard
        self.store = store
        # Dashboard は読み取り位置を持つため、複数のタブから同時に更新させない。
        self.lock = threading.Lock()
        self.allowed_hosts = {f"{name}:{self.server_port}" for name in (HOST, "localhost")}

    @property
    def url(self) -> str:
        return f"http://{HOST}:{self.server_port}/"

    def snapshot(self) -> dict:
        with self.lock:
            projects = self.dashboard.projects(self.store.load())
            return {
                "generated_at": iso_time(time.time()),
                "page_version": page_version(),
                "projects": [project_json(project) for project in projects],
                "warnings": [asdict(notice) for notice in self.dashboard.warnings],
                "statuses": list(STATUSES),
                "states": list(STATE_LABELS),
            }

    def change_status(self, path: object, status: object) -> None:
        if status not in (*STATUSES, UNSET):
            raise RequestError(HTTPStatus.BAD_REQUEST, "invalid_status", "使えないステータスです")
        with self.lock:
            projects = self.dashboard.projects(self.store.load())
            if path not in [project.path for project in projects]:
                raise RequestError(
                    HTTPStatus.NOT_FOUND,
                    "project_not_found",
                    "プロジェクトが見つかりません。画面を再読み込みしてください",
                )
            self.store.set(path, status)


def open_server(
    requested: int | None, used: set[int], dashboard: Dashboard, store: StatusStore
) -> DashboardServer:
    """空きポートで待ち受けを始める。事前の確認後に取られた場合は次の候補へ進む。"""
    for port in CANDIDATE_PORTS if requested is None else [requested]:
        if port in used or answers(port):
            continue
        try:
            return DashboardServer(port, dashboard, store)
        except OSError as error:
            if error.errno not in (errno.EADDRINUSE, errno.EACCES):
                raise PortError(f"ポート {port} で待ち受けできません ({error})") from error
    if requested is None:
        raise PortError(
            f"ポート {CANDIDATE_PORTS[0]}〜{CANDIDATE_PORTS[-1]} に空きがありません。"
            "--port で別の番号を指定してください"
        )
    raise PortError(
        f"ポート {requested} は使用中です。別の番号にするか、--port を省略して自動で選んでください"
    )


class Handler(BaseHTTPRequestHandler):
    server: DashboardServer
    timeout = 10

    def do_GET(self) -> None:
        self._respond(self._get)

    def do_POST(self) -> None:
        self._respond(self._post)

    def log_request(self, code: object = "-", size: object = "-") -> None:
        """数秒ごとの更新で端末が埋まるため、通常のアクセスは記録しない。"""

    def _respond(self, action) -> None:
        try:
            self._check_caller()
            action()
        except RequestError as error:
            self._send_json(error.status, {"code": error.code, "error": str(error)})
        except StatusError as error:
            path = str(self.server.store.path)
            self._send_failure({"code": "status_file", "path": path, "error": str(error)})
        except ConfigError as error:
            self._send_failure({"code": "context_window", "error": str(error)})

    def _send_failure(self, value: dict) -> None:
        self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, value)

    def _check_caller(self) -> None:
        # Host の確認で DNS リバインディングを、Origin の確認で他サイトからの操作を防ぐ。
        allowed = self.server.allowed_hosts
        origin = self.headers.get("Origin")
        if self.headers.get("Host") not in allowed or (
            origin is not None and origin.removeprefix("http://") not in allowed
        ):
            raise RequestError(HTTPStatus.FORBIDDEN, "forbidden", "この接続元からは利用できません")

    def _get(self) -> None:
        if self.path == "/api/dashboard":
            self._send_json(HTTPStatus.OK, self.server.snapshot())
        elif self.path in STATIC_FILES:
            name, content_type = STATIC_FILES[self.path]
            self._send(HTTPStatus.OK, content_type, (WEB_ROOT / name).read_bytes())
        else:
            raise RequestError(HTTPStatus.NOT_FOUND, "not_found", "ページがありません")

    def _post(self) -> None:
        if self.path != "/api/status":
            raise RequestError(HTTPStatus.NOT_FOUND, "not_found", "ページがありません")
        body = self._read_json()
        self.server.change_status(body.get("path"), body.get("status"))
        self._send_json(HTTPStatus.OK, {"ok": True})

    def _read_json(self) -> dict:
        if self.headers.get_content_type() != "application/json":
            raise RequestError(
                HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "bad_request", "JSON 形式で送信してください"
            )
        length = self.headers.get("Content-Length") or ""
        if not length.isdecimal() or int(length) > MAX_BODY_BYTES:
            raise RequestError(HTTPStatus.BAD_REQUEST, "bad_request", "送信内容の長さが正しくありません")
        try:
            body = json.loads(self.rfile.read(int(length)))
        except ValueError as error:
            raise RequestError(
                HTTPStatus.BAD_REQUEST, "bad_request", "送信内容を JSON として読めません"
            ) from error
        if not isinstance(body, dict) or not all(isinstance(v, str) for v in body.values()):
            raise RequestError(HTTPStatus.BAD_REQUEST, "bad_request", "送信内容の形式が正しくありません")
        return body

    def _send_json(self, status: HTTPStatus, value: dict) -> None:
        body = json.dumps(value, ensure_ascii=False).encode("utf-8", "replace")
        self._send(status, "application/json; charset=utf-8", body)

    def _send(self, status: HTTPStatus, content_type: str, body: bytes) -> None:
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            for name, value in SECURITY_HEADERS.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True  # タブが閉じられた


def serve(requested: int | None, dashboard: Dashboard, store: StatusStore) -> None:
    used = listening_ports()
    listed = "、".join(map(str, sorted(used))) or "なし (または確認できない環境)"
    print(f"使用中のポート: {listed}")
    with open_server(requested, used, dashboard, store) as server:
        print(f"ダッシュボード: {server.url}\nCtrl+C で終了", flush=True)
        server.serve_forever()
