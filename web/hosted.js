const id = (value) => document.getElementById(value);
const spaces = id("spaces");
const newSpace = id("new-space");
const spaceForm = id("create-space");
const spaceStatus = id("space-status");
const createStatus = id("create-status");
const retrySpaces = id("retry-spaces");
const sharing = id("sharing");
const memberControls = id("member-controls");
const memberStatus = id("member-status");
const shareForm = id("share-space");
const retryMembers = id("retry-members");
const invitation = id("invitation");
const inviteGroup = id("invite-group");
const inviteGrant = id("invite-grant");
const dialog = id("publication");
const publishForm = id("publish-form");
const publishControls = id("publish-controls");
const publishStatus = id("publish-status");
const clientStatus = id("client-status");
const retryClients = id("retry-clients");
const memories = id("memories");
const memoryStatus = id("memory-status");
const more = id("more");
const personalRoute = "/coforge/personal-spaces";
const kindLabels = { user: "个人空间", shared: "协作小组" };
const roleLabels = { read: "只读", write: "读写" };
const workspaceHintKey = "mars-workspace-launch";
const memberHintKey = "mars-member-launch:";
const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
let invite = null;
let publication = null;
const expectedWorkspace = readWorkspaceHint();
let scopeVersion = 0;
let searchVersion = 0;
let clientVersion = 0;
let nextOffset = null;
let query = "";
let published = false;
let currentMember = "";
let currentWorkspace = "";
let availableSpaces = new Map();
let memberRoles = new Map();

// The fragment can suggest a recipient, never a grant or a destination.
function readWorkspaceHint() {
  const params = new URLSearchParams(window.location.hash.slice(1));
  const incoming = params.get("workspace")?.toLowerCase();
  if (incoming && !uuid.test(incoming)) return null;
  let workspace = incoming;
  let hint = params;
  try {
    if (incoming) {
      sessionStorage.setItem(workspaceHintKey, incoming);
      sessionStorage.removeItem(memberHintKey + incoming);
    } else {
      workspace = sessionStorage.getItem(workspaceHintKey);
      hint = new URLSearchParams(sessionStorage.getItem(memberHintKey + workspace) || "");
    }
  } catch {
    // A login redirect may lose the hint when storage is unavailable.
  }
  if (!workspace || !uuid.test(workspace)) return null;
  const member = hint.get("member")?.toLowerCase();
  const kind = hint.get("kind");
  const role = hint.get("role");
  if (member && uuid.test(member) && ["agent", "user"].includes(kind) && ["read", "write"].includes(role)) {
    invite = { member, kind, role, name: Array.from(hint.get("name") || "").slice(0, 100).join("") };
    try {
      sessionStorage.setItem(memberHintKey + workspace, new URLSearchParams(invite).toString());
      history.replaceState(null, "", location.pathname + location.search);
    } catch {
      // The selection remains usable on this page only.
    }
  }
  return workspace;
}

function hideToken() {
  id("client-token").value = "";
  id("new-credential").hidden = true;
}

function signedOut(message) {
  scopeVersion++;
  closePublication();
  resetNote();
  if (currentMember) dismissInvite();
  shareForm.reset();
  memberStatus.textContent = "";
  memoryStatus.textContent = "";
  clientStatus.textContent = "";
  hideToken();
  closeSpaceForm();
  id("personal-spaces").hidden = true;
  id("space-panel").hidden = true;
  id("space-picker").hidden = true;
  id("account").open = false;
  id("client-connections").open = false;
  for (const name of ["user", "workspace", "member-id", "space-id", "session-status", "space-status"]) {
    id(name).textContent = "";
  }
  for (const name of ["clients", "members", "memories", "spaces"]) id(name).replaceChildren();
  currentMember = "";
  currentWorkspace = "";
  availableSpaces.clear();
  memberRoles.clear();
  createStatus.textContent = "";
  id("logout").hidden = true;
  id("login").hidden = false;
  id("sign-in").hidden = false;
  id("status").textContent = message;
}

