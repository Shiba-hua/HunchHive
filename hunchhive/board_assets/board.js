"use strict";

const main = document.getElementById("board-main");
const projectNav = document.getElementById("projects");
const sync = document.getElementById("sync");
const syncState = document.getElementById("sync-state");
const syncDate = document.getElementById("sync-date");
const offline = document.body.dataset.mode === "offline";
const sections = [
  ["overview", "总览"], ["leads", "研究线索"], ["team", "研究分工"],
  ["forum", "论坛"], ["evidence", "证据与资料"], ["timeline", "时间线"],
];
const statuses = {
  active: "进行中", running: "进行中", draft: "草拟中", open: "开放",
  pending: "待处理", queued: "排队中", planned: "待启动", ready: "就绪",
  paused: "已暂停", deferred: "已搁置", stopped: "已停止",
  completed: "已完成", done: "已完成", accepted: "已采纳", endorsed: "已采纳",
  candidate: "候选", needs_recheck: "须重新核实", rejected: "已否决", duplicate: "重复", abandoned: "已放弃",
  finding: "发现", historical: "历史研究重构", verified: "已核查",
  available: "可用", failed: "失败", blocked: "受阻",
  cancelled: "已取消", canceled: "已取消", withdrawn: "已撤回", retracted: "已撤稿",
  closed: "已结束", complete: "已完成", hold: "已搁置", reject: "已否决",
  stopping: "停止中", interrupted: "已中断", timeout: "已超时",
  merged: "已合并", invalid: "已失效", superseded: "已被替代", reserved: "已预留",
  unknown: "待核查", feasible: "可行", infeasible: "不可行",
  valid: "有效", unavailable: "不可用", error: "出错", retired: "已归档",
  endorse: "采纳", reopen: "重新开启", nominate: "提名为候选",
  support: "支持", challenge: "提出反证", uncertain: "待核查",
};
const roles = {
  researcher: "自主研究者",
  observer: "观察员", revisit: "复查员", compare: "比较分析员",
  coordinator: "协调者", captain: "领队", "tool-builder": "工具开发者",
  librarian: "资料员", "peer-reviewer": "同行评审者", "red-team": "红队",
  "grave-digger": "旧案复查员", auditor: "审计员", "mock-grader": "模拟评分员",
  "re-measurer": "复测员", "safety-reader": "安全审阅员", external: "外审",
};
const backends = { desktop: "Codex Desktop 原生子代理", cli: "Codex CLI", external: "外审" };
const nativePhases = {
  reserved: "已预留", launching: "已交给宿主，待返回 ID", attached: "已关联",
  closed: "已关闭", abandoned: "已放弃",
};
const toolPolicies = {
  community_only: "允许访问本组论坛和本人私信；不授权其他工具。",
  instructed_no_tools: "仅通过指令要求不使用工具，无法保证工具隔离。",
  open: "工具开放，实际权限由宿主决定。",
};
const events = {
  new: "登记委托", paused: "暂停调查", closed: "结束调查", resume: "恢复调查",
  source: "登记资料", invalidate: "标记资料失效",
  propose: "提出线索", revise: "修订线索", decision: "线索决定",
  post: "论坛发言", "topic-state": "变更主题状态", receive: "接收资料", share: "共享资料", merge: "合并线索", unmerge: "撤销合并",
  "live-read": "工作中查阅讨论", screen: "研究线索初筛",
  "live-source": "查阅共享资料", handover: "交接主持会话", neutralize: "登记中性稿",
  dispatch: "分派任务", start: "启动任务", settle: "结算任务", recover: "核实任务退出",
  "native-launch": "向宿主提交启动请求", "native-attach": "关联原生子代理", "native-follow": "同线程追问",
  "native-sent": "追问已提交",
  reserve: "预留算力", release: "结算算力",
  "external-disposition": "处置外审意见", external: "登记外审", "external-start": "启动外审", "external-end": "结束外审",
  "task-started": "任务开始", "task-finished": "任务结束",
};
const dateFormat = new Intl.DateTimeFormat("zh-CN", {
  dateStyle: "medium", timeStyle: "medium",
});
const timeFormat = new Intl.DateTimeFormat("zh-CN", { timeStyle: "medium" });
const numberFormat = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 12 });
let snapshot = null;
let lastSync = null;
let connection = offline ? "offline" : "loading";
let pollTimer;
let polling = false;
let indexKey = null;
let pageKey = null;
let budgetKey = null;
let renderedProjectId = null;
let renderPending = false;
const openDisclosures = new Map();

function node(tag, className = "", value = "") {
  const element = document.createElement(tag);
  if (className) element.className = className;
  element.textContent = value ?? "";
  return element;
}

function list(value) {
  return Array.isArray(value) ? value : [];
}

function known(dictionary, key) {
  return Object.hasOwn(dictionary, key) ? dictionary[key] : key;
}

function roleName(role) {
  return known(roles, role);
}

function taskBackend(task) {
  return task.role === "external" ? "external" : task.backend || "cli";
}

function requestName(model) {
  return model === "inherit" ? "继承主会话" : model;
}

function badge(status, label = known(statuses, status || "未记录")) {
  const element = node("span", "badge", label);
  if (["running", "active", "endorsed", "finding", "available", "verified", "feasible"].includes(status)) {
    element.dataset.tone = "green";
  } else if (["failed", "blocked", "rejected", "reject", "retracted", "withdrawn", "invalid", "timeout", "infeasible", "error"].includes(status)) {
    element.dataset.tone = "red";
  }
  return element;
}

function stamp(value, className = "") {
  if (!value) return node("span", className, "时间未记录");
  const parsed = new Date(value);
  if (!Number.isFinite(parsed.valueOf())) return node("span", className, value);
  const result = node("time", className, dateFormat.format(parsed));
  result.dateTime = parsed.toISOString();
  result.title = value;
  return result;
}

function count(value) {
  return Number.isFinite(value) ? numberFormat.format(value) : "—";
}

function route(project, view = "overview", selection = {}) {
  return "#" + new URLSearchParams({ project: project.id, view, ...selection });
}

function link(label, target, className = "") {
  const anchor = node("a", className, label);
  anchor.href = target;
  return anchor;
}

function external(label, raw) {
  try {
    if (typeof raw !== "string" || !/^https?:\/\//i.test(raw) || /[\s\u0000-\u001f\u007f\\]/u.test(raw)) {
      return node("span", "", label);
    }
    const url = new URL(raw);
    if ((url.protocol !== "https:" && url.protocol !== "http:") || url.username || url.password) {
      return node("span", "", label);
    }
    const anchor = link(label, url.href, "source-link");
    anchor.target = "_blank";
    anchor.rel = "noopener noreferrer";
    return anchor;
  } catch {
    return node("span", "", label);
  }
}

function renderConnection() {
  const labels = {
    offline: "离线快照", loading: "正在同步", current: "已同步",
    stale: "同步中断 · 显示上次记录", unavailable: "暂未取得记录",
  };
  sync.dataset.state = connection;
  if (syncState.textContent !== labels[connection]) {
    syncState.textContent = labels[connection];
  }
  syncDate.replaceChildren();
  if (lastSync) {
    const syncedAt = node("time", "", timeFormat.format(lastSync));
    syncedAt.dateTime = lastSync.toISOString();
    syncDate.append("最近同步 ", syncedAt);
  }
  if (snapshot) {
    if (lastSync) syncDate.append(" · ");
    syncDate.append(offline ? "记录时点 " : "记录更新 ", stamp(snapshot.updated_at));
  }
}

function projectIndex(projects, current) {
  const heading = node("div", "rail-heading", "研究项目");
  heading.append(node("span", "rail-count", String(projects.length)));
  const entries = node("ul", "project-list");
  for (const project of projects) {
    const anchor = link("", route(project), "project-link");
    if (project === current) anchor.setAttribute("aria-current", "true");
    const index = node("span", "project-meta", project.id);
    index.append(badge(project.status));
    anchor.append(index, node("span", "project-name", project.displayTitle));
    const entry = node("li");
    entry.append(anchor);
    entries.append(entry);
  }
  const content = [heading, entries];
  if (!projects.length && snapshot) content.push(node("p", "rail-empty", "暂无项目"));
  return content;
}

function heading(title, meta, className = "page-heading", status = null) {
  const header = node("header", className);
  if (meta || status) {
    const line = node("div", "page-meta", meta);
    if (status) line.append(badge(status));
    header.append(line);
  }
  header.append(node("h1", "", title));
  return header;
}

function sectionNav(project, view) {
  const nav = node("nav", "section-nav");
  nav.setAttribute("aria-label", "项目视图");
  for (const [id, label] of sections) {
    const anchor = link(label, route(project, id));
    if (id === view) anchor.setAttribute("aria-current", "page");
    nav.append(anchor);
  }
  return nav;
}

function empty(message) {
  return node("p", "empty", message);
}

function pane(title, className = "", action = null) {
  const section = node("section", "pane " + className);
  const header = node("header", "pane-heading");
  header.append(node("h2", "", title));
  if (action) header.append(action);
  section.append(header);
  return section;
}

function entryList(container, entries, renderEntry, missing, className = "entries") {
  if (!entries.length) {
    container.append(empty(missing));
    return;
  }
  const items = node("ul", className);
  for (const entry of entries) items.append(renderEntry(entry));
  container.append(items);
}

function newest(entries, field) {
  const millis = (entry) => Date.parse(entry[field]) || 0;
  return [...entries].reverse().sort((a, b) => millis(b) - millis(a));
}

function leadRow(project, lead) {
  const row = node("li", "record");
  const anchor = link("", route(project, "leads", { lead: lead.id }), "record-link");
  const text = node("div");
  text.append(node("span", "identifier", lead.id), node("h3", "", lead.title || "线索标题未记录"));
  anchor.append(text, badge(mergedTarget(lead) ? "merged" : lead.status));
  anchor.lastChild.setAttribute("aria-hidden", "true");
  row.append(anchor);
  return row;
}

