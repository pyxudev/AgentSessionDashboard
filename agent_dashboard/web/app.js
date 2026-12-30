"use strict";

const REFRESH_MS = 3000;
const REFRESH_FEEDBACK_MS = 500;
const AGENTS_SHOWN = 3;
const SESSIONS_SHOWN = 3;
const WORKS_SHOWN = 5;
const HIGH_CONTEXT = 0.8;
const ORDER_KEY = "asd-order";
const DRAG_START_PX = 6; // これより短い動きは、ただのクリックとみなす
const SCROLL_EDGE_PX = 70;
const SCROLL_STEP_PX = 14;
const SCROLL_INTENT_PX = 24;
const ICONS = {
  needs_input: "!", working: "▶", review: "◆", idle: "○",
  done: "✓", stopped: "■", archived: "▣", interrupted: "■",
};
const ACTIVE = ["needs_input", "working"];

const byId = (id) => document.getElementById(id);
const view = {
  data: null,
  cards: new Map(), // プロジェクトのパス → カードの部品
  pending: new Map(), // 保存中のステータス
  saves: Promise.resolve(),
  saveError: null, // 次に変更するまで表示し続ける
  loadError: null,
  opened: new Map(), // 利用者が開閉したものだけを覚え、ほかは状態に合わせる
  expanded: new Set(), // 「ほか n 件」を開いた一覧
  pressing: false,
  drag: null, // 移動中のカード
  request: 0,
  drawn: "",
};

// 題名などは外部由来の文字列なので、HTML としては解釈させない。
function h(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props)) {
    if (value === null || value === undefined || value === false) continue;
    if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else node.setAttribute(name, value === true ? "" : value);
  }
  node.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

function relative(iso) {
  if (!iso) return t("time.unknown");
  const minutes = Math.floor(Math.max(0, Date.now() - Date.parse(iso)) / 60000);
  if (minutes < 1) return t("time.now");
  if (minutes < 60) return t("time.minutes", { n: minutes });
  if (minutes < 1440) return t("time.hours", { n: Math.floor(minutes / 60) });
  return t("time.days", { n: Math.floor(minutes / 1440) });
}

const titleOf = (session) => (session.untitled ? t("untitled", { id: session.id.slice(0, 8) }) : session.title);
const time = (iso) => h("time", { class: "muted", datetime: iso || "" }, relative(iso));

function stateLabel(state, verified = true, suffix = "") {
  const title = verified ? null : t("state.unverified");
  return h("span", { class: "state", "data-state": state, "data-icon": ICONS[state], title },
    `${t(`state.${state}`)}${verified ? "" : "?"}${suffix}`);
}

function meter(label, value, high = false) {
  const percent = Math.min(100, Math.round(value * 100));
  const bar = h("div");
  bar.style.width = `${percent}%`;
  return h("div", {
    class: high ? "meter high" : "meter", role: "progressbar", "aria-label": label,
    "aria-valuemin": 0, "aria-valuemax": 100, "aria-valuenow": percent,
  }, bar);
}

const shownSessions = (project) => project.sessions.filter(
  (s) => s.state !== "archived" || byId("show-archived").checked,
);

function savedOrder() {
  try {
    const paths = JSON.parse(localStorage.getItem(ORDER_KEY));
    return Array.isArray(paths) ? paths : [];
  } catch {
    return []; // 壊れた値は、並べ替えていないものとして扱う
  }
}

// 並べ替えた後に増えたプロジェクトは、気づけるように先頭へ出す。
function orderedProjects() {
  const position = new Map(savedOrder().map((path, index) => [path, index]));
  const place = (project) => position.get(project.path) ?? -1;
  return [...view.data.projects].sort((a, b) => place(a) - place(b));
}