function showWorkspaceMismatch(workspace, stale = false) {
  try {
    sessionStorage.setItem(workspaceHintKey, workspace);
  } catch {
    // The authenticated session remains authoritative when storage is unavailable.
  }
  signedOut(stale ? "账号或工作区已切换，请刷新并重新核对。" : "MARS 当前登录在另一个工作区。请退出后用 CoForge 重新登录，选择你打开的工作区。");
  id("login").hidden = true;
  id("logout").hidden = false;
}

async function request(path, method = "GET", body) {
  const headers = currentWorkspace ? { "X-MARS-Workspace": currentWorkspace } : {};
  if (currentMember) headers["X-MARS-Member"] = currentMember;
  if (body) headers["Content-Type"] = "application/json";
  const response = await fetch(path, {
    method,
    credentials: "same-origin",
    cache: "no-store",
    headers,
    ...(body ? { body: JSON.stringify(body) } : {}),
  });
  if (response.status === 412 && currentWorkspace) showWorkspaceMismatch(currentWorkspace, true);
  if (response.status === 401 && !id("personal-spaces").hidden) signedOut("请重新登录 CoForge。");
  if (!response.ok) throw Object.assign(new Error("Request failed"), { status: response.status });
  return response.json();
}

function element(tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

function spaceRoute(space) {
  return personalRoute + "/" + encodeURIComponent(space);
}

function closeSpaceForm() {
  spaceForm.reset();
  spaceForm.hidden = true;
  newSpace.setAttribute("aria-expanded", "false");
}

function showKindHelp() {
  id("kind-help").textContent = spaceForm.elements.kind.value === "shared"
    ? "你将成为小组所有者。创建后可先自己使用，也可添加同一工作区的成员。"
    : "用于你自己的工具。可以让 Pi 和 Codex 共用此空间，也可以各建一个。";
}

function renderSpacePicker(selected) {
  const options = [...availableSpaces.values()].map(({ space, name, kind, owner, role }) => ({
    space,
    label: [name, kindLabels[kind], roleLabels[role], owner ? "所有者" : "获授权"].join(" · "),
  }));
  const labelCounts = new Map();
  for (const { label } of options) labelCounts.set(label, (labelCounts.get(label) ?? 0) + 1);
  options.sort((first, second) => first.label.localeCompare(second.label, "zh-CN"));
  spaces.replaceChildren(...options.map(({ space, label }) =>
    new Option(labelCounts.get(label) > 1 ? `${label} · ${space}` : label, space)));
  if (availableSpaces.has(selected)) spaces.value = selected;
  id("space-picker").hidden = options.length === 0;
}

async function showSpaces() {
  const version = scopeVersion;
  newSpace.disabled = true;
  retrySpaces.hidden = true;
  spaceStatus.textContent = "正在加载记忆空间…";
  try {
    const { items } = await request(personalRoute);
    if (version !== scopeVersion) return;
    availableSpaces = new Map(items.map((item) => [item.space, item]));
    renderSpacePicker();
    renderInvite();
    newSpace.disabled = false;
    selectSpace();
  } catch {
    if (version !== scopeVersion) return;
    spaceStatus.textContent = "暂时无法加载记忆空间。";
    retrySpaces.hidden = false;
  }
}

function selectSpace() {
  const version = ++scopeVersion;
  closePublication();
  inviteGroup.value = "";
  updateInvite();
  const space = spaces.value;
  const profile = availableSpaces.get(space);
  resetNote();
  id("private-editor").hidden = profile?.kind !== "user" || !profile.owner;
  query = "";
  published = false;
  id("published-search").checked = false;
  id("published-option").hidden = !profile?.published_search;
  nextOffset = null;
  memberRoles.clear();
  hideToken();
  id("search").reset();
  id("search").querySelector("button").disabled = false;
  id("create-client").reset();
  id("create-client").querySelector("button").disabled = false;
  shareForm.reset();
  showMemberHelp();
  id("space-panel").hidden = !profile;
  id("endpoint").textContent = window.location.origin;
  id("space-id").textContent = space;
  id("clients").replaceChildren();
  id("members").replaceChildren();
  memories.replaceChildren();
  more.disabled = false;
  more.hidden = true;
  memberStatus.textContent = "";
  clientStatus.textContent = "";
  memoryStatus.textContent = "";
  retryMembers.hidden = true;
  retryClients.hidden = true;
  const canShare = profile?.kind === "shared" && profile.owner;
  sharing.hidden = !canShare;
  id("client-write").disabled = profile?.role !== "write";
  spaceStatus.textContent = profile ? "" : "创建一个空间后即可连接客户端。";
  if (!profile) return;
  if (canShare) void showMembers(space, version);
  void showClients(space, version);
  void showMemories(space, version);
}

function groupOptions(filter) {
  const groups = [...availableSpaces.values()].filter((item) => item.kind === "shared" && filter(item));
  groups.sort((a, b) => a.name.localeCompare(b.name, "zh-CN"));
  const names = new Set();
  const duplicate = new Set();
  for (const { name } of groups) {
    if (names.has(name)) duplicate.add(name);
    names.add(name);
  }
  return groups.map(({ name, space }) => new Option(duplicate.has(name) ? name + " · " + space : name, space));
}

function memberKey({ kind = "user", member }) {
  return kind + ":" + member;
}

const memberLabels = { user: "用户", agent: "Agent · 任务召回", app_agent: "Agent · App 只读" };

function identity({ member, name, kind = "user" }) {
  const label = element("span", "");
  label.className = "member-identity";
  const heading = element("span", memberLabels[kind]);
  if (name) heading.append(" · ", element("bdi", name));
  const identifier = element("bdi", member);
  identifier.className = "caption";
  label.append(heading, identifier);
  return label;
}

function renderInvite() {
  if (!invite) return;
  const groups = groupOptions((item) => item.owner);
  inviteGroup.replaceChildren(new Option("请选择协作小组", ""), ...groups);
  inviteGroup.disabled = !groups.length;
  id("invite-empty").hidden = !!groups.length;
  id("invite-identity").replaceChildren(identity(invite));
  id("invite-role").value = invite.role;
  invitation.hidden = false;
}

function dismissInvite() {
  invite = null;
  invitation.hidden = true;
  inviteGroup.replaceChildren();
  id("invite-identity").replaceChildren();
  id("invite-status").textContent = "";
}

function updateInvite() {
  if (!invite) return;
  const selected = inviteGroup.value && inviteGroup.value === spaces.value && !sharing.hidden;
  const existing = memberRoles.has(memberKey(invite));
  const self = invite.kind === "user" && invite.member === currentMember;
  inviteGrant.disabled = !selected || memberControls.disabled || existing || self;
  id("invite-status").textContent = self ? "你已是小组所有者，无需授权。"
    : !selected ? "" : memberControls.disabled ? memberStatus.textContent
    : existing ? "已有授权，请在下方成员列表中核对或修改权限。" : "";
}

inviteGroup.addEventListener("change", () => {
  const selected = inviteGroup.value;
  if (selected && selected !== spaces.value) {
    spaces.value = selected;
    selectSpace();
    inviteGroup.value = selected;
  }
  updateInvite();
});
id("invite-dismiss").addEventListener("click", dismissInvite);
inviteGrant.addEventListener("click", () => {
  updateInvite();
  if (!invite || inviteGrant.disabled) return;
  void saveMember(invite, id("invite-role").value, "已添加小组成员。", "invite");
});

function showMemberHelp() {
  const kind = shareForm.elements.kind.value;
  const agent = kind !== "user";
  shareForm.elements.role.disabled = kind === "app_agent";
  if (kind === "app_agent") shareForm.elements.role.value = "read";
  id("member-label").textContent = agent ? "CoForge Agent ID" : "成员的 CoForge 用户 ID";
  id("member-help").textContent = kind === "app_agent"
    ? "请核对同一工作区的 Agent ID。该 Agent 可主动查询本组已发布的所有结论，不含私人原文。"
    : agent ? "请核对同一工作区内的 Agent ID，授权后它可读取小组的全部记忆。"
    : "请向同一工作区的成员索取他们在 MARS「账号信息」中看到的用户 ID。";
}

shareForm.elements.kind.addEventListener("change", () => {
  shareForm.elements.member.value = "";
  showMemberHelp();
});

function renderMembers(focusMember) {
  let focusTarget;
  const items = [...memberRoles].sort(([first], [second]) => first.localeCompare(second)).map(([key, entry]) => {
    const { role } = entry;
    const appReader = entry.kind === "app_agent";
    const member = (entry.kind ? memberLabels[entry.kind] + " " : "") + entry.member;
    const item = element("li", "");
    const form = element("form", "");
    form.className = "actions member-actions";
    const permission = element("select", "");
    permission.setAttribute("aria-label", `${member} 的空间权限`);
    permission.append(...Object.entries(roleLabels).map(([value, label]) => new Option(label, value)));
    permission.value = role;
    const save = element("button", "保存权限");
    save.className = "button secondary";
    save.type = "submit";
    save.disabled = true;
    save.setAttribute("aria-label", `保存 ${member} 的权限`);
    permission.addEventListener("change", () => { save.disabled = permission.value === role; });
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      if (permission.value !== role) void saveMember(entry, permission.value, "已更新成员权限。");
    });
    const revoke = element("button", "移除");
    revoke.type = "button";
    revoke.className = "button secondary";
    revoke.setAttribute("aria-label", `移除 ${member} 的空间授权`);
    revoke.addEventListener("click", () => void saveMember(entry, null, "已移除该成员的空间授权。"));
    if (key === focusMember) focusTarget = appReader ? revoke : permission;
    if (!appReader) form.append(permission, save);
    form.append(revoke);
    item.append(identity(entry), form);
    return item;
  });
  if (!items.length) items.push(element("li", "还没有添加其他成员。"));
  id("members").replaceChildren(...items);
  return focusTarget;
}