function labeled(parent, label, value) {
  if (value === undefined || value === null || value === "") return;
  const field = node("span", "field");
  field.append(label + " ", value);
  parent.append(field);
}

function recordSection(key, title, body) {
  const disclosure = node("details", "disclosure");
  disclosure.dataset.disclosure = key;
  disclosure.append(node("summary", "", title), body);
  return disclosure;
}

function modelCalls(project) {
  const limits = project.budget?.model_limits;
  if (!limits) return [];
  const used = new Map();
  for (const task of list(project.tasks)) {
    if (taskBackend(task) === "external") continue;
    const name = task.requested_model;
    used.set(name, (used.get(name) || 0) + (task.calls ?? 1));
  }
  return Object.entries(limits).map(([name, limit]) => [name, used.get(name) || 0, limit]);
}

function budgetPanel(project, calls = modelCalls(project)) {
  const panel = node("section", "budget");
  const values = [
    ["活跃任务 / 并发上限", project.usage?.active, project.budget?.max_workers],
    ["已用调用额度 / 上限", project.usage?.calls, project.budget?.max_calls],
    ["已用分钟 / 分钟上限", project.usage?.minutes, project.budget?.max_minutes],
  ];
  const metrics = node("dl", "metrics");
  for (const [label, used, limit] of values) {
    const item = node("div", "metric");
    const value = node("dd", "metric-value", count(used));
    value.append(node("span", "metric-limit", " / " + count(limit)));
    item.append(node("dt", "", label), value);
    metrics.append(item);
  }
  panel.append(node("h2", "", "调查预算"), metrics);
  if (calls.length) {
    const models = node("div", "record-meta budget-meta model-limits");
    models.append(node("strong", "", "各请求模型的已用次数 / 上限"));
    for (const [name, used, limit] of calls) {
      labeled(models, requestName(name), count(used) + " / " + count(limit));
    }
    models.append(node("span", "", "按预留额度计，含失败，不含外审"));
    panel.append(models);
  }
  const compute = node("div", "record-meta budget-meta");
  const { max_gpus, max_gpu_hours } = project.budget || {};
  if (Number.isFinite(max_gpus)) labeled(compute, "GPU 上限", count(max_gpus) + " 卡");
  if (Number.isFinite(max_gpu_hours)) labeled(compute, "卡时上限", count(max_gpu_hours));
  if (Number.isFinite(project.usage?.gpu_hours)) labeled(compute, "已结算卡时", count(project.usage.gpu_hours));
  if (compute.childElementCount) panel.append(compute);

  const measured = node("div", "record-meta budget-meta");
  const tokens = project.usage?.measured_tokens;
  for (const [key, label] of [["input_tokens", "输入"], ["output_tokens", "输出"]]) {
    if (Number.isInteger(tokens?.[key]) && tokens[key] >= 0) labeled(measured, label, count(tokens[key]));
  }
  if (measured.childElementCount) {
    measured.prepend(node("strong", "", "已记录的 token 计数"));
    panel.append(measured);
  }
  return panel;
}

function validationPanel(project) {
  const panel = pane("立项后的验证预算");
  const limits = project.validation || {};
  const meta = node("div", "record-meta budget-meta");
  for (const [key, label] of [["gpus", "GPU 卡数"], ["gpu_hours", "卡时"], ["hours", "墙钟小时"]]) {
    if (Number.isFinite(limits[key])) labeled(meta, label, count(limits[key]));
  }
  if (Array.isArray(limits.assets)) {
    labeled(meta, "可用资产", limits.assets.length ? limits.assets.join("、") : "无");
  }
  panel.append(meta.childElementCount ? meta : empty("尚未记录验证预算。"));
  return panel;
}

function allocationsPanel(project) {
  const panel = pane("调查资源登记");
  entryList(panel, newest(list(project.allocations), "registered"), (allocation) => {
    const row = node("li", "record");
    const head = node("div", "record-head");
    head.append(node("h3", "identifier", allocation.id),
      badge(allocation.status, allocation.status === "closed" ? "已结算" : undefined));
    row.append(head);
    if (allocation.purpose) row.append(node("p", "prose", allocation.purpose));
    const meta = node("div", "record-meta");
    const fields = [["gpus", "GPU 卡数"], ["minutes", "预留分钟"],
      ["reserved_hours", "预留卡时"], ["actual", "实耗卡时"]];
    for (const [key, label] of fields) {
      if (Number.isFinite(allocation[key])) labeled(meta, label, count(allocation[key]));
    }
    if (allocation.registered) labeled(meta, "登记", stamp(allocation.registered));
    if (allocation.closed_at) labeled(meta, "结算", stamp(allocation.closed_at));
    if (allocation.overrun === true) meta.append(node("span", "warning", "超出预留"));
    row.append(meta);
    appendSources(row, project, allocation.sources, "用到的资料");
    return row;
  }, "尚无算力登记。");
  return panel;
}

// Ledger details are prose with a few positionally defined fields. Translate only those fields.
function eventDetail(event) {
  const detail = event.detail || "";
  const statusIndex = { settle: 2, "external-end": 2, external: 2, "task-finished": 2 };
  const parts = detail.split(" · ");
  if (event.type === "screen" && parts.length > 1) parts[1] = known(screeningLabels, parts[1]);
  if (event.type === "topic-state" && parts.length > 1) {
    parts[1] = known({ open: "重新开启", closed: "已关闭" }, parts[1]);
  }
  if (parts.length > 1 && ["dispatch", "settle"].includes(event.type)) parts[1] = roleName(parts[1]);
  if (event.type === "dispatch" && parts.length >= 3) parts[2] = requestName(parts[2]);
  if (Object.hasOwn(statusIndex, event.type)) {
    const i = statusIndex[event.type];
    if (parts.length > i) parts[i] = known(statuses, parts[i]);
  }
  if (event.type === "source" && parts.length >= 3) {
    const status = parts.at(-1);
    parts[parts.length - 1] = status === "active" ? "有效" : known(statuses, status);
  }
  if (["decision", "invalidate"].includes(event.type) && parts.length >= 3) {
    parts[1] = known(statuses, parts[1]);
  }
  return parts.join(" · ");
}

function eventLink(project, event) {
  const id = (event.detail || "").split(/[\s·]/, 1)[0];
  if (["dispatch", "start", "settle", "native-launch", "native-attach", "native-follow"].includes(event.type)
      && list(project.tasks).some((task) => task.id === id)) {
    return taskLink(project, id);
  }
  if (["propose", "revise", "decision", "merge", "unmerge"].includes(event.type)
      && list(project.leads).some((lead) => lead.id === id)) {
    return relatedLead(project, id);
  }
  if (event.type === "source") {
    const source = list(project.sources).find((item) => item.id === id);
    if (source) return sourceLink(project, source);
  }
  if (["post", "topic-state", "screen"].includes(event.type)) {
    const message = list(project.messages).find((item) => item.id === id);
    if (message) return messageLink(project, message);
  }
  return null;
}

function eventRow(project, event) {
  const item = node("li", "event");
  const meta = node("div", "record-meta");
  meta.append(stamp(event.at, "small"));
  const target = eventLink(project, event);
  if (target) meta.append(target);
  item.append(meta, node("h3", "", known(events, event.type) || "事件"));
  const detail = eventDetail(event);
  if (!["native-launch", "native-attach"].includes(event.type) || detail !== target?.textContent) {
    item.append(node("p", "prose", detail));
  }
  return item;
}

function timeline(project) {
  const panel = pane("调查时间线");
  entryList(panel, newest(list(project.events), "at"), (event) => eventRow(project, event),
    "尚无活动记录。", "timeline");
  return panel;
}

function overview(project, calls) {
  const content = node("div", "overview stack");
  const leads = list(project.leads);
  const leadPane = pane("研究线索", "", link("查看全部", route(project, "leads"), "quiet-link"));
  entryList(leadPane, leads.slice(0, 6), (lead) => leadRow(project, lead), "项目尚未登记研究线索。");
  const activity = pane("近期动态", "", link("查看时间线", route(project, "timeline"), "quiet-link"));
  entryList(activity, newest(list(project.events), "at").slice(0, 8),
    (event) => eventRow(project, event), "尚无活动记录。", "timeline");
  const split = node("div", "overview-grid");
  split.append(leadPane, activity);
  content.append(budgetPanel(project, calls), validationPanel(project), allocationsPanel(project), split);
  return content;
}

function relatedLead(project, id) {
  const lead = list(project.leads).find((entry) => entry.id === id);
  const label = "线索 " + id;
  return lead
    ? link(label, route(project, "leads", { lead: id }), "inline-link")
    : node("span", "identifier", label);
}

function appendSources(parent, project, ids, label) {
  const keys = [...new Set(list(ids))];
  if (!keys.length) return;
  const meta = node("div", "record-meta");
  meta.append(node("span", "", label));
  for (const id of keys) {
    const source = list(project.sources).find((entry) => entry.id === id);
    meta.append(source ? sourceLink(project, source) : node("span", "identifier", id));
  }
  parent.append(meta);
}

function taskLink(project, id) {
  return link(id, route(project, "team", { task: id }), "inline-link identifier");
}

function taskEvents(project) {
  return list(project.events).filter((event) => ["dispatch", "start"].includes(event.type));
}

function taskMetadata(project) {
  const metadata = new Map();
  for (const event of taskEvents(project)) {
    const [id, role, model] = (event.detail || "").split(" · ");
    if (!id) continue;
    if (!metadata.has(id)) metadata.set(id, {});
    if (event.type === "dispatch" && role && model) metadata.get(id).requested = model;
    if (event.type === "start") metadata.get(id).started = event.at;
  }
  return metadata;
}

