<!-- ai-multilayer-review -->
## 🤖 AI 多層コードレビュー結果

🟡 **NEEDS HUMAN APPROVAL** — 責任者の承認が必要です

> medium: LOG-002 2 つ目以降の H1 の節も導入文として扱われる (agent_dashboard/about.py) / medium: SEC-001 細工した pyproject.toml の解析で画面の応答が数秒以上止まる (agent_dashboard/about.py) / medium: ARC-001 64 KiB を超える package.json / pyproject.toml が途中で切られ、正常でも「読めない」警告になる (agent_dashboard/about.py) / medium: LOG-003 古いアプリの要約が最終活動時刻で比較され、新しい要約に勝つ (agent_dashboard/model.py) / medium: LOG-001 削除したタスクを含む作業が永久に「途中で終了」になる (agent_dashboard/sources.py)

| critical | high | medium | low | info | ブロッキング | 降格 | 重複マージ |
| --: | --: | --: | --: | --: | --: | --: | --: |
| 0 | 0 | 5 | 9 | 0 | 5 | 0 | 2 |

### レビュアー別ステータス

| Reviewer | Status | 指摘数 | 概要 |
| -- | -- | --: | -- |
| architecture | findings | 5 | マージを止める設計上の問題はなし。64 KiB を超える package.json / pyproject.toml を途中で切って解析するため、正常なファイルに警告が出続ける問題を medium とした。ほかは low 4 件(保管済みの除外による集計の差、応答サイズの増加、説明の毎回の読み直し、警告の重複)。依存方 |
| logic | findings | 7 | medium 3 件、low 4 件を検出。既存テスト 96 件は成功。LOG-001〜006 は一時スクリプトで入力を与えて動作を確認し、LOG-007 はコードの読解のみ。実データの記録は参照していない。 |
| security | findings | 4 | 4 件 (medium 1、low 3)。細工した pyproject.toml で画面の応答が約 7 秒止まることを実測した。XSS (textContent と CSP)、端末制御文字 (clean)、Host / Origin の確認、秘密情報の混入には問題を認めなかった。共用 PC で他の利用者から見える点は  |

### 指摘

#### 🟡 Medium `LOG-002` 2 つ目以降の H1 の節も導入文として扱われる

- **場所**: `agent_dashboard/about.py:59`
- **分類**: `requirement` / **検出**: logic / **確信度**: 0.95
- **内容**: コメントは「先頭の題名は見出しとして扱わず」とあるが、実装はすべての H1 の題名を空にする。節を H1 で区切る README では、インストール手順やライセンスの節も除外されない。
- **根拠**: `title = "" if len(heading[1]) == 1 else plain(heading[2])` と、summarize_readme の `if not title or DESCRIPTIVE_HEADING.search(title)`。入力 '# T\nintro.\n\n# Installation\nrun npm install\n\n# License\nMIT' の結果は 'intro.\nrun npm install\nMIT' だった。
- **影響**: PR 本文と README の「導入文と、概要や機能の節だけ」に反し、手順などが説明として表示される。400 文字の上限も消費するため、後ろにある機能の節が切れることがある。
- **修正案**: 題名を空にするのは最初の H1 だけにし、以降の H1 は通常の見出しとして判定する。H1 を複数持つ README のテストを追加する。

#### 🟡 Medium `SEC-001` 細工した pyproject.toml の解析で画面の応答が数秒以上止まる