async function showMembers(space, version) {
  memberControls.disabled = true;
  retryMembers.hidden = true;
  memberStatus.textContent = "正在加载小组成员…";
  updateInvite();
  try {
    const { items } = await request(spaceRoute(space) + "/members");
    if (version !== scopeVersion) return;
    memberRoles = new Map(items.map((entry) => [memberKey(entry), entry]));
    renderMembers();
    memberControls.disabled = false;
    memberStatus.textContent = "";
  } catch {
    if (version !== scopeVersion) return;
    memberStatus.textContent = "暂时无法加载小组成员。";
    retryMembers.hidden = false;
  } finally {
    if (version === scopeVersion) updateInvite();
  }
}

async function saveMember(entry, role, success, action) {
  if (memberControls.disabled || sharing.hidden) return;
  const space = spaces.value;
  const version = scopeVersion;
  let focusTarget;
  memberControls.disabled = true;
  memberStatus.textContent = "正在保存小组授权…";
  updateInvite();
  try {
    const data = { member: entry.member, role };
    if (entry.kind && entry.kind !== "user") data.kind = entry.kind;
    const grant = await request(spaceRoute(space) + "/members", "POST", data);
    if (version !== scopeVersion) return;
    const key = memberKey(grant);
    if (grant.role === null) memberRoles.delete(key);
    else memberRoles.set(key, { ...memberRoles.get(key), ...grant });
    const permission = renderMembers(key);
    if (action === "invite") dismissInvite();
    if (action === "add") {
      shareForm.reset();
      showMemberHelp();
    }
    focusTarget = action === "add" || !permission ? shareForm.elements.member : permission;
    memberStatus.textContent = success;
  } catch {
    if (version === scopeVersion) memberStatus.textContent = "未能保存小组授权，请重试。";
  } finally {
    if (version === scopeVersion) {
      memberControls.disabled = false;
      updateInvite();
      if (action === "invite" && invite) id("invite-status").textContent = memberStatus.textContent;
      if (document.activeElement === document.body) focusTarget?.focus();
    }
  }
}

