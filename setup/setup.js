"use strict";
const el = id => document.getElementById(id);
const key = location.hash.slice(1);
history.replaceState(null, "", "/");
let current, timer, busy = false;
function render(state) {
  const {plan, phase, message, result} = state;
  const ready = phase === "ready", running = phase === "running";
  const online = plan.missing !== null;
  el("models").replaceChildren();
  for (const [name, size] of Object.entries(plan.models)) {
    const row = document.createElement("div");
    row.className = "row";
    const label = document.createElement("div");
    label.textContent = name;
    const hint = document.createElement("small");
    hint.textContent = name.includes("embedding") ? "向量 · 语义召回" : "对话 · 证据排序";
    label.append(hint);
    const status = document.createElement("span");
    const installed = online && !plan.missing.includes(name);
    status.textContent = !online ? "待检测" : installed ? "已安装" : "约 " + size + " MB";
    if (installed) status.className = "available";
    row.append(label, status);
    el("models").append(row);
  }
  el("disk").hidden = !online || phase === "done";
  el("disk").textContent = plan.size ?
    `需下载约 ${plan.size} MB，请为模型和临时文件预留额外空间。用户目录所在磁盘可用 ${plan.free} MB，Ollama 可能使用其他磁盘。` :
    "已检测到两个本机模型，无需下载。";
  el("help").hidden = online;
  el("deps").hidden = plan.dependencies;
  el("refresh").disabled = running;
  el("local").hidden = !ready || !online || !plan.dependencies;
  el("local").textContent = plan.size ? "确认下载缺少的模型并验证" : "验证本机模型";
  el("existing").hidden = !plan.configured || !plan.dependencies || !ready;
  el("feedback").hidden = ready;
  el("feedback").className = phase;
  el("cancel").hidden = !running;
  el("skip").hidden = running || phase === "done";
  el("heading").textContent = running ? "正在准备模型" : phase === "done" ? "六路检索已验证" : "设置未完成";
  el("status").textContent = message || "";
  el("counts").replaceChildren();
  el("command").hidden = !result;
  if (result) {
    const names = {vector:"向量",bm:"BM25",entity:"实体",community:"社区",label:"标签",graph:"图谱"};
    for (const [id, name] of Object.entries(names)) {
      const badge = document.createElement("span");
      badge.textContent = name + " " + result.counts[id];
      el("counts").append(badge);
    }
    const selection = {retained:"保留初选", replaced:"补充了互补证据"}[result.selection] || "未完成互补选择";
    el("status").textContent = `已核对 ${result.verified} 条原文。实际模式 ${result.mode}，CES ${selection}（${result.selection}）。下方为各路候选数。请在同一环境中运行启动命令。`;
    el("command").textContent = result.command;
  }
}
async function update(action) {
  if (busy) {
    if (action === "cancel") setTimeout(() => update(action), 150);
    return;
  }
  busy = true;
  clearTimeout(timer);
  try {
    const headers = {"X-Setup": key};
    if (action) {
      const body = JSON.stringify({action, revision: current.revision, consent: action === "local" ? current.plan.missing : []});
      const response = await fetch("/action", {method:"POST", headers, body});
      if (!response.ok && response.status !== 409) throw new Error();
    }
    const response = await fetch("/state", {headers});
    if (!response.ok) throw new Error();
    current = await response.json();
    render(current);
    if (current.phase === "running") timer = setTimeout(() => update(), 500);
  } catch {
    el("feedback").hidden = false;
    el("heading").textContent = "无法连接设置页面";
    el("status").textContent = "请从终端重新打开安装链接。";
    el("counts").replaceChildren();
    el("command").hidden = true;
    for (const id of ["local","configured","cancel","refresh"]) el(id).hidden = true;
  } finally {
    busy = false;
  }
}
for (const id of ["local","configured","cancel","refresh"]) el(id).onclick = () => update(id);
update();