- **場所**: `agent_dashboard/about.py:101`
- **分類**: `input-validation` / **検出**: security / **確信度**: 0.95
- **内容**: 取得したリポジトリの pyproject.toml を、更新のたびに tomllib で全文解析している。tomllib はドット区切りの長いキーの処理時間が長さのほぼ 2 乗で増えるため、64 KiB の読み取り上限では防げない。README には行の長さの上限があるが、TOML にはない。
- **根拠**: 到達経路: プロジェクトの pyproject.toml → read_head (先頭 64 KiB) → `tomllib.loads(text)` (about.py:102) ← read_about ← Dashboard.projects (model.py:323) ← DashboardServer.snapshot / change_status (web.py の self.lock 内)。結果のキャッシュはない。発生条件: README と package.json から説明が得られず、pyproject.toml に `a.a.a...=1` のような長いキーがある。Python 3.14.4 での実測: 8 KB 0.11 秒、16 KB 0.39 秒、32 KB 2.16 秒、64 KB 8.84 秒。一時データで起動したサーバーの GET /api/dashboard は、通常 0.0 秒に対し 2 回続けて約 7 秒。
- **影響**: 該当リポジトリで一度 Claude を使うと、記録が残る限り、全プロジェクトの表示とステータス変更が毎回数秒待たされ、CPU を使い続ける。CLI の list / watch / show / status も同じ処理を通る。情報漏洩や権限昇格はない。
- **修正案**: 解析前に行の長さを制限する(例: MAX_LINE_CHARS を超える行があれば読まない)か、TOML の読み取り上限を数 KB に下げる。あわせて、解決後のパス・更新時刻・サイズをキーに結果をキャッシュし、変更がないファイルを毎回解析しない。長いドット区切りキーのテストを追加する。
- **参照**: CWE-407, CWE-400

#### 🟡 Medium `ARC-001` 64 KiB を超える package.json / pyproject.toml が途中で切られ、正常でも「読めない」警告になる

- **場所**: `agent_dashboard/about.py:115`
- **分類**: `error-handling` / **検出**: architecture / **確信度**: 0.95
- **内容**: read_head は全種類のファイルを先頭 MAX_FILE_BYTES (64 KiB) で切る。README は途中まででも要約できるが、JSON と TOML は末尾が欠けると構文エラーになる。発生条件は、説明に使える README がなく、package.json か pyproject.toml が 64 KiB を超えること。
- **根拠**: read_head は `stream.read(MAX_FILE_BYTES)` の結果を返し、package_description は json.loads、pyproject_description は tomllib.loads に渡す。約 108 KB の正しい package.json で read_about を実行すると None と JSONDecodeError の警告になった。64 KiB を超える正しい pyproject.toml では、切れる位置を変えた 60 通りのうち 58 通りで失敗した。
- **影響**: description があるのに説明が表示されない。さらに Web 画面では 3 秒ごとの更新のたびに同じ警告が作られるため、壊れていないファイルについての警告が消えずに残り、本当の読み取り異常に気付きにくくなる。
- **修正案**: 切り詰めは README だけに適用する。JSON と TOML は別の大きめの上限で全体を読み、上限を超えたら解析せずに次の候補へ進む。64 KiB を超える正常なファイルのテストを加える。

#### 🟡 Medium `LOG-003` 古いアプリの要約が最終活動時刻で比較され、新しい要約に勝つ

- **場所**: `agent_dashboard/model.py:103`
- **分類**: `business-logic` / **検出**: logic / **確信度**: 0.65
- **内容**: latest_summary はアプリの要約の時刻として session.last_activity を返す。しかし DesktopSession.summary は turnWrapUp.description を優先し、これには最新の返答に対するものかの確認 (is_current) が適用されない。要約の後に会話が続いたセッションでは、古い要約に新しい時刻が付く。
- **根拠**: model.py: `return self.summary, self.last_activity`。sources.py 529-541 行: is_current は postTurnSummary だけに適用され、`recap = as_text(as_dict(row.get("turnWrapUp")).get("description"))` は無条件に使われる。postTurnSummaryFor と lastAssistantUuid が異なり last_activity=2000 のセッション A と、一致していて last_activity=1500 の B を与えると、Project.summary は A の要約を時刻 2000 で返した。
- **影響**: 複数セッションのプロジェクトで、カードの「直近の要約」に古い内容が出て、PR 本文の「最も新しいものを出す」に反する。summary_at も実際の要約時刻と異なる。発生には、会話の継続後も turnWrapUp がアプリの記録に残ることが条件で、この点は実データでは確認していない。
- **修正案**: 要約が最新の返答に対するものでない場合は、last_activity を時刻に使わない。turnWrapUp に時刻や対象の識別子があればそれを使い、なければ is_current でない要約の優先度を下げる。複数セッションで古い要約が残る場合のテストを追加する。