// 移動先のカードがある位置に入れる。絞り込みで隠れているカードの順番は保つ。
function moveProject(path, target) {
  const paths = orderedProjects().map((project) => project.path);
  const from = paths.indexOf(path);
  const to = paths.indexOf(target);
  if (from < 0 || to < 0 || from === to) return;
  paths.splice(from, 1);
  paths.splice(to, 0, path);
  // フォルダーが一時的に見えないプロジェクトの順番も捨てない。
  const missing = savedOrder().filter((saved) => !paths.includes(saved));
  localStorage.setItem(ORDER_KEY, JSON.stringify([...paths, ...missing]));
  draw();
}

function moveByKey(event, path) {
  const step = { ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 }[event.key];
  if (!step) return;
  event.preventDefault();
  const projects = shownProjects();
  const target = projects[projects.findIndex((project) => project.path === path) + step];
  if (!target) return;
  moveProject(path, target.path);
  view.cards.get(path).root.scrollIntoView({ block: "nearest" });
}

function startDrag(event, path) {
  const onHandle = event.target.closest(".handle");
  // 指で見出しに触れたときは、画面のスクロールを優先する。
  if (event.button !== 0 || view.drag || (!onHandle && (event.pointerType !== "mouse" || event.target.closest("select, .path")))) return;
  const { root } = view.cards.get(path);
  view.drag = { path, root, x: event.clientX, y: event.clientY, scrollY, at: event, target: null, moving: false };
  event.currentTarget.setPointerCapture(event.pointerId);
}

function dragTo(event) {
  const { drag } = view;
  if (!drag) return;
  drag.at = event;
  if (drag.moving || Math.hypot(event.clientX - drag.x, event.clientY - drag.y) < DRAG_START_PX) return;
  drag.moving = true;
  drag.root.classList.add("dragging");
  requestAnimationFrame(followPointer);
}

// 端の近くでつかんで横へ運ぶときに流れないよう、つかんだ位置からその端へ動いたときだけ送る。
function edgeDirection(startY, y, height) {
  const top = Math.min(SCROLL_EDGE_PX, Math.max(startY - SCROLL_INTENT_PX, 8));
  const bottom = Math.max(height - SCROLL_EDGE_PX, Math.min(startY + SCROLL_INTENT_PX, height - 8));
  if (y < top) return -1;
  return y > bottom ? 1 : 0;
}

// 画面の端では指やマウスが止まっていてもスクロールを続けるため、描画のたびに位置を合わせる。
function followPointer() {
  const { drag } = view;
  if (!drag?.moving) return;
  const { clientX, clientY } = drag.at;
  scrollBy(0, edgeDirection(drag.y, clientY, innerHeight) * SCROLL_STEP_PX);
  drag.root.style.translate = `${clientX - drag.x}px ${clientY - drag.y + scrollY - drag.scrollY}px`;
  const under = document.elementFromPoint(clientX, clientY)?.closest(".project");
  if (under !== drag.target) {
    drag.target?.classList.remove("drop-target");
    under?.classList.add("drop-target");
    drag.target = under;
  }
  requestAnimationFrame(followPointer);
}

function endDrag(isDropped) {
  const { drag } = view;
  if (!drag) return;
  view.drag = null;
  drag.root.classList.remove("dragging");
  drag.root.style.translate = "";
  drag.target?.classList.remove("drop-target");
  const target = [...view.cards].find(([, card]) => card.root === drag.target);
  if (!isDropped || !target) return;
  view.pressing = false; // 離した後なので、待たずに描き直せる
  moveProject(drag.path, target[0]);
}

function shownProjects() {
  const query = byId("search").value.trim().toLowerCase();
  const status = byId("status-filter").value;
  return orderedProjects().filter((p) =>
    (shownSessions(p).length || !p.status_automatic)
    && [p.name, ...shownSessions(p).map(titleOf)].some((text) => text.toLowerCase().includes(query))
    && (!status || p.status === status));
}

function reveal(project, session) {
  view.opened.set(session.id, true);
  view.expanded.add(`sessions:${project.path}`);
  if (!shownProjects().includes(project)) {
    byId("search").value = "";
    byId("status-filter").value = "";
  }
  view.pressing = false; // クリックの処理中なので、待たずに描き直し、移動先の位置を測る
  draw();
  const card = view.cards.get(project.path);
  if (!card) return;
  card.root.scrollIntoView({ block: "start" });
  const summary = card.body.querySelector(`[data-key="${CSS.escape(`session:${session.id}`)}"]`);
  card.body.scrollTop = summary?.parentNode.offsetTop ?? 0;
}