function specialtyLine(text) {
  const chars = Array.from(text.trim().replace(/\s+/g, " "));
  return node("p", "specialty", "自述兴趣与专长　" + chars.slice(0, 64).join("") + (chars.length > 64 ? "…" : ""));
}

function taskRecord(project, task, logged) {
  const item = node("li", "task record");
  const title = node("div", "record-head");
  const label = node("h3", "", task.alias || roleName(task.role) || "角色未记录");
  if (task.alias && task.role) label.append(node("span", "task-role", roleName(task.role)));
  if (task.id) label.prepend(taskLink(project, task.id), " · ");
  title.append(label, badge(task.status));

  const backend = taskBackend(task);
  // Only old CLI snapshots used an unsuffixed model as the observed name.
  const suffix = "（请求）";
  const marked = typeof task.model === "string" && task.model.endsWith(suffix);
  const legacy = !task.backend && backend === "cli" && !marked && !task.requested_model
    && !Object.hasOwn(task, "actual_model") && task.identity !== "unverified";
  const model = marked ? task.model.slice(0, -suffix.length) : task.model;
  const requested = task.requested_model || (legacy ? logged?.requested : model || logged?.requested);
  const observed = task.actual_model || (legacy ? task.model : null);
  const dispatch = node("div", "record-meta dispatch");
  labeled(dispatch, "后端", node("strong", "", known(backends, backend)));
  if (backend === "external") {
    labeled(dispatch, "外审服务", requested);
  } else {
    labeled(dispatch, "请求模型", requestName(requested));
    labeled(dispatch, "请求档位", task.requested_effort || "未记录");
  }
  labeled(dispatch, "实际模型", observed || "未核实");
  if (observed && backend !== "external") {
    if (task.identity === "mismatch" || (requested && requested !== "inherit" && observed !== requested)) {
      dispatch.append(badge("failed", "模型不符"));
    } else if (task.identity === "matched") {
      dispatch.append(node("span", "", "已核实，与请求一致"));
    } else {
      dispatch.append(node("span", "", "未核实"));
    }
  }
  if (task.valid === false) dispatch.append(badge("invalid"));
  if (task.version != null) labeled(dispatch, "线索版本", "v" + task.version);
  item.append(title);
  if (task.specialty?.trim()) item.append(specialtyLine(task.specialty));
  item.append(dispatch);
  if (backend === "desktop") {
    const native = node("div", "record-meta native-dispatch");
    labeled(native, "派工阶段", nativePhases[task.native_phase] || "未记录");
    labeled(native, "子代理 ID", node("code", "identifier", task.agent_id || "未记录"));
    labeled(native, "计入预算的调用额度", count(task.calls ?? 1) + " 次"
      + (task.has_follow_up ? "（含同线程追问，按两次预留）" : ""));
    labeled(native, "工具策略", toolPolicies[task.tool_policy] || "未记录");
    item.append(native);
  }
  return item;
}

function observationNote() {
  return node("p", "observation-note", "原始观察未经复核时，不能仅凭任务标为“已完成”就认定主张成立。");
}

function team(project, selected) {
  const content = pane("研究任务");
  const tasks = newest(list(project.tasks), "updated_at");
  const metadata = taskMetadata(project);
  if (selected && !tasks.some((task) => task.id === selected)) {
    content.append(empty("在当前记录中找不到任务 " + selected + "。"));
  }
  entryList(content, tasks, (task) => {
    const logged = metadata.get(task.id);
    const item = taskRecord(project, task, logged);
    if (task.id === selected) item.dataset.target = "true";
    const meta = node("div", "record-meta");
    if (task.lead) meta.append(relatedLead(project, task.lead));
    const started = task.started_at || logged?.started;
    if (started) labeled(meta, "启动", stamp(started));
    if (task.updated_at) labeled(meta, "更新", stamp(task.updated_at));
    if (meta.childElementCount) item.append(meta);
    if (task.summary) item.append(node("p", "prose", task.summary));
    appendSources(item, project, task.sources, "任务资料");

    const observations = list(task.observations);
    if (task.valid !== false && observations.length) {
      const entries = node("ul", "entries");
      for (const observation of observations) {
        const row = node("li", "record observation");
        row.append(node("p", "prose", observation.text));
        const detail = node("div", "record-meta");
        if (observation.locator) labeled(detail, "位置", external(observation.locator, observation.locator));
        if (Number.isFinite(observation.interest)) labeled(detail, "兴趣评分", count(observation.interest) + " / 5");
        row.append(detail);
        entries.append(row);
      }
      item.append(observationNote(), recordSection("observations:" + task.id, "查看观察 · " + observations.length, entries));
    }
    return item;
  }, "尚未登记任务。");
  return content;
}

function messageLink(project, message, scope = message.lead ? { lead: message.lead } : {}, label = message.id) {
  return link(label, route(project, "forum", { ...scope, message: message.id }), "inline-link identifier");
}

const activityFormat = new Intl.DateTimeFormat("zh-CN", {
  year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});
const forumTime = item => Date.parse(item.at) || 0;
const isOpening = post => post.opening === true && post.id === "M001" && !post.reply;
const screeningLabels = {
  advance: "初筛通过", hold: "初筛暂缓", reject: "初筛未入选", merge: "初筛合并",
};

function screeningOf(post) {
  return post.valid !== false && publicRecord(post.screening) && Object.hasOwn(screeningLabels, post.screening.decision)
    ? post.screening : null;
}

function forumTopics(project) {
  const messages = list(project.messages);
  const byId = new Map(messages.filter(m => m.id).map(m => [m.id, m]));
  const roots = new Map();
  const groups = new Map();
  // A legacy reply can precede its parent in a snapshot. Memoize paths and stop at cycles.
  for (const message of messages) {
    const path = new Set();
    let root = message;
    while (!roots.has(root) && !path.has(root)) {
      path.add(root);
      const parent = byId.get(root.thread) || byId.get(root.reply);
      if (!parent) break;
      root = parent;
    }
    root = roots.get(root) || root;
    for (const post of path) roots.set(post, root);
    if (!groups.has(root)) groups.set(root, []);
    if (message !== root) groups.get(root).push(message);
  }

  const topics = [];
  messages.forEach((root, index) => {
    if (!groups.has(root)) return;
    const replies = groups.get(root).sort((a, b) => forumTime(a) - forumTime(b));
    const changes = list(root.changes).filter(publicRecord);
    const posts = [root, ...replies];
    const screenings = posts.map(screeningOf).filter(Boolean);
    const activity = [...posts, ...changes, ...screenings];
    const latest = activity.reduce((last, item) => forumTime(item) >= forumTime(last) ? item : last);
    const leads = new Set([...posts, ...screenings].map(m => m.lead).filter(Boolean));
    const participants = new Map();
    for (const post of posts) {
      const id = post.author || post.alias;
      if (id && (!participants.has(id) || post.alias)) participants.set(id, post);
    }
    const authors = [...participants.values()];
    let title = root.valid === false ? "已失效的主题" : (root.title || "").trim();
    if (!title) {
      const firstLine = Array.from((root.body || "").trim().split(/\r?\n/, 1)[0]);
      title = firstLine.slice(0, 90).join("") + (firstLine.length > 90 ? "…" : "") || "未命名主题";
    }
    topics.push({ root, replies, changes, posts, latest, leads, authors, title,
      key: root.id || "~" + index, state: root.state === "closed" ? "closed" : "open" });
  });
  return topics.reverse().sort((a, b) => Number(isOpening(b.root)) - Number(isOpening(a.root))
    || forumTime(b.latest) - forumTime(a.latest));
}

function authorName(ctx, post) {
  const task = ctx.tasks.get(post.author);
  const alias = post.valid !== false && (post.alias || task?.alias);
  return alias || roleName(task?.role || post.author) || "作者未记录";
}

function forumAuthor(ctx, post) {
  const name = authorName(ctx, post);
  if (!ctx.tasks.has(post.author)) return node("span", "forum-author", name);
  const byline = link(name, route(ctx.project, "team", { task: post.author }), "forum-author inline-link");
  byline.append(" ", node("span", "identifier", post.author));
  return byline;
}

function appendBylineNote(container, ctx, topics) {
  const names = topics.flatMap(topic => topic.posts.map(post => authorName(ctx, post)));
  if (!names.some(name => name.includes("@"))) return;
  const note = node("p", "forum-note", "署名中的模型为请求型号，实报状态见");
  note.append(link("研究分工", route(ctx.project, "team")), "。");
  if (names.some(name => name.endsWith("@inherit"))) {
    note.append(" @inherit 仅表示继承主会话，无法据此确定型号。");
  }
  container.append(note);
}

function forumTint(text) {
  let value = 0;
  for (const char of text) value = (value * 31 + char.codePointAt(0)) >>> 0;
  return String(((value ^ (value >>> 16)) >>> 0) % 6);
}

function authorMark(ctx, post) {
  const name = authorName(ctx, post);
  const serial = /[-_](\d{3})@/.exec(name)?.[1];
  const mark = node("span", "author-mark", Array.from(name)[0].toUpperCase() + (serial ? Number(serial) : ""));
  if (serial && Number(serial) >= 10) mark.classList.add("numbered");
  mark.dataset.tint = forumTint(post.author || name);
  mark.title = ctx.tasks.has(post.author) ? name + " " + post.author : name;
  mark.setAttribute("role", "img");
  mark.setAttribute("aria-label", mark.title);
  return mark;
}

function forumTag(text) {
  const tag = node("span", "forum-tag", text);
  tag.dataset.tint = forumTint(text);
  return tag;
}

function topicState(topic) {
  const state = node("span", "topic-state", topic.state === "closed" ? "已关闭" : "开启中");
  state.dataset.state = topic.state;
  return state;
}

