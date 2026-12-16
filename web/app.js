const content = document.querySelector("#content");
const workspace = document.querySelector("#workspace");
const detail = document.querySelector("#detail");
const spacePicker = document.querySelector("#space");
const editor = document.querySelector("#editor");
const fields = document.querySelector("#edit-fields");
const searchInput = document.querySelector("#search");
const pageSize = 40;
const access = document.querySelector('meta[name="ledger-session"]').content;

const labels = {
  overview: "总览", memories: "长期记忆", topics: "专题", entity: "实体", threads: "对话记录", library: "资料库", graph: "知识图谱",
  context: "启动简报", ask: "知识问答", settings: "连接与备份", search: "搜索", pi: "Pi", codex: "Codex",
  decision: "决策", procedure: "流程", preference: "偏好", fact: "事实", insight: "见解",
};
const kindIds = ["decision", "procedure", "preference", "fact", "insight"];
const collections = ["memories", "topics", "threads", "library"];
const dateFormat = new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium", timeStyle: "short" });
let space = new URLSearchParams(location.search).get("space") || localStorage.getItem("ledger-space") || "default";
let spaces = [];
let view = "overview";
let selected = "";
let filter = "";
let query = "";
let generation = 0;
let detailGeneration = 0;
let editorSave;
let graphObserver;
let toastTimer;
let detailOffset = 0;
let models = { chat: false, semantic: false };
let searchMode = "basic";

function retrievalMode(current, includeKeyword = false) {
  const choices = [["basic", "基础模式"], ["deep", "深搜模式"], ["ces", "互补深搜（实验）"]];
  if (includeKeyword && models.semantic) choices.push(["keyword", "仅关键词与实体"]);
  const picker = optionsList(choices, current, "检索模式");
  picker.options[1].disabled = picker.options[2].disabled = !models.chat;
  return picker;
}

function retrievalNote(result, mode) {
  if (result.fallback) return "深搜未能完成，已使用基础模式。";
  if (result.six_unavailable) return "未能加载六路组件，已使用原深搜。请安装 requirements-deep6.txt 中的依赖。" +
    (result.check_unavailable ? "额外核对未完成。" : "");
  if (result.check_unavailable) return "额外核对未完成，以下为首次回答。";
  if (result.semantic_unavailable) return "语义模型暂不可用，已显示关键词和实体结果。";
  if (!models.chat) return "配置问答模型后可使用深搜。";
  if (mode === "keyword") return "仅使用关键词和实体，不调用语义模型。";
  if (mode === "ces") {
    const notes = {
      no_context: "末两条缺少对话信息，保留六路深搜初选。",
      insufficient: "候选不足或模型未选满 10 条，跳过替换。",
      retained: "没有符合条件的替换，保留六路深搜初选。",
      replaced: "初选时替换了 1 条证据，保留原有命中词并补充新词。",
    };
    if (result.checked === "insufficient") return "额外核对后证据不足，已使用基础回答。";
    const vector = result.signal_counts ? result.signal_counts.vector : models.semantic;
    return (notes[result.selection] ||
      "融合六路信号，将当前空间的候选片段发送给问答模型。选满 10 条后，最多替换 1 条来补充线索。") +
      (vector ? "" : "当前没有向量结果，其余信号仍可用。");
  }
  if (mode === "deep") return "深搜会将当前空间内的候选片段发送给已配置的问答模型，选取最多 10 条。";
  return "基础模式沿用原检索。切换深搜会调用问答模型比较候选片段。";
}

async function api(path, options = {}) {
  const settings = { headers: { "X-Ledger-Session": access } };
  if (options.method) settings.method = options.method;
  if (options.data) {
    settings.headers["Content-Type"] = "application/json";
    settings.body = JSON.stringify(options.data);
  }
  const reply = await fetch("/api/" + path, settings);
  const payload = await reply.json();
  if (!reply.ok) throw new Error(payload.error || "请求失败");
  return payload;
}

function request(path, params = {}) {
  return api(path + "?" + new URLSearchParams({ space, ...params }));
}

function h(tag, className, ...children) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  node.append(...children.filter(child => child !== null && child !== undefined));
  return node;
}

function button(text, onClick, className = "secondary") {
  const node = h("button", className, text);
  node.type = "button";
  node.addEventListener("click", async () => {
    try { await onClick(); } catch (error) { toast(error.message); }
  });
  return node;
}

function anchor(text, href, className = "") {
  const node = h("a", className, text);
  node.href = href;
  return node;
}

function timestamp(value) {
  const date = new Date(value);
  return value && !Number.isNaN(date.getTime()) ? dateFormat.format(date) : "";
}

function tag(text, type = "tag") {
  return h("span", "badge " + type, text);
}

function toast(text) {
  const node = document.querySelector("#toast");
  node.textContent = text;
  node.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { node.hidden = true; }, 3800);
}

function heading(title, description, action) {
  return h("div", "page-head", h("div", "", h("h1", "", title),
    description ? h("p", "description", description) : null), action);
}

function empty(text, action) {
  return h("div", "empty", h("p", "", text), action);
}

function showRoute(next, id = "") {
  const target = "#" + next + (id ? "/" + encodeURIComponent(id) : "");
  if (location.hash === target) render(true);
  else location.hash = target;
}

function itemHref(item) {
  return "#" + item.collection + "/" + encodeURIComponent(item.id) +
    (item.message_id ? "/" + encodeURIComponent(item.message_id) : "");
}

function spaceHref(id, hash = location.hash) {
  const url = new URL(location.href);
  url.searchParams.set("space", id);
  url.hash = hash;
  return url.href;
}

function selectSpace(id) {
  space = id;
  searchMode = "basic";
  localStorage.setItem("ledger-space", id);
  history.replaceState(history.state, "", spaceHref(id));
  spacePicker.value = id;
}

function itemList(items, route) {
  const list = h("ul", "list");
  appendItems(list, items, route);
  return list;
}

function appendItems(list, items, route) {
  for (const item of items) {
    const meta = h("div", "record-meta",
      tag(labels[item.kind] || labels[item.source] || item.source || labels[item.collection],
        item.source === "pi" ? "pi" : item.collection),
      timestamp(item.updated_at),
      item.kind && item.source ? tag(labels[item.source] || item.source) : null,
      item.pinned ? tag("置顶") : null,
      item.topic_state ? tag({ pending: "待审核", confirmed: "已确认", dismissed: "已忽略" }[item.topic_state], item.topic_state === "pending" ? "library" : "") : null,
      item.topic_source_count ? tag(`${item.topic_source_count} 条来源`) : null,
      item.graph_match ? tag(item.graph_match.relation ? `${item.graph_match.via} · ${item.graph_match.relation} · ${item.graph_match.entity}` : `实体 ${item.graph_match.entity}`, "entity") : null,
      item.facts?.some(f => f.status === "historical") ? tag(item.facts.every(f => f.status === "historical")
        ? "历史记录" : "含历史值") : null,
      item.facts?.some(fact => fact.status === "disputed") ? tag("有待核对的值", "library") : null,
      ...item.tags.slice(0, 3).map(label => tag(label)));
    const link = anchor(h("div", "record-title", item.title), itemHref({ ...item, collection: route || item.collection }),
      "record" + (item.id === selected ? " active" : ""));
    link.append(meta);
    if (item.excerpt) link.append(h("p", "", item.excerpt));
    list.append(h("li", "", link));
  }
}

function sourceRows(stats) {
  const rows = h("div", "");
  const keys = [...new Set(["pi", "codex", ...stats.sources.map(item => item.source), ...stats.connectors.map(item => item.source)])];
  for (const key of keys) {
    const c = stats.connectors.find(item => item.source === key);
    const n = stats.sources.find(item => item.source === key)?.count || 0;
    rows.append(h("div", "source-row", h("strong", "", labels[key] || key),
      h("small", "", c ? n + " 条对话 · " + timestamp(c.last_seen) : n ? n + " 条已导入对话" : "等待接入")));
  }
  return rows;
}

