"use strict";

// 描画の前に読み込み、保存済みのテーマと言語を反映する (切り替わりのちらつきを防ぐ)。
const MESSAGES = {
  ja: {
    "language": "表示言語",
    "theme": "ダークモード",
    "counts": "セッションの状態ごとの件数",
    "running": "稼働中のエージェント",
    "running.empty": "作業中のエージェントはありません",
    "projects": "プロジェクト",
    "projects.empty": "条件に合うプロジェクトがありません",
    "search": "名前で検索",
    "search.label": "プロジェクト名で検索",
    "filter.label": "ステータスで絞り込み",
    "filter.all": "すべてのステータス",
    "archived.show": "保管済みも表示",
    "updated": "最終更新 {time}",
    "refresh": "更新",
    "status.label": "{name} のステータス",
    "status.consulting": "コンサル中",
    "status.development": "開発作業中",
    "status.modification": "改修中",
    "status.maintenance": "保守中",
    "status.on-hold": "保留中",
    "status.completed": "完了済み",
    "status.unset": "未設定",
    "status.change": "ステータス変更",
    "status.auto": "（自動）",
    "status.clear": "ステータス自動更新",
    "state.needs_input": "要対応",
    "state.working": "作業中",
    "state.review": "確認待ち",
    "state.idle": "待機中",
    "state.done": "応答完了",
    "state.stopped": "停止",
    "state.archived": "保管済み",
    "state.interrupted": "中断",
    "state.unverified": "サンドボックス内で動いているため、起動中かどうかを確認できません",
    "step.completed": "完了",
    "step.in_progress": "作業中",
    "step.pending": "未着手",
    "time.unknown": "不明",
    "time.now": "たった今",
    "time.minutes": "{n}分前",
    "time.hours": "{n}時間前",
    "time.days": "{n}日前",
    "more": "ほか {n} 件を表示",
    "less": "少なく表示",
    "needs": "必要な対応: {text}",
    "action": "実行中の操作",
    "action.none": "実行中の操作なし",
    "about": "プロジェクトの説明",
    "about.first_work": "最初の作業より",
    "about.none": "説明はありません。フォルダーに README.md を置くと、ここに表示されます",
    "fact.started": "開始 {date}",
    "fact.steps": "手順 {done}/{total}",
    "fact.files": "変更したファイル {n} 件",
    "works": "プロジェクト全体のプラン",
    "works.count": "完了 {done} / {total} 件",
    "works.meter": "完了した作業の割合",
    "works.none": "計画の記録はありません",
    "work.done": "完了",
    "work.working": "作業中",
    "work.stopped": "途中で終了",
    "work.recap": "結果: ",
    "plan.short": "プラン {done}/{total}",
    "plan.none": "計画はありません",
    "agents": "サブエージェント",
    "agents.count": "作業中 {active} / 累計 {total}",
    "agents.active": "作業中のサブエージェント {n} 件",
    "agents.none": "使われていません",
    "agents.unknown": "種類不明",
    "context": "コンテキスト",
    "context.meter": "コンテキスト使用率",
    "context.none": "記録がありません",
    "context.compactions": "圧縮 {n} 回",
    "summary": "直近の要約",
    "details": "状態詳細",
    "sessions.empty": "表示できるセッションはありません",
    "sessions.archived": "保管済みのセッションだけです。「保管済みも表示」で確認できます",
    "untitled": "(無題 {id})",
    "source.desktop": "デスクトップ",
    "source.cli": "CLI",
    "notice.unreadable": "{path} を読めないため無視しました ({detail})",
    "notice.bad_lines": "{path} の {detail} 行は JSON として読めず、除外しました",
    "notice.missing_home": "{path} がありません。CLAUDE_CONFIG_DIR で場所を指定できます",
    "error.save": "ステータスを変更できませんでした: {text}",
    "error.connection": "サーバーに接続できません。端末で asd web が動いているか確認してください",
    "error.invalid_status": "使えないステータスです",
    "error.project_not_found": "プロジェクトが見つかりません。画面を再読み込みしてください",
    "error.status_file": "ステータスのファイル {path} を読み書きできません。内容と権限を確認してください",
    "error.context_window": "ASD_CONTEXT_WINDOW の値が使えません。200000 のような正の整数にしてください",
    "error.forbidden": "この接続元からは利用できません",
    "error.bad_request": "送信内容の形式が正しくありません",
    "error.not_found": "ページがありません",
    "error.unknown": "予期しないエラーが起きました。端末の表示を確認してください",
  },
  en: {
    "language": "Language",
    "theme": "Dark mode",
    "counts": "Number of sessions in each state",
    "running": "Active agents",
    "running.empty": "No agents are working",
    "projects": "Projects",
    "projects.empty": "No projects match these filters",
    "search": "Search by name",
    "search.label": "Search by project name",
    "filter.label": "Filter by status",
    "filter.all": "All statuses",
    "archived.show": "Show archived",
    "updated": "Updated {time}",
    "refresh": "Refresh",
    "status.label": "Status of {name}",
    "status.consulting": "Consulting",
    "status.development": "In development",
    "status.modification": "Modifying",
    "status.maintenance": "Maintenance",
    "status.on-hold": "On hold",
    "status.completed": "Completed",
    "status.unset": "Not set",
    "status.change": "Change status",
    "status.auto": " (auto)",
    "status.clear": "Update status automatically",
    "state.needs_input": "Needs input",
    "state.working": "Working",
    "state.review": "Ready for review",
    "state.idle": "Idle",
    "state.done": "Responded",
    "state.stopped": "Stopped",
    "state.archived": "Archived",
    "state.interrupted": "Interrupted",
    "state.unverified": "Running in a sandbox, so this process can't be checked",
    "step.completed": "done",
    "step.in_progress": "in progress",
    "step.pending": "not started",
    "time.unknown": "Unknown",
    "time.now": "Just now",
    "time.minutes": "{n} min ago",
    "time.hours": "{n} hr ago",
    "time.days": "{n}d ago",
    "more": "Show {n} more",
    "less": "Show less",
    "needs": "Needs: {text}",
    "action": "Current action",
    "action.none": "No current action",
    "about": "About this project",
    "about.first_work": "From the first task",
    "about.none": "No description. Add a README.md to the folder to show one here",
    "fact.started": "Started {date}",
    "fact.steps": "Steps {done}/{total}",
    "fact.files": "Files changed: {n}",
    "works": "Project plan",
    "works.count": "{done} of {total} done",
    "works.meter": "Share of tasks done",
    "works.none": "No plans recorded",
    "work.done": "Done",
    "work.working": "Working",
    "work.stopped": "Ended early",
    "work.recap": "Result: ",
    "plan.short": "Plan {done}/{total}",
    "plan.none": "No plan",
    "agents": "Subagents",
    "agents.count": "{active} working / {total} total",
    "agents.active": "Subagents working: {n}",
    "agents.none": "None used",
    "agents.unknown": "Unknown type",
    "context": "Context",
    "context.meter": "Context used",
    "context.none": "No data",
    "context.compactions": "Compactions: {n}",
    "summary": "Latest summary",
    "details": "Status details",
    "sessions.empty": "No sessions to show",
    "sessions.archived": "All sessions are archived. Select “Show archived” to see them",
    "untitled": "(Untitled {id})",
    "source.desktop": "Desktop",
    "source.cli": "CLI",
    "notice.unreadable": "Skipped {path} because it can't be read ({detail})",
    "notice.bad_lines": "Skipped lines that aren't valid JSON in {path}: {detail}",
    "notice.missing_home": "{path} doesn't exist. Set its location with CLAUDE_CONFIG_DIR",
    "error.save": "Couldn't change the status: {text}",
    "error.connection": "Can't reach the server. Check that asd web is running in your terminal",
    "error.invalid_status": "That status isn't available",
    "error.project_not_found": "Project not found. Reload the page",
    "error.status_file": "Can't read or write the status file {path}. Check its contents and permissions",
    "error.context_window": "ASD_CONTEXT_WINDOW isn't valid. Set a positive integer such as 200000",
    "error.forbidden": "Access from this address isn't allowed",
    "error.bad_request": "The request format isn't valid",
    "error.not_found": "Page not found",
    "error.unknown": "Something went wrong. Check the terminal for details",
  },
};