function topicMeta(ctx, topic) {
  const { root } = topic;
  const meta = node("div", "topic-meta");
  if (isOpening(root)) meta.append(node("span", "topic-pin", "置顶 · 委托一号帖"));
  if (root.valid !== false && root.category && !(isOpening(root) && root.category === "研究委托")) {
    meta.append(forumTag(root.category));
  }
  meta.append(topicState(topic));
  const original = ctx.byId.get(root.related);
  if (root.valid !== false && original && original !== topic && original.root.valid !== false) {
    const origin = link("原帖 " + original.key, route(ctx.project, "forum", { ...ctx.scope, thread: original.key }),
      "inline-link topic-origin");
    origin.title = original.title;
    meta.append(origin);
  }
  return meta;
}

function appendPostLabels(container, post) {
  if (post.valid === false) return;
  if (post.live === true) container.append(node("span", "post-live", "工作中发言"));
  if (post.submission === true) container.append(node("span", "post-submission", "研究线索提交"));
}

function topicRow(ctx, topic, outsideFilter) {
  const { scope } = ctx;
  const { root, authors, title, replies, latest, key } = topic;
  const row = node("li", "topic-row");
  if (isOpening(root)) row.classList.add("opening");
  const summary = node("div", "topic-summary");
  const heading = node("h3");
  const address = route(ctx.project, "forum", { ...scope, thread: key });
  heading.append(link(title, address, "topic-title"));
  const meta = topicMeta(ctx, topic);
  if (outsideFilter) meta.append(node("span", "filter-note", "不计入筛选结果"));
  if (root.id) meta.append(node("span", "identifier", root.id));
  meta.append(forumAuthor(ctx, root));
  appendPostLabels(meta, root);
  const screening = screeningOf(root);
  if (screening) meta.append(node("span", "screening-label", screeningLabels[screening.decision]));
  for (const id of topic.leads) meta.append(relatedLead(ctx.project, id));
  summary.append(heading, meta);

  const people = node("div", "topic-people");
  for (const author of authors.length > 4 ? authors.slice(0, 3) : authors) people.append(authorMark(ctx, author));
  if (authors.length > 4) {
    const others = node("span", "more-authors", "+" + count(authors.length - 3));
    others.title = authors.slice(3).map(post => forumAuthor(ctx, post).textContent).join("、");
    others.setAttribute("aria-label", "其他参与者 " + others.title);
    people.append(others);
  }
  const lastReply = replies.at(-1)?.id;
  const total = link(count(replies.length), lastReply
    ? route(ctx.project, "forum", { ...scope, message: lastReply }) : address, "reply-count");
  total.setAttribute("aria-label", count(replies.length) + " 条回复" + (lastReply ? "，查看最后一条" : ""));
  const recent = stamp(latest.at, "topic-activity");
  if (recent.dateTime) {
    recent.title = "最近活动 " + recent.textContent;
    recent.textContent = activityFormat.format(new Date(latest.at));
  }
  row.append(summary, people, total, recent);
  return row;
}

function searchKey(text) {
  return text.normalize("NFKC").toLowerCase();
}

function topicSearchText(ctx, topic) {
  const fields = [topic.title, ...topic.leads];
  if (isOpening(topic.root)) fields.push("委托一号帖");
  for (const post of topic.posts) {
    fields.push(post.id, post.author, authorName(ctx, post), roleName(ctx.tasks.get(post.author)?.role));
    if (post.valid === false) continue;
    fields.push(post.category, post.kind, post.body);
    if (ctx.byId.has(post.related)) fields.push(post.related);
    if (post.live === true) fields.push("工作中发言");
    if (post.submission === true) fields.push("研究线索提交");
    const screening = screeningOf(post);
    if (screening) fields.push(screeningLabels[screening.decision], screening.reason);
  }
  return searchKey(fields.join("\n"));
}

function topicIndex(ctx, topics) {
  const { project, scope } = ctx;
  const opening = topics.find(topic => isOpening(topic.root));
  const candidates = scope.lead ? topics.filter(topic => topic.leads.has(scope.lead)) : topics;
  const content = node("section", "forum-index");
  const toolbar = node("header", "forum-toolbar");
  const search = node("input", "forum-search");
  search.type = "search";
  search.placeholder = "搜索主题、评论或作者";
  search.setAttribute("aria-label", "搜索标题、正文、评论或作者");
  search.autocomplete = "off";
  search.value = scope.q || "";
  const box = node("label", "search-box");
  box.append(search);
  toolbar.append(node("h2", "", "讨论主题"), box);
  content.append(toolbar);
  appendBylineNote(content, ctx, candidates);
  if (scope.lead) {
    const context = node("div", "forum-context");
    const lead = list(project.leads).find(item => item.id === scope.lead);
    context.append(relatedLead(project, scope.lead), node("span", "", lead?.title || "线索未收录"),
      link("查看全部讨论", route(project, "forum"), "inline-link"));
    content.append(context);
  }

  const results = node("div", "topic-results");
  content.append(results);
  const corpus = new Map();
  function filter() {
    const terms = searchKey(search.value).split(/\s+/).filter(Boolean);
    const matches = terms.length ? candidates.filter(topic => {
      if (!corpus.has(topic)) corpus.set(topic, topicSearchText(ctx, topic));
      return terms.every(term => corpus.get(topic).includes(term));
    }) : candidates;
    const head = node("div", "topic-columns");
    const filters = node("nav", "topic-filters");
    filters.setAttribute("aria-label", "主题状态");
    filters.setAttribute("aria-live", "polite");
    const closed = matches.filter(topic => topic.state === "closed").length;
    for (const [state, name, n] of [["", "全部", matches.length],
      ["open", "开启中", matches.length - closed], ["closed", "已关闭", closed]]) {
      const params = { ...scope };
      if (state) params.state = state;
      else delete params.state;
      const tab = link(name + " ", route(project, "forum", params));
      tab.append(node("span", "", count(n)));
      if (state === (scope.state || "")) tab.setAttribute("aria-current", "page");
      filters.append(tab);
    }
    head.append(filters, node("span", "", "参与者"), node("span", "", "回复"), node("span", "", "最近活动"));
    results.replaceChildren(head);
    const visible = matches.filter(topic => !scope.state || topic.state === scope.state);
    // A pinned commission remains reachable even when no discussions match.
    const extra = opening && !visible.includes(opening);
    const missing = terms.length ? "没有符合搜索条件的主题。" : "此处暂无讨论主题。";
    entryList(results, extra ? [opening, ...visible] : visible,
      topic => topicRow(ctx, topic, extra && topic === opening), missing, "entries topic-list");
    if (extra && !visible.length) results.append(empty(missing));
  }
  search.addEventListener("input", () => {
    if (search.value) scope.q = search.value;
    else delete scope.q;
    history.replaceState(null, "", route(project, "forum", scope));
    filter();
  });
  search.addEventListener("compositionstart", () => { search.dataset.composing = "true"; });
  search.addEventListener("compositionend", () => {
    delete search.dataset.composing;
    if (renderPending) renderPage();
  });
  filter();
  return content;
}

function commissionBudget(raw) {
  let data;
  try { data = JSON.parse(raw); } catch { return null; }
  if (!data || typeof data !== "object" || Array.isArray(data)) return null;
  const names = {
    max_workers: ["并发成员", " 人"], max_calls: ["调用上限", " 次"], max_minutes: ["运行时间", " 分钟"],
    max_gpus: ["并用 GPU", " 卡"], max_gpu_hours: ["累计用量", " 卡时"],
    gpus: ["并用 GPU", " 卡"], gpu_hours: ["可用卡时", " 卡时"], hours: ["验证时间", " 小时"],
    assets: ["可用材料和设备", ""], model_limits: ["各型号调用上限", ""],
  };
  const pairs = Object.entries(data);
  if (!pairs.length || !pairs.every(([k]) => Object.hasOwn(names,k))) return null;
  const group = node("div", "commission-budget");
  const terms = node("dl");
  for (const [key, val] of pairs) {
    const [title, unit] = names[key];
    const value = val == null ? "尚未确认" : Array.isArray(val) ? val.join("、") || "无" :
      typeof val === "object" ? Object.entries(val).map(([k,v]) => k + " " + v + " 次").join("、") :
      String(val) + unit;
    terms.append(node("dt", "", title), node("dd", "", value));
  }
  const original = node("details");
  original.append(node("summary", "", "查看原始额度"), node("code", "", raw));
  group.append(terms,original);
  return group;
}

function postBody(post) {
  const body = node("div", "post-body");
  if (post.valid === false) {
    body.append(node("p", "prose", "本条引用的材料已失效，保留记录供复查。"));
    return body;
  }
  // Keep prose as text for the board's math renderer. Code never becomes markup or math.
  function prose(text) {
    let paragraph;
    const parts = text.trim().split(/(\x60[^\x60\n]+\x60|\\\([\s\S]*?\\\)|\\\[[\s\S]*?\\\]|\$\$[\s\S]*?\$\$|\*\*[^*\n]+\*\*|\[[^\]\n]+\]\(https?:\/\/[^\s)]+\)|\n(?:[ \t]*\n)+)/);
    for (const part of parts) {
      if (!part) continue;
      if (/^\n[ \t]*\n/.test(part)) {
        paragraph = null;
        continue;
      }
      if (!paragraph) {
        paragraph = node("p", "prose");
        body.append(paragraph);
        const section = isOpening(post) && /^(已有想法（可质疑）|希望收到的成果|调查上限|后续验证条件)\n/.exec(part);
        if (section) {
          paragraph.append(node("strong", "commission-label", section[1]));
          const value = part.slice(section[0].length);
          const budget = value.startsWith("{") && ["调查上限","后续验证条件"].includes(section[1]) ?
            commissionBudget(value) : null;
          if (budget) {
            body.append(budget);
            paragraph = null;
          } else paragraph.append(value);
          continue;
        }
      }
      const reference = /^\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)$/.exec(part);
      if (reference) paragraph.append(external(reference[1], reference[2]));
      else if (/^\x60[^\x60\n]+\x60$/.test(part)) paragraph.append(node("code", "", part.slice(1, -1)));
      else if (/^\*\*[^*\n]+\*\*$/.test(part)) paragraph.append(node("strong", "", part.slice(2, -2)));
      else paragraph.append(part);
    }
  }
  const text = (post.body || "").replace(/\r\n?/g, "\n");
  const fences = /^(\x60{3,}|~{3,})[ \t]*([^\n]*)\n([\s\S]*?)^\1[ \t]*$/gm;
  let start = 0;
  for (const block of text.matchAll(fences)) {
    prose(text.slice(start, block.index));
    const pre = node("pre");
    pre.tabIndex = 0;
    pre.setAttribute("aria-label", block[2].trim() || "代码片段");
    pre.append(node("code", "", block[3].replace(/\n$/, "")));
    body.append(pre);
    start = block.index + block[0].length;
  }
  prose(text.slice(start));
  return body;
}