async function showClients(space, version) {
  const listVersion = ++clientVersion;
  retryClients.hidden = true;
  const route = spaceRoute(space) + "/clients";
  try {
    const { items } = await request(route);
    if (version !== scopeVersion || listVersion !== clientVersion) return;
    id("clients").replaceChildren(...items.map(({ name, credential, role }) => {
      const item = element("li", "");
      const revoke = element("button", "撤销");
      revoke.type = "button";
      revoke.className = "button secondary";
      revoke.setAttribute("aria-label", `撤销 ${name} 的凭证`);
      revoke.addEventListener("click", async () => {
        revoke.disabled = true;
        try {
          await request(route + "/" + encodeURIComponent(credential), "DELETE");
          if (version !== scopeVersion) return;
          hideToken();
          clientStatus.textContent = "已撤销客户端凭证。";
          await showClients(space, version);
        } catch {
          if (version === scopeVersion) clientStatus.textContent = "撤销凭证失败，请重试。";
        } finally {
          revoke.disabled = false;
        }
      });
      item.append(element("span", `${name} · ${role === "published" ? "仅已发布结论" : roleLabels[role]}`), revoke);
      return item;
    }));
  } catch {
    if (version !== scopeVersion || listVersion !== clientVersion) return;
    clientStatus.textContent = "暂时无法加载客户端凭证列表。";
    retryClients.hidden = false;
  }
}

