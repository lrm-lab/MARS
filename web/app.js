const content = document.querySelector("#content");
const workspace = document.querySelector("#workspace");
const detail = document.querySelector("#detail");
const spacePicker = document.querySelector("#space");
const editor = document.querySelector("#editor");
const fields = document.querySelector("#edit-fields");
const searchInput = document.querySelector("#search");
const pageSize = 40;
const access = document.querySelector('meta[name="ledger-session"]').content;

// Only the new personal entry opts into English. Translate UI copy at its
// source, never rendered text, record values, queries or server responses.
const english = Boolean(window.marsLocalPanel) && navigator.language.startsWith("en");
const t = (cn, en) => english ? en : cn;
const labels = {
  overview: t("总览", "Overview"), memories: t("长期记忆", "Memories"), topics: t("专题", "Topics"), entity: t("实体", "Entities"), threads: t("对话记录", "Conversations"), library: t("资料库", "Library"), graph: t("知识图谱", "Knowledge graph"),
  context: t("启动简报", "Session brief"), ask: t("知识问答", "Ask"), settings: t("连接与备份", "Connections & backup"), search: t("搜索", "Search"), pi: "Pi", codex: "Codex",
  decision: t("决策", "Decision"), procedure: t("流程", "Procedure"), preference: t("偏好", "Preference"), fact: t("事实", "Fact"), insight: t("见解", "Insight"),
};
if (english) {
  document.documentElement.lang = "en";
  document.title = "MARS · Personal";
  document.querySelector(".brand strong").textContent = "MARS · Personal";
  document.querySelector(".brand").setAttribute("aria-label", "MARS overview");
  document.querySelector(".space-picker span").textContent = "Workspace";
  spacePicker.setAttribute("aria-label", "Workspace");
  document.querySelector("nav").setAttribute("aria-label", "Main navigation");
  for (const link of document.querySelectorAll("nav [data-view]")) {
    link.lastChild.textContent = labels[link.dataset.view];
  }
  document.querySelector("#classic").textContent = "Back to classic";
  document.querySelector("#server-status").textContent = "Connecting…";
  searchInput.placeholder = "Search this space";
  searchInput.setAttribute("aria-label", "Search all records");
  document.querySelector("#create").textContent = "+ New memory";
  detail.setAttribute("aria-label", "Record details");
  editor.querySelector(".close.ghost").setAttribute("aria-label", "Cancel editing");
  editor.querySelector(".close.secondary").textContent = "Cancel";
  editor.querySelector("[type=submit]").textContent = "Save";
}
const kindIds = ["decision", "procedure", "preference", "fact", "insight"];
const collections = ["memories", "topics", "threads", "library"];
const dateFormat = new Intl.DateTimeFormat(english ? "en" : "zh-CN", { dateStyle: "medium", timeStyle: "short" });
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
  const choices = [["basic", t("基础模式", "Basic")], ["deep", t("深搜模式", "Deep search")], ["ces", t("互补深搜（实验）", "Complementary search (experimental)")]];
  if (includeKeyword && models.semantic) choices.push(["keyword", t("仅关键词与实体", "Keywords and entities only")]);
  const picker = optionsList(choices, current, t("检索模式", "Search mode"));
  picker.options[1].disabled = picker.options[2].disabled = !models.chat;
  return picker;
}

function retrievalNote(result, mode) {
  if (result.fallback) return t("深搜未能完成，已使用基础模式。", "Deep search failed. Showing basic results.");
  if (result.six_unavailable) return t("未能加载六路组件，已使用原深搜。请安装 requirements-deep6.txt 中的依赖。", "Six-way search is unavailable. Using deep search. Install the dependencies in requirements-deep6.txt.") +
    (result.check_unavailable ? t("额外核对未完成。", " Extra verification did not finish.") : "");
  if (result.check_unavailable) return t("额外核对未完成，以下为首次回答。", "Extra verification did not finish. Showing the initial answer.");
  if (result.semantic_unavailable) return t("语义模型暂不可用，已显示关键词和实体结果。", "The semantic model is unavailable. Showing keyword and entity matches.");
  if (!models.chat) return t("配置问答模型后可使用深搜。", "Configure a chat model to use deep search.");
  if (mode === "keyword") return t("仅使用关键词和实体，不调用语义模型。", "Search keywords and entities without calling the semantic model.");
  if (mode === "ces") {
    const notes = {
      no_context: t("末两条缺少对话信息，保留六路深搜初选。", "The last two results lack conversation context. Keeping the original selection."),
      insufficient: t("候选不足或模型未选满 10 条，跳过替换。", "Fewer than ten results were selected. No replacements made."),
      retained: t("没有符合条件的替换，保留六路深搜初选。", "No suitable replacement found. Keeping the original selection."),
      replaced: t("初选时替换了 1 条证据，保留原有命中词并补充新词。", "One result was replaced to cover more terms while retaining all previous matches."),
    };
    if (result.checked === "insufficient") return t("额外核对后证据不足，已使用基础回答。", "Too little evidence after verification. Showing the basic answer.");
    const vector = result.signal_counts ? result.signal_counts.vector : models.semantic;
    return (notes[result.selection] ||
      t("融合六路信号，将当前空间的候选片段发送给问答模型。选满 10 条后，最多替换 1 条来补充线索。", "Six signals rank excerpts from this space for the chat model. If it selects ten, one may be replaced to cover more clues.")) +
      (vector ? "" : t("当前没有向量结果，其余信号仍可用。", " No vector results. The other signals are still available."));
  }
  if (mode === "deep") return t("深搜会将当前空间内的候选片段发送给已配置的问答模型，选取最多 10 条。", "Deep search sends candidate excerpts from this space to your chat model to select up to ten results.");
  return t("基础模式沿用原检索。切换深搜会调用问答模型比较候选片段。", "Basic mode uses standard search. Deep search asks the chat model to compare excerpts.");
}

async function api(path, options = {}) {
  const owner = space;
  if (window.marsLocalPanel && options.data?.space !== undefined && options.data.space !== owner) {
    throw new Error(t("工作空间已变化，请重新打开。", "The space changed. Reopen this page."));
  }
  const settings = { headers: { "X-Ledger-Session": access } };
  if (options.method) settings.method = options.method;
  if (options.data) {
    settings.headers["Content-Type"] = "application/json";
    settings.body = JSON.stringify(options.data);
  }
  const reply = await fetch("/api/" + path, settings);
  if (window.marsLocalPanel && view==="overview" && [401,403,412].includes(reply.status)) {
    throw new Error(t("访问权限已变化，请重新加载。", "Access changed. Reload to verify."));
  }
  const payload = await reply.json();
  if (window.marsLocalPanel && space !== owner) throw new Error(t("工作空间已变化，请重新打开。", "The space changed. Reopen this page."));
  if (window.marsLocalPanel && view==="overview" && !reply.ok)
    throw new Error(t("本机总览加载失败，请重试。","Could not load the local overview. Try again."));
  if (!reply.ok) throw new Error(payload.error || t("请求失败", "Request failed"));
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
      item.pinned ? tag(t("置顶", "Pinned")) : null,
      item.topic_state ? tag({ pending: t("待审核", "Pending review"), confirmed: t("已确认", "Confirmed"), dismissed: t("已忽略", "Dismissed") }[item.topic_state], item.topic_state === "pending" ? "library" : "") : null,
      item.topic_source_count ? tag(t(`${item.topic_source_count} 条来源`, `Sources · ${item.topic_source_count}`)) : null,
      item.graph_match ? tag(item.graph_match.relation ? `${item.graph_match.via} · ${item.graph_match.relation} · ${item.graph_match.entity}` : t(`实体 ${item.graph_match.entity}`, `Entity · ${item.graph_match.entity}`), "entity") : null,
      item.facts?.some(f => f.status === "historical") ? tag(item.facts.every(f => f.status === "historical")
        ? t("历史记录", "History") : t("含历史值", "Includes past values")) : null,
      item.facts?.some(fact => fact.status === "disputed") ? tag(t("有待核对的值", "Needs review"), "library") : null,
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
  if (window.marsLocalPanel) rows.append(h("p", "description", t(
    "对话数只统计当前空间。最近活动涵盖本机库的所有空间，显示连接器上报或成功导入对话的最新时间。无法据此判断设备当前是否在线。",
    "Conversation counts are for this space. Last activity is the latest connector report or successful conversation import across all spaces in this local database. It does not show whether a device is online.")));
  const keys = [...new Set(["pi", "codex", ...stats.sources.map(item => item.source), ...stats.connectors.map(item => item.source)])];
  for (const key of keys) {
    const c = stats.connectors.find(item => item.source === key);
    const n = stats.sources.find(item => item.source === key)?.count || 0;
    if (window.marsLocalPanel) {
      const name = key === "pi" ? "Pi" : key === "codex" ? "Codex" : key;
      const count = n + t(" 条对话", " conversations");
      const seen = timestamp(c?.last_seen);
      const status = seen ? t("最近活动 · ", "Last activity · ") + seen :
        c ? t("最近活动时间未知", "Last activity time unknown") :
          t("暂无活动记录", "No activity recorded");
      const line = h("div", "source-row", h("strong", "", name), h("small", "", count));
      rows.append(h("div", "local-source", n ? anchor(line, overviewLink(key)) : line, h("small", "", status)));
      continue;
    }
    rows.append(h("div", "source-row", h("strong", "", labels[key] || key),
      h("small", "", c ? n + t(" 条对话 · ", " conversations · ") + timestamp(c.last_seen) : n ? n + t(" 条已导入对话", " imported conversations") : t("暂无活动记录", "No activity recorded"))));
  }
  return rows;
}