function screeningRecord(ctx, post, screening) {
  const record = node("aside", "post-screening");
  const meta = node("div", "record-meta");
  meta.append(node("strong", "screening-label", screeningLabels[screening.decision]));
  if (screening.lead) {
    meta.append(relatedLead(ctx.project, screening.lead));
    if (screening.version != null) meta.append(node("span", "identifier", "v" + screening.version));
  }
  if (screening.decision === "merge") {
    for (const id of new Set([screening.target, screening.root])) {
      const target = ctx.byId.get(id);
      if (!target || target.root.valid === false || id === post.id) continue;
      const label = (id === screening.target ? "并入 " : "最终归入 ") + id;
      const anchor = link(label, route(ctx.project, "forum", { ...ctx.scope, thread: id }), "inline-link");
      anchor.title = target.title;
      meta.append(anchor);
    }
  }
  if (screening.at) meta.append(stamp(screening.at));
  record.append(meta, postBody({ body: screening.reason || "未记录初筛理由。" }));
  return record;
}

function forumPost(ctx, post, floor, parents) {
  const { project, scope, selected } = ctx;
  const item = node(floor ? "li" : "article", floor ? "message reply" : "message main-post");
  if (selected && post.id === selected) item.dataset.target = "true";
  const header = node("header", "post-heading");
  if (post.author || post.alias) {
    const mark = authorMark(ctx, post);
    mark.setAttribute("aria-hidden", "true");
    header.append(mark);
  }
  header.append(forumAuthor(ctx, post));
  if (post.valid === false) header.append(badge("invalid"));
  else if (floor && post.kind) header.append(forumTag(post.kind));
  appendPostLabels(header, post);
  const when = node("span", "post-stamp");
  const number = floor ? "第 " + floor + " 楼" : "主帖";
  when.append(stamp(post.at), post.id ? messageLink(project, post, scope, number + " · " + post.id) : number);
  header.append(when);
  item.append(header);
  const specialty = post.specialty || ctx.tasks.get(post.author)?.specialty;
  if (post.valid !== false && specialty?.trim()) item.append(specialtyLine(specialty));

  if (post.reply) {
    const meta = node("div", "record-meta reply-to");
    const parent = parents.get(post.reply);
    const label = parent?.floor ? "第 " + parent.floor + " 楼" : "主帖";
    labeled(meta, "回复", parent
      ? messageLink(project, parent.post, scope, label + " · " + post.reply)
      : post.reply + "（原消息未收录）");
    item.append(meta);
  }
  item.append(postBody(post));
  const refs = node("footer", "post-refs");
  if (post.lead) {
    const lead = node("span");
    lead.append(relatedLead(project, post.lead));
    if (post.version != null) lead.append(" · v" + post.version);
    refs.append(lead);
  }
  appendSources(refs, project, post.sources, "引用资料");
  if (refs.childElementCount) item.append(refs);
  const screening = screeningOf(post);
  if (screening) item.append(screeningRecord(ctx, post, screening));
  return item;
}

function topicChange(ctx, change, valid) {
  const row = node("li", "topic-change");
  const action = change.state === "closed" ? "关闭主题" : "重新开启主题";
  row.append(forumAuthor(ctx, change), node("strong", "", action), stamp(change.at));
  if (valid && change.reason) row.append(node("p", "prose", change.reason));
  return row;
}

function topicDetail(ctx, topic) {
  const article = node("article", "forum-topic");
  const back = link("返回主题列表", route(ctx.project, "forum", ctx.scope), "forum-back");
  article.append(back);
  if (!topic) {
    article.append(empty("在当前讨论中找不到该主题或消息。"));
    return article;
  }
  const head = node("header", "topic-heading");
  const meta = topicMeta(ctx, topic);
  meta.append(node("span", "", count(topic.replies.length) + " 条回复"));
  head.append(node("h2", "", topic.title), meta);
  appendBylineNote(head, ctx, [topic]);
  const parents = new Map();
  topic.posts.forEach((post, floor) => {
    if (post.id) parents.set(post.id, { post, floor });
  });
  article.append(head, forumPost(ctx, topic.root, 0, parents));

  if (topic.root.id && topic.root.valid !== false) {
    const related = [...ctx.byId.values()].filter(t =>
      t !== topic && t.root.valid !== false && t.root.related === topic.root.id);
    if (related.length) {
      const nav = node("nav", "related-topics");
      nav.setAttribute("aria-label", "相关主题");
      nav.append(node("h3", "", "相关主题"));
      const more = node("div", "more-topics");
      for (const [index, t] of related.entries()) {
        const address = route(ctx.project, "forum", { ...ctx.scope, thread: t.key });
        const subject = link(t.title, address, "inline-link");
        subject.prepend(node("span", "identifier", t.key), " ");
        (index < 3 ? nav : more).append(subject);
      }
      if (more.childElementCount) nav.append(recordSection("related:" + topic.key,
        "查看其余 " + count(more.childElementCount) + " 个主题", more));
      article.append(nav);
    }
  }

  const comments = node("section", "topic-comments");
  comments.append(node("h3", "", "评论"));
  const entries = node("ol", "entries");
  const history = [...topic.replies, ...topic.changes].sort((a, b) => forumTime(a) - forumTime(b));
  const changes = new Set(topic.changes);
  let floor = 0;
  for (const item of history) {
    entries.append(changes.has(item) ? topicChange(ctx, item, topic.root.valid !== false)
      : forumPost(ctx, item, ++floor, parents));
  }
  comments.append(entries);
  if (!topic.replies.length) comments.append(empty("暂无评论。"));
  article.append(comments);
  return article;
}

function forum(project, hash) {
  const scope = {};
  if (hash.get("lead")) scope.lead = hash.get("lead");
  if (["open", "closed"].includes(hash.get("state"))) scope.state = hash.get("state");
  if (hash.get("q")) scope.q = hash.get("q");
  const selected = hash.get("message");
  const thread = hash.get("thread");
  // Filters scope the index, never the targets of links between public topics.
  const topics = forumTopics(project);
  const ctx = { project, scope, selected, tasks: new Map(list(project.tasks).map(task => [task.id, task])),
    byId: new Map(topics.filter(t => t.root.id).map(t => [t.key, t])) };
  if (selected || thread) {
    const topic = topics.find(t => selected ? t.posts.some(post => post.id === selected) : t.key === thread);
    return topicDetail(ctx, topic);
  }
  return topicIndex(ctx, topics);
}

function sourceLink(project, source) {
  return link(source.name || source.id, route(project, "evidence", { source: source.id }), "inline-link");
}

function evidenceSource(project, evidence) {
  const sources = list(project.sources);
  const byId = sources.find((source) => source.id === evidence.source);
  if (byId) return byId;
  const byName = sources.filter((source) => source.name === evidence.source);
  return byName.length === 1 ? byName[0] : null;
}

function evidenceRow(project, evidence, lead = null) {
  const row = node("li", "evidence record");
  row.append(node("p", "prose", evidence.text));
  const meta = node("div", "record-meta");
  const source = evidenceSource(project, evidence);
  if (lead) meta.append(relatedLead(project, lead.id));
  if (source) {
    meta.append(sourceLink(project, source));
  } else if (evidence.source) {
    meta.append(external(evidence.source, evidence.source));
  }
  if (evidence.locator) meta.append(external(evidence.locator, evidence.locator));
  row.append(meta);
  return row;
}

function evidenceView(project, selected) {
  const content = node("div", "stack");
  const source = list(project.sources).find((item) => item.id === selected);
  if (selected) {
    const panel = pane("资料记录", "", link("查看资料索引", route(project, "evidence"), "quiet-link"));
    entryList(panel, source ? [source] : [], (entry) => sourceRow(entry),
      "在当前记录中找不到资料 " + selected + "。");
    content.append(panel);
    if (!source) return content;
  }
  const evidence = pane(selected ? "引用该资料的证据" : "线索证据");
  const records = list(project.leads).flatMap((lead) =>
    list(lead.evidence)
      .filter((item) => !selected || evidenceSource(project, item) === source)
      .map((item) => ({ lead, item })),
  );
  entryList(evidence, records, ({ lead, item }) => evidenceRow(project, item, lead), "暂无证据记录。");
  content.append(evidence);
  if (!selected) {
    const sources = pane("资料索引");
    entryList(sources, list(project.sources), (item) => sourceRow(item, project), "尚未登记资料。");
    content.append(sources);
  }
  return content;
}

function sourceRow(source, project = null) {
  const row = node("li", "record source");
  const title = node("div", "record-head");
  const name = node("h3");
  name.append(project ? sourceLink(project, source) : source.name || source.id);
  title.append(name, badge(source.status, source.status === "active" ? "有效" : undefined));
  const meta = node("div", "record-meta");
  meta.append(node("span", "identifier", source.id));
  labeled(meta, "资料版本", source.version);
  if (source.registered_at) labeled(meta, "登记", stamp(source.registered_at));
  if (source.updated_at) labeled(meta, "更新", stamp(source.updated_at));
  if (typeof source.raw === "string" && /^[a-f0-9]{64}$/i.test(source.raw)) {
    labeled(meta, "原始资料 SHA-256", node("code", "checksum", source.raw));
  }
  const address = external(source.uri, source.uri);
  row.append(title, meta);
  if (address instanceof HTMLAnchorElement || source.uri?.startsWith("urn:")) {
    const uri = node("p", "source-uri");
    uri.append(address);
    row.append(uri);
  }
  return row;
}