#### 🟡 Medium `LOG-001` 削除したタスクを含む作業が永久に「途中で終了」になる

- **場所**: `agent_dashboard/sources.py:129`
- **分類**: `business-logic` / **検出**: logic / **確信度**: 0.88
- **内容**: TaskUpdate の status には、タスクを取り除く deleted がある。_update_task はこれを通常の状態として保存し、is_done は全手順が completed であることを求めるため、残りの手順がすべて完了しても作業が完了にならない。
- **根拠**: is_done: `return all(step.status == "completed" for step in self.steps)`。_update_task: `step.status = status`。TaskCreate a, b の後に a=completed, b=deleted を適用し、次の依頼を記録すると、状態は stopped、手順は ['completed', 'deleted']、done は 1 になった。
- **影響**: 完了した作業が「途中で終了」と表示され、「完了 n / m 件」と手順の分母も誤る。note_request の closed 判定も成立しないため、次の依頼の処理中に「作業中」と出る。deleted を保存する点は以前からあるが、作業の完了判定への影響は今回の変更で生じる。
- **修正案**: taskId の対応を保つため _tasks の要素は残し、deleted の手順は Work.steps から除く(または is_done と件数の集計から除外する)。全手順が削除された作業の扱いも決め、deleted を含むテストを追加する。

#### 🔵 Low `LOG-005` 下線形式の見出しと複数行の HTML コメントが説明に混ざる

- **場所**: `agent_dashboard/about.py:62`
- **分類**: `boundary` / **検出**: logic / **確信度**: 0.93
- **内容**: 見出しは # 形式だけを認識する。=== や --- を下に置く形式では節が分かれず、=== の行も本文になる。HTML コメントは < で始まる行だけが除かれ、2 行目以降が残る。
- **根拠**: 'Tool\n====\nIntro.\n\nUsage\n-----\nrun it' の結果は 'Tool ==== Intro.\nUsage\nrun it'、'# T\n<!--\nTODO hidden\n-->\nIntro.' の結果は 'TODO hidden --> Intro.' だった。
- **影響**: 該当する README では、記号、使い方の節、画面に出さない前提のコメントが説明に表示される。
- **修正案**: 解析の前に <!-- から --> までを除き、次の行が = または - だけの段落を見出しとして扱う。

#### 🔵 Low `SEC-003` README がフォルダー内の .env などへのリンクでも中身を表示する

- **場所**: `agent_dashboard/about.py:111`
- **分類**: `path-traversal` / **検出**: security / **確信度**: 0.85
- **内容**: リンク先がフォルダー内かどうかだけを確かめ、リンク先が文書かどうかは確かめていない。README.md が同じフォルダーの .env を指すと、その内容が説明として表示される。
- **根拠**: `if not path.is_relative_to(folder.resolve()) or not path.is_file()` は、README.md → .env のリンクを通す。ダミーの .env で read_about を実行し、`About(text='DUMMY_KEY=dummy-value', source='README.md')` を確認した。発生条件: 取得したリポジトリに README.md → .env のリンクがあり、利用者が後から .env を作る。
- **影響**: 秘密情報の先頭 (最大約 400 文字) が画面と JSON 出力に出る。外部への送信はなく、見えるのは画面や出力の共有先と、README が注意している共用 PC のほかの利用者に限られる。
- **修正案**: 解決後のファイル名も README_NAMES や .md / .txt などの許可リストで確かめる。docs/README.md などへの正当なリンクは引き続き読める。
- **参照**: CWE-59, CWE-200

#### 🔵 Low `LOG-006` 64 KB を超える正常な package.json が読み取りエラーになる

- **場所**: `agent_dashboard/about.py:115`
- **分類**: `boundary` / **検出**: logic / **確信度**: 0.93
- **内容**: read_head は全種類のファイルを先頭 64 KB で切る。README では問題ないが、JSON は途中で切れると解析できない。pyproject.toml も切れる位置によって解析に失敗する。BOM 付きの package.json も、utf-8 で復号するため失敗する。
- **根拠**: `return stream.read(MAX_FILE_BYTES).decode("utf-8", "replace")` の結果を json.loads に渡している。約 70 KB の正しい package.json と BOM 付きの package.json は、どちらも About が None になり、unreadable (JSONDecodeError) の警告が出た。
- **影響**: 説明が表示されず、正常なファイルについて「読めないため無視しました」という警告が更新のたびに出る。該当するファイルは少ない。
- **修正案**: JSON と TOML には別の大きめの上限を設け、超えた場合は警告せずに次の候補へ進む。復号には utf-8-sig を使う。