function closePublication() {
  publication = null;
  if (dialog.open) dialog.close();
  publishForm.reset();
  publishForm.elements.group.replaceChildren();
  for (const name of ["preview-group", "preview-title", "preview-body", "preview-members", "publish-status"]) {
    id(name).replaceChildren();
  }
}

function editPublication(message = "") {
  publication.confirmation = null;
  id("publication-heading").textContent = "向小组发布结论";
  id("publish-editor").hidden = false;
  id("publish-preview").hidden = true;
  id("publish-edit").hidden = true;
  id("publish-submit").textContent = "预览发布";
  publishStatus.textContent = message;
}

function openPublication(source, entry) {
  const groups = groupOptions((item) => item.role === "write");
  if (!groups.length) {
    memoryStatus.textContent = "还没有可写入的协作小组，请先新建小组或向小组所有者申请读写权限。";
    memoryStatus.tabIndex = -1;
    memoryStatus.focus();
    return;
  }
  publication = { path: spaceRoute(source) + "/publications/" + encodeURIComponent(entry) };
  publishForm.elements.group.replaceChildren(new Option("请选择协作小组", ""), ...groups);
  publishForm.elements.headline.value = "";
  publishForm.elements.conclusion.value = "";
  publishControls.disabled = false;
  editPublication();
  dialog.showModal();
}

function previewPublication(draft, data) {
  if (!data.confirmation || !data.group || !data.title || !data.body ||
      !Number.isInteger(data.revision) || !data.recipients?.length) throw new Error("Incomplete preview");
  const members = data.recipients.map((entry) => {
    const row = element("li", "");
    row.append(identity(entry), element("span", roleLabels[entry.role]));
    return row;
  });
  id("preview-members").replaceChildren(...members);
  id("preview-group").textContent = "协作小组 · " + data.group + (data.revision ? " · 将更新第 " + data.revision + " 版" : "");
  id("preview-title").textContent = data.title;
  id("preview-body").textContent = data.body;
  id("publication-heading").textContent = "核对结论和可见范围";
  id("publish-editor").hidden = true;
  id("publish-preview").hidden = false;
  id("publish-edit").hidden = false;
  id("publish-submit").textContent = data.revision ? "确认更新" : "确认发布";
  publishStatus.textContent = "";
  publication.group = data.group;
  publication.confirmation = { ...draft, confirmation: data.confirmation };
  id("publication-heading").focus();
}