function moreButton(key, hidden) {
  const all = view.expanded.has(key);
  return hidden > 0 && h("button", {
    type: "button", class: "link", "data-key": key,
    onclick: () => {
      if (all) view.expanded.delete(key); else view.expanded.add(key);
      draw();
    },
  }, all ? t("less") : t("more", { n: hidden }));
}

function drawCounts() {
  const sessions = view.data.projects.flatMap(shownSessions);
  byId("counts").replaceChildren(...view.data.states.flatMap((state) => {
    const count = sessions.filter((s) => s.state === state).length;
    return count ? [h("li", {}, stateLabel(state, true, ` ${count}`))] : [];
  }));
}

function drawRunning() {
  const cards = view.data.projects.flatMap((project) => project.sessions
    .filter((s) => ACTIVE.includes(s.state) || s.subagents.active)
    .map((s) => h("button", {
      type: "button", "data-key": `run:${s.id}`,
      onclick: () => reveal(project, s),
    },
    h("div", { class: "row" }, stateLabel(s.state, s.state_verified),
      h("span", { class: "muted", title: project.path }, project.title)),
    h("strong", {}, titleOf(s)),
    // 行数を固定し、更新のたびに下のボタンの位置がずれるのを防ぐ。
    h("div", { class: "line" }, s.needs_action ? t("needs", { text: s.needs_action })
      : s.progress.current ? `${s.progress.done}/${s.progress.total} ${s.progress.current}` : t("plan.none")),
    h("div", { class: "line code" }, s.progress.action || t("action.none")),
    h("div", { class: "line muted" }, t("agents.active", { n: s.subagents.active })))));
  byId("running").replaceChildren(...(cards.length ? cards
    : [h("p", { class: "empty" }, t("running.empty"))]));
}

function block(name, title, value, ...children) {
  return h("section", { class: `block ${name}` },
    h("h5", {}, h("span", {}, title), value && h("span", { class: "value" }, value)), ...children);
}

// 終わった作業に残る「進行中」は、もう動いていないので未着手と同じ印にする。
function stepList(steps, isLive) {
  const shown = (status) => (!isLive && status === "in_progress" ? "pending" : status);
  return h("ol", { class: "steps" }, steps.map((step) => h("li", { "data-status": shown(step.status) },
    h("span", {}, step.text,
      h("span", { class: "visually-hidden" }, ` (${t(`step.${shown(step.status)}`)})`)))));
}

function agentsBlock(session) {
  const order = ["working", "interrupted", "done"];
  const agents = [...session.subagents.items].sort((a, b) =>
    order.indexOf(a.state) - order.indexOf(b.state)
    || Date.parse(b.last_activity) - Date.parse(a.last_activity));
  const key = `agents:${session.id}`;
  const limit = Math.max(AGENTS_SHOWN, session.subagents.active);
  const count = t("agents.count", { active: session.subagents.active, total: agents.length });
  return block("agents-block", t("agents"), agents.length ? count : null,
    agents.length ? null : h("p", { class: "muted" }, t("agents.none")),
    h("ul", { class: "agents" }, (view.expanded.has(key) ? agents : agents.slice(0, limit)).map((a) => h("li", {},
      h("div", { class: "row" }, stateLabel(a.state), h("span", { class: "muted" }, a.kind || t("agents.unknown")),
        time(a.last_activity)),
      a.description && h("div", {}, a.description),
      a.state === "working" && a.action && h("div", { class: "code" }, a.action)))),
    moreButton(key, agents.length - limit));
}

