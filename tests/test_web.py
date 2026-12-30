import json
import os
import re
import shutil
import socket
import threading
import time
from http.client import HTTPConnection
from pathlib import Path
from unittest import TestCase, mock

from agent_dashboard import web
from agent_dashboard.model import STATE_LABELS, Dashboard
from agent_dashboard.sources import NOTICE_TEXTS
from agent_dashboard.status_store import STATUSES, StatusStore
from tests.helpers import FakeHomeTest, assistant

PLAN = {"items": [{"content": "手順1", "status": "in_progress"}, {"content": "手順2"}]}


class ServerTest(FakeHomeTest):
    def setUp(self):
        super().setUp()
        self.store = StatusStore(self.root / "data" / "project-status.json")
        self.board = Dashboard(self.claude, self.desktop)
        tools = [
            ("mcp__ccd_turn__update_plan", PLAN),
            ("Bash", {"command": "秘密の引数", "description": "テストを実行"}),
        ]
        self.transcript = self.write_transcript("s", "/w/alpha", [assistant(5, tools)])
        self.server = web.DashboardServer(0, self.board, self.store)
        thread = threading.Thread(target=self.server.serve_forever, args=(0.01,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path, body=None, **headers):
        connection = HTTPConnection(web.HOST, self.server.server_port, timeout=5)
        self.addCleanup(connection.close)
        names = {name.replace("_", "-"): value for name, value in headers.items()}
        connection.request(method, path, body, names)
        response = connection.getresponse()
        return response, response.read().decode()

    def change(self, path="/w/alpha", status="on-hold", **headers):
        headers = {"Content_Type": "application/json", **headers}
        body = json.dumps({"path": path, "status": status})
        return self.request("POST", "/api/status", body, **headers)[0].status

    def session(self):
        body = json.loads(self.request("GET", "/api/dashboard")[1])
        return body["projects"][0]["sessions"][0]

    def test_static_files_are_served_with_security_headers(self):
        for path in web.STATIC_FILES:
            with self.subTest(path):
                response, body = self.request("GET", path)
                self.assertEqual(response.status, 200)
                self.assertTrue(body)
                self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])

    def test_page_version_changes_with_page_files(self):
        folder = self.root / "web"
        shutil.copytree(web.WEB_ROOT, folder)
        with mock.patch.object(web, "WEB_ROOT", folder):
            version = lambda: json.loads(self.request("GET", "/api/dashboard")[1])["page_version"]
            before = version()
            self.assertEqual(version(), before)
            later = time.time() + 60
            os.utime(folder / "app.js", (later, later))
            self.assertNotEqual(version(), before)

    def test_other_files_are_not_served(self):
        for path in ("/../web.py", "/web.py", "/%2e%2e/web.py", "/api/x"):
            with self.subTest(path):
                self.assertEqual(self.request("GET", path)[0].status, 404)

    def test_dashboard_contains_plan_and_current_action(self):
        self.write_live("s", os.getpid(), cwd="/w/alpha")
        response, body = self.request("GET", "/api/dashboard")
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        progress = self.session()["progress"]
        self.assertEqual((progress["total"], progress["current"]), (2, "手順1"))
        self.assertEqual(progress["action"], "Bash: テストを実行")
        self.assertNotIn("秘密の引数", body)

    def test_project_overview(self):
        project = json.loads(self.request("GET", "/api/dashboard")[1])["projects"][0]
        self.assertIsNone(project["about"])
        self.assertIsNone(project["summary"])
        self.assertEqual(project["edited_files"], 0)
        (work,) = project["works"]
        self.assertEqual((work["title"], work["state"], len(work["steps"])), ("手順1", "stopped", 2))

    def test_title_is_folder_name_even_when_duplicated(self):
        self.write_transcript("t", "/x/alpha", [assistant(5)])
        projects = json.loads(self.request("GET", "/api/dashboard")[1])["projects"]
        self.assertEqual({p["name"] for p in projects}, {"w/alpha", "x/alpha"})
        self.assertEqual([p["title"] for p in projects], ["alpha", "alpha"])

    def test_subagent_states(self):
        folder = self.transcript.with_suffix("") / "subagents"
        folder.mkdir(parents=True)
        now = time.time()
        for name, finished, age in (("a", True, 0), ("b", False, 0), ("c", False, 900)):
            meta = {"agentType": name, "description": "調査", "finished": finished}
            (folder / f"agent-{name}.meta.json").write_text(json.dumps(meta))
            log = folder / f"agent-{name}.jsonl"
            row = assistant(5, [("Read", {"file_path": "/w/alpha/main.py"})])
            log.write_text("途中で切れた行\n" + json.dumps(row) + "\n")
            os.utime(log, (now - age, now - age))
        started = (now - 60) * 1000
        # 親が待機中でも、バックグラウンドの子は作業中と表示する。
        self.write_live("s", os.getpid(), cwd="/w/alpha", status="idle", startedAt=started)
        subagents = self.session()["subagents"]
        states = {item["kind"]: item["state"] for item in subagents["items"]}
        self.assertEqual(states, {"a": "done", "b": "working", "c": "interrupted"})
        self.assertEqual(subagents["active"], 1)
        self.assertEqual(subagents["items"][1]["action"], "Read: main.py")

    def test_every_status_can_be_saved_and_cleared(self):
        for status in STATUSES:
            with self.subTest(status):
                self.assertEqual(self.change(status=status), 200)
                saved = {path: manual.status for path, manual in self.store.load().items()}
                self.assertEqual(saved, {"/w/alpha": status})
        self.assertEqual(self.change(status="unset"), 200)
        self.assertEqual(self.store.load(), {})

    def test_invalid_changes_are_rejected(self):
        self.assertEqual(self.change(status="謎"), 400)
        self.assertEqual(self.change(path="/w/unknown"), 404)
        self.assertEqual(self.change(Content_Type="text/plain"), 415)
        for body in ("{broken", "[]", '{"path": ["x"]}', "x" * (web.MAX_BODY_BYTES + 1)):
            with self.subTest(body[:20]):
                response, _ = self.request(
                    "POST", "/api/status", body, Content_Type="application/json"
                )
                self.assertEqual(response.status, 400)
        self.assertEqual(self.store.load(), {})

    def test_other_sites_are_rejected(self):
        port = self.server.server_port
        self.assertEqual(self.change(Origin="https://evil.example"), 403)
        self.assertEqual(self.change(Origin="null"), 403)
        self.assertEqual(self.request("GET", "/api/dashboard", Host=f"evil.example:{port}")[0].status, 403)
        self.assertEqual(self.store.load(), {})
        self.assertEqual(self.change(Origin=f"http://localhost:{port}"), 200)

    def test_broken_store_is_reported(self):
        self.store.path.parent.mkdir()
        self.store.path.write_text("{broken")
        response, body = self.request("GET", "/api/dashboard")
        self.assertEqual(response.status, 500)
        self.assertEqual(json.loads(body)["code"], "status_file")

    def test_warnings_carry_code_for_translation(self):
        (self.claude / "sessions" / "1.json").write_text("{broken")
        body = json.loads(self.request("GET", "/api/dashboard")[1])
        self.assertEqual([w["code"] for w in body["warnings"]], ["unreadable"])

    def test_used_port_is_detected_and_skipped(self):
        busy = self.server.server_port
        if os.path.exists("/proc/net/tcp"):
            self.assertIn(busy, web.listening_ports())
        with socket.socket() as free_socket:
            free_socket.bind((web.HOST, 0))
            free = free_socket.getsockname()[1]
        with mock.patch.object(web, "CANDIDATE_PORTS", [busy, free]):
            with web.open_server(None, set(), self.board, self.store) as server:
                self.assertEqual(server.server_port, free)
        with mock.patch.object(web, "CANDIDATE_PORTS", [busy]):
            with self.assertRaises(web.PortError):
                web.open_server(None, set(), self.board, self.store)
        with self.assertRaisesRegex(web.PortError, "使用中"):
            web.open_server(busy, set(), self.board, self.store)


