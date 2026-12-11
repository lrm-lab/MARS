const id = (value) => document.getElementById(value);
const status = id("status");
const login = id("login");
const logout = id("logout");
const spaces = id("spaces");
const spaceStatus = id("space-status");
const memories = id("memories");
const personalRoute = "/coforge/personal-spaces";
let scopeVersion = 0;
let searchVersion = 0;
let nextOffset = null;
let query = "";
let availableSpaces = new Map();

function hideToken() {
  id("client-token").value = "";
  id("new-credential").hidden = true;
}

function signedOut(message) {
  scopeVersion++;
  hideToken();
  id("personal-spaces").hidden = true;
  id("clients").replaceChildren();
  id("members").replaceChildren();
  memories.replaceChildren();
  spaces.replaceChildren();
  availableSpaces.clear();
  id("heading").textContent = "登录 MARS";
  id("account").hidden = true;
  logout.hidden = true;
  login.hidden = false;
  status.textContent = message;
}

async function request(path, method = "GET", body) {
  const response = await fetch(path, {
    method,
    credentials: "same-origin",
    cache: "no-store",
    ...(body ? { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {}),
  });
  if (response.status === 401) signedOut("请重新登录 CoForge。");
  if (!response.ok) throw new Error("request failed");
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

async function showSpaces(selected) {
  const current = scopeVersion;
  const { items } = await request(personalRoute);
  if (current !== scopeVersion) return;
  availableSpaces = new Map(items.map((item) => [item.space, item]));
  spaces.replaceChildren(...items.map(({ name, space, kind }) =>
    new Option(kind === "shared" ? name + " · 协作" : name, space)));
  id("space-picker").hidden = items.length === 0;
  id("personal-spaces").hidden = false;
  if (items.some(({ space }) => space === selected)) spaces.value = selected;
  await selectSpace();
}

async function selectSpace() {
  const version = ++scopeVersion;
  const space = spaces.value;
  const profile = availableSpaces.get(space);
  query = "";
  id("query").value = "";
  hideToken();
  id("space-panel").hidden = !space;
  id("endpoint").textContent = window.location.origin;
  id("space-id").textContent = space;
  id("clients").replaceChildren();
  id("members").replaceChildren();
  memories.replaceChildren();
  id("more").hidden = true;
  const canShare = profile?.kind === "shared" && profile.owner;
  id("sharing").hidden = !canShare;
  id("client-write").disabled = profile?.role !== "write";
  if (id("client-write").disabled) id("create-client").elements.role.value = "read";
  spaceStatus.textContent = space ? "" : "创建一个空间后即可连接客户端。";
  if (!space) return;
  await Promise.all([showClients(space, version), showMemories(space, version),
    canShare ? showMembers(space, version) : undefined]);
}

async function showMembers(space, version) {
  const route = spaceRoute(space) + "/members";
  const { items } = await request(route);
  if (version !== scopeVersion) return;
  id("members").replaceChildren(...items.map(({ member, role }) => {
    const item = element("li", "");
    const revoke = element("button", "移除");
    revoke.type = "button";
    revoke.className = "button secondary";
    revoke.setAttribute("aria-label", `移除 ${member} 的空间授权`);
    revoke.addEventListener("click", async () => {
      revoke.disabled = true;
      try {
        await request(route, "POST", { member, role: null });
        if (version !== scopeVersion) return;
        await showMembers(space, version);
        spaceStatus.textContent = "已移除该协作者的空间授权。";
      } catch {
        if (version === scopeVersion) spaceStatus.textContent = "移除失败，请重试。";
      } finally {
        revoke.disabled = false;
      }
    });
    item.append(element("span", `${member} · ${role === "write" ? "读写" : "只读"}`), revoke);
    return item;
  }));
}

async function showClients(space, version) {
  const route = spaceRoute(space) + "/clients";
  const { items } = await request(route);
  if (version !== scopeVersion) return;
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
        if (version === scopeVersion) {
          hideToken();
          await showClients(space, version);
          spaceStatus.textContent = "已撤销客户端凭证。";
        }
      } catch {
        if (version === scopeVersion) spaceStatus.textContent = "撤销失败，请重试。";
      } finally {
        revoke.disabled = false;
      }
    });
    item.append(element("span", `${name} · ${role === "write" ? "读写" : "只读"}`), revoke);
    return item;
  }));
}