function contextBlock(session) {
  const { tokens, window: limit, compactions } = session.context;
  const ratio = tokens ? tokens / limit : 0;
  const k = (n) => `${Math.round(n / 1000).toLocaleString(document.documentElement.lang)}k`;
  return block("context", t("context"), tokens ? `${Math.round(ratio * 100)}%` : null,
    tokens ? meter(t("context.meter"), ratio, ratio >= HIGH_CONTEXT) : null,
    h("p", {}, tokens ? `${k(tokens)} / ${k(limit)}` : t("context.none")),
    h("p", { class: "muted" }, t("context.compactions", { n: compactions })));
}

function aboutBlock(project) {
  // 説明の文書がないプロジェクトは、最初の作業を手がかりとして出す。
  const first = project.works.at(-1);
  const text = project.about?.text ?? first?.title;
  const source = project.about ? project.about.source : first && t("about.first_work");
  const started = project.first_activity
    && new Date(project.first_activity).toLocaleDateString(document.documentElement.lang);
  const steps = project.works.flatMap((work) => work.steps);
  const facts = [
    started && t("fact.started", { date: started }),
    steps.length && t("fact.steps", { done: steps.filter((s) => s.status === "completed").length, total: steps.length }),
    project.edited_files && t("fact.files", { n: project.edited_files }),
  ].filter(Boolean);
  return h("section", { class: "block about" },
    h("h5", {}, h("span", {}, t("about")), source && h("span", { class: "muted" }, source)),
    h("p", { class: text ? "prose" : "muted" }, text || t("about.none")),
    facts.length ? h("p", { class: "muted facts" }, facts.map((fact) => h("span", {}, fact))) : null);
}

function workItem(work) {
  const key = `work:${work.id}`;
  const open = view.opened.get(key) ?? work.state === "working";
  const done = work.steps.filter((s) => s.status === "completed").length;
  return h("li", { "data-state": work.state }, h("details", { open },
    h("summary", {
      "data-key": key,
      onclick: (event) => {
        event.preventDefault();
        view.opened.set(key, !open);
        draw();
      },
    },
    h("span", { class: "work-title" }, work.title),
    h("span", { class: "muted facts" }, h("span", {}, t(`work.${work.state}`)),
      h("span", {}, t("fact.steps", { done, total: work.steps.length })), time(work.updated))),
    open && h("div", { class: "work-body" },
      stepList(work.steps, work.state === "working"),
      work.recap && h("p", { class: "prose" }, h("strong", {}, t("work.recap")), work.recap))));
}

function worksBlock(project) {
  const { works } = project;
  const key = `works:${project.path}`;
  const done = works.filter((work) => work.state === "done").length;
  return block("works", t("works"), works.length ? t("works.count", { done, total: works.length }) : null,
    works.length ? meter(t("works.meter"), done / works.length) : h("p", { class: "muted" }, t("works.none")),
    h("ol", { class: "work-list" }, (view.expanded.has(key) ? works : works.slice(0, WORKS_SHOWN)).map(workItem)),
    moreButton(key, works.length - WORKS_SHOWN));
}

function overviewBlocks(project) {
  // 常駐中のサーバーを再起動するまでは、古い応答にこれらの項目がない。
  if (!project.works) return [];
  return [
    aboutBlock(project),
    project.summary && block("summary", t("summary"), null, h("p", { class: "prose" }, project.summary)),
    worksBlock(project),
  ].filter(Boolean);
}