function overviewLink(source = "", offset = 0, pinned = false) {
  const params = new URLSearchParams();
  if (source) params.set("source", source);
  if (offset) params.set("offset", offset);
  if (pinned) params.set("order", "pinned");
  return "#overview" + (params.size ? "?" + params : "");
}

async function overview() {
  const local = Boolean(window.marsLocalPanel);
  const options = new URLSearchParams(local ? location.hash.split("?")[1] : "");
  const source = options.get("source") || "";
  const offset = Number(options.get("offset") || 0);
  const pinned = options.get("order") === "pinned";
  if ((source && !/^[a-z0-9][a-z0-9_-]{0,39}$/.test(source)) || !Number.isSafeInteger(offset) || offset<0 || offset%8) {
    return empty(t("总览链接无效", "Invalid overview link"), anchor(labels.overview, "#overview"));
  }
  const params = {limit:8};
  if (local) {
    params.offset = offset;
    if (!pinned) params.order = "recent";
    if (source) Object.assign(params, {collection:"threads", source});
  }
  const [stats, feed, ctx, directory] = await Promise.all([request("stats"), request("search", params), request("context"), api("spaces")]);
  if (local && (feed.items.some(item=>item.space!==space || !collections.includes(item.collection) ||
      (source && (item.collection!=="threads" || item.source!==source))) ||
      collections.some(key=>!Number.isSafeInteger(stats.counts[key]) || stats.counts[key]<0) ||
      stats.sources.reduce((sum,row)=>sum+row.count,0)!==stats.counts.threads)) {
    throw new Error(t("记录范围已变化，请重试。","Records changed. Try again."));
  }
  const metrics = h("div", "metrics");
  for (const collection of collections) {
    metrics.append(anchor(h("span", "", labels[collection]), "#" + collection, "metric"));
    metrics.lastChild.append(h("strong", "", stats.counts[collection].toLocaleString(english ? "en" : "zh-CN")));
  }
  const stream = h("section", "card", h("div", "panel-head", h("h2", "", source ?
    (source==="pi" ? "Pi" : source==="codex" ? "Codex" : source) + t(" · 对话", " · Conversations") : local && pinned ? t("全部记录", "All records") : t("近期记录", "Recent records")),
    button(t("刷新", "Refresh"), () => render(), "ghost")));
  if (local) {
    const count = source ? stats.sources.find(row=>row.source===source)?.count || 0 :
      collections.reduce((sum,key)=>sum+stats.counts[key],0);
    const sort = optionsList([["recent",t("最近更新","Recently updated")],["pinned",t("置顶优先","Pinned first")]],
      pinned ? "pinned" : "recent", t("排序","Sort"));
    sort.onchange = () => { location.hash = overviewLink(source,0,sort.value==="pinned"); };
    const range = feed.items.length ? (offset+1) + "–" + (offset+feed.items.length) + " / " + count : "";
    stream.append(h("div", "overview-controls", sort, source ? anchor(t("全部记录","All records"),"#overview") : null, h("small","",range)));
    if (offset && !feed.items.length) stream.append(empty(t("此页已变化","Page changed"),anchor(t("返回首页","First page"), overviewLink(source,0,pinned))));
    else if (feed.items.length !== Math.min(8,count-offset) || feed.next_offset !== (offset+8<count ? offset+8 : null)) {
      throw new Error(t("记录数量已变化，请重试。","Record count changed. Try again."));
    } else stream.append(feed.items.length ? itemList(feed.items) : empty(t("暂无记录。","No records yet.")));
    if (feed.items.length && (offset || feed.next_offset!==null)) stream.append(h("div","overview-controls",
      offset ? anchor(t("上一页","Previous"),overviewLink(source,offset-8,pinned)) : null,
      feed.next_offset!==null ? anchor(t("下一页","Next"),overviewLink(source,feed.next_offset,pinned)) : null));
  } else stream.append(feed.items.length ? itemList(feed.items) :
    empty(t("接入 Pi 或 Codex 后，会话会出现在这里。", "Connect Pi or Codex to see conversations here."), anchor(t("查看接入方式", "Connection guide"), "#settings")));
  const status = h("section", "card", h("div", "panel-head", h("h2", "", local ? t("对话来源与连接器","Conversation sources & connectors") : t("连接器", "Connectors")), anchor(t("管理", "Manage"), "#settings")),
    sourceRows(stats));
  const briefing = h("section", "card", h("div", "panel-head", h("h2", "", t("启动简报", "Session brief")), anchor(t("编辑", "Edit"), "#context")),
    ctx.briefing ? h("p", "prose clip", ctx.briefing.slice(0, 370)) : empty(t("为这个空间记录当前目标和偏好。", "Add your current goals and preferences for this space.")));
  const populated = directory.filter(item => item.id !== space && item.entry_count > 0);
  const otherSpaces = populated.length ? h("section", "card", h("h2", "", t("其他有记录的工作空间", "Other spaces with records")),
    ...populated.map(item => h("div", "source-row", anchor(item.name, spaceHref(item.id, "#overview")),
      h("small", "", t(`${item.entry_count} 条记录`, `Records · ${item.entry_count}`))))) : null;
  return h("div", "", heading(t("总览", "Overview"), spaces.find(item => item.id === space)?.name), metrics,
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
    memories: t("保存下来的决策、偏好和操作流程。", "Decisions, preferences and procedures you saved."),
    topics: t("综合多条独立记忆，可逐条回查来源。", "Combine independent memories and check each source."),
    threads: t("来自已接入工具和历史导入的会话。", "Conversations from connected tools and previous imports."),
    library: t("放在同一个索引里的文档和笔记。", "Search your documents and notes together."),
    search: query ? t("查询 « ", "Search for « ") + query + " »" : t("输入关键词检索当前空间。", "Enter keywords to search this space."),
  };
  const action = collection === "library" ? button(t("＋ 添加资料", "＋ Add document"), () => entryEditor({ collection }), "primary") :
    collection === "topics" ? button(t("＋ 综合专题", "＋ Create topic"), () => topicEditor(), "primary") : null;
  const controls = h("div", "controls");
  if (stats) {
    const sources = [...new Set(["pi", "codex", ...stats.sources.map(item => item.source)])];
    const source = optionsList([["", t("所有来源", "All sources")], ...sources.map(item => [item, labels[item] || item])], filter, t("筛选来源", "Filter by source"));
    source.addEventListener("change", () => { filter = source.value; render(); });
    controls.append(source);
  }
  if (view === "search") {
    const type = optionsList([["", t("全部类型", "All types")], ...collections.map(item => [item, labels[item]])], "", t("筛选记录类型", "Filter by record type"));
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
  const blank = empty(t("这里暂时没有匹配的记录。", "No matching records."));
  blank.hidden = Boolean(result.items.length);
  const status = h("small", "description", retrievalNote(result, params.mode));
  status.setAttribute("role", "status");
  if (view === "search") controls.append(status);
  let next = result.next_offset;
  let pageMode = result.fallback ? "basic" : params.mode;
  let pageRequest = 0;
  const more = button(t("加载更多", "Load more"), () => loadPage(next), "secondary more");
  more.hidden = next === null;
  async function loadPage(offset) {
    const token = ++pageRequest;
    status.textContent = ["deep", "ces"].includes(params.mode) ? t("正在比较候选片段…", "Comparing excerpts…") : t("正在检索…", "Searching…");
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
  const owner = space;
  editorSave = () => {
    if (space !== owner) throw new Error(t("工作空间已变化，请重新打开。", "The space changed. Reopen this page."));
    return save();
  };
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
  openEditor(current ? t("编辑空间", "Edit space") : t("创建空间", "Create space"), [current ? null : field(t("空间 ID", "Space ID"), id), field(t("名称", "Name"), name)].filter(Boolean),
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
  const tags = input("tags", item.tags?.join(", "), { placeholder: t("数据库, 发布", "database, release") });
  const kind = optionsList(kindIds.map(kind => [kind, labels[kind]]), item.kind || "fact", t("记忆类型", "Memory type"));
  const target = optionsList(spaces.map(item => [item.id, item.name]), item.space || space, t("归属空间", "Space"));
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
  const elements = [field(t("标题", "Title"), title)];
  if (collection === "library" && !item.id) {
    const file = h("input", "");
    file.type = "file";
    file.accept = ".md,.txt,.json,.csv,.tsv,.log,text/*";
    file.addEventListener("change", async () => {
      const chosen = file.files[0];
      if (!chosen) return;
      if (chosen.size > 1_600_000) { toast(t("文本文件过大", "The text file is too large.")); return; }
      body.value = await chosen.text();
      if (!title.value) title.value = chosen.name;
    });
    elements.push(field(t("导入文本文件（可选）", "Import a text file (optional)"), file));
  }
  if (collection !== "threads") elements.push(field(t("正文", "Body"), body));
  if (collection === "memories") elements.push(field(t("类型", "Type"), kind),
    field(t("发生时间（可选，使用本地时区）", "Event time (optional, local time)"), eventTime),
    h("p", "time-note", t("填写作出决定或发生变化的时间。留空时参考原消息时间，再参考录入时间。", "Enter when the decision or change happened. If blank, the original message time or the record creation time is used.")));
  elements.push(field(t("标签（逗号分隔）", "Tags (comma-separated)"), tags));
  if (item.id && !item.origin && collection !== "topics") elements.push(field(t("归属空间", "Space"), target));
  if (source) elements.push(h("p", "description", t("来源 · ", "Source · ") + source.title));
  if (collection === "memories") elements.push(h("label", "inline-field", pinned, t("置顶到启动简报", "Pin to session brief")));
  openEditor(item.id ? t("编辑记录", "Edit record") : collection === "library" ? t("添加资料", "Add document") : t("新建记忆", "New memory"), elements, async () => {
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
    if (item.id) Object.assign(data, expected(item));
    const saved = await api(item.id ? "entries/" + encodeURIComponent(item.id) : "entries", { method: item.id ? "PATCH" : "POST", data });
    toast(t("记录已保存", "Record saved"));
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
  const relationInput = input("relations", lines(current.relations, relationKeys), { multiline: true, placeholder: t("订单库 | 使用 | PostgreSQL", "Orders database | uses | PostgreSQL") });
  const claimInput = input("claims", lines(current.claims, claimKeys), { multiline: true, placeholder: t("Redis | TTL | 10 分钟 | 生产", "Redis | TTL | 10 minutes | Production") });
  function parse(value, keys) {
    return value.split("\n").map(line => line.trim()).filter(Boolean).map(line => {
      const columns = line.split("|");
      return Object.fromEntries(keys.map((key, index) => [key, (index === keys.length - 1 ? columns.slice(index).join("|") : columns[index] || "").trim()]));
    });
  }
  const observed = profile.inferred;
  const inference = observed.claims.length || observed.relations.length ? h("p", "description",
    t(`从正文识别到 ${observed.claims.length} 条属性和 ${observed.relations.length} 条关系。`, `Detected ${observed.claims.length} properties and ${observed.relations.length} relationships.`)) : null;
  openEditor(t("编辑实体与关系", "Edit entities and relationships"), [inference, field(t("实体名称 | 别名（逗号分隔）", "Entity name | aliases (comma-separated)"), entityInput),
    field(t("主体 | 关系 | 客体 | 引文（可选）", "Subject | relationship | object | quote (optional)"), relationInput), field(t("实体 | 属性 | 值 | 范围 | 引文（后两项可选）", "Entity | property | value | scope | quote (last two optional)"), claimInput)], async () => {
    const entities = parse(entityInput.value, ["name", "aliases"]).map(entry => ({
      ...entry, aliases: entry.aliases.split(/[,，]/).map(alias => alias.trim()).filter(Boolean),
    }));
    await api(path, { method: "PATCH", data: { entities, relations: parse(relationInput.value, relationKeys), claims: parse(claimInput.value, claimKeys) } });
    toast(t("知识关系已保存", "Entities and relationships saved"));
    await render(true);
  });
}

async function topicEditor(options = {}) {
  const title = input("title", options.title || "", { required: true });
  const filterInput = input("source-query", "", { placeholder: t("查找当前空间的长期记忆", "Find memories in this space") });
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
    count.textContent = t(`已选 ${checked.size} 条，至少选择 3 条独立记忆。`, `${checked.size} selected. Choose at least three independent memories.`);
    candidates.replaceChildren(...visible.map(item => {
      const check = h("input", "");
      check.type = "checkbox";
      check.checked = checked.has(item.id);
      check.addEventListener("change", () => {
        if (check.checked) checked.add(item.id);
        else checked.delete(item.id);
        count.textContent = t(`已选 ${checked.size} 条，至少选择 3 条独立记忆。`, `${checked.size} selected. Choose at least three independent memories.`);
      });
      return h("label", "inline-field", check, item.title, item.source ? tag(labels[item.source] || item.source) : null);
    }));
  }
  filterInput.addEventListener("input", () => listSources().catch(error => toast(error.message)));
  await listSources();
  openEditor(options.id ? t("重新综合专题", "Rebuild topic") : t("综合专题", "Create topic"), [field(t("专题标题", "Topic title"), title), field(t("查找记忆", "Find memories"), filterInput), count, candidates], async () => {
    const topic = await api(options.id ? "topics/" + encodeURIComponent(options.id) : "topics", { method: "POST",
      data: { space, title: title.value, sources: [...checked] } });
    toast(t("专题已保存", "Topic saved"));
    showRoute("topics", topic.id);
  });
}

function citedParagraph(text, sources) {
  const parts = text.split(/(\[\d+\])/g).map(part => {
    const number = /^\[(\d+)\]$/.exec(part);
    const source = number && sources.get(Number(number[1]));
    return source?.id ? anchor(part, itemHref(source)) : part;
  });
  return h("p", "prose", ...parts);
}

function topicContent(item) {
  const review = item.review;
  const status = review?.automatic ? h("div", "subsection", h("p", "record-meta",
    { pending: t("自动发现 · 待审核", "Automatically suggested · Pending review"), confirmed: t("已确认", "Confirmed"), dismissed: t("已忽略", "Dismissed") }[review.state],
    review.stale ? t(" · 证据有变化，现有版本已保留", " · Evidence changed. Current version retained.") : ""),
    ...Object.entries({ confirmed: t("确认专题", "Confirm topic"), dismissed: t("忽略专题", "Dismiss topic"), pending: t("恢复审核", "Reopen review") })
      .filter(([state]) => state !== review.state).map(([state, label]) => button(label, async () => {
        await api(`topics/${encodeURIComponent(item.id)}/review`, { method: "PATCH",
          data: { space, state, updated_at: item.updated_at } });
        await render(true);
      }))) : null;
  const sources = new Map(item.sources.map(source => [source.number, source]));
  const lines = item.body.split("\n").filter(line => line.trim()).map(line => {
    if (/^#{1,4} /.test(line)) return h("h3", "", line.replace(/^#+ /, ""));
    return citedParagraph(line, sources);
  });
  return h("section", "topic-content", status, ...lines, h("h3", "", t("支持来源", "Supporting sources")), ...item.sources.map(source => h("div", "source-row",
    source.id ? anchor(`[${source.number}] ${source.title}`, itemHref(source)) : h("span", "", t(`[${source.number}] 来源已删除`, `[${source.number}] Source deleted`)),
    source.status === "changed" ? tag(t("已更新，待重新综合", "Updated · Rebuild needed"), "library") : null)));
}

async function contextPage() {
  const [ctx, activeSpace] = await Promise.all([request("context"), Promise.resolve(spaces.find(item => item.id === space))]);
  const briefing = input("briefing", ctx.briefing, { multiline: true });
  briefing.id = "working-briefing";
  const save = button(t("保存简报", "Save brief"), async () => {
    await api("spaces/" + encodeURIComponent(space), { method: "PATCH", data: { briefing: briefing.value } });
    toast(t("启动简报已保存", "Session brief saved"));
  }, "primary");
  const pinned = h("ul", "list", ...ctx.pinned.map(item => h("li", "",
    anchor(item.title, "#memories/" + encodeURIComponent(item.id), "record"))));
  const project = optionsList([["", t("当前空间", "Current space")], ...ctx.projects.map(path => [path, path])], "", t("选择项目", "Select project"));
  const summary = h("div", "stack");
  function showSummary(items) {
    summary.replaceChildren(...(items.length ? items.map(item => h("div", "source-row",
      h("div", "", anchor(item.title, itemHref(item)), h("p", "prose", item.body),
        item.open_conflicts.length ? tag(t("待核对", "Needs review"), "library") : null))) : [empty(t("后台处理当前空间的记忆后会更新。", "This will update after background processing."))]));
  }
  showSummary(ctx.space_summary);
  project.addEventListener("change", async () => {
    const selected = project.value;
    const data = selected ? await request("context", { project: selected }) : ctx;
    if (selected === project.value) showSummary(selected ? data.project_summary : data.space_summary);
  });
  return h("div", "", heading(t("启动简报", "Session brief"), activeSpace?.name),
    h("div", "stack",
      h("section", "card", h("h2", "", t("当前工作", "Current work")),
        h("p", "prose", t("Pi 和 Codex 开启新会话时会收到这份简报。", "Pi and Codex receive this brief when a new session starts.")),
        field(t("目标、优先事项与偏好", "Goals, priorities and preferences"), briefing), save),
      h("section", "card", h("h2", "", t("后台工作摘要", "Background summary")), project, summary),
      h("section", "card", h("h2", "", t("置顶记忆", "Pinned memories")), ctx.pinned.length ? pinned : empty(t("在长期记忆的详情中置顶一条记录。", "Pin a record from its memory details.")))));
}

function askPage() {
  const question = input("question", "", { multiline: true, required: true, placeholder: t("我们为什么选择这个缓存策略？", "Why did we choose this caching strategy?") });
  question.maxLength = 1000;
  const output = h("div", "subsection");
  output.setAttribute("aria-live", "polite");
  const submit = h("button", "primary", t("提问", "Ask"));
  submit.type = "submit";
  const mode = retrievalMode("basic");
  const note = h("p", "description", retrievalNote({}, mode.value));
  mode.addEventListener("change", () => {
    note.textContent = retrievalNote({}, mode.value);
    output.replaceChildren();
  });
  const form = h("form", "card", field(t("向当前空间提问", "Ask about this space"), question), field(t("检索模式", "Search mode"), mode), note, submit, output);
  submit.disabled = !models.chat;
  if (!models.chat) output.append(h("p", "description", t("在服务端配置问答模型后可用。", "Configure a chat model on the server to ask questions.")),
    anchor(t("查看模型接入方式", "Model setup"), "#settings"));
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (!question.value.trim()) return;
    submit.disabled = mode.disabled = question.readOnly = true;
    output.replaceChildren(h("p", "description", t("正在检索并整理来源…", "Finding and organizing sources…")));
    try {
      const result = await api("ask", { method: "POST", data: { space, question: question.value.trim(), mode: mode.value } });
      note.textContent = retrievalNote(result, mode.value);
      if (!result.sources.length) output.replaceChildren(empty(t("当前空间没有找到相关记录。", "No relevant records in this space.")));
      else output.replaceChildren(citedParagraph(result.answer, new Map(result.sources.map(source => [source.number, source]))),
        result.answer.includes("[?]") ? h("p", "description",
          t("[?] 表示引用或记录编号无法核实，请查看下方来源。", "[?] marks an unverified citation or record number. Check the sources below.")) : null,
        h("h3", "", t("来源", "Source")),
        ...result.sources.map(source => h("div", "source-row",
          anchor("[" + source.number + "] " + source.title, itemHref(source)), tag(labels[source.collection], source.collection))));
    } catch (error) { output.replaceChildren(h("p", "error", error.message)); }
    finally { submit.disabled = mode.disabled = question.readOnly = false; }
  });
  return h("div", "", heading(t("知识问答", "Ask"), t("用当前空间的记录回答问题，附上可点开的来源。", "Get answers from this space with links to the original records.")), form);
}

function transcriptEditor() {
  const type = optionsList([["pi", "Pi"], ["codex", "Codex"]], "pi", t("对话来源", "Conversation source"));
  const file = h("input", "");
  file.type = "file";
  file.accept = ".jsonl";
  file.required = true;
  const info = h("p", "description");
  let approved = null;
  const preview = button(t("预览导入", "Preview import"), async () => {
    const chosen = file.files[0];
    if (!chosen) { info.textContent = t("请选择 JSONL 会话文件。", "Select a JSONL conversation file."); return; }
    if (chosen.size > 28 * 1024 * 1024) { info.textContent = t("大型会话请使用命令行导入器。", "Use the command-line importer for large conversations."); return; }
    const source = type.value;
    const data = { content: await chosen.text(), source, space, revision: chosen.lastModified * 1000 };
    const response = await api("import-transcript", { method: "POST", data });
    approved = response.eligible ? { chosen, source, data } : null;
    info.textContent = t("找到 ", "Found ") + response.count + t(" 条消息。", " messages.") + (approved ? t(" 点击保存以导入。", " Click Save to import.") : t(" 至少需要一问一答。", " Include at least one question and answer."));
  });
  openEditor(t("导入对话", "Import conversation"), [field(t("来源", "Source"), type), field(t("会话文件", "Conversation file"), file), preview, info], async () => {
    if (!approved || approved.chosen !== file.files[0] || approved.source !== type.value) {
      throw new Error(t("请先预览当前选择的会话", "Preview this conversation first."));
    }
    const result = await api("import-transcript", { method: "POST", data: { ...approved.data, apply: true } });
    if (result.reason === "revision conflict") {
      throw new Error(t("库中已有相同版本，但内容不同。请导入修改时间更新的会话文件。", "This version already exists with different content. Import a more recently modified file."));
    }
    toast(result.saved ? t("会话已导入", "Conversation imported") : t("库中已有相同或更新的会话", "An identical or newer conversation already exists."));
    showRoute("threads", result.id || "");
  });
}

function connectionSteps() {
  if (document.querySelector('meta[name="mars-install"][content="linux"]')) {
    return [
      h("p", "prose", t("保持本机服务运行。在另一个终端选择一条命令，本次启动会加载 Pi 扩展或 Codex MCP。",
        "Keep this server running. In another terminal, choose one command to load the Pi extension or Codex MCP for this session.")),
      h("pre", "command", "~/.local/bin/mars pi"),
      h("pre", "command", "~/.local/bin/mars codex"),
      h("p", "prose", t("要导入已有的 Pi 或 Codex JSONL 会话，请在下方选择「导入对话」并预览。",
        "To preview an existing Pi or Codex JSONL session, select Import conversation below.")),
    ];
  }
  return [
    h("p", "prose", t("在项目目录用独立扩展启动 Pi：", "Start Pi with the extension in your project directory.")), h("pre", "command", "pi -e ./connectors/pi.ts"),
    h("p", "prose", t("生成 Codex hooks，并按输出添加 MCP。运行后在 Codex 的 /hooks 里审核这些 hook。", "Generate Codex hooks and follow the output to add MCP. Then review the hooks in Codex with /hooks.")),
    h("pre", "command", "python3 -m ledger codex-hooks"),
    h("p", "prose", t("已有的 Pi 和 Codex JSONL 会话可以先预览，再用 --apply 导入。", "Preview existing Pi and Codex JSONL conversations, then use --apply to import.")),
    h("pre", "command", "python3 -m ledger import-history pi --limit 20\npython3 -m ledger import-history codex --limit 20")
  ];
}

async function settings() {
  const stats = await request("stats");
  const file = h("input", "");
  file.type = "file";
  file.accept = ".json,application/json";
  const mode = optionsList([["merge", t("合并，保留现有记录", "Merge and keep current records")], ["strict", t("完整恢复（建议用于新库）", "Full restore (recommended for a new library)")]], "merge", t("恢复方式", "Restore mode"));
  const restore = button(t("恢复备份", "Restore backup"), async () => {
    const chosen = file.files[0];
    if (!chosen) { toast(t("请先选择备份文件", "Choose a backup file first")); return; }
    if (!confirm(t("把此备份导入当前本机库？", "Import this backup into your local library?"))) return;
    const data = JSON.parse(await chosen.text());
    const result = await api("restore?mode=" + encodeURIComponent(mode.value), { method: "POST", data });
    await refreshSpaces();
    toast(t("已恢复 ", "Restored ") + result.entries + t(" 条记录，跳过 ", " records, skipped ") + result.skipped_entries + t(" 条", " records"));
    await render();
  });
  const download = button(t("导出备份", "Export backup"), async () => {
    const data = await api("export");
    const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
    const link = anchor(t("导出备份", "Export backup"), url);
    link.download = "memory-ledger-backup.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  return h("div", "", heading(t("连接与备份", "Connections & backup"), t("管理本机连接、空间和数据迁移。", "Manage local connections, spaces and data transfers.")),
    h("div", "stack",
      h("section", "card", h("div", "panel-head", h("h2", "", t("Agent 接入", "Connect agents"))), sourceRows(stats),
        ...connectionSteps()),
      h("section", "card", h("div", "panel-head", h("h2", "", t("工作空间", "Workspace")), button(t("＋ 新空间", "＋ New space"), () => spaceEditor())),
        ...spaces.map(item => h("div", "source-row", h("span", "", item.name + " · " + item.id),
          button(t("编辑", "Edit"), () => spaceEditor(item), "ghost")))),
      h("section", "card", h("div", "panel-head", h("h2", "", t("导入与导出", "Import & export")), h("div", "actions", button(t("导入对话", "Import conversation"), transcriptEditor), download)),
        field(t("选择 Memory Ledger JSON 备份", "Choose a Memory Ledger JSON backup"), file), field(t("恢复方式", "Restore mode"), mode), restore),
      h("section", "card", h("h2", "", t("模型连接", "Model connections")),
        h("p", "prose", t("检索模式 ", "Search · ") + (models.semantic ? t("关键词、图关系与向量", "Keywords, graph and vectors") : t("关键词与图关系", "Keywords and graph")) + t(" · 知识问答 ", " · Q&A · ") + (models.chat ? t("已配置", "Configured") : t("待配置", "Setup required"))),
        h("p", "prose", t("聊天模型 ", "Chat model · ") + (models.chat_model || t("未配置", "Not configured")) + t(" · 嵌入模型 ", " · Embedding model · ") + (models.embedding_model || t("未配置", "Not configured"))),
        h("p", "prose", t("自动提炼 ", "Automatic extraction · ") + (models.auto_distill ? t("已启用", "On") : t("关闭", "Off")) + t(" · 自动知识分析 ", " · Knowledge analysis · ") + (models.auto_knowledge ? t("已启用", "On") : t("关闭", "Off")) + t(" · 自动专题 ", " · Automatic topics · ") + (models.auto_crystal ? t("已启用", "On") : t("关闭", "Off"))),
        h("p", "description", t("配置聊天模型后，可用 LEDGER_AUTO_DISTILL=1 后台提炼对话，用 LEDGER_AUTO_KNOWLEDGE=1 分析实体关系和属性。", "With a chat model configured, use LEDGER_AUTO_DISTILL=1 to extract memories and LEDGER_AUTO_KNOWLEDGE=1 to analyze entities and relationships.")))));

}

function timePanel(first, entry = "", updateGraph = null) {
  const axis = optionsList([["event", t("按发生时间", "Event time")], ["recorded", t("按录入时间", "Recorded time")]], "event", t("回看视角", "Time axis"));
  const day = input("until", "");
  day.type = "date";
  day.setAttribute("aria-label", t("截至日期", "As of"));
  const term = input("timeline-query", "", { placeholder: t("筛选事项、项目或值", "Filter by topic, project or value") });
  term.type = "search";
  term.setAttribute("aria-label", t("筛选时间线", "Filter timeline"));
  const note = h("p", "time-note");
  const body = h("div", "time-body");
  const count = h("small", "time-note");
  const pages = h("div", "actions");
  const reset = button(t("回到现在", "Back to now"), () => { day.value = ""; return load(); }, "ghost");
  let selectedFact = "";
  let sequence = 0;
  const owner = space;
  const root = h("section", entry ? "timeline subsection" : "timeline card",
    h("div", "panel-head", h(entry ? "h3" : "h2", "", t("记忆时间线", "Memory timeline")), count),
    h("div", "time-filter", entry ? null : term, axis, day, reset), note, body, pages);

  function draw(data, offset) {
    const past = Boolean(day.value);
    if (updateGraph) updateGraph(data.graph);
    reset.hidden = !past;
    count.textContent = data.total + t(" 项事实", " facts");
    note.textContent = axis.value === "recorded"
      ? t("按录入先后查看。回看仅含当日已保存且此后未编辑的记录和当时已有时间戳的判断。", "Shows records saved by this date and unchanged since then, including judgments already dated at the time.")
      : t("按发生时间查看，未填写时依次参考原消息和录入时间。补录和后来的判断也会计入。", "Uses event time, then message time or creation time. Includes later entries and judgments.");
    if (past) note.textContent += t(" 截至所选日期当天结束（本地时间）。", " Through the end of the selected day in local time.");
    pages.replaceChildren();
    if (data.total > 12) {
      pages.append(h("span", "time-note", (offset + 1) + "–" + (offset + data.items.length) + " / " + data.total));
      if (offset) pages.append(button(t("上一组", "Previous group"), () => load(offset - 12), "ghost"));
      if (offset + 12 < data.total) pages.append(button(t("下一组", "Next group"), () => load(offset + 12), "ghost"));
    }
    if (!data.items.length) {
      body.replaceChildren(empty(past || term.value ? t("这个范围内没有可回看的事实。", "No facts in this range.") : t("在长期记忆中记录事项，例如“评审会的时间是周四。”", "Add a fact to a memory, such as the date of a review.")));
      return;
    }
    const picker = h("div", "time-picker");
    const focus = h("div", "time-focus");
    const name = g => [g.entity, g.property].join(" · ");
    const scope = g => [g.project, g.scope].filter(Boolean).join(" · ");
    const choose = group => {
      selectedFact = group.id;
      for (const pick of picker.children) pick.setAttribute("aria-pressed", String(pick.dataset.id === group.id));
      const state = group.disputed ? t("待核对", "Needs review") : group.values.length > 1 ? t("分别适用", "Different contexts") : past ? t("截至当日", "As of this date") : t("当前结论", "Current conclusion");
      const cap = h("div", group.disputed ? "time-cap uncertain" : "time-cap",
        h("div", "record-meta", tag(state, group.disputed ? "library" : "memories"), name(group)),
        h("strong", "", group.values.join(" / ")), scope(group) ? h("small", "", scope(group)) : null);
      const list = h("ol", "time-steps");
      let previous;
      for (const event of group.events) {
        const before = previous?.run === event.run_id && previous.origin;
        const origin = event.origin || event.id;
        const label = { historical: t("已替代", "Superseded"), disputed: t("待核对", "Needs review"), current: t("现行", "Current") }[event.status];
        const basis = { event_time: t("发生", "Event"), evidence_time: t("原消息", "Original message"), created_at: t("发生时间未填", "No event time"), unknown: t("时间未知", "Time unknown") }[event.basis];
        const when = event.basis === "created_at" || event.basis === "unknown" ? basis : basis + " " + timestamp(event.event_time);
        const recorded = t("录入 ", "Recorded ") + timestamp(event.recorded_at);
        const links = h("div", "time-links", anchor(event.title, itemHref(event)));
        if (event.origin && event.origin_message) links.append(anchor(t("原文 ↗", "Source ↗"),
          itemHref({ collection: "threads", id: event.origin, message_id: event.origin_message })));
        const line = h("li", "time-step " + event.status,
          h("div", "time-point", h("strong", "", event.value), tag(label, event.status === "disputed" ? "library" :
            event.status === "current" ? "memories" : "tag"),
            before && before !== origin ? tag(t("再次确认", "Reconfirmed"), "entity") : null),
          h("div", "time-stamps", ...((axis.value === "event" ? [when, recorded] : [recorded, when])
            .map(text => h("span", "", text)))), links);
        if (event.quote) line.append(h("details", "time-quote", h("summary", "", t("证据摘录", "Evidence excerpt")), h("p", "", event.quote)));
        list.append(line);
        previous = { run: event.run_id, origin };
      }
      const trail = h("details", "time-trail", h("summary", "", t("变更经过 · ", "Change history · ") + group.events.length + t(" 条记录", " records")), list);
      trail.open = !entry || group.events.length < 4;
      focus.replaceChildren(cap, trail);
      if (!past && group.conflicts.length) {
        const revise = h("div", "time-revise");
        const toggle = button(group.disputed ? t("核对分歧", "Review conflict") : t("修正判断", "Revise decision"), () => {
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
      pick.append(h("strong", "", name(group)), h("small", "", (group.disputed ? t("待核对 · ", "Needs review · ") : "") + group.values.join(" / ")),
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
      if (visible.has(memory.id)) data.edges.push({ a: node.id, b: memory.id, relation: t("提及", "Mentions") });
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
  const title = heading(t("知识图谱", "Knowledge graph"), t("当前空间", "Current space"));
  function drawGraph(filtered) {
    const graphData = filtered || data;
    const { nodes, edges } = graphData;
    const caption = (filtered ? t("筛选结果 · ", "Filtered · ") : "") + nodes.length + t(" 个节点 · ", " nodes · ") + edges.length + t(" 条关联", " links");
    title.querySelector(".description").textContent = caption;
    graphObserver?.disconnect();
    if (!nodes.length) {
      panel.replaceChildren(empty(filtered ? t("没有符合条件的记忆。", "No matching memories.") : t("新增带来源或标签的记录后，关联会显示在这里。", "Add records with tags or sources to see links.")));
      return;
    }
    const canvas = h("canvas", "graph");
    canvas.setAttribute("role", "img");
    canvas.setAttribute("aria-label", t("当前空间的知识图谱。图下方可用键盘打开记录。", "Knowledge graph for this space. Use the controls below to open records with the keyboard."));
    const choices = optionsList([["", t("打开一条图谱记录", "Open graph record")], ...nodes.map(node => [node.id, node.title])], "", t("打开一条图谱记录", "Open graph record"));
    choices.addEventListener("change", () => {
      const item = nodes.find(node => node.id === choices.value);
      if (item) openGraphNode(item);
    });
    panel.replaceChildren(filtered ? h("p", "time-note", t("显示符合时间线筛选的记忆及演进关系，最多 80 条。", "Up to 80 memories and changes matching the timeline filter.")) :
      h("div", "graph-legend", ...[...collections, "entity"].map(item => tag(labels[item], item))), canvas, choices);
    requestAnimationFrame(() => { if (canvas.isConnected) paintGraph(canvas, graphData); });
  }
  const current = graphActions(knowledge, drafts);
  const history = timePanel(timeline, "", filtered => {
    current.hidden = Boolean(filtered);
    drawGraph(filtered);
  });
  return h("div", "", title, h("div", "stack", history, panel, current));
}

// Keep the same action forms, revision checks and draft workflow in both views.
function graphActions(knowledge, drafts, includeRelations = true) {
  const relationships = h("section", "card", h("h2", "", t("实体关系", "Entity relationships")));
  relationships.append(...(knowledge.relations.length ? knowledge.relations.map(edge => h("p", "relation",
    h("span", "", `${edge.subject} → ${edge.relation} → ${edge.object}`), anchor(t("查看证据", "View evidence"), itemHref({ id: edge.entry, collection: "memories" })))) :
    [empty(t("在长期记忆中添加关系后，可从一个实体找到与它相连的记忆。", "Add relationships to memories to explore linked entities.")) ]));
  const conflicts = h("section", "card", h("h2", "", t("记忆分歧", "Memory conflicts")));
  conflicts.append(...(knowledge.conflicts.length ? knowledge.conflicts.map(conflictPanel) : [empty(t("当前空间没有检测到分歧。", "No conflicts detected in this space.")) ]));
  const topics = h("section", "card", h("h2", "", t("可综合的专题", "Suggested topics")));
  topics.append(...(knowledge.suggestions.length ? knowledge.suggestions.map(item => h("div", "source-row", h("strong", "", item.title),
    button(t(`综合 ${item.sources.length} 条证据`, `Combine ${item.sources.length} sources`), () => topicEditor(item)))) : [empty(t("同一实体拥有三条独立记忆后，会出现在这里。", "Topics appear when three independent memories mention the same entity.")) ]));
  const evolution = h("section", "card", h("h2", "", t("知识演进", "Knowledge changes")), ...(knowledge.evolution.length
    ? knowledge.evolution.map(evolutionRow) : [empty(t("有证据支持的变更、补充、印证和分歧会显示在这里。", "Evidence-backed updates, additions, confirmations and conflicts appear here."))]));
  const communities = knowledge.communities.length ? h("section", "card", h("h2", "", t("实体群组", "Entity groups")),
    ...knowledge.communities.map(group => h("div", "source-row", h("div", "actions",
      ...group.entities.map(entity => button(entity.name, () => openGraphNode({ title: entity.name, collection: "entity" }), "ghost"))),
      h("small", "", group.evidence_count + t(" 条关联记忆", " linked memories"))))) : null;
  const suggestions = h("section", "card", h("h2", "", t("后台审核", "Review suggestions")), ...(drafts.length
    ? drafts.map(draftPanel) : [empty(t("当前没有待整理的反复做法、规则或重复记录。", "No pending suggestions for procedures, rules or duplicates."))]));
  return h("div", "stack", communities, includeRelations ? relationships : null, conflicts, evolution, topics, suggestions);
}
if (window.marsLocalPanel) window.marsGraphActions = graphActions;

const evolutionLabels = { replaces: t("替代", "Replaces"), enriches: t("补充", "Adds to"), confirms: t("印证", "Confirms"), challenges: t("有分歧", "Conflicts with") };

function evolutionRow(edge) {
  return h("div", "source-row", anchor(edge.from.title, itemHref(edge.from)),
    tag(evolutionLabels[edge.type], "entity"), anchor(edge.to.title, itemHref(edge.to)));
}

function draftPanel(draft) {
  const kinds = { skill: t("操作流程", "Procedure"), rule: t("常用规则", "Common rule"), insight: t("关联见解", "Related insight"), duplicate_memory: t("重复记忆", "Duplicate memory"),
    duplicate_label: t("重复标签", "Duplicate tag"), memory_type: t("记忆分类", "Memory category") };
  const states = { pending: t("待处理", "Pending"), applied: t("已采纳", "Accepted"), dismissed: t("已忽略", "Dismissed") };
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
    return openEditor(kinds[draft.kind], [field(t("标题", "Title"), title), field(t("内容", "Content"), body)], () =>
      change("applied", { title: title.value, body: body.value }));
  };
  return h("details", "subsection", h("summary", "", draft.title + " · " + kinds[draft.kind] + " · " + states[draft.state]),
    h("p", "prose", draft.body), h("ul", "list", ...draft.sources.slice(0, 24).map(source =>
      h("li", "", anchor(source.title, itemHref(source))))),
    draft.state === "pending" ? h("div", "actions", button(t("采纳", "Accept"), accept), button(t("忽略", "Dismiss"), () => change("dismissed"))) : null,
    draft.state === "dismissed" ? button(t("恢复审核", "Reopen review"), () => change("pending")) : null);
}

function openGraphNode(node) {
  if (node.collection !== "entity") return showRoute("graph", node.id);
  query = node.title;
  searchInput.value = query;
  showRoute("search");
}

function conflictPanel(pair) {
  const statuses = [["open", t("待核对", "Needs review")], ["newer_current", t("采用较新记忆", "Use newer memory")], ["older_current", t("保留较早记忆", "Keep older memory")],
    ["separate_contexts", t("分别适用于不同情况", "Use in different contexts")]];
  const resolution = optionsList(statuses, pair.resolution, t("处理方式", "Resolution"));
  const impact = h("p", "time-note");
  const payload = () => ({ space, resolution: resolution.value, revision: pair.revision });
  const save = async value => {
    await api("conflicts/" + pair.id, { method: "PATCH", data: { ...payload(), resolution: value } });
    toast(t("已保存分歧判断", "Decision saved"));
    await render(true);
  };
  let sequence = 0;
  resolution.addEventListener("change", async () => {
    const seq = ++sequence;
    impact.textContent = t("正在预览…", "Loading preview…");
    try {
      const result = await api("conflicts/" + pair.id, { method: "PATCH", data: { ...payload(), preview: true } });
      if (seq === sequence) impact.textContent = t("保存后", "After saving · ") + (result.disputed ? t("仍需核对", "Needs review") : t("采用", "Use")) + " · " + result.values.join(" / ");
    } catch (error) {
      if (seq === sequence) impact.textContent = error.message;
    }
  });
  return h("article", "knowledge-item", h("strong", "", `${pair.entity} · ${pair.property}`),
    pair.cycle ? h("p", "error", t("旧判断形成循环，请重新核对。", "Previous decisions form a loop. Review them again.")) : null,
    h("p", "record-meta", [...new Set([pair.project, pair.scope].filter(Boolean))].join(" · ")),
    ...[[t("较早", "Older"), pair.older], [t("较新", "Newer"), pair.newer]].map(([label, part]) => h("p", "prose",
      t(`${label}记录 · ${part.value} · `, `${label} record · ${part.value} · `), anchor(part.title, itemHref(part)))),
    h("div", "actions", resolution, button(t("保存判断", "Save decision"), () => save(resolution.value)),
      pair.resolution !== "open" || pair.cycle ? button(t("撤销判断", "Undo decision"), () => save("open"), "ghost") : null), impact);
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
  const search = input("query", "", { placeholder: t("输入关键词", "Enter keywords") });
  const results = optionsList([["", t("选择一条记录", "Choose a record")]], "", t("关联对象", "Linked record"));
  const relationship = input("relationship", "related", { required: true });
  let version = 0;
  search.addEventListener("input", async () => {
    const index = ++version;
    try {
      const result = await request("search", { q: search.value, limit: 12 });
      if (index !== version) return;
      results.replaceChildren(new Option(t("选择一条记录", "Choose a record"), ""), ...result.items.filter(hit => hit.id !== item.id)
        .map(hit => new Option(hit.title, hit.id)));
    } catch (error) { document.querySelector("#form-error").textContent = error.message; }
  });
  openEditor(t("添加关联", "Add link"), [field(t("搜索当前空间", "Search this space"), search), field(t("关联对象", "Linked record"), results), field(t("关系", "Relationship"), relationship)], async () => {
    if (!results.value) throw new Error(t("请先选择一条记录", "Select a record first"));
    await api("links", { method: "POST", data: { a: item.id, b: results.value, relation: relationship.value } });
    await render(true);
  });
  search.dispatchEvent(new Event("input"));
}

const sourceStatus = {
  changed: t("文件已变更，请核对后重新关联。", "The file changed. Review it and link it again."), missing: t("找不到文件，请检查原文件位置。", "File not found. Check the original location."),
  denied: t("当前未授权，无法读取。", "Access to this file is no longer available."), memory_changed: t("记忆已修改，请重新核对来源。", "The memory changed. Check the source again."),
  reader_missing: t("请为本机服务安装 PDF 和表格读取依赖。", "Install the PDF and spreadsheet readers for this local service."),
  invalid_range: t("内容为空或过长，请缩小范围。", "The passage is empty or too long. Check the range."), busy: t("读取繁忙，请稍后重试。", "Readers are busy. Try again shortly."),
  unavailable: t("无法读取。请检查文件格式、大小和引用范围。", "Check the file format, size and selected range."),
};

function fileSources(item) {
  const base = "entries/" + encodeURIComponent(item.id) + "/references";
  const params = new URLSearchParams({ space: item.space });
  const manage = (method, data) => api(base + "?" + params, { method, data });
  const panel = h("section", "subsection file-sources");
  const form = h("div", "");
  const add = button(t("关联文件", "Link a file"), async () => {
    if (form.childElementCount) {
      form.replaceChildren();
      add.textContent = t("关联文件", "Link a file");
      return;
    }
    const { files, memory_hash } = await manage("GET");
    if (memory_hash !== item.reference_version) {
      await render(true);
      return toast(t("记忆已更新，请核对后再关联。", "The memory changed. Review it before linking."));
    }
    add.textContent = t("取消", "Cancel");
    if (!files.length) {
      form.append(h("p", "description", t("此空间没有可用文件，请检查本机服务的文件清单。", "No available files in this space. Check the local file list.")));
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
      range.replaceChildren(kind === "page" ? field(t("页码", "Page"), start) : field(t("起始行", "Start"), start));
      if (kind !== "page") range.append(field(t("结束行", "End"), end));
      if (kind === "rows") range.prepend(field(t("工作表名（A–Z 列）", "Sheet name (columns A–Z)"), sheet));
    };
    select.onchange = layout;
    for (const input of [start, end, sheet]) input.oninput = clear;
    layout();
    const check = button(t("预览片段", "Preview passage"), async () => {
      clear();
      const run = revision;
      const { file_key, kind } = files[select.selectedIndex];
      const draft = { memory_hash, file_key, start: Number(start.value),
        end: Number(kind === "page" ? start.value : end.value), sheet: kind === "rows" ? sheet.value : "" };
      const result = await manage("POST", draft);
      if (run !== revision) return;
      if (result.status !== "available") return preview.replaceChildren(h("p", "error", sourceStatus[result.status]));
      const save = button(t("确认关联", "Confirm link"), async () => {
        const saved = await manage("POST", { ...draft, digest: result.digest });
        if (saved.status !== "linked") return preview.replaceChildren(h("p", "error", sourceStatus[saved.status]));
        if (panel.isConnected) await render(true);
      }, "primary");
      preview.replaceChildren(h("blockquote", "prose", result.text),
        h("p", "description", (result.next_offset ? t("仅预览前 4000 字。 ", "Only the first 4,000 characters are shown. ") : "") +
          t("关联后，本机库的客户端可读取整个选定范围。模型可能收到这段内容。", "Clients connected to this local library can read the entire selection and may send it to their model.")), save);
    });
    form.replaceChildren(h("div", "citation", field(t("选择已授权的本机文件", "Select an approved local file"), select), range, check, preview));
  }, "ghost");
  panel.append(h("div", "panel-head", h("h3", "", t("关联资料 · ", "Linked files · ") + item.file_references.length), add),
    h("p", "description", t("按需读取本机原文，每次打开都核对文件版本。", "The local file version is checked each time you open a passage.")), form);
  for (const ref of item.file_references) {
    const span = ref.start === ref.end ? ref.start : ref.start + "–" + ref.end;
    const location = ref.kind === "page" ? t("第 " + span + " 页", "Page " + span) :
      (ref.sheet ? ref.sheet + t(" · A–Z 列 · ", " · A–Z · ") : "") + t("第 " + span + " 行", (ref.sheet ? "Rows " : "Lines ") + span);
    const info = h("div", "record-meta", ref.path ? location + t(" · 版本 ", " · Version ") + ref.version : "");
    const body = h("div", "");
    const controls = h("div", "actions");
    const remove = button(t("解除关联", "Unlink"), async () => {
      if (!confirm(t("解除关联？原文件将保留。", "Remove this link? The file will stay on disk."))) return;
      await manage("DELETE", { id: ref.id });
      if (panel.isConnected) await render(true);
    }, "ghost");
    const read = async offset => {
      if (!offset) body.replaceChildren();
      controls.replaceChildren(h("span", "record-meta", t("正在核对文件版本…", "Checking file version…")));
      try {
        const result = await api(base + "/" + encodeURIComponent(ref.id) + "?" + params + "&offset=" + offset);
        controls.replaceChildren();
        if (result.status !== "available") {
          body.replaceChildren(h("p", "error", sourceStatus[result.status]));
        } else {
          if (!offset) body.append(h("div", "record-meta", tag(t("已核对版本", "Version verified"))));
          body.append(h("blockquote", "prose", result.text));
          if (result.next_offset) controls.append(button(t("继续读取", "Read more"), () => read(result.next_offset)));
          controls.append(button(t("收起", "Collapse"), () => { body.replaceChildren(); controls.replaceChildren(open, remove); }));
        }
      } catch (error) {
        controls.replaceChildren();
        body.replaceChildren(h("p", "error", error.message));
      }
      if (!controls.childElementCount) controls.append(open);
      controls.append(remove);
    };
    const open = button(t("查看片段", "Read passage"), () => read(0));
    if (ref.status === "unchecked") controls.append(open);
    else body.append(h("p", "error", sourceStatus[ref.status]));
    controls.append(remove);
    panel.append(h("article", "citation", h("strong", "", ref.path || t("未授权资料", "File unavailable")), info, body, controls));
  }
  return panel;
}

function expected(item) {
  return window.marsLocalPanel && item.collection === "memories" ?
    {expected_space: item.space, expected_updated_at: item.updated_at} : {};
}

function recordActions(item) {
  const id = item.id;
  const actions = h("div", "actions",
    button(t("编辑", "Edit"), () => entryEditor(item)),
    button(t("关联", "Link"), () => linkEditor(item)));
  if (item.collection === "memories") {
    actions.append(button(item.pinned ? t("取消置顶", "Unpin") : t("置顶", "Pin"), async () => {
      await api("entries/" + encodeURIComponent(id), { method: "PATCH", data: { pinned: !item.pinned, ...expected(item) } });
      await render(true);
    }));
    actions.append(button(t("实体与关系", "Entities and relationships"), () => knowledgeEditor(item)));
    if (models.chat) actions.append(button(t("分析知识", "Analyze knowledge"), async () => {
      await api("entries/" + encodeURIComponent(id) + "/analyze", { method: "POST", data: {} });
      toast(t("分析已保存", "Analysis saved"));
      await knowledgeEditor(item);
    }));
  }
  if (item.collection === "topics") actions.append(button(t("重新综合", "Rebuild"), () => topicEditor({
    ...item, sources: item.review?.proposed?.length ? item.review.proposed : item.sources,
  })));
  if (item.collection === "threads") {
    const source = { id: item.id, title: item.title };
    actions.append(button(t("提炼记忆", "Extract memory"), () => entryEditor({ kind: "insight", title: item.title }, source)));
    if (models.chat) actions.append(button(t("生成记忆草稿", "Draft memory"), async () => {
      const draft = await api("distill/" + encodeURIComponent(item.id), { method: "POST", data: {} });
      entryEditor({ kind: "insight", title: item.title, body: draft.body }, source);
    }));
  }
  actions.append(button(t("删除", "Delete"), async () => {
    if (!confirm(t("删除《", "Delete “") + item.title + t("》？", "”?"))) return;
    await api("entries/" + encodeURIComponent(item.id), { method: "DELETE", data: expected(item) });
    showRoute(view);
    toast(t("记录已删除", "Record deleted"));
  }, "ghost danger"));
  return actions;
}

function appendRelations(details, item) {
  if (item.file_references) details.append(fileSources(item));
  if (item.evolution?.length) {
    details.append(h("section", "subsection", h("h3", "", t("知识演进", "Knowledge changes")), ...item.evolution.map(evolutionRow)));
  }
  if (item.evidence_status) {
    const status = item.evidence_status;
    details.append(h("div", "record-meta", tag(t(`${status.source_count} 条独立支持来源${item.file_references?.length ? "（不含关联资料）" : ""}`, `Independent sources · ${status.source_count}${item.file_references?.length ? " (excluding file links)" : ""}`)),
      timestamp(status.evidence_time), status.superseded ? tag(t("含已被替代的内容", "Contains superseded content"), "library") : null,
      status.disputed ? tag(t("存在待核对分歧", "Unresolved conflict"), "library") : null));
  }
  if (item.links.length) {
    details.append(h("section", "subsection", h("h3", "", t("已建立的关联", "Linked records")), ...item.links.map(link =>
      h("div", "relation", anchor(link.title, itemHref(link)), tag(link.relation), button(t("移除", "Remove"), async () => {
        await api("links", { method: "DELETE", data: { a: item.id, b: link.id } });
        await render(true);
      }, "ghost")))));
  }
}

if (window.marsLocalPanel) window.marsMemoryForms = { recordActions, appendRelations, entryEditor };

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
  close.setAttribute("aria-label", t("关闭详情", "Close details"));
  detail.replaceChildren(h("div", "panel-head", h("h2", "", t("加载详情", "Loading details")), close));
  try {
    const item = await request("entries/" + encodeURIComponent(id));
    if (run !== detailGeneration) return;
    if (item.space !== space) throw new Error(t("这条记录属于其他工作空间", "This record belongs to another space"));
    const details = h("div", "", h("div", "panel-head", h("h2", "", item.title), close),
      h("div", "record-meta", tag(labels[item.kind] || labels[item.source] || item.source || labels[item.collection], item.collection),
        timestamp(item.updated_at), ...item.tags.map(text => tag(text))));
    details.append(recordActions(item));
    if (item.collection === "memories") {
      const timeline = await request("timeline", { entry: id });
      if (run !== detailGeneration) return;
      if (timeline.total) details.append(timePanel(timeline, id));
      else details.append(h("div", "time-stamps", item.event_time ? t("发生 ", "Event ") + timestamp(item.event_time) : null,
        t("录入 ", "Recorded ") + timestamp(item.created_at)));
    }
    if (item.project) details.append(h("p", "record-meta clip", item.project));
    if (item.origin) details.append(h("p", "record-meta",
      anchor(t("查看来源", "View source"), itemHref({ ...(item.origin_record || { collection: "threads", id: item.origin }),
        message_id: item.origin_message })), item.origin_role ? (item.origin_role === "user" ? t(" · 用户原文", " · User message") : t(" · Agent 原文", " · Agent message"))
          : item.origin_message ? t(" · 已指定原始消息", " · Original message selected") : ""));
    if (item.origin_quote) details.append(h("blockquote", "prose", item.origin_quote));
    if (item.messages) {
      if (item.summaries?.length) details.append(h("section", "subsection", h("h3", "", t("阶段摘要", "Session summaries")),
        ...item.summaries.map(stage => h("ul", "list", ...stage.map(point => h("li", "source-row",
          h("div", "", h("p", "prose", point.text), anchor(t("查看原始消息", "View original message"), itemHref({ ...item, message_id: point.message_id })))))))));
      const list = h("div", "");
      const pagination = h("div", "actions");
      const selectPage = offset => {
        detailOffset = offset;
        const portion = item.messages.slice(offset, offset + 30);
        list.replaceChildren(...portion.map(message => h("article", "message " + message.role + (message.id === messageId ? " cited" : ""),
          h("header", "", h("strong", "", message.role === "user" ? t("用户", "User") : labels[item.source] || item.source),
            timestamp(message.time),
            button(t("提炼", "Extract"), () => entryEditor({ kind: "insight", title: item.title, body: message.text.slice(0, 400000) },
              { id: item.id, title: item.title, messageId: message.id }), "ghost")),
          h("p", "prose", message.text))));
        pagination.replaceChildren(h("span", "record-meta", (offset + 1) + "–" + (offset + portion.length) + " / " + item.messages.length),
          ...[offset > 0 ? button(t("上一页", "Previous"), () => selectPage(Math.max(0, offset - 30))) : null,
            offset + 30 < item.messages.length ? button(t("下一页", "Next"), () => selectPage(offset + 30)) : null].filter(Boolean));
      };
      const cited = messageId ? item.messages.findIndex(message => message.id === messageId) : -1;
      selectPage(cited >= 0 ? Math.floor(cited / 30) * 30 :
        Math.min(detailOffset, Math.floor(Math.max(0, item.messages.length - 1) / 30) * 30));
      details.append(list, pagination);
    } else if (item.collection === "topics") details.append(topicContent(item));
    else details.append(h("p", "prose", item.body));
    appendRelations(details, item);
    if (item.collection === "memories" || item.collection === "topics") {
      const versionsSection = h("section", "subsection", h("h3", "", t("版本记录", "Version history")));
      const versionsList = h("div", "");
      versionsSection.append(button(t("查看版本", "View history"), async () => {
        const versions = await api("entries/" + encodeURIComponent(id) + "/versions");
        versionsList.replaceChildren(...(versions.length ? versions.map(version => {
          const panel = h("details", "subsection");
          panel.append(h("summary", "", "v" + version.revision + " · " + timestamp(version.change_time) + " · " + version.snapshot.title),
            h("p", "prose", version.snapshot.body));
          if (version.snapshot._change?.reason) {
            panel.append(h("p", "meta", t("变更原因 · ", "Reason · ") + version.snapshot._change.reason));
          }
          if (item.collection === "topics") {
            const sources = version.snapshot.sources || [];
            if (sources.length) panel.append(h("div", "actions", ...sources.map(source =>
              anchor(t(`来源 [${source.position + 1}]`, `Source [${source.position + 1}]`), itemHref({ id: source.memory, collection: "memories" }))),
              button(t("恢复此版本及来源", "Restore version and sources"), async () => {
                await api(`topics/${encodeURIComponent(item.id)}/versions/${version.revision}`, { method: "POST", data: { space } });
                await render(true);
              })));
          } else {
            panel.append(button(t("采用这个版本的内容", "Use this version"), () => entryEditor({ ...item, title: version.snapshot.title,
              body: version.snapshot.body, tags: version.snapshot.tags, kind: version.snapshot.kind })));
          }
          return panel;
        }) : [empty(t("这条记忆还没有历史版本。", "No previous versions for this memory."))]));
      }, "ghost"), versionsList);
      details.append(versionsSection);
    }
    if (run !== detailGeneration) return;
    detail.replaceChildren(details);
    if (messageId) detail.querySelector(".message.cited")?.scrollIntoView({ block: "nearest" });
  } catch (error) {
    if (run === detailGeneration) detail.replaceChildren(h("div", "panel-head", h("h2", "", error.message), close));
  }
}

async function render(keepSelection = false) {
  const run = ++generation;
  ++detailGeneration;
  const [next, id = "", messageId = ""] = location.hash.replace(/^#\/?/, "").split("/");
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
  if (window.marsLocalPanel) {
    showDetail("");
    if (window.marsLocalPanel({ view, selected, space, models, open: showRoute })) return;
    content.replaceChildren();
  } else if (!selected) showDetail("");
  try {
    const renderer = { overview, graph, context: contextPage, ask: askPage, settings }[view] || records;
    const page = await renderer();
    if (run !== generation) return;
    content.replaceChildren(page);
    if (window.marsLocalPanel && view==="overview" && next.startsWith("overview?")) {
      const controls = page.querySelector(".overview-controls");
      if (controls) controls.closest(".card")?.scrollIntoView({block:"start"});
    }
    if (selected) await showDetail(selected, decodeURIComponent(messageId));
  } catch (error) {
    if (run === generation) content.replaceChildren(heading(t("服务暂不可用", "Service unavailable")), empty(error.message, button(t("重试", "Retry"), () => render())));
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
if (window.marsLocalPanel) {
  const recheck = () => {
    if (view!=="overview" || !spaces.length) return;
    if (document.hidden) { ++generation; content.replaceChildren(); }
    else render();
  };
  window.addEventListener("focus", recheck);
  document.addEventListener("visibilitychange", recheck);
}
window.addEventListener("keydown", event => {
  if (editor.open || document.querySelector(".kg-dialog[open]") || /INPUT|TEXTAREA|SELECT/.test(event.target.tagName)) return;
  if (event.key === "/") { event.preventDefault(); searchInput.focus(); }
  if (event.key === "Escape" && selected) showRoute(view);
});

try {
  const [health] = await Promise.all([api("health"), refreshSpaces()]);
  models = { ...health, ...health.models };
  document.querySelector("#server-status").textContent = t("记忆服务在线", "Memory service online");
  document.querySelector("#indicator").classList.add("ok");
  await render();
} catch (error) {
  document.querySelector("#server-status").textContent = t("服务未连接", "Disconnected");
  document.querySelector("#indicator").classList.add("fail");
  content.replaceChildren(heading(t("无法连接本机服务", "Cannot connect to the local service")), empty(error.message, button(t("重试", "Retry"), () => location.reload())));
}