async function overview() {
  const [stats, feed, ctx, directory] = await Promise.all([request("stats"), request("search", { limit: 8 }), request("context"), api("spaces")]);
  const metrics = h("div", "metrics");
  for (const collection of collections) {
    metrics.append(anchor(h("span", "", labels[collection]), "#" + collection, "metric"));
    metrics.lastChild.append(h("strong", "", stats.counts[collection].toLocaleString("zh-CN")));
  }
  const stream = h("section", "card", h("div", "panel-head", h("h2", "", "近期记录"),
    button("刷新", () => render(), "ghost")), feed.items.length ? itemList(feed.items) :
    empty("接入 Pi 或 Codex 后，会话会出现在这里。", anchor("查看接入方式", "#settings")));
  const status = h("section", "card", h("div", "panel-head", h("h2", "", "连接器"), anchor("管理", "#settings")),
    sourceRows(stats));
  const briefing = h("section", "card", h("div", "panel-head", h("h2", "", "启动简报"), anchor("编辑", "#context")),
    ctx.briefing ? h("p", "prose clip", ctx.briefing.slice(0, 370)) : empty("为这个空间记录当前目标和偏好。"));
  const populated = directory.filter(item => item.id !== space && item.entry_count > 0);
  const otherSpaces = populated.length ? h("section", "card", h("h2", "", "其他有记录的工作空间"),
    ...populated.map(item => h("div", "source-row", anchor(item.name, spaceHref(item.id, "#overview")),
      h("small", "", `${item.entry_count} 条记录`)))) : null;
  return h("div", "", heading("总览", spaces.find(item => item.id === space)?.name), metrics,
    h("div", "stack", otherSpaces, h("div", "duo", stream, h("div", "stack", status, briefing))));
}

function optionsList(values, selectedValue, title) {
  const select = h("select", "");
  select.setAttribute("aria-label", title);
  for (const [value, label] of values) select.append(new Option(label, value));
  select.value = selectedValue;
  return select;
}

async function records() {
  const collection = view === "search" ? "" : view;
  const params = { collection, q: view === "search" ? query : "", source: view === "threads" ? filter : "", limit: pageSize, mode: view === "search" ? searchMode : "basic" };
  const [result, stats] = await Promise.all([request("search", params), view === "threads" ? request("stats") : Promise.resolve(null)]);
  const description = {
    memories: "保存下来的决策、偏好和操作流程。",
    topics: "综合多条独立记忆，可逐条回查来源。",
    threads: "来自已接入工具和历史导入的会话。",
    library: "放在同一个索引里的文档和笔记。",
    search: query ? "查询 « " + query + " »" : "输入关键词检索当前空间。",
  };
  const action = collection === "library" ? button("＋ 添加资料", () => entryEditor({ collection }), "primary") :
    collection === "topics" ? button("＋ 综合专题", () => topicEditor(), "primary") : null;
  const controls = h("div", "controls");
  if (stats) {
    const sources = [...new Set(["pi", "codex", ...stats.sources.map(item => item.source)])];
    const source = optionsList([["", "所有来源"], ...sources.map(item => [item, labels[item] || item])], filter, "筛选来源");
    source.addEventListener("change", () => { filter = source.value; render(); });
    controls.append(source);
  }
  if (view === "search") {
    const type = optionsList([["", "全部类型"], ...collections.map(item => [item, labels[item]])], "", "筛选记录类型");
    type.addEventListener("change", async () => {
      params.collection = type.value;
      await loadPage(0);
    });
    controls.append(type);
    const mode = retrievalMode(params.mode, true);
    mode.addEventListener("change", async () => {
      searchMode = mode.value;
      params.mode = mode.value;
      await loadPage(0);
    });
    controls.append(mode);
  }
  const list = itemList(result.items, view === "search" ? "search" : "");
  const blank = empty("这里暂时没有匹配的记录。");
  blank.hidden = Boolean(result.items.length);
  const status = h("small", "description", retrievalNote(result, params.mode));
  status.setAttribute("role", "status");
  if (view === "search") controls.append(status);
  let next = result.next_offset;
  let pageMode = result.fallback ? "basic" : params.mode;
  let pageRequest = 0;
  const more = button("加载更多", () => loadPage(next), "secondary more");
  more.hidden = next === null;
  async function loadPage(offset) {
    const token = ++pageRequest;
    status.textContent = ["deep", "ces"].includes(params.mode) ? "正在比较候选片段…" : "正在检索…";
    more.hidden = true;
    if (offset === 0) { list.replaceChildren(); blank.hidden = true; }
    let later;
    try { later = await request("search", { ...params, offset, mode: offset ? pageMode : params.mode }); }
    catch (error) {
      if (token === pageRequest) {
        status.textContent = error.message;
        more.hidden = offset === 0;
        if (view !== "search") controls.append(status);
      }
      return;
    }
    if (token !== pageRequest) return;
    if (!offset) pageMode = later.fallback ? "basic" : params.mode;
    if (pageMode === params.mode || !offset) status.textContent = retrievalNote(later, params.mode);
    next = later.next_offset;
    appendItems(list, later.items, view === "search" ? "search" : "");
    blank.hidden = Boolean(list.childElementCount);
    more.hidden = next === null;
  }
  return h("div", "", heading(labels[view], description[view], action), controls, h("section", "card", list, blank, more));
}

function field(label, input) {
  return h("label", "field", h("span", "", label), input);
}

function input(name, value, opts = {}) {
  const input = h(opts.multiline ? "textarea" : "input", "");
  input.name = name;
  input.value = value || "";
  input.required = Boolean(opts.required);
  if (opts.placeholder) input.placeholder = opts.placeholder;
  return input;
}

function openEditor(title, children, save) {
  document.querySelector("#editor-title").textContent = title;
  document.querySelector("#form-error").textContent = "";
  fields.replaceChildren(...children);
  editorSave = save;
  editor.showModal();
}

async function refreshSpaces() {
  spaces = await api("spaces");
  spacePicker.replaceChildren(...spaces.map(item => new Option(item.name, item.id)));
  if (!spaces.some(item => item.id === space)) selectSpace("default");
  else spacePicker.value = space;
}

function spaceEditor(current) {
  const id = input("id", current?.id, { required: true, placeholder: "work" });
  id.pattern = "[a-z0-9][a-z0-9_\x2d]{0,39}";
  const name = input("name", current?.name, { required: true });
  openEditor(current ? "编辑空间" : "创建空间", [current ? null : field("空间 ID", id), field("名称", name)].filter(Boolean),
    async () => {
      const result = await api(current ? "spaces/" + encodeURIComponent(current.id) : "spaces", {
        method: current ? "PATCH" : "POST", data: current ? { name: name.value } : { id: id.value, name: name.value },
      });
      selectSpace(result.id);
      await refreshSpaces();
      await render();
    });
}

function entryEditor(item = {}, source = null) {
  const collection = item.collection || "memories";
  const title = input("title", item.title, { required: true });
  const body = input("body", item.body, { required: true, multiline: true });
  const tags = input("tags", item.tags?.join(", "), { placeholder: "数据库, 发布" });
  const kind = optionsList(kindIds.map(kind => [kind, labels[kind]]), item.kind || "fact", "记忆类型");
  const target = optionsList(spaces.map(item => [item.id, item.name]), item.space || space, "归属空间");
  const pinned = h("input", "");
  pinned.type = "checkbox";
  pinned.checked = Boolean(item.pinned);
  const eventTime = input("event_time", "");
  eventTime.type = "datetime-local";
  eventTime.step = "any";
  if (item.event_time) {
    const time = new Date(item.event_time);
    eventTime.value = new Date(time.getTime() - time.getTimezoneOffset() * 60000).toISOString().slice(0, -1);
  }
  const originalTime = eventTime.value;
  const elements = [field("标题", title)];
  if (collection === "library" && !item.id) {
    const file = h("input", "");
    file.type = "file";
    file.accept = ".md,.txt,.json,.csv,.tsv,.log,text/*";
    file.addEventListener("change", async () => {
      const chosen = file.files[0];
      if (!chosen) return;
      if (chosen.size > 1_600_000) { toast("文本文件过大"); return; }
      body.value = await chosen.text();
      if (!title.value) title.value = chosen.name;
    });
    elements.push(field("导入文本文件（可选）", file));
  }
  if (collection !== "threads") elements.push(field("正文", body));
  if (collection === "memories") elements.push(field("类型", kind),
    field("发生时间（可选，使用本地时区）", eventTime),
    h("p", "time-note", "填写作出决定或发生变化的时间。留空时参考原消息时间，再参考录入时间。"));
  elements.push(field("标签（逗号分隔）", tags));
  if (item.id && !item.origin && collection !== "topics") elements.push(field("归属空间", target));
  if (source) elements.push(h("p", "description", "来源 · " + source.title));
  if (collection === "memories") elements.push(h("label", "inline-field", pinned, "置顶到启动简报"));
  openEditor(item.id ? "编辑记录" : collection === "library" ? "添加资料" : "新建记忆", elements, async () => {
    const labels = tags.value.split(/[,，]/).map(value => value.trim()).filter(Boolean);
    const data = { collection, title: title.value, space: target.value, tags: labels, pinned: pinned.checked };
    if (collection !== "threads") data.body = body.value;
    if (collection === "memories") {
      data.kind = kind.value;
      if (eventTime.value !== originalTime) data.event_time = eventTime.value ? new Date(eventTime.value).toISOString() : "";
    }
    if (source) {
      data.origin = source.id;
      if (source.messageId) data.origin_message = source.messageId;
    }
    const saved = await api(item.id ? "entries/" + encodeURIComponent(item.id) : "entries", { method: item.id ? "PATCH" : "POST", data });
    toast("记录已保存");
    if (saved.space !== space) {
      selectSpace(saved.space);
    }
    showRoute(saved.collection, saved.id);
  });
}