function sessionBlock(session, index, projectSummary) {
  const isActive = ACTIVE.includes(session.state) || session.subagents.active > 0;
  const open = view.opened.get(session.id) ?? isActive;
  const { done, total } = session.progress;
  const facts = [t(`source.${session.source}`), session.model, session.branch];
  return h("details", { class: "session", open },
    h("summary", {
      "data-key": `session:${session.id}`,
      onclick: (event) => {
        event.preventDefault();
        view.opened.set(session.id, !open);
        draw();
      },
    },
    // 先頭のセッションの題名はカードのタイトルに出ている。2 件目以降は題名で区別する。
    h("h4", {}, index === 0 ? t("details") : titleOf(session)),
    h("div", { class: "row" }, stateLabel(session.state, session.state_verified),
      total ? h("span", { class: "plan-count" }, t("plan.short", { done, total })) : null,
      time(session.last_activity)),
    h("div", { class: "muted facts" }, facts.filter(Boolean).map((fact) => h("span", {}, fact)))),
    open && h("div", { class: "body" },
      session.needs_action && h("p", { class: "callout" }, t("needs", { text: session.needs_action })),
      session.progress.action && h("p", { class: "action" },
        h("span", { class: "muted" }, t("action")), h("span", { class: "code" }, session.progress.action)),
      h("div", { class: "columns" }, agentsBlock(session), contextBlock(session)),
      // カード上部に出している要約は繰り返さない。
      session.summary && session.summary !== projectSummary && block("summary", t("summary"), null, h("p", {}, session.summary))));
}

const statusOption = (key, text) => h("option", { value: key },
  h("span", { class: "dot", "data-status": key || "all" }), text);
const statusOptions = () => view.data.statuses.map((key) => statusOption(key, t(`status.${key}`)));
// 閉じた状態にも選択肢と同じ色の印を出す。未対応のブラウザーでは標準の表示になる。
const selectedButton = () => h("button", { type: "button" }, h("selectedcontent"));

// 長いパスは途中を省き、末尾のフォルダー名は必ず見せる。
function pathLine(path) {
  const end = path.lastIndexOf("/") + 1;
  return h("p", { class: "path muted", title: path },
    h("span", { class: "line" }, path.slice(0, end)), h("span", { class: "folder" }, path.slice(end)));
}

function createCard(path) {
  const card = {
    name: h("h3"),
    activity: h("div"),
    status: h("select", {
      "data-key": `status:${path}`, onchange: () => changeStatus(path, card.status.value),
    }, selectedButton(), statusOption("unset", ""), statusOptions()),
    overview: h("div", { class: "overview" }),
    sessions: h("div"),
  };
  card.handle = h("button", {
    type: "button", class: "handle", "data-key": `move:${path}`, title: t("move.hint"),
    onkeydown: (event) => moveByKey(event, path),
  });
  card.body = h("div", { class: "card-body" }, card.overview, card.sessions);
  card.root = h("article", { class: "project" },
    h("header", {
      onpointerdown: (event) => startDrag(event, path),
      onpointermove: dragTo,
      onpointerup: () => endDrag(true),
      onpointercancel: () => endDrag(false),
    }, card.handle, h("div", {}, card.name, pathLine(path), card.activity), card.status),
    card.body);
  return card;
}

// 先頭の選択肢は「自動」。自動判定中はその結果を示し、手動のときは自動へ戻す操作になる。
function showStatus(select, status, automatic) {
  const isJudged = automatic && status !== "unset";
  const text = isJudged ? t(`status.${status}`) : t(automatic ? "status.change" : "status.clear");
  const value = automatic ? "unset" : status;
  const option = [...select.options].find((o) => o.value === "unset");
  const drawn = `${automatic} ${status} ${text}`;
  if (select.value === value && select.dataset.drawn === drawn) return;
  select.dataset.drawn = drawn;
  option.replaceChildren(
    h("span", { class: "dot", "data-status": automatic ? status : "unset" }), text,
    ...(isJudged ? [h("span", { class: "muted" }, t("status.auto"))] : []));
  select.value = value;
  // 閉じた状態の表示は選択時の複製なので、文言の変更を反映させる。
  const shown = select.querySelector("selectedcontent");
  shown?.replaceChildren(...[...select.selectedOptions[0].childNodes].map((n) => n.cloneNode(true)));
}