async function showMemories(space, version, offset = 0) {
  if (!offset) searchVersion++;
  const requestVersion = searchVersion;
  const route = spaceRoute(space) + "/entries";
  const params = new URLSearchParams({ q: query, limit: "10", offset: String(offset) });
  if (!offset) id("more").hidden = true;
  if (!offset) memories.replaceChildren();
  const { items, next_offset } = await request(route + "?" + params);
  if (version !== scopeVersion || requestVersion !== searchVersion) return;
  nextOffset = next_offset;
  for (const { id: entry, title, excerpt } of items) {
    const item = element("li", "");
    const details = element("details", "");
    const body = element("p", excerpt);
    details.append(element("summary", title), body);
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
  if (!offset && !items.length) memories.append(element("li", "没有匹配的记忆。"));
  id("more").hidden = nextOffset === null;
}

function reportSpaceError() {
  if (!id("personal-spaces").hidden) spaceStatus.textContent = "操作暂未完成，请重试。";
}

function submit(formId, action) {
  id(formId).addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const button = form.querySelector("button");
    button.disabled = true;
    try {
      await action(form);
    } catch {
      reportSpaceError();
    } finally {
      button.disabled = false;
    }
  });
}

submit("create-space", async (form) => {
  const version = scopeVersion;
  const { space } = await request(personalRoute, "POST", Object.fromEntries(new FormData(form)));
  if (version !== scopeVersion) return;
  form.reset();
  await showSpaces(space);
});

submit("share-space", async (form) => {
  const space = spaces.value;
  const version = scopeVersion;
  await request(spaceRoute(space) + "/members", "POST", Object.fromEntries(new FormData(form)));
  if (version !== scopeVersion) return;
  form.reset();
  await showMembers(space, version);
  spaceStatus.textContent = "已保存空间授权。";
});

submit("create-client", async (form) => {
  const space = spaces.value;
  const version = scopeVersion;
  hideToken();
  const data = Object.fromEntries(new FormData(form));
  const client = await request(spaceRoute(space) + "/clients", "POST", data);
  if (version !== scopeVersion) return;
  form.reset();
  id("client-token").value = client.token;
  id("new-credential").hidden = false;
  await showClients(space, version);
});

submit("search", async () => {
  query = id("query").value.trim();
  await showMemories(spaces.value, scopeVersion);
});

spaces.addEventListener("change", () => void selectSpace().catch(reportSpaceError));
id("hide-token").addEventListener("click", hideToken);
id("more").addEventListener("click", async (event) => {
  if (nextOffset === null) return;
  const button = event.currentTarget;
  button.disabled = true;
  try {
    await showMemories(spaces.value, scopeVersion, nextOffset);
  } catch {
    reportSpaceError();
  } finally {
    button.disabled = false;
  }
});

async function showSession() {
  try {
    const response = await fetch("/coforge/session", { credentials: "same-origin", cache: "no-store" });
    if (response.status === 401) {
      signedOut("使用 CoForge 账号进入所属工作区。");
      return;
    }
    if (!response.ok) throw new Error("session unavailable");
    const { user } = await response.json();
    id("heading").textContent = "已登录";
    status.textContent = "已通过 CoForge 验证身份。";
    id("user").textContent = user.name || user.sub;
    id("workspace").textContent = user.workspace_slug || user.workspace_id;
    id("member-id").textContent = user.sub;
    id("account").hidden = false;
    logout.hidden = false;
    login.hidden = true;
    id("personal-spaces").hidden = false;
    await showSpaces().catch(reportSpaceError);
  } catch {
    signedOut("暂时无法检查登录状态，请稍后刷新重试。");
  }
}

logout.addEventListener("click", async () => {
  logout.disabled = true;
  try {
    const response = await fetch("/coforge/logout", { method: "POST", credentials: "same-origin" });
    if (!response.ok) throw new Error("logout failed");
    signedOut("你已退出 MARS。");
  } catch {
    status.textContent = "退出未完成，请重试。";
  } finally {
    logout.disabled = false;
  }
});

void showSession();