function paragraphs(parent, values) {
  for (const body of list(values)) parent.append(node("p", "prose", body));
}

function figureTable(headers, rows) {
  const frame = node("div", "table-frame");
  frame.tabIndex = 0;
  frame.setAttribute("role", "region");
  frame.setAttribute("aria-label", "图表数据");
  const table = node("table");
  const head = node("thead");
  const headingRow = node("tr");
  const body = node("tbody");
  for (const value of headers) {
    const cell = node("th", "", value);
    cell.scope = "col";
    headingRow.append(cell);
  }
  head.append(headingRow);
  for (const row of rows) {
    const tr = node("tr");
    for (const value of list(row)) tr.append(node("td", "", value));
    body.append(tr);
  }
  table.append(head, body);
  frame.append(table);
  return frame;
}

function cardFigures(parent, card, placement) {
  for (const figure of list(card.figures).filter((item) => item.placement === placement)) {
    const block = node("figure", "figure");
    const title = node("figcaption", "", figure.title);
    if (figure.caption) title.append(node("span", "prose", figure.caption));
    block.append(title);
    if (figure.type === "table") {
      block.append(figureTable(list(figure.headers), list(figure.rows)));
    } else if (figure.type === "flow") {
      const steps = node("ol", "flow");
      for (const step of list(figure.nodes)) steps.append(node("li", "", step));
      block.append(steps);
    } else if (figure.type === "bars" || figure.type === "lines") {
      const series = figure.type === "bars"
        ? [{ name: "数值", values: figure.values }]
        : list(figure.series);
      const unit = figure.unit ? "（" + figure.unit + "）" : "";
      const headers = ["类别", ...series.map((item) => item.name + unit)];
      const rows = list(figure.labels).map((label, index) => [
        label, ...series.map((item) => list(item.values)[index]),
      ]);
      block.append(figureTable(headers, rows));
    }
    parent.append(block);
  }
}

function cardView(card) {
  const published = ["candidate", "endorsed", "finding", "historical"].includes(card.status);
  const content = pane(published ? "成果条目" : "草稿预览", "card");
  const meta = node("div", "record-meta");
  if (card.id) meta.append(node("span", "identifier", card.id));
  if (card.chapter) meta.append(node("span", "", card.chapter));
  if (card.kind) meta.append(node("span", "", known({ conjecture: "猜想", invention: "技术发明" }, card.kind)));
  if (card.status) meta.append(badge(card.status));
  content.append(meta);
  if (card.title) content.append(node("h3", "card-title", card.title));
  if (card.significance) {
    content.append(node("h4", "", "若成立有何意义"), node("p", "prose", card.significance));
    if (card.confidence) {
      content.append(node("h4", "", "现有证据支持到什么程度"), node("p", "prose", card.confidence.support),
        node("h4", "", "主要不确定性"), node("p", "prose", card.confidence.uncertainty));
    }
  }
  if (list(card.summary).length) content.append(node("h4", "", "摘要"));
  paragraphs(content, card.summary);
  cardFigures(content, card, "summary");
  if (list(card.evidence).length) content.append(node("h4", "", "支持证据"));
  list(card.evidence).forEach((item, index) => {
    const detail = node("div", "card-evidence");
    detail.append(node("h5", "", item.title));
    paragraphs(detail, item.body);
    cardFigures(detail, card, "evidence:" + index);
    content.append(detail);
  });
  if (list(card.limitations).length) {
    content.append(node("h4", "", "局限"));
    paragraphs(content, card.limitations);
  }
  if (list(card.followups).length) {
    content.append(node("h4", "", "待检验问题"));
    for (const item of card.followups) content.append(node("h5", "", item.question), node("p", "prose", item.body));
  }
  if (list(card.references).length) {
    const references = node("ol", "references");
    for (const ref of card.references) {
      const item = node("li");
      item.append(external(ref.text || ref.url, ref.url));
      references.append(item);
    }
    content.append(node("h4", "", "参考文献"), references);
  }
  if (list(card.data).length) {
    content.append(node("h4", "", "数据"));
    for (const item of card.data) {
      const title = node("h5");
      title.append(external(item.title || item.url, item.url));
      content.append(title, node("p", "prose", item.body));
    }
  }
  if (card.disclosure) content.append(node("h4", "", "披露"), node("p", "prose", card.disclosure));
  return content;
}

function mergedTarget(lead) {
  return lead.merged_into || /^已合并至 (HH-[0-9]+)(?:\n|$)/u.exec(lead.resources || "")?.[1];
}

function leadLog(project, lead) {
  const decisions = [];
  let merge;
  for (const event of list(project.events)) {
    const [target, action, ...reason] = (event.detail || "").split(" · ");
    if (event.type === "decision" && target.startsWith(lead.id + " v")) {
      const version = target.slice(lead.id.length + 2);
      if (/^[0-9]+$/.test(version)) {
        decisions.push({ action, reason: reason.join(" · "), at: event.at, version: Number(version) });
      }
    }
    if (["merge", "unmerge"].includes(event.type) && (target === lead.id || action === lead.id)) {
      merge = { ...event, target, other: action, reason: reason.join(" · ") };
    }
  }
  return { decisions, merge };
}

function decisionPanel(project, lead) {
  const panel = pane("线索决定");
  const log = leadLog(project, lead);
  const decision = list(lead.decisions).at(-1) || log.decisions.at(-1);
  if (decision) {
    const head = node("div", "record-meta budget-meta");
    const version = decision.version ?? lead.version;
    head.append(badge(decision.action));
    if (version != null) labeled(head, "决定对应版本", "v" + version);
    if (decision.human === true) head.append(node("span", "", "研究者"));
    if (decision.human === false) head.append(node("span", "", "系统"));
    if (decision.at) head.append(stamp(decision.at));
    panel.append(head, decision.reason ? node("p", "prose", decision.reason) : empty("决定理由未记录。"));
  } else {
    panel.append(empty("尚无决定记录。"));
  }

  const target = mergedTarget(lead);
  if (target || log.merge) {
    const isMerged = Boolean(target || (log.merge?.type === "merge" && log.merge.other === lead.id));
    const into = target || (isMerged ? log.merge.target : null);
    const record = node("div", "record-meta budget-meta");
    record.append(node("strong", "", isMerged ? "已合并至" : known(events, log.merge.type)));
    if (into) record.append(relatedLead(project, into));
    else record.append(relatedLead(project, log.merge.target === lead.id ? log.merge.other : log.merge.target));
    if (log.merge?.at) record.append(stamp(log.merge.at));
    panel.append(record);
    if (log.merge?.reason) panel.append(node("p", "prose", log.merge.reason));
  }
  if (lead.reason) panel.append(node("p", "prose", lead.reason));

  const history = list(lead.history);
  if (history.length) {
    const body = node("div");
    entryList(body, [...history].reverse(), (revision) => {
      const row = node("li", "record");
      const head = node("div", "record-head");
      head.append(node("h3", "", "v" + revision.version + " · " + revision.title), badge(revision.status));
      row.append(head);
      if (revision.reason) row.append(node("p", "prose", revision.reason));
      const prior = log.decisions.findLast((entry) => entry.version === revision.version);
      if (prior && prior !== decision) {
        const meta = node("div", "record-meta");
        meta.append(badge(prior.action), stamp(prior.at));
        row.append(meta);
        if (prior.reason) row.append(node("p", "prose", prior.reason));
      }
      return row;
    }, "");
    panel.append(recordSection("lead-history:" + lead.id, "早期版本 · " + history.length, body));
  }
  return panel;
}

function reviewPanel(project, lead) {
  const review = pane("评审记录");
  if (lead.recheck_reason) review.append(node("p", "prose", lead.recheck_reason));
  entryList(review, list(lead.reviews), (item) => {
    const row = node("li", "record review");
    const head = node("div", "record-head");
    head.append(node("h3", "", roleName(item.role) || "角色未记录"));
    if (item.verdict) head.append(badge(item.verdict));
    const [prefix, ...rest] = (item.summary || "").split(" · ");
    const task = item.task || (rest.length && list(project.tasks).some((entry) => entry.id === prefix) ? prefix : null);
    let summary = task === prefix ? rest.join(" · ") : known(statuses, item.summary);
    if (item.role === "librarian") {
      const novelty = { known: "已知", member: "新成员", variant: "新变体", new: "新类别", unknown: "待核查" };
      summary = (summary || "").replace(/^文献分类 (\w+)。/, (_, key) => "文献分类 " + known(novelty, key) + "。");
    }
    row.append(head, node("p", "prose", summary));
    if (task) {
      const meta = node("div", "record-meta");
      labeled(meta, "评审任务", taskLink(project, task));
      const boundary = lead.selection?.independence?.[task];
      if (boundary) {
        const names = {discussion:"讨论意见", separate_context:"另开上下文", unverified:"无法核实"};
        labeled(meta, "信息条件", known(names, boundary.status) + " · " + boundary.reason);
      }
      row.append(meta);
    }
    return row;
  }, "尚无评审记录。");

  const grades = pane("盲评与校准");
  entryList(grades, list(lead.grades), (grade) => {
    const row = node("li", "record record-meta");
    if (grade.task) labeled(row, "评分任务", taskLink(project, grade.task));
    if (Number.isFinite(grade.score)) labeled(row, "评分", count(grade.score) + " / 5");
    const calibration = grade.calibration;
    if (typeof calibration === "string" && calibration) {
      const source = list(project.sources).find((item) => item.id === calibration);
      labeled(row, "使用人工校准样例", source ? sourceLink(project, source) : calibration);
    } else if (calibration === true) {
      row.append(node("span", "", "使用人工校准样例"));
    } else {
      row.append(node("span", "", calibration === undefined ? "校准状态未记录" : "未使用人工校准样例"));
    }
    return row;
  }, "尚无盲评记录。");
  return [review, grades];
}