function updateCard(card, project) {
  const sessions = shownSessions(project);
  const key = `sessions:${project.path}`;
  const limit = Math.max(SESSIONS_SHOWN, sessions.filter((s) => ACTIVE.includes(s.state)).length);
  const pending = view.pending.get(project.path);
  const [titled] = sessions.length ? sessions : project.sessions;
  card.name.textContent = titled ? titleOf(titled) : project.title;
  card.activity.replaceChildren(time(project.last_activity));
  card.status.setAttribute("aria-label", t("status.label", { name: project.name }));
  showStatus(card.status, pending ?? project.status, pending ? pending === "unset" : project.status_automatic);
  card.overview.replaceChildren(...overviewBlocks(project));
  card.sessions.replaceChildren(
    ...(view.expanded.has(key) ? sessions : sessions.slice(0, limit))
      .map((session, index) => sessionBlock(session, index, project.summary)),
    ...[moreButton(key, sessions.length - limit)].filter(Boolean),
    ...(sessions.length ? [] : [h("p", { class: "empty" }, project.sessions.length ? t("sessions.archived") : t("sessions.empty"))]),
  );
}

const isChoosing = () => document.activeElement?.closest("#projects select");

function drawProjects() {
  const grid = byId("projects");
  const projects = shownProjects();
  const roots = projects.map((project, index) => {
    if (!view.cards.has(project.path)) view.cards.set(project.path, createCard(project.path));
    const card = view.cards.get(project.path);
    updateCard(card, project);
    card.handle.setAttribute("aria-label", t("move.label", { name: project.name, n: index + 1, total: projects.length }));
    return card.root;
  });
  // カードを動かすと開いているドロップダウンが閉じるため、操作中は並べ替えない。
  const sameCards = roots.length === grid.children.length && roots.every((r) => r.parentNode === grid);
  const sameOrder = sameCards && roots.every((r, index) => r === grid.children[index]);
  if (!sameOrder && !(isChoosing() && sameCards)) {
    // カードを置き直すと、カード内のスクロール位置が先頭に戻る。
    const cards = [...view.cards.values()].map((card) => [card.body, card.body.scrollTop]);
    grid.replaceChildren(...roots);
    for (const [body, top] of cards) body.scrollTop = top;
  }
  byId("reset-order").hidden = !savedOrder().length;
  byId("no-projects").hidden = projects.length > 0;
}

function draw() {
  // 押している途中で部品を作り直すと、クリックが成立しない。離した後に描き直す。
  if (!view.data || view.pressing) return;
  const focused = document.activeElement?.dataset?.key;
  drawCounts();
  drawRunning();
  drawProjects();
  // 自動更新で部品を作り直しても、キーボードの位置を失わせない。
  if (focused && document.activeElement?.dataset?.key !== focused) {
    document.querySelector(`[data-key="${CSS.escape(focused)}"]`)?.focus({ preventScroll: true });
  }
}

function drawStatusFilter() {
  const filter = byId("status-filter");
  if (filter.options.length) return;
  filter.append(selectedButton(), statusOption("", t("filter.all")), ...statusOptions());
}

function describeError(error) {
  if (!error) return "";
  // 応答の code は i18n.js の error.* と対応する。
  return MESSAGES.ja[`error.${error.code}`] ? t(`error.${error.code}`, error) : t("error.unknown");
}

function drawMessages() {
  const saveError = describeError(view.saveError);
  const warnings = view.data?.warnings.map((w) => t(`notice.${w.code}`, w)) ?? [];
  const text = [saveError && t("error.save", { text: saveError }), describeError(view.loadError), ...warnings]
    .filter(Boolean).join(" / ");
  const box = byId("message");
  if (box.textContent !== text) box.textContent = text;
  box.hidden = !text;
}

async function call(url, options) {
  let response;
  try {
    response = await fetch(url, options);
  } catch {
    throw { code: "connection" };
  }
  const body = await response.json();
  if (!response.ok) throw body;
  return body;
}

function drawUpdated() {
  if (!view.data) return;
  const clock = new Date(view.data.generated_at).toLocaleTimeString(document.documentElement.lang);
  byId("updated").textContent = t("updated", { time: clock });
}