async function knowledgeEditor(item) {
  const path = "entries/" + encodeURIComponent(item.id) + "/knowledge";
  const profile = await api(path);
  const current = profile.explicit || { entities: [], claims: [], relations: [] };
  const lines = (list, keys) => list.map(row => keys.map(key => Array.isArray(row[key]) ? row[key].join(", ") : row[key] || "")
    .join(" | ").trim()).join("\n");
  const entityInput = input("entities", lines(current.entities, ["name", "aliases"]), { multiline: true, placeholder: "PostgreSQL | Postgres, PG" });
  const relationKeys = ["subject", "relation", "object", "quote"];
  const claimKeys = ["entity", "property", "value", "scope", "quote"];
  const relationInput = input("relations", lines(current.relations, relationKeys), { multiline: true, placeholder: "订单库 | 使用 | PostgreSQL" });
  const claimInput = input("claims", lines(current.claims, claimKeys), { multiline: true, placeholder: "Redis | TTL | 10 分钟 | 生产" });
  function parse(value, keys) {
    return value.split("\n").map(line => line.trim()).filter(Boolean).map(line => {
      const columns = line.split("|");
      return Object.fromEntries(keys.map((key, index) => [key, (index === keys.length - 1 ? columns.slice(index).join("|") : columns[index] || "").trim()]));
    });
  }
  const observed = profile.inferred;
  const inference = observed.claims.length || observed.relations.length ? h("p", "description",
    `从正文识别到 ${observed.claims.length} 条属性和 ${observed.relations.length} 条关系。`) : null;
  openEditor("编辑实体与关系", [inference, field("实体名称 | 别名（逗号分隔）", entityInput),
    field("主体 | 关系 | 客体 | 引文（可选）", relationInput), field("实体 | 属性 | 值 | 范围 | 引文（后两项可选）", claimInput)], async () => {
    const entities = parse(entityInput.value, ["name", "aliases"]).map(entry => ({
      ...entry, aliases: entry.aliases.split(/[,，]/).map(alias => alias.trim()).filter(Boolean),
    }));
    await api(path, { method: "PATCH", data: { entities, relations: parse(relationInput.value, relationKeys), claims: parse(claimInput.value, claimKeys) } });
    toast("知识关系已保存");
    await render(true);
  });
}

async function topicEditor(options = {}) {
  const title = input("title", options.title || "", { required: true });
  const filterInput = input("source-query", "", { placeholder: "查找当前空间的长期记忆" });
  const checked = new Set((options.sources || []).map(item => typeof item === "string" ? item : item.id).filter(Boolean));
  const candidates = h("div", "topic-picker");
  const count = h("p", "description");
  const shown = new Map();
  for (const id of checked) {
    const matching = (options.sources || []).find(item => item.id === id);
    if (matching) shown.set(id, matching);
  }
  for (const id of checked) {
    if (!shown.has(id)) {
      const item = await api("entries/" + encodeURIComponent(id));
      shown.set(id, item);
    }
  }
  let version = 0;
  async function listSources() {
    const run = ++version;
    const response = await request("search", { collection: "memories", q: filterInput.value.trim(), limit: 45 });
    if (run !== version) return;
    for (const item of response.items) shown.set(item.id, item);
    const selected = [...checked].map(id => shown.get(id)).filter(Boolean);
    const visible = [...selected, ...response.items.filter(item => !checked.has(item.id))];
    count.textContent = `已选 ${checked.size} 条，至少选择 3 条独立记忆。`;
    candidates.replaceChildren(...visible.map(item => {
      const check = h("input", "");
      check.type = "checkbox";
      check.checked = checked.has(item.id);
      check.addEventListener("change", () => {
        if (check.checked) checked.add(item.id);
        else checked.delete(item.id);
        count.textContent = `已选 ${checked.size} 条，至少选择 3 条独立记忆。`;
      });
      return h("label", "inline-field", check, item.title, item.source ? tag(labels[item.source] || item.source) : null);
    }));
  }
  filterInput.addEventListener("input", () => listSources().catch(error => toast(error.message)));
  await listSources();
  openEditor(options.id ? "重新综合专题" : "综合专题", [field("专题标题", title), field("查找记忆", filterInput), count, candidates], async () => {
    const topic = await api(options.id ? "topics/" + encodeURIComponent(options.id) : "topics", { method: "POST",
      data: { space, title: title.value, sources: [...checked] } });
    toast("专题已保存");
    showRoute("topics", topic.id);
  });
}

function topicContent(item) {
  const review = item.review;
  const status = review?.automatic ? h("div", "subsection", h("p", "record-meta",
    { pending: "自动发现 · 待审核", confirmed: "已确认", dismissed: "已忽略" }[review.state],
    review.stale ? " · 证据有变化，现有版本已保留" : ""),
    ...Object.entries({ confirmed: "确认专题", dismissed: "忽略专题", pending: "恢复审核" })
      .filter(([state]) => state !== review.state).map(([state, label]) => button(label, async () => {
        await api(`topics/${encodeURIComponent(item.id)}/review`, { method: "PATCH",
          data: { space, state, updated_at: item.updated_at } });
        await render(true);
      }))) : null;
  const sources = new Map(item.sources.map(source => [source.number, source]));
  const lines = item.body.split("\n").filter(line => line.trim()).map(line => {
    if (/^#{1,4} /.test(line)) return h("h3", "", line.replace(/^#+ /, ""));
    const parts = line.split(/(\[\d+\])/g).map(part => {
      const number = /^\[(\d+)\]$/.exec(part);
      const source = number && sources.get(Number(number[1]));
      return source?.id ? anchor(part, itemHref(source)) : part;
    });
    return h("p", "prose", ...parts);
  });
  return h("section", "topic-content", status, ...lines, h("h3", "", "支持来源"), ...item.sources.map(source => h("div", "source-row",
    source.id ? anchor(`[${source.number}] ${source.title}`, itemHref(source)) : h("span", "", `[${source.number}] 来源已删除`),
    source.status === "changed" ? tag("已更新，待重新综合", "library") : null)));
}

async function contextPage() {
  const [ctx, activeSpace] = await Promise.all([request("context"), Promise.resolve(spaces.find(item => item.id === space))]);
  const briefing = input("briefing", ctx.briefing, { multiline: true });
  briefing.id = "working-briefing";
  const save = button("保存简报", async () => {
    await api("spaces/" + encodeURIComponent(space), { method: "PATCH", data: { briefing: briefing.value } });
    toast("启动简报已保存");
  }, "primary");
  const pinned = h("ul", "list", ...ctx.pinned.map(item => h("li", "",
    anchor(item.title, "#memories/" + encodeURIComponent(item.id), "record"))));
  const project = optionsList([["", "当前空间"], ...ctx.projects.map(path => [path, path])], "", "选择项目");
  const summary = h("div", "stack");
  function showSummary(items) {
    summary.replaceChildren(...(items.length ? items.map(item => h("div", "source-row",
      h("div", "", anchor(item.title, itemHref(item)), h("p", "prose", item.body),
        item.open_conflicts.length ? tag("待核对", "library") : null))) : [empty("后台处理当前空间的记忆后会更新。")]));
  }
  showSummary(ctx.space_summary);
  project.addEventListener("change", async () => {
    const selected = project.value;
    const data = selected ? await request("context", { project: selected }) : ctx;
    if (selected === project.value) showSummary(selected ? data.project_summary : data.space_summary);
  });
  return h("div", "", heading("启动简报", activeSpace?.name),
    h("div", "stack",
      h("section", "card", h("h2", "", "当前工作"),
        h("p", "prose", "Pi 和 Codex 开启新会话时会收到这份简报。"),
        field("目标、优先事项与偏好", briefing), save),
      h("section", "card", h("h2", "", "后台工作摘要"), project, summary),
      h("section", "card", h("h2", "", "置顶记忆"), ctx.pinned.length ? pinned : empty("在长期记忆的详情中置顶一条记录。"))));
}

function askPage() {
  const question = input("question", "", { multiline: true, required: true, placeholder: "我们为什么选择这个缓存策略？" });
  question.maxLength = 1000;
  const output = h("div", "subsection");
  output.setAttribute("aria-live", "polite");
  const submit = h("button", "primary", "提问");
  submit.type = "submit";
  const mode = retrievalMode("basic");
  const note = h("p", "description", retrievalNote({}, mode.value));
  mode.addEventListener("change", () => {
    note.textContent = retrievalNote({}, mode.value);
    output.replaceChildren();
  });
  const form = h("form", "card", field("向当前空间提问", question), field("检索模式", mode), note, submit, output);
  submit.disabled = !models.chat;
  if (!models.chat) output.append(h("p", "description", "在服务端配置问答模型后可用。"),
    anchor("查看模型接入方式", "#settings"));
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (!question.value.trim()) return;
    submit.disabled = mode.disabled = question.readOnly = true;
    output.replaceChildren(h("p", "description", "正在检索并整理来源…"));
    try {
      const result = await api("ask", { method: "POST", data: { space, question: question.value.trim(), mode: mode.value } });
      note.textContent = retrievalNote(result, mode.value);
      if (!result.sources.length) output.replaceChildren(empty("当前空间没有找到相关记录。"));
      else output.replaceChildren(h("p", "prose", result.answer), h("h3", "", "来源"),
        ...result.sources.map(source => h("div", "source-row",
          anchor("[" + source.number + "] " + source.title, itemHref(source)), tag(labels[source.collection], source.collection))));
    } catch (error) { output.replaceChildren(h("p", "error", error.message)); }
    finally { submit.disabled = mode.disabled = question.readOnly = false; }
  });
  return h("div", "", heading("知识问答", "用当前空间的记录回答问题，附上可点开的来源。"), form);
}

