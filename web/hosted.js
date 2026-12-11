const id = (value) => document.getElementById(value);
const status = id("status");
const login = id("login");
const logout = id("logout");

function signedOut(message) {
  id("heading").textContent = "登录 MARS";
  id("account").hidden = true;
  logout.hidden = true;
  login.hidden = false;
  status.textContent = message;
}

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
    id("account").hidden = false;
    logout.hidden = false;
    login.hidden = true;
  } catch {
    signedOut("暂时无法检查登录状态，可以重新登录。");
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