async function refresh() {
  const request = ++view.request;
  try {
    const data = await call("/api/dashboard");
    if (request !== view.request) return; // ステータス変更より前の古い結果
    const isOutdated = view.data && view.data.page_version !== data.page_version;
    if (isOutdated && !view.pending.size && !view.drag && !isChoosing()) {
      location.reload();
      return;
    }
    if (isOutdated) data.page_version = view.data.page_version; // 操作が終わった次の更新で読み込み直す
    view.data = data;
    view.loadError = null;
    const { generated_at: _, ...content } = data;
    const drawn = JSON.stringify(content);
    drawStatusFilter();
    if (drawn !== view.drawn) draw();
    view.drawn = drawn;
    document.querySelectorAll("time").forEach((t) => { t.textContent = relative(t.dateTime); });
    drawUpdated();
  } catch (error) {
    if (request !== view.request) return;
    view.loadError = error;
  }
  drawMessages();
}

async function refreshNow() {
  const button = byId("refresh");
  if (button.getAttribute("aria-busy") === "true") return;
  button.setAttribute("aria-busy", "true");
  try {
    await view.saves; // 保存中のステータスを古い値で上書きしない
    // 読み込みは一瞬で終わるので、押したことが分かる長さだけ表示を続ける。
    await Promise.all([refresh(), new Promise((done) => setTimeout(done, REFRESH_FEEDBACK_MS))]);
  } finally {
    button.setAttribute("aria-busy", "false");
  }
}

async function saveStatus(path, status) {
  view.saveError = null;
  try {
    await call("/api/status", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path, status }),
    });
  } catch (error) {
    view.saveError = error;
  }
  if (view.pending.get(path) === status) view.pending.delete(path);
  await refresh();
  draw(); // 保存に失敗したときは、選択を元の値に戻す
}

function changeStatus(path, status) {
  // 矢印キーでは続けて変わるため、選んだ順に 1 件ずつ保存する。
  view.pending.set(path, status);
  view.saves = view.saves.then(() => saveStatus(path, status));
}

async function poll() {
  if (!document.hidden && !view.pending.size) await refresh();
  setTimeout(poll, REFRESH_MS);
}

function changeLanguage(value) {
  setPreference("language", value);
  translatePage();
  view.cards.clear(); // 選択肢の文字も作り直す
  const filter = byId("status-filter");
  const selected = filter.value;
  filter.replaceChildren();
  if (view.data) drawStatusFilter();
  filter.value = selected;
  view.pressing = false; // クリックの処理中なので、待たずに描き直せる
  draw();
  drawUpdated();
  drawMessages();
}

function drawPreferences() {
  byId("theme").setAttribute("aria-checked", String(getPreference("theme") === "dark"));
  for (const button of document.querySelectorAll("[data-language]")) {
    button.setAttribute("aria-pressed", String(button.dataset.language === getPreference("language")));
  }
}

byId("refresh").addEventListener("click", refreshNow);
byId("theme").addEventListener("click", () => {
  setPreference("theme", getPreference("theme") === "dark" ? "light" : "dark");
  drawPreferences();
});
for (const button of document.querySelectorAll("[data-language]")) {
  button.addEventListener("click", () => {
    changeLanguage(button.dataset.language);
    drawPreferences();
  });
}
systemDark.addEventListener("change", () => {
  applyPreferences();
  drawPreferences();
});
drawPreferences();
translatePage();
byId("reset-order").addEventListener("click", () => {
  localStorage.removeItem(ORDER_KEY);
  view.pressing = false; // クリックの処理中なので、待たずに描き直せる
  draw();
});
document.addEventListener("keydown", (event) => { if (event.key === "Escape") endDrag(false); });
for (const id of ["search", "status-filter", "show-archived"]) byId(id).addEventListener("input", draw);
document.addEventListener("pointerdown", () => { view.pressing = true; });
for (const name of ["pointerup", "pointercancel"]) {
  // click は pointerup の後に届くため、その処理が済んでから描き直す。
  document.addEventListener(name, () => setTimeout(() => { view.pressing = false; draw(); }, 0));
}
document.addEventListener("visibilitychange", () => { if (!document.hidden && !view.pending.size) refresh(); });
poll();