id("publish-cancel").addEventListener("click", closePublication);
dialog.addEventListener("cancel", (event) => {
  event.preventDefault();
  if (!publishControls.disabled) closePublication();
});
id("publish-edit").addEventListener("click", () => {
  editPublication();
  publishForm.elements.conclusion.focus();
});
publishForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!publication || publishControls.disabled) return;
  const active = publication;
  const { group, headline, conclusion } = publishForm.elements;
  const draft = active.confirmation || { target: group.value, title: headline.value.trim(), body: conclusion.value.trim() };
  if (!draft.title || !draft.body || draft.title.length > 200) {
    publishStatus.textContent = "请填写 200 字以内的标题和共享结论。";
    return;
  }
  publishControls.disabled = true;
  publishStatus.textContent = active.confirmation ? "正在发布…" : "正在核对可见范围…";
  try {
    const data = await request(active.path, "POST", draft);
    if (publication !== active) return;
    if (!active.confirmation) {
      previewPublication(draft, data);
      return;
    }
    if (!data.published) throw new Error("Publication not confirmed");
    memoryStatus.textContent = "已发布到「" + active.group + "」，第 " + data.revision + " 版。";
    closePublication();
  } catch (error) {
    if (publication !== active) return;
    editPublication(error.status === 409 ? "小组成员或记忆版本已变化，请重新预览后确认。"
      : error.status === 403 ? "没有发布权限，请核对目标小组。"
      : active.confirmation ? "未能确认发布结果，请重新预览并核对版本。"
      : "暂时无法预览，请检查内容后重试。");
  } finally {
    if (publication === active) {
      publishControls.disabled = false;
      if (!active.confirmation) id("publish-submit").focus();
    }
  }
});

async function showMemories(space, version, offset = 0) {
  if (!offset) searchVersion++;
  const requestVersion = searchVersion;
  const route = spaceRoute(space) + "/entries";
  const params = new URLSearchParams({ q: query, limit: "10", offset: String(offset) });
  memoryStatus.textContent = "正在加载记忆…";
  if (!offset) {
    nextOffset = null;
    more.hidden = true;
    memories.replaceChildren();
  }
  try {
    const { items, next_offset, mode, selection, fallback } =
      await request(route + (published ? "?published=1&" : "?") + params);
    if (version !== scopeVersion || requestVersion !== searchVersion) return;
    nextOffset = next_offset;
    const profile = availableSpaces.get(space);
    for (const { id: entry, title, excerpt } of items) {
      const item = element("li", "");
      const details = element("details", "");
      const body = element("p", excerpt);
      details.append(element("summary", title), body);
      if (profile?.kind === "user" && profile.owner) {
        const publish = element("button", "向小组发布结论");
        publish.type = "button";
        publish.className = "button secondary";
        publish.setAttribute("aria-haspopup", "dialog");
        publish.addEventListener("click", () => openPublication(space, entry));
        details.append(publish);
      }
      details.addEventListener("toggle", async () => {
        if (!details.open || details.dataset.loaded) return;
        try {
          const data = await request(route + "/" + encodeURIComponent(entry));
          if (version !== scopeVersion || requestVersion !== searchVersion) return;
          body.textContent = data.body;
          details.dataset.loaded = "true";
        } catch {
          if (version === scopeVersion) body.textContent = "全文暂时无法读取。";
        }
      });
      item.append(details);
      memories.append(item);
    }
    memoryStatus.textContent = !offset && !items.length ? "没有匹配的记忆。" : "";
    if (published && query) {
      const status = mode === "ces" || mode === "deep6"
        ? (selection === "insufficient" ? "六路检索 · 候选不足，未执行 CES" : "六路检索 · CES 已执行")
        : (fallback === "index_incomplete" ? "索引准备中，已使用关键词检索" : "深搜暂不可用，已使用关键词检索");
      memoryStatus.textContent = [status, memoryStatus.textContent].filter(Boolean).join("。");
    }
    more.hidden = nextOffset === null;
  } catch (error) {
    if (version !== scopeVersion || requestVersion !== searchVersion) return;
    if (error.status === 409) {
      searchVersion++;
      nextOffset = null;
      more.hidden = true;
      memories.replaceChildren();
      memoryStatus.textContent = "搜索结果已变化或过期，请重新搜索以查看最新内容。";
    } else {
      memoryStatus.textContent = "暂时无法加载记忆，请重试。";
    }
  }
}