const systemDark = matchMedia("(prefers-color-scheme: dark)");
const PREFERENCES = {
  // 一度も切り替えていない間は OS の設定に合わせる。
  theme: { key: "asd-theme", values: ["light", "dark"], initial: () => (systemDark.matches ? "dark" : "light") },
  language: { key: "asd-language", values: ["ja", "en"], initial: () => "ja" },
};

function getPreference(name) {
  const { key, values, initial } = PREFERENCES[name];
  const saved = localStorage.getItem(key);
  return values.includes(saved) ? saved : initial();
}

function applyPreferences() {
  document.documentElement.dataset.theme = getPreference("theme");
  document.documentElement.lang = getPreference("language");
}

function setPreference(name, value) {
  localStorage.setItem(PREFERENCES[name].key, value);
  applyPreferences();
}

function t(key, values = {}) {
  const text = MESSAGES[document.documentElement.lang][key];
  // 辞書にない値は、新しい Claude Code が追加した状態などなので、そのまま見せる。
  if (text === undefined) return key.slice(key.indexOf(".") + 1);
  return text.replace(/\{(\w+)\}/g, (_, name) => String(values[name] ?? ""));
}

function translatePage() {
  for (const node of document.querySelectorAll("[data-i18n]")) node.textContent = t(node.dataset.i18n);
  for (const node of document.querySelectorAll("[data-i18n-label]")) {
    node.setAttribute("aria-label", t(node.dataset.i18nLabel));
  }
  for (const node of document.querySelectorAll("[data-i18n-placeholder]")) {
    node.placeholder = t(node.dataset.i18nPlaceholder);
  }
}

applyPreferences();