#### 🔵 Low `ARC-005` 開けないフォルダー 1 つにつき、同じ原因の警告が 6 件出る

- **場所**: `agent_dashboard/about.py:132`
- **分類**: `error-handling` / **検出**: architecture / **確信度**: 0.90
- **内容**: read_about は候補のファイルごとに例外を捕まえて警告を足す。フォルダー自体に権限がない場合も次の候補へ進むため、存在するか分からないファイルの分まで警告になる。
- **根拠**: FileNotFoundError と NotADirectoryError 以外の OSError は `warnings.append(unreadable(folder / name, error))` の後に continue する。権限を 0 にしたフォルダーで read_about を実行すると、警告は 6 件だった。app.js の drawMessages は全警告を " / " でつないで 1 つの欄に出す。
- **影響**: 権限のないプロジェクトが 1 つあるだけで、画面と標準エラー出力に 6 件の警告が更新のたびに並び、ほかの警告やエラーが埋もれる。
- **修正案**: フォルダーを開けないことを最初に判定し、フォルダーの警告 1 件だけを出して終える。

#### 🔵 Low `ARC-002` プロジェクト全体の集計が、表示用に絞り込んだ sessions から計算される

- **場所**: `agent_dashboard/model.py:143`
- **分類**: `separation-of-concerns` / **検出**: architecture / **確信度**: 0.85
- **内容**: Project.works、edited_files、first_activity、summary は self.sessions から毎回計算する。一方 cli.filter_projects は、保管済みを除いた sessions に差し替えた Project を作る。そのため、表示の絞り込みがプロジェクト全体の集計値まで変える。README は「全セッションの作業計画」と説明している。
- **根拠**: cli.py:119 の `replace(project, sessions=kept)` の後に project_json が呼ばれる。通常 1 件(計画 2 件)と保管済み 1 件(計画 3 件)の合成データでは、`list --json` 相当で works 2 件・edited_files 1、`--all` 相当で works 5 件・edited_files 2 になった。web.snapshot と run_show は filter_projects を通らないため、常に全件になる。
- **影響**: 同じプロジェクトの同じ JSON 項目が、`asd list --json` と `asd show --json` や Web 画面とで食い違う。JSON を使うスクリプトが完了数や変更ファイル数を誤る。今後、集計項目を足すたびに同じ差が生じる。
- **修正案**: 全体の集計は絞り込みの前に確定させて Project に持たせるか、絞り込んだ一覧を sessions とは別の項目にする。現在の動作が意図どおりなら、`list --json` の集計は保管済みを含まないと README に書く。

#### 🔵 Low `LOG-004` 中断した古い計画が、計画のない別の依頼の処理中に「作業中」になる

- **場所**: `agent_dashboard/model.py:151`
- **分類**: `business-logic` / **検出**: logic / **確信度**: 0.80
- **内容**: 未完了の計画は、後の依頼が wrap_up で終わっても closed にならない。その後の依頼が計画を作らない限り最新の作業であり続け、セッションが動くたびに WORKING と判定される。
- **根拠**: `is_current = not work.closed and (work is latest or is_resumed)`。計画 old を作成し、note_request、wrap_up、note_request の順に適用してセッション状態を working にすると、old の状態は working になった。_wrap_up は _has_new_request が真のとき計画に触れない。
- **影響**: 進んでいない過去の計画が、展開された「作業中」として表示される。依頼の直後は計画を再開するか判別できないため、短時間の表示は避けにくいが、別の依頼が wrap_up で終わった後も続く。
- **修正案**: _has_new_request が真の状態で wrap_up が来たら、前の計画は未完了のまま現在の作業から外す印を付ける。計画が再び進んだときに印を外す。