function selectionView(lead) {
  const data = list(lead.decisions).findLast(item => item.selection)?.selection;
  const snapshot = lead.selection;
  const section = pane("遴选依据");
  const line = (title, text) => {
    const row = node("div", "record-meta");
    labeled(row, title, text || "尚未判断");
    section.append(row);
  };
  const names = {known:"已知", member:"新成员", variant:"新变体", new:"新类别", unknown:"未能确定"};
  line("影响", list(snapshot.impact).map(g => g.task + " · 科学 " + g.scientific + " / 工程 " + g.technical).join("　"));
  line("主观成立概率", list(snapshot.subjective_chance).map(g => g.task + " · " + count(100*g.probability) + "%").join("　"));
  line("新颖性", list(snapshot.novelty).map(g => known(names, g.answer.novelty)).join("、"));
  const q = snapshot.evidence_quality;
  if (q) {
    line("证据质量", "原始依据 " + list(q.evidence).length + " 项 · 核查意见 " +
      list(q.checks).length + " 份 · 本版异议 " + (list(q.contrary).length + list(q.external_challenges).length) +
      " 项 · 旧版未结 " + list(snapshot.prior_issues).filter(item => !item.resolved).length +
      " 项 · 关联限制 " + (list(snapshot.related_holds).length + list(snapshot.related_objections).length) + " 项");
    for (const check of list(q.contrary)) section.append(node("p", "prose", check.task + " · " + check.answer.summary));
    if (snapshot.independence) {
      const byContext = list(q.checks).map(r => snapshot.independence[r.task]?.status || "unverified");
      const number = key => byContext.filter(v => v === key).length;
      line("核查的信息条件", "讨论意见 " + number("discussion") + " 份 · 另开上下文 " +
        number("separate_context") + " 份 · 无法核实 " + number("unverified") + " 份");
      section.append(node("p", "prose", "另开上下文仅说明会话记录分离，无法据此证明底层访问隔离或判断相互独立。"));
    }
  }
  for (const hold of list(snapshot.related_holds)) line("研究者决定", hold);
  for (const conflict of list(snapshot.related_objections)) line("关联异议", conflict);
  for (const prior of list(snapshot.prior_issues)) {
    line("旧版 v" + prior.version + " · " + prior.key, prior.issue + " · " + prior.status);
    section.append(node("p", "prose", prior.claim + "　" + prior.summary));
    if (prior.response) line("修订说明", prior.response);
  }
  for (const record of list(snapshot.archived_dispositions))
    line("原外审 " + record.review_id, record.disposition.reason);
  for (const review of list(snapshot.human_appraisals))
    line("研究者评价", review.rationale);
  if (data) line("遴选时记录", data.id + " · v" + data.version + " · 保留当时的 " +
    list(data.reviews ?? data.independent_reviews).length + " 份评议（含查新、评分等）");
  return section;
}

function leadTasks(project, lead) {
  // Several independent readings can share a source. Only origin identifies the upstream tasks.
  const origin = new Set(list(lead.origin));
  const ids = new Set(origin);
  const tasks = new Map();
  for (const task of list(project.tasks)) {
    tasks.set(task.id, task);
    if (task.lead === lead.id) ids.add(task.id);
  }
  const metadata = taskMetadata(project);
  return [...ids].map(id => ({ id, origin: origin.has(id), task: tasks.get(id), logged: metadata.get(id) }));
}

function appendLeadTasks(panel, project, lead) {
  const origins = node("div", "record-meta budget-meta origin-tasks", "来源任务");
  const related = node("div", "record-meta budget-meta", "相关任务");
  const records = node("ul", "entries");
  let hasObservations = false;
  for (const { id, origin, task, logged } of leadTasks(project, lead)) {
    const links = origin ? origins : related;
    links.append(task ? taskLink(project, id) : node("span", "identifier", id + "（任务未收录）"));
    if (!task) continue;
    const record = taskRecord(project, task, logged);
    if (origin) {
      appendSources(record, project, task.sources, "任务资料");
      if (list(task.observations).length) hasObservations = true;
    }
    records.append(record);
  }
  if (origins.childElementCount) panel.append(origins);
  if (hasObservations) panel.append(observationNote());
  if (related.childElementCount) panel.append(related);
  if (records.childElementCount) {
    panel.append(recordSection("dispatch:" + lead.id, "查看派工详情 · " + records.childElementCount, records));
  }
}

function resourcePanel(lead) {
  const retired = ["invalid", "retired", "reject", "hold", "merged"].includes(lead.status) || mergedTarget(lead);
  const panel = pane(retired ? "检验资源与处置记录" : "检验资源", "validation-options");
  if (lead.test) panel.append(node("p", "prose", lead.test));
  if (Object.hasOwn(lead, "options")) {
    panel.append(node("h3", "", "验证方案（估算）"));
    const rows = node("ol", "entries");
    for (const option of list(lead.options)) {
      const row = node("li", "record validation-option");
      row.append(node("h4", "", option.name || "方案 " + (rows.childElementCount + 1)));
      const needs = node("div", "record-meta");
      labeled(needs, "GPU 卡数", option.gpus ?? "未知");
      labeled(needs, "卡时", option.gpu_hours ?? "未知");
      labeled(needs, "墙钟时间", option.hours == null ? "未知" : option.hours + " 小时");
      labeled(needs, "所需资产", Array.isArray(option.assets) ? option.assets.join("、") || "无" : "未知");
      labeled(needs, "充分性", option.sufficient === true ? "足以检验完整主张"
        : option.sufficient === false ? "不足以检验完整主张" : "未知");
      row.append(needs);
      rows.append(row);
    }
    panel.append(rows.childElementCount ? rows
      : empty(lead.options == null ? "尚未调查验证方案。" : "未列出验证方案。"));
  }
  if (lead.rationale || list(lead.options).length) {
    panel.append(node("h3", "", "估算依据"), node("p", "prose", lead.rationale || "未记录"));
  }
  const notes = Array.isArray(lead.resource_notes) ? lead.resource_notes.join("\n") : lead.resources;
  if (notes) {
    if (list(lead.options).length && lead.resource_notes) panel.append(node("h3", "", "资源核对与处置"));
    panel.append(node("p", "prose", notes));
  }
  if (panel.childElementCount === 1) panel.append(empty("尚未记录检验资源。"));
  return panel;
}

function leadView(project, leadId) {
  if (!leadId) {
    const content = pane("线索索引");
    entryList(content, list(project.leads), (lead) => leadRow(project, lead), "项目尚未登记研究线索。");
    return content;
  }
  const back = link("线索索引", route(project, "leads"), "quiet-link");
  const lead = list(project.leads).find((entry) => entry.id === leadId);
  if (!lead) {
    const content = pane("线索未找到", "", back);
    content.append(empty("在当前记录中找不到线索 " + leadId + "。"));
    return content;
  }

  const content = node("article", "stack lead-detail");
  const header = node("header", "lead-heading");
  const meta = node("div", "page-meta", lead.id);
  if (lead.version != null) meta.append(node("span", "identifier", "v" + lead.version));
  if (lead.status) meta.append(badge(lead.status));
  if (mergedTarget(lead) && lead.status !== "merged") meta.append(badge("merged"));
  header.append(back, meta, node("h2", "", lead.title || "线索标题未记录"));
  const discussion = link("查看线索讨论", route(project, "forum", { lead: lead.id }), "quiet-link");
  const claim = node("section", "claim");
  claim.append(node("h2", "", "主张"));
  claim.append(lead.claim ? node("p", "prose", lead.claim) : empty("尚未记录主张。"));
  claim.append(discussion);

  const evidence = pane("证据记录");
  entryList(evidence, list(lead.evidence), (item) => evidenceRow(project, item), "尚无证据记录。");

  appendSources(evidence, project, lead.sources, "关联资料");
  appendLeadTasks(evidence, project, lead);

  const action = pane("在 Codex 中追问", "codex-action");
  action.append(node("p", "prose",
    "请继续查看 HunchHive 项目「" + project.id + "」的线索「" + lead.id
    + "」，列出当前证据、待检验问题和资源缺口。"));
  content.append(header, claim, decisionPanel(project, lead));
  if (lead.selection) content.append(selectionView(lead));
  content.append(evidence, ...reviewPanel(project, lead), resourcePanel(lead));
  if (lead.card) content.append(cardView(lead.card));
  content.append(action);
  return content;
}

function viewData(project, view, hash) {
  const leadId = hash.get("lead");
  const lead = list(project.leads).find((entry) => entry.id === leadId);
  const leadRows = list(project.leads).map(({ id, title, status, resources, merged_into }) =>
    [id, title, status, Boolean(mergedTarget({ resources, merged_into }))]);
  const sources = list(project.sources).map(({ id, name }) => [id, name]);
  const timelineLinks = [list(project.tasks).map(({ id }) => id), sources,
    list(project.messages).map(({ id, lead }) => [id, lead])];

  switch (view) {
    case "overview":
      return [leadRows.slice(0, 6), newest(list(project.events), "at").slice(0, 8),
        project.validation, project.allocations, timelineLinks];
    case "leads":
      return leadId ? [lead, lead && leadLog(project, lead), sources,
        list(project.tasks).map(({ id }) => id), lead && leadTasks(project, lead)] : leadRows;
    case "team":
      return [project.tasks, list(project.leads).map(({ id }) => id), sources, taskEvents(project)];
    case "forum":
      return [project.messages, lead?.title, list(project.leads).map(({ id }) => id),
        list(project.tasks).map(({ id, role, alias, specialty }) => [id, role, alias, specialty]), sources];
    case "evidence":
      return [project.sources, list(project.leads).map(({ id, evidence }) => [id, evidence])];
    case "timeline":
      return [project.events, leadRows, timelineLinks];
    default:
      return null;
  }
}

