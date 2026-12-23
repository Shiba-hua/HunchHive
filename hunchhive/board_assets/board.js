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
  candidate: "候选", rejected: "已否决", duplicate: "重复", abandoned: "已放弃",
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
  observer: "观察员", revisit: "复查员", compare: "比较分析员",
  coordinator: "协调者", captain: "领队", "tool-builder": "工具开发者",
  librarian: "资料员", "peer-reviewer": "同行评审者", "red-team": "红队",
  "grave-digger": "旧案复查员", auditor: "审计员", "mock-grader": "模拟评分员",
  "re-measurer": "复测员", "safety-reader": "安全审阅员",
};
const events = {
  new: "登记委托", paused: "暂停调查", closed: "结束调查", resume: "恢复调查",
  source: "登记资料", invalidate: "标记资料失效",
  propose: "提出线索", revise: "修订线索", decision: "线索决定",
  post: "论坛发言", receive: "接收资料", share: "共享资料", merge: "合并线索", unmerge: "撤销合并",
  dispatch: "分派任务", start: "启动任务", settle: "结算任务", recover: "核实任务退出",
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
    anchor.append(index, node("span", "project-name", project.question || "研究问题未记录"));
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
  anchor.append(text, badge(mergedTarget(lead) ? "merged" : lead.status), node("span", "arrow", "↗"));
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

function budgetPanel(project) {
  const panel = node("section", "budget");
  const values = [
    ["活跃任务 / 并发上限", project.usage?.active, project.budget?.max_workers],
    ["已用调用 / 调用上限", project.usage?.calls, project.budget?.max_calls],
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
  if (parts.length > 1 && ["dispatch", "settle"].includes(event.type)) parts[1] = roleName(parts[1]);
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
  if (["dispatch", "start", "settle"].includes(event.type) && list(project.tasks).some((task) => task.id === id)) {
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
  if (event.type === "post") {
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
  item.append(meta, node("h3", "", known(events, event.type) || "事件"),
    node("p", "prose", eventDetail(event)));
  return item;
}

function timeline(project) {
  const panel = pane("调查时间线");
  entryList(panel, newest(list(project.events), "at"), (event) => eventRow(project, event),
    "尚无活动记录。", "timeline");
  return panel;
}

function overview(project) {
  const content = node("div", "overview stack");
  const leads = list(project.leads);
  const leadPane = pane("研究线索", "", link("查看全部 →", route(project, "leads"), "quiet-link"));
  entryList(leadPane, leads.slice(0, 6), (lead) => leadRow(project, lead), "项目尚未登记研究线索。");
  const activity = pane("近期动态", "", link("查看时间线 →", route(project, "timeline"), "quiet-link"));
  entryList(activity, newest(list(project.events), "at").slice(0, 8),
    (event) => eventRow(project, event), "尚无活动记录。", "timeline");
  const split = node("div", "overview-grid");
  split.append(leadPane, activity);
  content.append(budgetPanel(project), validationPanel(project), allocationsPanel(project), split);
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

function team(project, selected) {
  const content = pane("研究任务");
  const tasks = newest(list(project.tasks), "updated_at");
  const metadata = taskMetadata(project);
  if (selected && !tasks.some((task) => task.id === selected)) {
    content.append(empty("在当前记录中找不到任务 " + selected + "。"));
  }
  entryList(content, tasks, (task) => {
    const item = node("li", "task record");
    if (task.id === selected) item.dataset.target = "true";
    const title = node("div", "record-head");
    const label = node("h3", "", roleName(task.role) || "角色未记录");
    if (task.id) label.prepend(taskLink(project, task.id), " · ");
    title.append(label, badge(task.status));
    const meta = node("div", "record-meta");
    const requestSuffix = "（请求）";
    const legacyRequest = typeof task.model === "string" && task.model.endsWith(requestSuffix);
    const logged = metadata.get(task.id);
    const requested = task.requested_model || logged?.requested
      || (legacyRequest ? task.model.slice(0, -requestSuffix.length) : null);
    const observed = task.actual_model || (legacyRequest ? null : task.model);
    if (observed) labeled(meta, "实际模型", observed);
    if (!observed && task.identity === "unverified") labeled(meta, "实际模型", "回执未报告");
    if (task.identity === "mismatch") meta.append(badge("模型不符"));
    if (requested) labeled(meta, "请求模型", requested);
    if (task.valid === false) meta.append(badge("invalid"));
    if (task.lead) meta.append(relatedLead(project, task.lead));
    if (task.version != null) labeled(meta, "线索版本", "v" + task.version);
    const started = task.started_at || logged?.started;
    if (started) labeled(meta, "启动", stamp(started));
    if (task.updated_at) labeled(meta, "更新", stamp(task.updated_at));
    item.append(title, meta);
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
      item.append(recordSection("observations:" + task.id, "查看观察 · " + observations.length, entries));
    }
    return item;
  }, "尚未登记任务。");
  return content;
}

function messageLink(project, message) {
  return link(message.id, route(project, "forum", {
    ...(message.lead ? { lead: message.lead } : {}), message: message.id,
  }), "inline-link identifier");
}

function threadOrder(messages) {
  const ids = new Set(messages.map((message) => message.id).filter(Boolean));
  const replies = new Map();
  const roots = [];
  for (const message of newest(messages, "at")) {
    if (!ids.has(message.reply)) {
      roots.push(message);
    } else {
      if (!replies.has(message.reply)) replies.set(message.reply, []);
      replies.get(message.reply).push(message);
    }
  }

  const order = [];
  const visited = new Set();
  // Traversing iteratively keeps long threads usable and tolerates incomplete snapshots.
  for (const root of [...roots, ...messages]) {
    const pending = [root];
    while (pending.length) {
      const message = pending.pop();
      if (visited.has(message)) continue;
      visited.add(message);
      order.push(message);
      pending.push(...(replies.get(message.id) || []));
    }
  }
  return order;
}

function forum(project, leadId, selected) {
  const lead = leadId && list(project.leads).find((entry) => entry.id === leadId);
  const clearFilter = leadId && link("查看全部讨论 →", route(project, "forum"), "quiet-link");
  const content = pane(leadId ? "线索讨论" : "研究论坛", "", clearFilter);
  if (leadId) {
    if (!lead) {
      content.append(empty("在当前记录中找不到该线索。"));
      return content;
    }
    const context = node("p", "forum-context");
    context.append(relatedLead(project, leadId), " · ", lead.title || "线索标题未记录");
    content.append(context);
  }
  const all = list(project.messages);
  const byId = new Map(all.map((message) => [message.id, message]));
  const messages = all.filter((message) => !leadId || message.lead === leadId);
  const taskIds = new Set(list(project.tasks).map((task) => task.id));
  if (selected && !messages.some((message) => message.id === selected)) {
    content.append(empty("在当前讨论中找不到消息 " + selected + "。"));
  }
  entryList(content, threadOrder(messages), (message) => {
    const item = node("li", "message record");
    if (message.id === selected) item.dataset.target = "true";
    if (message.reply) item.classList.add("reply");
    const title = node("div", "record-head");
    const author = node("h3");
    author.append(taskIds.has(message.author)
      ? taskLink(project, message.author) : message.author || "作者未记录");
    if (message.id) author.prepend(messageLink(project, message), " · ");
    title.append(author, stamp(message.at, "small"));
    const meta = node("div", "record-meta");
    if (message.valid === false) meta.append(badge("invalid"));
    if (message.lead && !leadId) meta.append(relatedLead(project, message.lead));
    if (message.version != null) labeled(meta, "线索版本", "v" + message.version);
    if (message.reply) {
      const parent = byId.get(message.reply);
      labeled(meta, "回复", parent ? messageLink(project, parent) : message.reply);
    }
    item.append(title, meta, node("p", "prose", message.valid === false
      ? "本条引用的材料已失效，保留记录供复查。" : message.body));
    appendSources(item, project, message.sources, "讨论引用");
    return item;
  }, "尚无讨论记录。");
  return content;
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
    const panel = pane("资料记录", "", link("查看资料索引 →", route(project, "evidence"), "quiet-link"));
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
    line("证据质量", "原始依据 " + list(q.evidence).length + " 项 · 独立核查 " +
      list(q.checks).length + " 份 · 本版异议 " + (list(q.contrary).length + list(q.external_challenges).length) +
      " 项 · 旧版未结 " + list(snapshot.prior_issues).filter(item => !item.resolved).length +
      " 项 · 关联限制 " + (list(snapshot.related_holds).length + list(snapshot.related_objections).length) + " 项");
    for (const check of list(q.contrary)) section.append(node("p", "prose", check.task + " · " + check.answer.summary));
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
  if (data) line("遴选时记录", data.id + " · v" + data.version + " · 保留当时的 " + list(data.independent_reviews).length + " 份核查");
  return section;
}

function leadView(project, leadId) {
  if (!leadId) {
    const content = pane("线索索引");
    entryList(content, list(project.leads), (lead) => leadRow(project, lead), "项目尚未登记研究线索。");
    return content;
  }
  const back = link("← 线索索引", route(project, "leads"), "quiet-link");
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
  const discussion = link("查看线索讨论 →", route(project, "forum", { lead: lead.id }), "quiet-link");
  const claim = node("section", "claim");
  claim.append(node("h2", "", "主张"));
  claim.append(lead.claim ? node("p", "prose", lead.claim) : empty("尚未记录主张。"));
  claim.append(discussion);

  const evidence = pane("证据记录");
  entryList(evidence, list(lead.evidence), (item) => evidenceRow(project, item), "尚无证据记录。");

  appendSources(evidence, project, lead.sources, "关联资料");
  const tasks = list(project.tasks).filter((task) => task.lead === lead.id);
  if (tasks.length) {
    const links = node("div", "record-meta budget-meta");
    links.append(node("span", "", "相关任务"));
    for (const task of tasks) links.append(taskLink(project, task.id));
    evidence.append(links);
  }

  const retired = ["invalid", "retired", "reject", "hold", "merged"].includes(lead.status) || mergedTarget(lead);
  const resources = pane(retired ? "检验资源与处置记录" : "检验资源");
  resources.append(lead.resources
    ? node("p", "prose", lead.resources)
    : empty("尚未记录检验资源。"));

  const action = pane("在 Codex 中追问", "codex-action");
  action.append(node("p", "prose",
    "请继续查看 HunchHive 项目「" + project.id + "」的线索「" + lead.id
    + "」，列出当前证据、待检验问题和资源缺口。"));
  content.append(header, claim, decisionPanel(project, lead));
  if (lead.selection) content.append(selectionView(lead));
  content.append(evidence, ...reviewPanel(project, lead), resources);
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
        list(project.tasks).map(({ id, lead: linked }) => [id, linked])] : leadRows;
    case "team":
      return [project.tasks, list(project.leads).map(({ id }) => id), sources, taskEvents(project)];
    case "forum":
      return [project.messages, lead?.title, list(project.leads).map(({ id }) => id),
        list(project.tasks).map(({ id }) => id), sources];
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
    projects.map(({ id, question, status }) => [id, question, status])]);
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
    ? [location.hash, project.id, project.question, project.status, viewData(project, view, hash)]
    : [location.hash, Boolean(snapshot), connection === "loading"]);
  const nextBudget = project && view === "overview" ? JSON.stringify([project.budget, project.usage]) : null;
  updateIndex(projects, project, moveFocus);
  if (key !== pageKey || nextBudget !== budgetKey) {
    if (!moveFocus && hasSelection(main)) {
      renderPending = true;
      return;
    }
    if (key === pageKey) {
      const budget = main.querySelector(".budget");
      if (budget) budget.replaceWith(budgetPanel(project));
    } else if (project) {
      const title = project.question || "研究问题未记录";
      const header = heading(title, project.id, view === "overview" ? "page-heading" : "page-heading compact", project.status);
      const panel = {
        overview: () => overview(project),
        leads: () => leadView(project, hash.get("lead")),
        team: () => team(project, hash.get("task")),
        forum: () => forum(project, hash.get("lead"), hash.get("message")),
        evidence: () => evidenceView(project, hash.get("source")),
        timeline: () => timeline(project),
      }[view]();
      replacePage([header, sectionNav(project, view), panel], project.id);
      document.title = title + " · HunchHive";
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

function readSnapshot(payload) {
  const data = JSON.parse(payload);
  if (!data || !Array.isArray(data.projects) || typeof data.updated_at !== "string") {
    throw new Error("Invalid snapshot");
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