#### 🔵 Low `ARC-004` 説明の文書を、使わない操作も含めて毎回すべて読み直す

- **場所**: `agent_dashboard/model.py:323`
- **分類**: `performance` / **検出**: architecture / **確信度**: 0.75
- **内容**: Dashboard.projects() は呼ばれるたびに、全プロジェクトの README などを読んで解析する。会話記録は追記分だけを読む設計だが、説明には再利用の仕組みがない。説明を表示しない list(文字表示)、watch、status と、パスの確認だけが目的の web の change_status でも読む。
- **根拠**: ループ内で `about = read_about(Path(path), self.warnings)` を無条件に呼ぶ。web.py の snapshot と change_status は、どちらも self.lock を持ったまま projects() を呼ぶ。合成データの実測は 1 回あたり、約 10 KB の README で約 1 ms、約 64 KB で約 6 ms。30 プロジェクトで各 10 KB と仮定すると、3 秒ごとに約 30 ms。
- **影響**: ローカルディスクでは負荷は小さい。ただし、応答の遅いネットワーク上のフォルダーが 1 つでもあると、その読み取りを待つ間はロックが解放されず、全プロジェクトの更新とステータスの保存が待たされる(コードからの推定で、再現はしていない)。
- **修正案**: Dashboard に、パスごとの結果をファイルの更新時刻とサイズ付きで保持し、変わったときだけ読み直す。社内規約の TTL は API 応答のキャッシュが対象だが、保持期間も決めておくと安全。または、説明を使う表示でだけ読む。

#### 🔵 Low `ARC-003` 全作業の手順と結果を 3 秒ごとに全件送るため、応答が履歴に比例して増え続ける

- **場所**: `agent_dashboard/render.py:338`
- **分類**: `performance` / **検出**: architecture / **確信度**: 0.80
- **内容**: project_json は過去の全作業について、手順と結果の全文を返す。画面が最初に出すのは 5 件で、手順と結果は開いた作業でしか使わない。以前の応答に含まれた計画は、セッションごとに最新の 1 つだけだった。
- **根拠**: `"works": [work_json(work, state) for work, state in project.works]` に件数の上限がない。app.js は REFRESH_MS = 3000 で取得し、毎回 JSON.stringify で全体を比較する。1 プロジェクト 30 セッション、各 10 計画、各 8 手順、結果 200 字という仮定の合成データでは、応答 577 KB のうち works が 534 KB で、先頭 5 件だけなら 8 KB だった。実際の件数は未確認。
- **影響**: 長く使うほど、サーバーのロック内での組み立てと、ブラウザーでの解析・比較の負荷が増える。通信は同じ PC の中だけなので、当面の実害は小さい。
- **修正案**: 一覧の応答では、画面の集計に要る件数と各作業の見出しだけを返し、手順と結果は開いたときに取得する。先に実データで応答サイズを測り、問題になる大きさでなければ見送ってよい。

#### 🔵 Low `LOG-007` 作業中の計画が 6 件目以降にあると一覧に出ない

- **場所**: `agent_dashboard/web/app.js:219`
- **分類**: `requirement` / **検出**: logic / **確信度**: 0.85
- **内容**: 作業は開始時刻の新しい順に並び、先頭の 5 件だけが表示される。状態は考慮されないため、早く始まって続いている作業は「ほか n 件」に隠れる。
- **根拠**: `works.slice(0, WORKS_SHOWN)`。Project.works は started の降順で返す。同じファイルのセッション一覧とサブエージェント一覧は、`Math.max(SESSIONS_SHOWN, ...)` と `Math.max(AGENTS_SHOWN, session.subagents.active)` で稼働中の件数まで上限を広げている。
- **影響**: 並行するセッションで新しい計画が 5 件以上作られると、README の「作業中のものは手順が開いた状態で出ます」が満たされない。
- **修正案**: 最後の作業中の項目の位置まで表示件数を広げる。

---
<sub>生成: 2026-12-30T03:56:12+00:00 / ポリシー: `review/policy/` / 判定ルール: `review/config/review-config.json`</sub>