class TranslationTest(TestCase):
    def setUp(self):
        source = (web.WEB_ROOT / "i18n.js").read_text()
        blocks = re.search(r"  ja: \{\n(.*?)\n  \},\n  en: \{\n(.*?)\n  \},", source, re.S)
        self.ja, self.en = (
            dict(re.findall(r'^    "([^"]+)": "(.*)",$', block, re.M)) for block in blocks.groups()
        )

    def test_languages_have_same_keys_and_placeholders(self):
        self.assertEqual(self.ja.keys(), self.en.keys())
        for key in self.ja:
            with self.subTest(key):
                names = [sorted(re.findall(r"\{\w+\}", t[key])) for t in (self.ja, self.en)]
                self.assertEqual(*names)

    def test_every_used_key_is_translated(self):
        script = (web.WEB_ROOT / "app.js").read_text()
        page = (web.WEB_ROOT / "index.html").read_text()
        server = Path(web.__file__).read_text()
        used = set(re.findall(r'\bt\("([^"]+)"', script))
        used |= set(re.findall(r'data-i18n(?:-\w+)?="([^"]+)"', page))
        used |= {f"status.{key}" for key in [*STATUSES, "unset"]}
        used |= {f"work.{key}" for key in ("done", "working", "stopped")}
        used |= {f"state.{key}" for key in [*STATE_LABELS, "interrupted"]}
        used |= {f"notice.{key}" for key in NOTICE_TEXTS}
        used |= {f"error.{key}" for key in re.findall(r'HTTPStatus\.\w+,\s*"(\w+)"', server)}
        used |= {f"error.{key}" for key in re.findall(r'"code": "(\w+)"', server)}
        self.assertGreater(len(used), 60)
        self.assertEqual(used - self.ja.keys(), set())

    def test_script_has_no_untranslated_text(self):
        script = (web.WEB_ROOT / "app.js").read_text()
        code = re.sub(r"//.*", "", script)
        self.assertEqual(re.findall(r"[ぁ-んァ-ヶ一-龠]+", code), [])