function transcriptEditor() {
  const type = optionsList([["pi", "Pi"], ["codex", "Codex"]], "pi", "对话来源");
  const file = h("input", "");
  file.type = "file";
  file.accept = ".jsonl";
  file.required = true;
  const info = h("p", "description");
  let approved = null;
  const preview = button("预览导入", async () => {
    const chosen = file.files[0];
    if (!chosen) { info.textContent = "请选择 JSONL 会话文件。"; return; }
    if (chosen.size > 28 * 1024 * 1024) { info.textContent = "大型会话请使用命令行导入器。"; return; }
    const source = type.value;
    const data = { content: await chosen.text(), source, space, revision: chosen.lastModified * 1000 };
    const response = await api("import-transcript", { method: "POST", data });
    approved = response.eligible ? { chosen, source, data } : null;
    info.textContent = "找到 " + response.count + " 条消息。" + (approved ? " 点击保存以导入。" : " 至少需要一问一答。");
  });
  openEditor("导入对话", [field("来源", type), field("会话文件", file), preview, info], async () => {
    if (!approved || approved.chosen !== file.files[0] || approved.source !== type.value) {
      throw new Error("请先预览当前选择的会话");
    }
    const result = await api("import-transcript", { method: "POST", data: { ...approved.data, apply: true } });
    if (result.reason === "revision conflict") {
      throw new Error("库中已有相同版本，但内容不同。请导入修改时间更新的会话文件。");
    }
    toast(result.saved ? "会话已导入" : "库中已有相同或更新的会话");
    showRoute("threads", result.id || "");
  });
}