newSpace.addEventListener("click", () => {
  createStatus.textContent = "";
  if (spaceForm.hidden) {
    showKindHelp();
    newSpace.setAttribute("aria-expanded", "true");
    spaceForm.hidden = false;
    spaceForm.elements.name.focus();
  } else {
    closeSpaceForm();
  }
});
spaceForm.elements.kind.addEventListener("change", showKindHelp);
id("cancel-space").addEventListener("click", () => {
  closeSpaceForm();
  createStatus.textContent = "";
  newSpace.focus();
});
spaceForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const name = spaceForm.elements.name.value.trim();
  const kind = spaceForm.elements.kind.value;
  if (!name) {
    createStatus.textContent = "请输入空间名称。";
    return;
  }
  const existing = [...availableSpaces.values()].find((space) => space.owner && space.name === name);
  if (existing && existing.kind !== kind) {
    createStatus.textContent = "你已使用此名称创建另一个类型的空间，请换一个名称。";
    return;
  }
  const version = scopeVersion;
  const buttons = [newSpace, id("cancel-space"), spaceForm.querySelector("button[type=submit]"), spaces];
  for (const button of buttons) button.disabled = true;
  createStatus.textContent = "正在创建空间…";
  let created;
  try {
    created = await request(personalRoute, "POST", { name, kind });
  } catch {
    if (version === scopeVersion) createStatus.textContent = "未能创建空间，请重试。";
  } finally {
    if (version === scopeVersion) for (const button of buttons) button.disabled = false;
  }
  if (!created || version !== scopeVersion) return;
  closeSpaceForm();
  availableSpaces.set(created.space, { ...created, owner: true, role: "write" });
  renderSpacePicker(created.space);
  renderInvite();
  selectSpace();
  createStatus.textContent = existing ? `已选择「${created.name}」。` : `「${created.name}」已可使用。`;
  spaces.focus();
});

shareForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const member = shareForm.elements.member.value.trim();
  const kind = shareForm.elements.kind.value;
  if (!member || (kind === "user" && member === currentMember)) {
    memberStatus.textContent = "请输入另一位工作区成员的 CoForge 用户 ID。";
    return;
  }
  if (memberRoles.has(memberKey({ kind, member }))) {
    memberStatus.textContent = "该成员已有授权，可在成员列表中修改权限。";
    return;
  }
  void saveMember({ kind, member }, shareForm.elements.role.value, "已添加小组成员。", "add");
});

function submit(formId, messageTarget, failure, action) {
  id(formId).addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const button = form.querySelector("button");
    if (button.disabled) return;
    const version = scopeVersion;
    button.disabled = true;
    try {
      await action(form, spaces.value, version);
    } catch {
      if (version === scopeVersion) messageTarget.textContent = failure;
    } finally {
      if (version === scopeVersion) button.disabled = false;
    }
  });
}

const noteForm = id("private-note");
let noteRequest;

function resetNote() {
  noteForm.reset();
  noteForm.querySelector("fieldset").disabled = false;
  noteRequest = null;
  id("private-editor").open = false;
  id("note-status").textContent = "";
}

