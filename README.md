# Agent Session Dashboard (`asd`)

Claude Code(CLI とデスクトップアプリ)のセッションを、プロジェクト別に端末へ表示します。
Python 3.11 以降の標準ライブラリだけで動きます。外部への通信はなく、Claude のファイルは読み取るだけです。

## 使い方

```bash
./asd                            # 一覧
./asd watch                      # 5 秒ごとに更新 (-n で間隔を変更)
./asd show PROJECT_NAME           # 詳細: 作業手順、コンテキスト、子Agent、要約
./asd status PROJECT_NAME 開発作業中  # ステータスを変更
./asd status PROJECT_NAME         # 現在のステータスを確認
./asd list --active              # 動きのあるプロジェクトだけ
./asd list --status 保守中        # ステータスで絞り込み
./asd list --all --json          # 保管済みも含めて JSON で出力
```

`PROJECT_NAME` は一覧に出るプロジェクト名に置き換えてください。名前、名前の一部、パスのどれでも指定できます。

## プロジェクトのステータス(手動)

| 表示 | 英語キー |
|---|---|
| コンサル中 | `consulting` |
| 開発作業中 | `development` |
| 改修中 | `modification` |
| 保守中 | `maintenance` |
| 保留中 | `on-hold` |
| 完了済み | `completed` |

解除は `未設定` (`unset`) です。`data/project-status.json` に保存されます。

## セッションの状態(自動)

| 表示 | 条件 |
|---|---|
| 要対応 | 許可や回答を待っている、またはアプリの要約が `blocked` |
| 作業中 | プロセスが応答を処理している |
| 確認待ち | アプリの要約が `review_ready` |
| 待機中 | 起動中で、次の指示を待っている |
| 応答完了 | アプリの要約が `completed` |
| 停止 | プロセスがなく、上のどれにも当たらない |
| 保管済み | アプリでアーカイブした (`--all` で表示) |

`?` は、サンドボックスやコンテナの中で実行したため、プロセスの生存を確認できなかった印です。

- **進捗**: Claude が作った作業計画の完了数です。計画を作らなかったセッションは「計画なし」になります。
- **コンテキスト**: 直近のリクエストの入力トークン数です。上限は Haiku を 200k、ほかを 1M として計算します。
  上限より手前で自動圧縮されることがあるため、`show` で圧縮回数も確認してください。

## 環境変数

| 名前 | 用途 |
|---|---|
| `CLAUDE_CONFIG_DIR` | `~/.claude` 以外を読む |
| `ASD_DESKTOP_DIR` | デスクトップアプリのデータの場所。WSL2 から Windows 版を読むときなど |
| `ASD_DATA_DIR` | ステータスの保存先 |
| `ASD_CONTEXT_WINDOW` | コンテキスト上限のトークン数 |
| `NO_COLOR` | 色を付けない |

## 注意

- 出力にはセッションの題名と要約が含まれます。共有する前に、顧客名などがないか確認してください。
- 読み取るファイルは非公開の形式です。Claude Code の更新で項目が変わると、一部が「不明」になることがあります。

## テスト

```bash
python3 -m unittest discover -t . -s tests
```
