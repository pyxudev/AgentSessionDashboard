import os
import time
from pathlib import Path
from unittest import TestCase

from agent_dashboard.about import MAX_CHARS, read_about, summarize_readme
from tests.helpers import FakeHomeTest

README = """# 題名

[English](README.md) | **日本語**

> 画像を**比べる**[ツール](https://example.com)です。
結果は `out/` に出ます。

![図](a.png)

| 表 | 値 |
|---|---|

```bash
npm start
```

## 使い方

起動の手順です。

## 機能

- 重ね表示
- 保存
"""


class SummarizeTest(TestCase):
    def test_keeps_introduction_and_features_without_markup(self):
        self.assertEqual(
            summarize_readme(README),
            "画像を比べるツールです。結果は out/ に出ます。\n【機能】\n・重ね表示\n・保存",
        )

    def test_english_lines_are_joined_with_space(self):
        self.assertEqual(summarize_readme("# T\nOne\ntwo."), "One two.")

    def test_long_text_ends_at_sentence(self):
        text = summarize_readme("あ" * 300 + "。" + "い" * 300)
        self.assertEqual(text, "あ" * 300 + "。…")
        self.assertLessEqual(len(summarize_readme("あ" * 900)), MAX_CHARS + 1)

    def test_hostile_text_is_processed_quickly(self):
        for text in ("[" * 65536, "[](" * 21845, "](README" * 8192, ("[" * 999 + "\n") * 65):
            with self.subTest(text[:8]):
                started = time.perf_counter()
                summarize_readme(text)
                self.assertLess(time.perf_counter() - started, 1)

    def test_only_first_title_is_introduction(self):
        text = "# T\nintro.\n\n# Installation\nrun it\n\n# Features\nfast"
        self.assertEqual(summarize_readme(text), "intro.\n【Features】\nfast")

    def test_readme_without_description(self):
        self.assertEqual(summarize_readme("# T\n## Usage\nrun it"), "")


class ReadAboutTest(FakeHomeTest):
    def read(self, **files):
        folder = self.root / "project"
        folder.mkdir(exist_ok=True)
        for old in folder.iterdir():
            old.unlink()
        for name, text in files.items():
            (folder / name.replace("__", ".")).write_text(text)
        self.warnings = []
        about = read_about(folder, self.warnings)
        return about and (about.source, about.text)

    def test_source_priority(self):
        package = '{"description": "包"}'
        self.assertEqual(
            self.read(README__ja__md="和", README__md="en"), ("README.ja.md", "和")
        )
        self.assertEqual(
            self.read(README__md="# T", package__json=package), ("package.json", "包")
        )
        self.assertEqual(
            self.read(pyproject__toml='[project]\ndescription = "py"'), ("pyproject.toml", "py")
        )

    def test_missing_or_empty_files_are_not_warnings(self):
        self.assertIsNone(self.read(package__json=""))
        self.assertEqual(self.warnings, [])
        self.assertIsNone(read_about(Path("/nonexistent/x"), self.warnings))
        self.assertEqual(self.warnings, [])

    def test_broken_file_is_reported(self):
        self.assertIsNone(self.read(package__json="{broken"))
        self.assertEqual([w.code for w in self.warnings], ["unreadable"])

    def test_deeply_nested_file_is_reported(self):
        self.assertIsNone(self.read(package__json="[" * 60000))
        self.assertEqual([w.code for w in self.warnings], ["unreadable"])

    def test_link_out_of_project_is_not_followed(self):
        self.read(package__json='{"description": "包"}', docs__md="中の文書")
        folder = self.root / "project"
        (self.root / "private.txt").write_text("外の内容")
        (folder / "README.md").symlink_to(self.root / "private.txt")
        self.assertEqual(read_about(folder, self.warnings).text, "包")
        (folder / "README.ja.md").symlink_to("docs.md")
        self.assertEqual(read_about(folder, self.warnings).text, "中の文書")

    def test_link_to_non_document_is_not_followed(self):
        for target, link in ((".env", "README.md"), ("credentials.json", "package.json")):
            with self.subTest(target):
                self.read()
                folder = self.root / "project"
                (folder / target).write_text('{"description": "dummy"}')
                (folder / link).symlink_to(target)
                self.assertIsNone(read_about(folder, self.warnings))
                self.assertEqual(self.warnings, [])

    def test_project_folder_itself_may_be_link(self):
        self.read(README__md="説明")
        (self.root / "alias").symlink_to(self.root / "project")
        self.assertEqual(read_about(self.root / "alias", self.warnings).text, "説明")

    def test_pipe_is_not_opened(self):
        self.read()
        os.mkfifo(self.root / "project" / "README.md")
        self.assertIsNone(read_about(self.root / "project", self.warnings))

    def test_oversized_settings_are_skipped_without_warning(self):
        padding = "x" * 70000
        self.assertIsNone(self.read(package__json=f'{{"description": "包", "x": "{padding}"}}'))
        self.assertEqual(self.warnings, [])

    def test_long_toml_key_is_not_parsed(self):
        started = time.perf_counter()
        self.assertIsNone(self.read(pyproject__toml="a." * 32000 + "a=1"))
        lines = "\n".join(f"b{i}." + "a." * 490 + "a=1" for i in range(65))
        self.read(pyproject__toml=lines)
        self.assertLess(time.perf_counter() - started, 1)