noteForm.addEventListener("input", () => {
  noteRequest = null;
  id("note-status").textContent = "";
});
noteForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const controls = noteForm.querySelector("fieldset");
  if (controls.disabled || id("private-editor").hidden) return;
  const version = scopeVersion;
  const space = spaces.value;
  const title = noteForm.elements.headline.value.trim();
  const body = noteForm.elements.body.value.trim();
  if (!title || !body) {
    id("note-status").textContent = "请填写标题和正文。";
    return;
  }
  controls.disabled = true;
  id("note-status").textContent = "正在保存…";
  try {
    noteRequest ??= crypto.randomUUID();
    await request(spaceRoute(space) + "/entries", "POST", { request_id: noteRequest, title, body });
    if (version !== scopeVersion) return;
    resetNote();
    id("search").reset();
    query = "";
    id("space-status").textContent = "私人笔记已保存，尚未发布到小组。";
    id("private-editor").querySelector("summary").focus();
    await showMemories(space, version);
  } catch {
    if (version === scopeVersion) id("note-status").textContent = "保存未确认，请重试。";
  } finally {
    if (version === scopeVersion) controls.disabled = false;
  }
});

submit("create-client", clientStatus, "未能生成客户端凭证，请重试。", async (form, space, version) => {
  hideToken();
  clientStatus.textContent = "正在生成客户端凭证…";
  const data = Object.fromEntries(new FormData(form));
  const client = await request(spaceRoute(space) + "/clients", "POST", data);
  if (version !== scopeVersion) return;
  form.reset();
  id("client-token").value = client.token;
  id("new-credential").hidden = false;
  clientStatus.textContent = "已生成客户端凭证。";
  await showClients(space, version);
});

submit("search", memoryStatus, "暂时无法加载记忆，请重试。", async (form, space, version) => {
  query = id("query").value.trim();
  published = id("published-search").checked;
  await showMemories(space, version);
});

spaces.addEventListener("change", () => {
  createStatus.textContent = "";
  selectSpace();
});
retrySpaces.addEventListener("click", () => void showSpaces());
retryMembers.addEventListener("click", () => void showMembers(spaces.value, scopeVersion));
retryClients.addEventListener("click", () => {
  clientStatus.textContent = "";
  void showClients(spaces.value, scopeVersion);
});
id("hide-token").addEventListener("click", hideToken);
more.addEventListener("click", async () => {
  if (nextOffset === null) return;
  const version = scopeVersion;
  more.disabled = true;
  try {
    await showMemories(spaces.value, version, nextOffset);
  } finally {
    if (version === scopeVersion) more.disabled = false;
  }
});

async function showSession() {
  try {
    const response = await fetch("/coforge/session", { credentials: "same-origin", cache: "no-store" });
    if (response.status === 401) {
      signedOut("使用 CoForge 账号进入所属工作区。");
      return;
    }
    if (!response.ok) throw new Error("Session unavailable");
    const { user } = await response.json();
    if (expectedWorkspace && user.workspace_id !== expectedWorkspace) {
      showWorkspaceMismatch(expectedWorkspace);
      return;
    }
    try {
      sessionStorage.removeItem(workspaceHintKey);
      sessionStorage.removeItem(memberHintKey + user.workspace_id);
    } catch {
      // The workspace hint is only used to steer navigation; CoForge verifies the session.
    }
    currentMember = user.sub;
    currentWorkspace = user.workspace_id;
    id("user").textContent = user.name || user.sub;
    id("workspace").textContent = user.workspace_slug || user.workspace_id;
    id("member-id").textContent = currentMember;
    id("logout").hidden = false;
    id("sign-in").hidden = true;
    id("personal-spaces").hidden = false;
    await showSpaces();
  } catch {
    signedOut("暂时无法检查登录状态，请稍后刷新重试。");
  }
}

id("logout").addEventListener("click", async () => {
  const logout = id("logout");
  logout.disabled = true;
  try {
    const response = await fetch("/coforge/logout", { method: "POST", credentials: "same-origin" });
    if (!response.ok) throw new Error("Logout failed");
    signedOut("你已退出 MARS。");
  } catch {
    id(id("sign-in").hidden ? "session-status" : "status").textContent = "退出未完成，请重试。";
  } finally {
    logout.disabled = false;
  }
});

void showSession();