async function settings() {
  const stats = await request("stats");
  const file = h("input", "");
  file.type = "file";
  file.accept = ".json,application/json";
  const mode = optionsList([["merge", "合并，保留现有记录"], ["strict", "完整恢复（建议用于新库）"]], "merge", "恢复方式");
  const restore = button("恢复备份", async () => {
    const chosen = file.files[0];
    if (!chosen) { toast("请先选择备份文件"); return; }
    if (!confirm("把此备份导入当前本机库？")) return;
    const data = JSON.parse(await chosen.text());
    const result = await api("restore?mode=" + encodeURIComponent(mode.value), { method: "POST", data });
    await refreshSpaces();
    toast("已恢复 " + result.entries + " 条记录，跳过 " + result.skipped_entries + " 条");
    await render();
  });
  const download = button("导出备份", async () => {
    const data = await api("export");
    const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
    const link = anchor("导出备份", url);
    link.download = "memory-ledger-backup.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  return h("div", "", heading("连接与备份", "管理本机连接、空间和数据迁移。"),
    h("div", "stack",
      h("section", "card", h("div", "panel-head", h("h2", "", "Agent 接入")), sourceRows(stats),
        h("p", "prose", "在项目目录用独立扩展启动 Pi："), h("pre", "command", "pi -e ./connectors/pi.ts"),
        h("p", "prose", "生成 Codex hooks，并按输出添加 MCP。运行后在 Codex 的 /hooks 里审核这些 hook。"),
        h("pre", "command", "python3 -m ledger codex-hooks"),
        h("p", "prose", "已有的 Pi 和 Codex JSONL 会话可以先预览，再用 --apply 导入。"),
        h("pre", "command", "python3 -m ledger import-history pi --limit 20\npython3 -m ledger import-history codex --limit 20")),
      h("section", "card", h("div", "panel-head", h("h2", "", "工作空间"), button("＋ 新空间", () => spaceEditor())),
        ...spaces.map(item => h("div", "source-row", h("span", "", item.name + " · " + item.id),
          button("编辑", () => spaceEditor(item), "ghost")))),
      h("section", "card", h("div", "panel-head", h("h2", "", "导入与导出"), h("div", "actions", button("导入对话", transcriptEditor), download)),
        field("选择 Memory Ledger JSON 备份", file), field("恢复方式", mode), restore),
      h("section", "card", h("h2", "", "模型连接"),
        h("p", "prose", "检索模式 " + (models.semantic ? "关键词、图关系与向量" : "关键词与图关系") + " · 知识问答 " + (models.chat ? "已配置" : "待配置")),
        h("p", "prose", "聊天模型 " + (models.chat_model || "未配置") + " · 嵌入模型 " + (models.embedding_model || "未配置")),
        h("p", "prose", "自动提炼 " + (models.auto_distill ? "已启用" : "关闭") + " · 自动知识分析 " + (models.auto_knowledge ? "已启用" : "关闭") + " · 自动专题 " + (models.auto_crystal ? "已启用" : "关闭")),
        h("p", "description", "配置聊天模型后，可用 LEDGER_AUTO_DISTILL=1 后台提炼对话，用 LEDGER_AUTO_KNOWLEDGE=1 分析实体关系和属性。"))));

}

function timePanel(first, entry = "", updateGraph = null) {
  const axis = optionsList([["event", "按发生时间"], ["recorded", "按录入时间"]], "event", "回看视角");
  const day = input("until", "");
  day.type = "date";
  day.setAttribute("aria-label", "截至日期");
  const term = input("timeline-query", "", { placeholder: "筛选事项、项目或值" });
  term.type = "search";
  term.setAttribute("aria-label", "筛选时间线");
  const note = h("p", "time-note");
  const body = h("div", "time-body");
  const count = h("small", "time-note");
  const pages = h("div", "actions");
  const reset = button("回到现在", () => { day.value = ""; return load(); }, "ghost");
  let selectedFact = "";
  let sequence = 0;
  const owner = space;
  const root = h("section", entry ? "timeline subsection" : "timeline card",
    h("div", "panel-head", h(entry ? "h3" : "h2", "", "记忆时间线"), count),
    h("div", "time-filter", entry ? null : term, axis, day, reset), note, body, pages);

  function draw(data, offset) {
    const past = Boolean(day.value);
    if (updateGraph) updateGraph(data.graph);
    reset.hidden = !past;
    count.textContent = data.total + " 项事实";
    note.textContent = axis.value === "recorded"
      ? "按录入先后查看。回看仅含当日已保存且此后未编辑的记录和当时已有时间戳的判断。"
      : "按发生时间查看，未填写时依次参考原消息和录入时间。补录和后来的判断也会计入。";
    if (past) note.textContent += " 截至所选日期当天结束（本地时间）。";
    pages.replaceChildren();
    if (data.total > 12) {
      pages.append(h("span", "time-note", (offset + 1) + "–" + (offset + data.items.length) + " / " + data.total));
      if (offset) pages.append(button("上一组", () => load(offset - 12), "ghost"));
      if (offset + 12 < data.total) pages.append(button("下一组", () => load(offset + 12), "ghost"));
    }
    if (!data.items.length) {
      body.replaceChildren(empty(past || term.value ? "这个范围内没有可回看的事实。" : "在长期记忆中记录事项，例如“评审会的时间是周四。”"));
      return;
    }
    const picker = h("div", "time-picker");
    const focus = h("div", "time-focus");
    const name = g => [g.entity, g.property].join(" · ");
    const scope = g => [g.project, g.scope].filter(Boolean).join(" · ");
    const choose = group => {
      selectedFact = group.id;
      for (const pick of picker.children) pick.setAttribute("aria-pressed", String(pick.dataset.id === group.id));
      const state = group.disputed ? "待核对" : group.values.length > 1 ? "分别适用" : past ? "截至当日" : "当前结论";
      const cap = h("div", group.disputed ? "time-cap uncertain" : "time-cap",
        h("div", "record-meta", tag(state, group.disputed ? "library" : "memories"), name(group)),
        h("strong", "", group.values.join(" / ")), scope(group) ? h("small", "", scope(group)) : null);
      const list = h("ol", "time-steps");
      let previous;
      for (const event of group.events) {
        const before = previous?.run === event.run_id && previous.origin;
        const origin = event.origin || event.id;
        const label = { historical: "已替代", disputed: "待核对", current: "现行" }[event.status];
        const basis = { event_time: "发生", evidence_time: "原消息", created_at: "发生时间未填", unknown: "时间未知" }[event.basis];
        const when = event.basis === "created_at" || event.basis === "unknown" ? basis : basis + " " + timestamp(event.event_time);
        const recorded = "录入 " + timestamp(event.recorded_at);
        const links = h("div", "time-links", anchor(event.title, itemHref(event)));
        if (event.origin && event.origin_message) links.append(anchor("原文 ↗",
          itemHref({ collection: "threads", id: event.origin, message_id: event.origin_message })));
        const line = h("li", "time-step " + event.status,
          h("div", "time-point", h("strong", "", event.value), tag(label, event.status === "disputed" ? "library" :
            event.status === "current" ? "memories" : "tag"),
            before && before !== origin ? tag("再次确认", "entity") : null),
          h("div", "time-stamps", ...((axis.value === "event" ? [when, recorded] : [recorded, when])
            .map(text => h("span", "", text)))), links);
        if (event.quote) line.append(h("details", "time-quote", h("summary", "", "证据摘录"), h("p", "", event.quote)));
        list.append(line);
        previous = { run: event.run_id, origin };
      }
      const trail = h("details", "time-trail", h("summary", "", "变更经过 · " + group.events.length + " 条记录"), list);
      trail.open = !entry || group.events.length < 4;
      focus.replaceChildren(cap, trail);
      if (!past && group.conflicts.length) {
        const revise = h("div", "time-revise");
        const toggle = button(group.disputed ? "核对分歧" : "修正判断", () => {
          revise.hidden = !revise.hidden;
          toggle.setAttribute("aria-expanded", String(!revise.hidden));
          if (!revise.childElementCount) revise.append(...group.conflicts.map(conflictPanel));
        });
        revise.hidden = true;
        toggle.setAttribute("aria-expanded", "false");
        focus.append(toggle, revise);
      }
    };
    for (const group of data.items) {
      const pick = button("", () => choose(group), "time-pick");
      pick.dataset.id = group.id;
      pick.append(h("strong", "", name(group)), h("small", "", (group.disputed ? "待核对 · " : "") + group.values.join(" / ")),
        scope(group) ? h("small", "", scope(group)) : null);
      picker.append(pick);
    }
    body.replaceChildren(...(data.items.length > 1 ? [picker, focus] : [focus]));
    choose(data.items.find(group => group.id === selectedFact) || data.items[0]);
  }

  async function load(offset = 0) {
    const seq = ++sequence;
    const until = day.value ? new Date(day.value + "T23:59:59.999").toISOString().replace(".999Z", ".999999Z") : "";
    body.setAttribute("aria-busy", "true");
    try {
      const data = await request("timeline", { space: owner, entry, axis: axis.value, q: term.value, until, offset });
      if (seq === sequence && owner === space) draw(data, offset);
    } catch (error) {
      if (seq === sequence) {
        body.replaceChildren(h("p", "error", error.message));
        pages.replaceChildren();
      }
    } finally {
      if (seq === sequence) body.removeAttribute("aria-busy");
    }
  }
  for (const field of [day, axis]) field.addEventListener("change", () => load());
  let debounce;
  term.addEventListener("input", () => {
    clearTimeout(debounce);
    debounce = setTimeout(() => load(), 200);
  });
  draw(first, 0);
  return root;
}

async function graph() {
  const [data, knowledge, drafts, timeline] = await Promise.all([
    request("graph"), request("knowledge"), request("knowledge/drafts"), request("timeline")]);
  const virtual = new Map(knowledge.entities.slice(0, 28).map(entity => [entity.key, {
    id: "entity:" + entity.key, title: entity.name, collection: "entity",
  }]));
  const visible = new Set(data.nodes.map(node => node.id));
  for (const entity of knowledge.entities.slice(0, 28)) {
    const node = virtual.get(entity.key);
    data.nodes.push(node);
    for (const memory of entity.memories) {
      if (visible.has(memory.id)) data.edges.push({ a: node.id, b: memory.id, relation: "提及" });
    }
  }
  for (const edge of knowledge.relations) {
    if (virtual.has(edge.subject_key) && virtual.has(edge.object_key)) {
      data.edges.push({ a: virtual.get(edge.subject_key).id, b: virtual.get(edge.object_key).id, relation: edge.relation });
    }
  }
  for (const edge of knowledge.evolution) {
    if (visible.has(edge.from.id) && visible.has(edge.to.id))
      data.edges.push({ a: edge.from.id, b: edge.to.id, relation: evolutionLabels[edge.type] });
  }
  const panel = h("section", "card graph-layout");
  const title = heading("知识图谱", "当前空间");
  function drawGraph(filtered) {
    const graphData = filtered || data;
    const { nodes, edges } = graphData;
    const caption = (filtered ? "筛选结果 · " : "") + nodes.length + " 个节点 · " + edges.length + " 条关联";
    title.querySelector(".description").textContent = caption;
    graphObserver?.disconnect();
    if (!nodes.length) {
      panel.replaceChildren(empty(filtered ? "没有符合条件的记忆。" : "新增带来源或标签的记录后，关联会显示在这里。"));
      return;
    }
    const canvas = h("canvas", "graph");
    canvas.setAttribute("role", "img");
    canvas.setAttribute("aria-label", "当前空间的知识图谱。图下方可用键盘打开记录。");
    const choices = optionsList([["", "打开一条图谱记录"], ...nodes.map(node => [node.id, node.title])], "", "打开一条图谱记录");
    choices.addEventListener("change", () => {
      const item = nodes.find(node => node.id === choices.value);
      if (item) openGraphNode(item);
    });
    panel.replaceChildren(filtered ? h("p", "time-note", "显示符合时间线筛选的记忆及演进关系，最多 80 条。") :
      h("div", "graph-legend", ...[...collections, "entity"].map(item => tag(labels[item], item))), canvas, choices);
    requestAnimationFrame(() => { if (canvas.isConnected) paintGraph(canvas, graphData); });
  }
  const relationships = h("section", "card", h("h2", "", "实体关系"));
  relationships.append(...(knowledge.relations.length ? knowledge.relations.map(edge => h("p", "relation",
    h("span", "", `${edge.subject} → ${edge.relation} → ${edge.object}`), anchor("查看证据", itemHref({ id: edge.entry, collection: "memories" })))) :
    [empty("在长期记忆中添加关系后，可从一个实体找到与它相连的记忆。") ]));
  const conflicts = h("section", "card", h("h2", "", "记忆分歧"));
  conflicts.append(...(knowledge.conflicts.length ? knowledge.conflicts.map(conflictPanel) : [empty("当前空间没有检测到分歧。") ]));
  const topics = h("section", "card", h("h2", "", "可综合的专题"));
  topics.append(...(knowledge.suggestions.length ? knowledge.suggestions.map(item => h("div", "source-row", h("strong", "", item.title),
    button(`综合 ${item.sources.length} 条证据`, () => topicEditor(item)))) : [empty("同一实体拥有三条独立记忆后，会出现在这里。") ]));
  const evolution = h("section", "card", h("h2", "", "知识演进"), ...(knowledge.evolution.length
    ? knowledge.evolution.map(evolutionRow) : [empty("有证据支持的变更、补充、印证和分歧会显示在这里。")]));
  const communities = knowledge.communities.length ? h("section", "card", h("h2", "", "实体群组"),
    ...knowledge.communities.map(group => h("div", "source-row", h("div", "actions",
      ...group.entities.map(entity => button(entity.name, () => openGraphNode({ title: entity.name, collection: "entity" }), "ghost"))),
      h("small", "", group.evidence_count + " 条关联记忆")))) : null;
  const suggestions = h("section", "card", h("h2", "", "后台审核"), ...(drafts.length
    ? drafts.map(draftPanel) : [empty("当前没有待整理的反复做法、规则或重复记录。")]));
  const current = h("div", "stack", communities, relationships, conflicts, evolution, topics, suggestions);
  const history = timePanel(timeline, "", filtered => {
    current.hidden = Boolean(filtered);
    drawGraph(filtered);
  });
  return h("div", "", title, h("div", "stack", history, panel, current));
}

const evolutionLabels = { replaces: "替代", enriches: "补充", confirms: "印证", challenges: "有分歧" };

function evolutionRow(edge) {
  return h("div", "source-row", anchor(edge.from.title, itemHref(edge.from)),
    tag(evolutionLabels[edge.type], "entity"), anchor(edge.to.title, itemHref(edge.to)));
}

function draftPanel(draft) {
  const kinds = { skill: "操作流程", rule: "常用规则", insight: "关联见解", duplicate_memory: "重复记忆",
    duplicate_label: "重复标签", memory_type: "记忆分类" };
  const states = { pending: "待处理", applied: "已采纳", dismissed: "已忽略" };
  const change = async (state, fields = {}) => {
    const result = await api("knowledge/drafts/" + draft.id, { method: "PATCH",
      data: { space, revision: draft.revision, state, ...fields } });
    if (result.result) showRoute("memories", result.result);
    else await render(true);
  };
  const accept = () => {
    if (!["rule", "skill", "insight"].includes(draft.kind)) return change("applied");
    const title = input("title", draft.title, { required: true });
    const body = input("body", draft.body, { required: true, multiline: true });
    return openEditor(kinds[draft.kind], [field("标题", title), field("内容", body)], () =>
      change("applied", { title: title.value, body: body.value }));
  };
  return h("details", "subsection", h("summary", "", draft.title + " · " + kinds[draft.kind] + " · " + states[draft.state]),
    h("p", "prose", draft.body), h("ul", "list", ...draft.sources.slice(0, 24).map(source =>
      h("li", "", anchor(source.title, itemHref(source))))),
    draft.state === "pending" ? h("div", "actions", button("采纳", accept), button("忽略", () => change("dismissed"))) : null,
    draft.state === "dismissed" ? button("恢复审核", () => change("pending")) : null);
}

function openGraphNode(node) {
  if (node.collection !== "entity") return showRoute("graph", node.id);
  query = node.title;
  searchInput.value = query;
  showRoute("search");
}

function conflictPanel(pair) {
  const statuses = [["open", "待核对"], ["newer_current", "采用较新记忆"], ["older_current", "保留较早记忆"],
    ["separate_contexts", "分别适用于不同情况"]];
  const resolution = optionsList(statuses, pair.resolution, "处理方式");
  const impact = h("p", "time-note");
  const payload = () => ({ space, resolution: resolution.value, revision: pair.revision });
  const save = async value => {
    await api("conflicts/" + pair.id, { method: "PATCH", data: { ...payload(), resolution: value } });
    toast("已保存分歧判断");
    await render(true);
  };
  let sequence = 0;
  resolution.addEventListener("change", async () => {
    const seq = ++sequence;
    impact.textContent = "正在预览…";
    try {
      const result = await api("conflicts/" + pair.id, { method: "PATCH", data: { ...payload(), preview: true } });
      if (seq === sequence) impact.textContent = "保存后" + (result.disputed ? "仍需核对" : "采用") + " · " + result.values.join(" / ");
    } catch (error) {
      if (seq === sequence) impact.textContent = error.message;
    }
  });
  return h("article", "knowledge-item", h("strong", "", `${pair.entity} · ${pair.property}`),
    pair.cycle ? h("p", "error", "旧判断形成循环，请重新核对。") : null,
    h("p", "record-meta", [...new Set([pair.project, pair.scope].filter(Boolean))].join(" · ")),
    ...[["较早", pair.older], ["较新", pair.newer]].map(([label, part]) => h("p", "prose",
      `${label}记录 · ${part.value} · `, anchor(part.title, itemHref(part)))),
    h("div", "actions", resolution, button("保存判断", () => save(resolution.value)),
      pair.resolution !== "open" || pair.cycle ? button("撤销判断", () => save("open"), "ghost") : null), impact);
}

function paintGraph(canvas, data) {
  graphObserver?.disconnect();
  const palette = { memories: "#087468", threads: "#536dac", library: "#b8792d", topics: "#7759a2", entity: "#365c72" };
  const points = new Map();
  let focus = null;
  let connected = new Set();
  function draw() {
    const width = canvas.clientWidth || 600;
    const height = canvas.clientHeight || 410;
    const ratio = window.devicePixelRatio || 1;
    canvas.width = width * ratio;
    canvas.height = height * ratio;
    const ctx = canvas.getContext("2d");
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    points.clear();
    const columns = Math.max(2, Math.min(10, Math.floor(width / 70), Math.ceil(Math.sqrt(data.nodes.length * width / height))));
    const countRows = Math.ceil(data.nodes.length / columns);
    const fieldX = (width - 46) / Math.max(columns, 1);
    const fieldY = (height - 32) / Math.max(countRows, 1);
    for (const [index, node] of data.nodes.entries()) {
      const col = index % columns;
      const row = Math.floor(index / columns);
      const radius = data.nodes.length > 35 ? 7 : 10;
      const x = 23 + fieldX * (col + .5) + Math.sin(index * 17) * fieldX * .12;
      const y = 16 + fieldY * (row + .5) + Math.sin(index * 23) * fieldY * .12;
      points.set(node.id, { ...node, x, y, radius });
    }
    for (const edge of data.edges) {
      const a = points.get(edge.a), b = points.get(edge.b);
      if (!a || !b) continue;
      const highlighted = !focus || focus === a.id || focus === b.id;
      ctx.strokeStyle = highlighted ? "#9db0bf" : "#dfe7ed";
      ctx.beginPath();
      ctx.moveTo(a.x, a.y);
      ctx.lineTo(b.x, b.y);
      ctx.stroke();
    }
    for (const point of points.values()) {
      ctx.fillStyle = !focus || point.id === focus || connected.has(point.id) ? palette[point.collection] : "#b7c3cf";
      ctx.beginPath();
      ctx.arc(point.x, point.y, point.radius, 0, 2 * Math.PI);
      ctx.fill();
      if (data.nodes.length < 18 || point.id === focus) {
        ctx.fillStyle = "#243a4b";
        ctx.textAlign = "center";
        ctx.font = "12px system-ui";
        ctx.fillText(point.title.slice(0, focus === point.id ? 28 : 12), point.x, point.y + 25, Math.min(fieldX, 150));
      }
    }
  }
  function pointAt(event) {
    const rect = canvas.getBoundingClientRect();
    return [...points.values()].find(node => Math.hypot(event.clientX - rect.left - node.x, event.clientY - rect.top - node.y) < node.radius + 6);
  }
  canvas.addEventListener("pointermove", event => {
    const point = pointAt(event);
    if ((point?.id || null) === focus) return;
    focus = point?.id || null;
    canvas.title = point?.title || "";
    connected = new Set(data.edges.filter(edge => edge.a === focus || edge.b === focus)
      .map(edge => edge.a === focus ? edge.b : edge.a));
    draw();
  });
  canvas.addEventListener("pointerleave", () => { focus = null; draw(); });
  canvas.addEventListener("click", event => { const point = pointAt(event); if (point) openGraphNode(point); });
  graphObserver = new ResizeObserver(draw);
  graphObserver.observe(canvas);
  draw();
}

function linkEditor(item) {
  const search = input("query", "", { placeholder: "输入关键词" });
  const results = optionsList([["", "选择一条记录"]], "", "关联对象");
  const relationship = input("relationship", "related", { required: true });
  let version = 0;
  search.addEventListener("input", async () => {
    const index = ++version;
    try {
      const result = await request("search", { q: search.value, limit: 12 });
      if (index !== version) return;
      results.replaceChildren(new Option("选择一条记录", ""), ...result.items.filter(hit => hit.id !== item.id)
        .map(hit => new Option(hit.title, hit.id)));
    } catch (error) { document.querySelector("#form-error").textContent = error.message; }
  });
  openEditor("添加关联", [field("搜索当前空间", search), field("关联对象", results), field("关系", relationship)], async () => {
    if (!results.value) throw new Error("请先选择一条记录");
    await api("links", { method: "POST", data: { a: item.id, b: results.value, relation: relationship.value } });
    await render(true);
  });
  search.dispatchEvent(new Event("input"));
}

const sourceStatus = {
  changed: "文件已变更，请核对后重新关联。", missing: "找不到文件，请检查原文件位置。",
  denied: "当前未授权，无法读取。", memory_changed: "记忆已修改，请重新核对来源。",
  reader_missing: "请为本机服务安装 PDF 和表格读取依赖。",
  invalid_range: "内容为空或过长，请缩小范围。", busy: "读取繁忙，请稍后重试。",
  unavailable: "无法读取。请检查文件格式、大小和引用范围。",
};

function fileSources(item) {
  const base = "entries/" + encodeURIComponent(item.id) + "/references";
  const params = new URLSearchParams({ space: item.space });
  const manage = (method, data) => api(base + "?" + params, { method, data });
  const panel = h("section", "subsection file-sources");
  const form = h("div", "");
  const add = button("关联文件", async () => {
    if (form.childElementCount) {
      form.replaceChildren();
      add.textContent = "关联文件";
      return;
    }
    const { files, memory_hash } = await manage("GET");
    if (memory_hash !== item.reference_version) {
      await showDetail(item.id);
      return toast("记忆已更新，请核对后再关联。");
    }
    add.textContent = "取消";
    if (!files.length) {
      form.append(h("p", "description", "此空间没有可用文件，请检查本机服务的文件清单。"));
      return;
    }
    const select = h("select", "", ...files.map(file => h("option", "", file.path)));
    const field = (name, input) => h("label", "field", name, input);
    const start = h("input"), end = h("input"), sheet = h("input");
    for (const number of [start, end]) {
      number.type = "number";
      number.min = "1";
      number.value = "1";
    }
    const range = h("div", "citation-range");
    const preview = h("div", "");
    let revision = 0;
    const clear = () => { revision++; preview.replaceChildren(); };
    const layout = () => {
      clear();
      const kind = files[select.selectedIndex].kind;
      range.replaceChildren(kind === "page" ? field("页码", start) : field("起始行", start));
      if (kind !== "page") range.append(field("结束行", end));
      if (kind === "rows") range.prepend(field("工作表名（A–Z 列）", sheet));
    };
    select.onchange = layout;
    for (const input of [start, end, sheet]) input.oninput = clear;
    layout();
    const check = button("预览片段", async () => {
      clear();
      const run = revision;
      const { file_key, kind } = files[select.selectedIndex];
      const draft = { memory_hash, file_key, start: Number(start.value),
        end: Number(kind === "page" ? start.value : end.value), sheet: kind === "rows" ? sheet.value : "" };
      const result = await manage("POST", draft);
      if (run !== revision) return;
      if (result.status !== "available") return preview.replaceChildren(h("p", "error", sourceStatus[result.status]));
      const save = button("确认关联", async () => {
        const saved = await manage("POST", { ...draft, digest: result.digest });
        if (saved.status !== "linked") return preview.replaceChildren(h("p", "error", sourceStatus[saved.status]));
        if (panel.isConnected) await showDetail(item.id);
      }, "primary");
      preview.replaceChildren(h("blockquote", "prose", result.text),
        h("p", "description", (result.next_offset ? "仅预览前 4000 字。 " : "") +
          "关联后，本机库的客户端可读取整个选定范围。模型可能收到这段内容。"), save);
    });
    form.replaceChildren(h("div", "citation", field("选择已授权的本机文件", select), range, check, preview));
  }, "ghost");
  panel.append(h("div", "panel-head", h("h3", "", "关联资料 · " + item.file_references.length), add),
    h("p", "description", "按需读取本机原文，每次打开都核对文件版本。"), form);
  for (const ref of item.file_references) {
    const span = ref.start === ref.end ? ref.start : ref.start + "–" + ref.end;
    const location = ref.kind === "page" ? "第 " + span + " 页" :
      (ref.sheet ? ref.sheet + " · A–Z 列 · " : "") + "第 " + span + " 行";
    const info = h("div", "record-meta", ref.path ? location + " · 版本 " + ref.version : "");
    const body = h("div", "");
    const controls = h("div", "actions");
    const remove = button("解除关联", async () => {
      if (!confirm("解除关联？原文件将保留。")) return;
      await manage("DELETE", { id: ref.id });
      if (panel.isConnected) await showDetail(item.id);
    }, "ghost");
    const read = async offset => {
      if (!offset) body.replaceChildren();
      controls.replaceChildren(h("span", "record-meta", "正在核对文件版本…"));
      try {
        const result = await api(base + "/" + encodeURIComponent(ref.id) + "?" + params + "&offset=" + offset);
        controls.replaceChildren();
        if (result.status !== "available") {
          body.replaceChildren(h("p", "error", sourceStatus[result.status]));
        } else {
          if (!offset) body.append(h("div", "record-meta", tag("已核对版本")));
          body.append(h("blockquote", "prose", result.text));
          if (result.next_offset) controls.append(button("继续读取", () => read(result.next_offset)));
          controls.append(button("收起", () => { body.replaceChildren(); controls.replaceChildren(open, remove); }));
        }
      } catch (error) {
        controls.replaceChildren();
        body.replaceChildren(h("p", "error", error.message));
      }
      if (!controls.childElementCount) controls.append(open);
      controls.append(remove);
    };
    const open = button("查看片段", () => read(0));
    if (ref.status === "unchecked") controls.append(open);
    else body.append(h("p", "error", sourceStatus[ref.status]));
    controls.append(remove);
    panel.append(h("article", "citation", h("strong", "", ref.path || "未授权资料"), info, body, controls));
  }
  return panel;
}

async function showDetail(id, messageId = "") {
  const run = ++detailGeneration;
  if (!id) {
    detail.hidden = true;
    workspace.classList.remove("split");
    return;
  }
  detail.hidden = false;
  workspace.classList.add("split");
  const close = button("×", () => showRoute(view), "ghost");
  close.setAttribute("aria-label", "关闭详情");
  detail.replaceChildren(h("div", "panel-head", h("h2", "", "加载详情"), close));
  try {
    const item = await request("entries/" + encodeURIComponent(id));
    if (run !== detailGeneration) return;
    if (item.space !== space) throw new Error("这条记录属于其他工作空间");
    const details = h("div", "", h("div", "panel-head", h("h2", "", item.title), close),
      h("div", "record-meta", tag(labels[item.kind] || labels[item.source] || item.source || labels[item.collection], item.collection),
        timestamp(item.updated_at), ...item.tags.map(text => tag(text))));
    const actions = h("div", "actions",
      button("编辑", () => entryEditor(item)),
      button("关联", () => linkEditor(item)));
    if (item.collection === "memories") {
      actions.append(button(item.pinned ? "取消置顶" : "置顶", async () => {
        await api("entries/" + encodeURIComponent(id), { method: "PATCH", data: { pinned: !item.pinned } });
        await render(true);
      }));
      actions.append(button("实体与关系", () => knowledgeEditor(item)));
      if (models.chat) actions.append(button("分析知识", async () => {
        await api("entries/" + encodeURIComponent(id) + "/analyze", { method: "POST", data: {} });
        toast("分析已保存");
        await knowledgeEditor(item);
      }));
    }
    if (item.collection === "topics") actions.append(button("重新综合", () => topicEditor({
      ...item, sources: item.review?.proposed?.length ? item.review.proposed : item.sources,
    })));
    if (item.collection === "threads") {
      const source = { id: item.id, title: item.title };
      actions.append(button("提炼记忆", () => entryEditor({ kind: "insight", title: item.title }, source)));
      if (models.chat) actions.append(button("生成记忆草稿", async () => {
        const draft = await api("distill/" + encodeURIComponent(item.id), { method: "POST", data: {} });
        entryEditor({ kind: "insight", title: item.title, body: draft.body }, source);
      }));
    }
    actions.append(button("删除", async () => {
      if (!confirm("删除《" + item.title + "》？")) return;
      await api("entries/" + encodeURIComponent(item.id), { method: "DELETE" });
      showRoute(view);
      toast("记录已删除");
    }, "ghost danger"));
    details.append(actions);
    if (item.collection === "memories") {
      const timeline = await request("timeline", { entry: id });
      if (run !== detailGeneration) return;
      if (timeline.total) details.append(timePanel(timeline, id));
      else details.append(h("div", "time-stamps", item.event_time ? "发生 " + timestamp(item.event_time) : null,
        "录入 " + timestamp(item.created_at)));
    }
    if (item.project) details.append(h("p", "record-meta clip", item.project));
    if (item.origin) details.append(h("p", "record-meta",
      anchor("查看来源", itemHref({ ...(item.origin_record || { collection: "threads", id: item.origin }),
        message_id: item.origin_message })), item.origin_role ? (item.origin_role === "user" ? " · 用户原文" : " · Agent 原文")
          : item.origin_message ? " · 已指定原始消息" : ""));
    if (item.origin_quote) details.append(h("blockquote", "prose", item.origin_quote));
    if (item.messages) {
      if (item.summaries?.length) details.append(h("section", "subsection", h("h3", "", "阶段摘要"),
        ...item.summaries.map(stage => h("ul", "list", ...stage.map(point => h("li", "source-row",
          h("div", "", h("p", "prose", point.text), anchor("查看原始消息", itemHref({ ...item, message_id: point.message_id })))))))));
      const list = h("div", "");
      const pagination = h("div", "actions");
      const selectPage = offset => {
        detailOffset = offset;
        const portion = item.messages.slice(offset, offset + 30);
        list.replaceChildren(...portion.map(message => h("article", "message " + message.role + (message.id === messageId ? " cited" : ""),
          h("header", "", h("strong", "", message.role === "user" ? "用户" : labels[item.source] || item.source),
            timestamp(message.time),
            button("提炼", () => entryEditor({ kind: "insight", title: item.title, body: message.text.slice(0, 400000) },
              { id: item.id, title: item.title, messageId: message.id }), "ghost")),
          h("p", "prose", message.text))));
        pagination.replaceChildren(h("span", "record-meta", (offset + 1) + "–" + (offset + portion.length) + " / " + item.messages.length),
          ...[offset > 0 ? button("上一页", () => selectPage(Math.max(0, offset - 30))) : null,
            offset + 30 < item.messages.length ? button("下一页", () => selectPage(offset + 30)) : null].filter(Boolean));
      };
      const cited = messageId ? item.messages.findIndex(message => message.id === messageId) : -1;
      selectPage(cited >= 0 ? Math.floor(cited / 30) * 30 :
        Math.min(detailOffset, Math.floor(Math.max(0, item.messages.length - 1) / 30) * 30));
      details.append(list, pagination);
    } else if (item.collection === "topics") details.append(topicContent(item));
    else details.append(h("p", "prose", item.body));
    if (item.file_references) details.append(fileSources(item));
    if (item.evolution?.length) {
      details.append(h("section", "subsection", h("h3", "", "知识演进"), ...item.evolution.map(evolutionRow)));
    }
    if (item.evidence_status) {
      const status = item.evidence_status;
      details.append(h("div", "record-meta", tag(`${status.source_count} 条独立支持来源${item.file_references?.length ? "（不含关联资料）" : ""}`),
        timestamp(status.evidence_time), status.superseded ? tag("含已被替代的内容", "library") : null,
        status.disputed ? tag("存在待核对分歧", "library") : null));
    }
    if (item.links.length) {
      details.append(h("section", "subsection", h("h3", "", "已建立的关联"), ...item.links.map(link =>
        h("div", "relation", anchor(link.title, itemHref(link)), tag(link.relation), button("移除", async () => {
          await api("links", { method: "DELETE", data: { a: item.id, b: link.id } });
          await render(true);
        }, "ghost")))));
    }
    if (item.collection === "memories" || item.collection === "topics") {
      const versionsSection = h("section", "subsection", h("h3", "", "版本记录"));
      const versionsList = h("div", "");
      versionsSection.append(button("查看版本", async () => {
        const versions = await api("entries/" + encodeURIComponent(id) + "/versions");
        versionsList.replaceChildren(...(versions.length ? versions.map(version => {
          const panel = h("details", "subsection");
          panel.append(h("summary", "", timestamp(version.change_time) + " · " + version.snapshot.title),
            h("p", "prose", version.snapshot.body));
          if (item.collection === "topics") {
            const sources = version.snapshot.sources || [];
            if (sources.length) panel.append(h("div", "actions", ...sources.map(source =>
              anchor(`来源 [${source.position + 1}]`, itemHref({ id: source.memory, collection: "memories" }))),
              button("恢复此版本及来源", async () => {
                await api(`topics/${encodeURIComponent(item.id)}/versions/${version.revision}`, { method: "POST", data: { space } });
                await render(true);
              })));
          } else {
            panel.append(button("采用这个版本的内容", () => entryEditor({ ...item, title: version.snapshot.title,
              body: version.snapshot.body, tags: version.snapshot.tags, kind: version.snapshot.kind })));
          }
          return panel;
        }) : [empty("这条记忆还没有历史版本。")]));
      }, "ghost"), versionsList);
      details.append(versionsSection);
    }
    detail.replaceChildren(details);
    if (messageId) detail.querySelector(".message.cited")?.scrollIntoView({ block: "nearest" });
  } catch (error) {
    if (run === detailGeneration) detail.replaceChildren(h("div", "panel-head", h("h2", "", error.message), close));
  }
}

async function render(keepSelection = false) {
  const run = ++generation;
  const [next, id = "", messageId = ""] = location.hash.slice(1).split("/");
  const normalized = labels[next] && ["overview", "search", "graph", "context", "ask", "settings", ...collections].includes(next) ? next : "overview";
  if (normalized !== view) filter = "";
  view = normalized;
  const currentId = decodeURIComponent(id);
  if (selected !== currentId) detailOffset = 0;
  selected = currentId;
  for (const link of document.querySelectorAll("[data-view]")) {
    link.classList.toggle("active", link.dataset.view === view);
    if (link.dataset.view === view) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  if (!keepSelection) graphObserver?.disconnect();
  if (!selected) showDetail("");
  try {
    const renderer = { overview, graph, context: contextPage, ask: askPage, settings }[view] || records;
    const page = await renderer();
    if (run !== generation) return;
    content.replaceChildren(page);
    if (selected) await showDetail(selected, decodeURIComponent(messageId));
  } catch (error) {
    if (run === generation) content.replaceChildren(heading("服务暂不可用"), empty(error.message, button("重试", () => render())));
  }
}

document.querySelector("#edit-form").addEventListener("submit", async event => {
  event.preventDefault();
  const submit = event.submitter || event.currentTarget.querySelector("button[type=submit]");
  const error = document.querySelector("#form-error");
  error.textContent = "";
  submit.disabled = true;
  try {
    await editorSave();
    editor.close();
  } catch (failure) { error.textContent = failure.message; }
  finally { submit.disabled = false; }
});
for (const close of editor.querySelectorAll(".close")) close.addEventListener("click", () => editor.close());
document.querySelector("#create").addEventListener("click", () => entryEditor());
document.querySelector("#search-form").addEventListener("submit", event => {
  event.preventDefault();
  query = searchInput.value.trim();
  showRoute("search");
});
spacePicker.addEventListener("change", () => {
  selectSpace(spacePicker.value);
  showRoute(view);
});
window.addEventListener("hashchange", () => render());
window.addEventListener("keydown", event => {
  if (editor.open || /INPUT|TEXTAREA|SELECT/.test(event.target.tagName)) return;
  if (event.key === "/") { event.preventDefault(); searchInput.focus(); }
  if (event.key === "Escape" && selected) showRoute(view);
});

try {
  const [health] = await Promise.all([api("health"), refreshSpaces()]);
  models = { ...health, ...health.models };
  document.querySelector("#server-status").textContent = "记忆服务在线";
  document.querySelector("#indicator").classList.add("ok");
  await render();
} catch (error) {
  document.querySelector("#server-status").textContent = "服务未连接";
  document.querySelector("#indicator").classList.add("fail");
  content.replaceChildren(heading("无法连接本机服务"), empty(error.message, button("重试", () => location.reload())));
}