function hasSelection(element) {
  const selection = window.getSelection();
  if (!selection || selection.isCollapsed) return false;
  for (let i = 0; i < selection.rangeCount; i++) {
    if (selection.getRangeAt(i).intersectsNode(element)) return true;
  }
  return false;
}

function restoreFocus(previous, container) {
  if (previous.isConnected) return;
  let replacement;
  if (previous.matches("[data-target]")) {
    replacement = container.querySelector("[data-target]");
    if (replacement) replacement.tabIndex = -1;
  } else if (previous.matches(".forum-search")) {
    replacement = container.querySelector(".forum-search");
    replacement?.setSelectionRange(previous.selectionStart, previous.selectionEnd, previous.selectionDirection);
  } else if (previous.nodeName === "SUMMARY") {
    const key = previous.parentElement?.dataset.disclosure;
    const disclosure = [...container.querySelectorAll("details")].find((item) => item.dataset.disclosure === key);
    replacement = disclosure?.firstElementChild;
  } else if (previous instanceof HTMLAnchorElement) {
    const target = previous.getAttribute("href");
    replacement = [...container.querySelectorAll("a")].find((item) => item.getAttribute("href") === target);
  }
  (replacement || main).focus({ preventScroll: true });
}

function updateIndex(projects, project, moveFocus) {
  const key = JSON.stringify([project?.id, Boolean(snapshot),
    projects.map(({ id, displayTitle, status }) => [id, displayTitle, status])]);
  if (key === indexKey) return;
  if (!moveFocus && hasSelection(projectNav)) {
    renderPending = true;
    return;
  }
  const previous = document.activeElement;
  const offset = projectNav.querySelector(".project-list")?.scrollLeft || 0;
  projectNav.replaceChildren(...projectIndex(projects, project));
  indexKey = key;
  const strip = projectNav.querySelector(".project-list");
  strip.scrollLeft = offset;
  const active = strip.querySelector("[aria-current]");
  if (active && strip.scrollWidth > strip.clientWidth) {
    const visible = strip.getBoundingClientRect();
    const selected = active.getBoundingClientRect();
    if (selected.left < visible.left) strip.scrollLeft += selected.left - visible.left;
    if (selected.right > visible.right) strip.scrollLeft += selected.right - visible.right;
  }
  if (!moveFocus) restoreFocus(previous, projectNav);
}

function replacePage(children, projectId) {
  const previous = document.activeElement;
  const open = openDisclosures.get(renderedProjectId) || new Set();
  for (const disclosure of main.querySelectorAll("details[data-disclosure]")) {
    const key = disclosure.dataset.disclosure;
    if (disclosure.open) open.add(key);
    else open.delete(key);
  }
  if (renderedProjectId !== null) openDisclosures.set(renderedProjectId, open);

  main.replaceChildren(...children);
  renderedProjectId = projectId;
  const current = openDisclosures.get(projectId);
  if (current) {
    for (const disclosure of main.querySelectorAll("details[data-disclosure]")) {
      disclosure.open = current.has(disclosure.dataset.disclosure);
    }
  }
  restoreFocus(previous, main);
}

function renderPage(moveFocus = false) {
  renderPending = false;
  const hash = new URLSearchParams(location.hash.slice(1));
  const id = hash.get("project");
  const requested = hash.get("view");
  const view = sections.some(([key]) => key === requested) ? requested : "overview";
  const projects = list(snapshot?.projects);
  const project = id === null ? projects[0] : projects.find((entry) => entry.id === id);
  const key = JSON.stringify(project
    ? [location.hash, project.id, project.displayTitle, project.status, viewData(project, view, hash)]
    : [location.hash, Boolean(snapshot), connection === "loading"]);
  const calls = project && view === "overview" ? modelCalls(project) : null;
  const nextBudget = calls ? JSON.stringify([project.budget, project.usage, calls]) : null;
  updateIndex(projects, project, moveFocus);
  if (key !== pageKey || nextBudget !== budgetKey) {
    if (!moveFocus && (hasSelection(main) || main.querySelector(".forum-search[data-composing]"))) {
      renderPending = true;
      return;
    }
    if (key === pageKey) {
      const budget = main.querySelector(".budget");
      if (budget) budget.replaceWith(budgetPanel(project, calls));
    } else if (project) {
      const title = project.displayTitle;
      const header = heading(title, project.directed_test ? project.id + " · 定向工程测试" : project.id,
        view === "overview" ? "page-heading" : "page-heading compact", project.status);
      if (view === "forum") header.classList.replace("compact", "forum-project");
      const panel = {
        overview: () => overview(project, calls),
        leads: () => leadView(project, hash.get("lead")),
        team: () => team(project, hash.get("task")),
        forum: () => forum(project, hash),
        evidence: () => evidenceView(project, hash.get("source")),
        timeline: () => timeline(project),
      }[view]();
      replacePage([header, sectionNav(project, view), panel], project.id);
      document.title = (panel.querySelector(".topic-heading h2")?.textContent || title) + " · HunchHive";
    } else {
      let title = "研究工作台";
      let detail = "正在读取项目记录。";
      if (!snapshot && connection !== "loading") {
        detail = offline ? "无法读取此文件内的快照。" : "尚未取得快照，工作台将自动重试。";
      } else if (snapshot && id !== null) {
        title = "项目未找到";
        detail = "当前快照中没有项目 " + id + "。";
      } else if (snapshot) {
        title = "尚无研究项目";
        detail = "在 Codex 中提交研究问题和预算。项目登记后即可在这里查看进展。";
      }
      replacePage([heading(title, ""), empty(detail)], null);
      document.title = "HunchHive · " + title;
    }
    pageKey = key;
    budgetKey = nextBudget;
  }
  if (moveFocus) {
    main.focus({ preventScroll: true });
    const target = main.querySelector("[data-target]");
    if (target) {
      target.tabIndex = -1;
      target.focus({ preventScroll: true });
      target.scrollIntoView({ block: "nearest" });
    }
    else window.scrollTo(0, 0);
  }
}

function publicRecord(row) {
  if (!row || row.private || row.recipient || row.to || row.dm || row.mail) return false;
  if (row.visibility && row.visibility !== "public") return false;
  return ![row.type, row.kind, row.channel].some(value => /^(?:dm|mail|private|direct|私信)(?:$|[-_])/i.test(value));
}

function filterPublicDiscussion(project) {
  const hidden = new Set();
  const messages = list(project.messages).filter(m => {
    if (publicRecord(m)) return true;
    if (m?.id || m?.mail) hidden.add(m.id || m.mail);
    return false;
  });
  // Mixed snapshots may include out-of-order replies without a thread ID. Never
  // promote a descendant of a private message to an orphan public discussion.
  if (hidden.size) {
    const children = new Map();
    for (const { id, reply, thread } of messages) {
      for (const parent of [reply, thread]) {
        if (!id || !parent || parent === id) continue;
        if (!children.has(parent)) children.set(parent, []);
        children.get(parent).push(id);
      }
    }
    for (const id of hidden) {
      for (const child of children.get(id) || []) hidden.add(child);
    }
  }
  project.messages = hidden.size ? messages.filter(m =>
    !hidden.has(m.id) && !hidden.has(m.reply) && !hidden.has(m.thread)) : messages;
  project.events = list(project.events).filter(event => publicRecord(event)
    && (!hidden.size || !hidden.has((event.detail || "").split(/[\s·]/, 1)[0])));
}

function readSnapshot(payload) {
  const data = JSON.parse(payload);
  if (!data || !Array.isArray(data.projects) || typeof data.updated_at !== "string") {
    throw new Error("Invalid snapshot");
  }
  for (const project of data.projects) {
    filterPublicDiscussion(project);
    const opening = project.messages.find(isOpening);
    // The project question may contain the entire commission. Keep that text in the post.
    project.displayTitle = opening
      ? (opening.valid === false ? "已失效的委托" : opening.title?.trim() || "研究委托")
      : project.question || "研究问题未记录";
  }
  return data;
}

async function poll() {
  if (polling) return;
  clearTimeout(pollTimer);
  polling = true;
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 4000);
  const previousConnection = connection;
  try {
    const reply = await fetch("/api/snapshot", {
      cache: "no-store", credentials: "same-origin", redirect: "error", signal: controller.signal,
    });
    if (!reply.ok) throw new Error("Snapshot unavailable");
    const data = readSnapshot(await reply.text());
    const previousSnapshot = snapshot;
    snapshot = data;
    try {
      renderPage(!previousSnapshot && Boolean(location.hash));
    } catch (error) {
      snapshot = previousSnapshot;
      throw error;
    }
    lastSync = new Date();
    connection = "current";
  } catch {
    connection = snapshot ? "stale" : "unavailable";
    if (!snapshot && connection !== previousConnection) renderPage();
  } finally {
    clearTimeout(timeout);
    polling = false;
    renderConnection();
    pollTimer = setTimeout(poll, 5000);
  }
}

document.querySelector(".skip").addEventListener("click", (event) => {
  event.preventDefault();
  main.focus();
});
window.addEventListener("hashchange", () => renderPage(true));
document.addEventListener("selectionchange", () => {
  if (renderPending && !hasSelection(main) && !hasSelection(projectNav)) renderPage();
});
if (offline) {
  try {
    snapshot = readSnapshot(document.getElementById("snapshot").textContent);
  } catch {
    connection = "unavailable";
  }
}
renderPage(offline && Boolean(location.hash));
renderConnection();
if (!offline) {
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) void poll();
  });
  void poll();
}
