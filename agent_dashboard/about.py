"""プロジェクトのフォルダーにある文書から、説明文を作る(読み取り専用)。"""

from __future__ import annotations

import json
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from .sources import Notice, as_dict, as_text, unreadable

# 日本語版があれば優先する。
README_NAMES = ("README.ja.md", "README.md", "README.txt", "README")
DOCUMENT_SUFFIXES = (".md", ".markdown", ".rst", ".txt")
MAX_FILE_BYTES = 64 * 1024
# 正規表現の処理時間は行の長さの 2 乗で増えるため、説明に足りる長さで切る。
MAX_LINE_CHARS = 1000
MAX_CHARS = 400
# 手順や注意の節は、何のプロジェクトかの説明にならない。
DESCRIPTIVE_HEADING = re.compile(
    r"概要|目的|背景|機能|特徴|できること|構成|about|overview|introduction|feature|goal|purpose"
    r"|architecture",
    re.IGNORECASE,
)
SKIPPED_LINE = re.compile(r"\||<|!\[|\[!|[-*_]{3,}\s*$|.*\]\(README[^)]*\)")
LIST_ITEM = re.compile(r"(?:[-*+]|\d+[.)])\s+")


@dataclass(frozen=True)
class About:
    text: str
    source: str  # 元にしたファイルの名前


def plain(text: str) -> str:
    """文中の Markdown の記号を外す。"""
    text = re.sub(r"!?\[([^\[\]]*)\]\([^()]*\)", r"\1", text)
    return re.sub(r"\*\*|__|`", "", text).strip()


def join_lines(first: str, second: str) -> str:
    """文の途中の改行をつなぐ。日本語の間には空白を入れない。"""
    needs_space = first[-1:].isascii() and second[:1].isascii()
    return f"{first} {second}" if first and needs_space else first + second


def sections(markdown: str) -> list[tuple[str, list[str]]]:
    """(見出し, 段落の一覧)。表、コード、画像は除く。"""
    found: list[tuple[str, list[str]]] = [("", [])]
    in_code = continues = False
    for raw in markdown.splitlines():
        line = raw[:MAX_LINE_CHARS].strip().lstrip(">").strip()
        if line.startswith(("```", "~~~")):
            in_code, continues = not in_code, False
        elif in_code:
            continue
        elif heading := re.match(r"(#{1,6})\s+(.+)", line):
            # 先頭の題名は見出しとして扱わず、続く文を導入とみなす。
            title = "" if len(heading[1]) == 1 and len(found) == 1 else plain(heading[2])
            found.append((title, []))
            continues = False
        elif not line or SKIPPED_LINE.match(line):
            continues = False
        else:
            paragraphs = found[-1][1]
            item = LIST_ITEM.match(line)
            text = plain(line[item.end() :] if item else line)
            if item:
                paragraphs.append(f"・{text}")
            elif continues:
                paragraphs[-1] = join_lines(paragraphs[-1], text)
            else:
                paragraphs.append(text)
            continues = True
    return [(title, paragraphs) for title, paragraphs in found if paragraphs]


def shorten(text: str) -> str:
    """長い文は、できるだけ文の終わりで切る。"""
    if len(text) <= MAX_CHARS:
        return text
    head = text[:MAX_CHARS]
    end = max(head.rfind(mark) + len(mark.rstrip()) for mark in ("。", ". ", "\n"))
    return (head[:end] if end > MAX_CHARS // 2 else head).rstrip() + "…"


def summarize_readme(markdown: str) -> str:
    """導入の文と、概要や機能を説明する節。"""
    parts = [
        "\n".join([f"【{title}】", *paragraphs] if title else paragraphs)
        for title, paragraphs in sections(markdown)
        if not title or DESCRIPTIVE_HEADING.search(title)
    ]
    return shorten("\n".join(parts))


def package_description(text: str) -> str:
    return as_text(as_dict(json.loads(text)).get("description"))


def pyproject_description(text: str) -> str:
    # 点で区切った長いキーの解析時間は、長さの 2 乗で増える。
    if any(len(line) > MAX_LINE_CHARS for line in text.splitlines()):
        return ""
    return as_text(as_dict(tomllib.loads(text).get("project")).get("description"))


def read_head(folder: Path, name: str) -> str:
    """ファイルの先頭を読む。読むべきでないものは空とみなす。

    取得したリポジトリの README が、利用者の別のファイルや .env へのリンクになっている
    ことがある。フォルダーの外と、文書ではないファイルへのリンクはたどらない。
    パイプは開くと戻らないため、開く前に種類を確かめる。
    """
    path = (folder / name).resolve(strict=True)
    is_document = path.name == name or path.suffix.lower() in DOCUMENT_SUFFIXES
    if not is_document or not path.is_relative_to(folder.resolve()) or not path.is_file():
        return ""
    with path.open("rb") as stream:
        content = stream.read(MAX_FILE_BYTES + 1)
    # 設定ファイルは途中で切ると解析できない。README は先頭だけで足りる。
    if len(content) > MAX_FILE_BYTES and name not in README_NAMES:
        return ""
    return content[:MAX_FILE_BYTES].decode("utf-8", "replace")


def read_about(folder: Path, warnings: list[Notice]) -> About | None:
    readers = [(name, summarize_readme) for name in README_NAMES]
    readers += [
        ("package.json", package_description),
        ("pyproject.toml", pyproject_description),
    ]
    for name, read in readers:
        try:
            content = read_head(folder, name)
            text = read(content).strip() if content.strip() else ""
        except (FileNotFoundError, NotADirectoryError):
            continue
        except (OSError, ValueError, RuntimeError) as error:
            # RuntimeError は、深すぎる入れ子の解析 (RecursionError) と循環するリンク。
            warnings.append(unreadable(folder / name, error))
            continue
        if text:
            return About(text, name)
    return None
