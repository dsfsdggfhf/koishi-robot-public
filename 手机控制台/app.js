"use strict";

const $ = (id) => document.getElementById(id);
let csrf = "";
let readOnly = false;
let features = [];
let activeTab = "overview";
let toastTimer;
const nativePanel = Boolean(window.KoishiDevice);
let nextCall = 0;
const waiting = new Map();
function mobileCall(path,body=null) {
  return new Promise((resolve,reject)=>{
    const id=++nextCall;
    const timeout=setTimeout(()=>{
      waiting.delete(id);
      reject(new Error("没有收到结果，请刷新核对，避免重复操作。"));
    },45000);
    waiting.set(id,{resolve,reject,timeout});
    window.KoishiDevice.request(id,JSON.stringify({path,body}));
  });
}
window.resolveConsole=(id,answer)=>{
  const call=waiting.get(id);
  if(!call) return;
  clearTimeout(call.timeout);
  waiting.delete(id);
  try {
    const data=JSON.parse(answer);
    if(data.error) throw new Error(data.error);
    call.resolve(data);
  } catch(error) {call.reject(error);}
};

function toast(message, error = false) {
  const box = $("toast");
  box.textContent = String(message);
  box.classList.toggle("error", error);
  box.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => box.classList.add("hidden"), 5000);
}

async function request(path, method = "GET", body = null) {
  if(nativePanel) {
    if(path==="/api/session") return {logged_in:true,csrf:"device"};
    if(path==="/api/logout") { window.KoishiDevice.closeConsole(); return {}; }
    if(path==="/api/sessions") return {devices:[{device_name:"当前手机",current:true,read_only:false}]};
    if(path==="/api/logs?which=health") return mobileCall("health");
    if(path==="/api/logs?which=supervisor") return mobileCall("supervisor");
    if(method==="POST" && ["/api/feature","/api/setting","/api/robot"].includes(path)) {
      if(path==="/api/setting" && !confirm("确认保存电脑端参数？重启电脑端机器人后生效。")) throw new Error("已取消");
      return mobileCall(path.slice(5),body);
    }
    throw new Error("此项需在原连接方式下操作");
  }
  const headers = {"Accept": "application/json"};
  if (body !== null) headers["Content-Type"] = "application/json";
  if (method !== "GET" && csrf) headers["X-CSRF"] = csrf;
  const response = await fetch(path, {method, headers, credentials: "same-origin", body: body === null ? undefined : JSON.stringify(body), cache: "no-store"});
  let result;
  try { result = await response.json(); } catch { throw new Error("服务器返回格式不正确"); }
  if (!response.ok) {
    if (response.status === 401 && path !== "/api/login") showLogin();
    throw new Error(result.error || `请求失败 (${response.status})`);
  }
  return result;
}

function showLogin() {
  csrf = "";
  $("login-view").classList.remove("hidden");
  $("dashboard").classList.add("hidden");
  $("page-select").classList.add("hidden");
}

function showDashboard() {
  $("login-view").classList.add("hidden");
  $("dashboard").classList.remove("hidden");
  $("page-select").classList.remove("hidden");
  $("session-role").textContent = readOnly ? "本次登录：只读，不能修改设置或启停机器人。" : "本次登录：管理权限。登录将在12小时后过期。";
  for (const id of ["start-bot", "restart-bot", "stop-bot", "refresh-sessions"]) $(id).disabled = readOnly || nativePanel;
  if(nativePanel) {
    $("session-role").textContent="正在核对手机与服务状态";
    $("updated-at").textContent="正在连接云端和电脑，请稍候";
    const note=$("start-bot").closest("section")?.querySelector(".muted");
    if(note) note.textContent="此处只控制电脑端。返回首页可单独启停云端。";
  }
}

async function refreshSessions() {
  if (readOnly) { $("session-devices").replaceChildren(); return; }
  try {
    const result = await request("/api/sessions");
    const devices = (result.devices || []).map(device => {
      const line = row(device.device_name, `${device.current ? "当前设备 · " : ""}${device.read_only ? "只读" : "管理"}`);
      if (!device.current) {
        const button = document.createElement("button");
        button.type = "button"; button.className = "secondary"; button.textContent = "撤销登录";
        button.addEventListener("click", async () => {
          if (!confirm(`撤销“${device.device_name}”的登录？`)) return;
          try { await request("/api/session/revoke", "POST", {device_id: device.id}); await refreshSessions(); }
          catch (error) { toast(error.message, true); }
        });
        line.append(button);
      }
      return line;
    });
    $("session-devices").replaceChildren(...devices);
  } catch (error) { toast(error.message, true); }
}

function number(value) {
  return Number.isFinite(Number(value)) ? Number(value).toLocaleString("zh-CN") : "—";
}

function row(label, value, className = "kv-row") {
  const box = document.createElement("div");
  box.className = className;
  const name = document.createElement("span");
  name.textContent = label;
  const val = document.createElement("strong");
  val.textContent = value;
  box.append(name, val);
  return box;
}

function renderStatus(data) {
  const processes = data.processes || {};
  const supervisor = Boolean(processes.supervisor?.running);
  const run = Boolean(processes.run?.running);
  const state = supervisor && run ? "运行中" : supervisor ? "启动中或部分异常" : "未运行";
  $("overall-state").textContent = state;
  $("state-light").className = "state-light " + (supervisor && run ? "running" : supervisor ? "" : "stopped");
  $("updated-at").textContent = data.updated ? `数据更新：${data.updated.replace("T", " ")}` : "状态时间未知";
  const daily = data.daily || {};
  const usage = data.ai_usage || {};
  $("stat-comments").textContent = number(daily.comments || 0);
  $("stat-shares").textContent = number(daily.shares || 0);
  $("stat-calls").textContent = number(usage.calls || 0);
  $("stat-tokens").textContent = number(usage.input_tokens || 0);
  $("stat-output-tokens").textContent = number(usage.output_tokens || 0);
  $("stat-cached-tokens").textContent = number(usage.cached_tokens || 0);
  $("stat-fan-thanks").textContent = number(daily.fan_thanks || 0);
  const dailyExtra = Object.entries(daily).filter(([key]) => !["comments", "shares", "fan_thanks"].includes(key));
  $("daily-details").replaceChildren(...dailyExtra.map(([key, value]) => row(`今日 · ${key}`, number(value))));
  const actions = Object.entries(data.actions || {});
  $("action-details").replaceChildren(...(actions.length ? actions.map(([key, value]) => row(`动作 · ${key}`, number(value))) : [row("动作记录", "今日暂无记录")]));
  const alerts = Array.isArray(data.alerts) ? data.alerts : [];
  $("alerts").classList.toggle("hidden", alerts.length === 0);
  $("alerts").textContent = alerts.join("；");
  $("restart-note").classList.toggle("hidden", !data.pending_restart);
  $("last-operation").textContent = data.last_operation || "";
  const processNames = {supervisor:"守护进程", run:"主程序", "chat-run":"聊天进程", "health-run":"健康检查"};
  $("processes").replaceChildren(...Object.entries(processNames).map(([key, name]) => {
    const p = processes[key] || {};
    const item = row(name, p.running ? `运行中 · PID ${p.pid}` : "未运行", "process-item");
    item.lastChild.className = p.running ? "good" : "bad";
    return item;
  }));
  const rounds = Object.entries(data.rounds_24h || {});
  $("rounds").replaceChildren(...rounds.map(([mode, value]) => row(`${mode} 轮次`, `${number(value.rounds || 0)} 轮 · 成功 ${number(value.success || 0)} · 失败 ${number(value.failure || 0)}`)));
  const events = Object.entries(data.events_24h || {}).filter(([, value]) => Number(value) > 0);
  $("events").replaceChildren(...events.map(([key, value]) => row(key, number(value))));
  if (!rounds.length && !events.length) $("rounds").replaceChildren(row("记录", "过去 24 小时暂无轮次或事件"));
  const stale = data.stale_audio || {};
  const complete = stale.complete !== false;
  const environment = [row("磁盘剩余", data.disk_free_gb == null ? "—" : `${data.disk_free_gb} GB`), row("媒体缓存", complete ? `${(Number(stale.cache_bytes || 0) / 2**30).toFixed(2)} GB` : "盘点未完成"), row("待清理音频", complete ? `${(Number(stale.bytes || 0) / 2**30).toFixed(2)} GB · ${number(stale.files || 0)} 个` : "盘点未完成")];
  if (stale.scanned_at) environment.push(row("媒体盘点", `${stale.scanned_at.replace("T", " ")}${stale.cached ? ` · 缓存 ${number(stale.cache_age_seconds || 0)} 秒` : ""}`));
  if (stale.refresh_error) environment.push(row("盘点状态", complete ? "刷新失败，显示上次完整结果" : "盘点未完成，容量暂不可确认"));
  $("environment").replaceChildren(...environment);
}

const FEATURE_GROUPS = window.KOISHI_CATALOG || [];
if (nativePanel) {
  FEATURE_GROUPS.push(
    {page:"private",title:"私信表情包",summary:"配合私聊发送表情。",detail:"不改变用户自己的表情和拒收设置。",paths:["cloud.stickers"]},
    {page:"greetings",title:"节日与节气",summary:"控制节日、节气问候。",detail:"按原定时段和接收偏好执行。",paths:["cloud.events"]},
    {page:"greetings",title:"个人提醒",summary:"用户订阅的定时提醒。",detail:"仅影响之后的投递，关闭不会清除订阅。",paths:["cloud.reminders"]}
  );
  for(const group of FEATURE_GROUPS) {
    if(group.paths.includes("birthday_reminder")) {
      group.title="生日祝福总开关";
      group.summary="关闭后生日文字、故事和贺卡都不再发送。";
      group.detail="生日故事与生日贺卡可以单独关闭。";
    }
    if(group.paths.includes("interactive_chat")) {
      group.title="电脑端互动与补查";
      group.summary="控制电脑上的评论互动和漏消息补查，私信由云端处理。";
    }
    if(group.paths.includes("interactive_chat.private_messages"))
      group.detail="关闭日常回复后仍处理拒收请求。识图和表情需要日常私信开启。";
  }
  $("logout").textContent="返回运行控制";
  $("refresh-sessions").hidden=true;
  $("session-role").nextElementSibling.textContent="此设备通过独立密钥连接。网页配对码和网页会话不在这里管理。";
  document.querySelector(".gallery-link").removeAttribute("target");
}
const FEATURE_PAGES = new Set(["private", "comments", "greetings", "birthdays", "content", "station", "persona", "knowledge", "learning", "media", "recognition", "safety", "health"]);

function renderFeatures() {
  $("feature-search").placeholder="搜索 "+features.length+" 个功能开关";
  const query = $("feature-search").value.trim().toLowerCase();
  $("feature-count").textContent = `${features.length} 项 · ${FEATURE_GROUPS.length} 组`;
  const byPath = new Map(features.map(item => [item.path, item]));
  for (const page of FEATURE_PAGES) {
    const containers = [];
    for (const meta of FEATURE_GROUPS.filter(item => item.page === page)) {
      const items = meta.paths.map(path => byPath.get(path)).filter(Boolean);
      if (!items.length) continue;
      if (query && !`${meta.title} ${meta.summary} ${meta.detail} ${items.map(item => `${item.label} ${item.path}`).join(" ")}`.toLowerCase().includes(query)) continue;
      const group = document.createElement("details");
      group.className = "feature-group";
      group.open = Boolean(query);
      const heading = document.createElement("summary");
      const title = document.createElement("strong");
      title.textContent = meta.title;
      const count = document.createElement("span");
      count.textContent = `${items.length} 项`;
      heading.append(title, count);
      const intro = document.createElement("p");
      intro.className = "group-intro";
      intro.textContent = meta.summary;
      const detail = document.createElement("p");
      detail.className = "group-detail";
      detail.textContent = meta.detail;
      group.append(heading, intro, detail);
      for (const item of items) {
        const line = document.createElement("label");
        line.className = "feature-row";
        const info = document.createElement("span");
        const label = document.createElement("span");
        label.className = "feature-label";
        label.textContent = nativePanel ? (item.side==="cloud" ? "云端 · " : "电脑 · ")+item.label : item.label;
        const path = document.createElement("span");
        path.className = "feature-path";
        path.textContent = nativePanel ? (item.side==="cloud" ? "云端 · 后续任务生效" : "电脑端 · 保存后重启机器人") : item.path;
        info.append(label, path);
        const checkbox = document.createElement("input");
        checkbox.type = "checkbox";
        checkbox.checked = item.enabled;
        checkbox.disabled = readOnly;
        checkbox.setAttribute("aria-label", `${item.label} 开关`);
        checkbox.addEventListener("change", async () => {
          const intended = checkbox.checked;
          if(nativePanel && !confirm('确认'+(intended?'开启':'关闭')+'「'+item.label+'」？\n'+path.textContent)) {
            checkbox.checked=!intended; return;
          }
          checkbox.disabled = true;
          try {
            const result = await request("/api/feature", "POST", {path:item.path, enabled:intended});
            item.enabled = intended;
            toast(result.message);
            if(result.restart_required !== false) $("restart-note").classList.remove("hidden");
          } catch (error) { checkbox.checked = !intended; toast(error.message, true); }
          finally { checkbox.disabled = false; }
        });
        line.append(info, checkbox);
        group.append(line);
      }
      containers.push(group);
    }
    if (!containers.length) containers.push(row("本页", query ? "没有匹配功能；可切换目录查看" : "暂无开关"));
    $(`features-${page}`).replaceChildren(...containers);
  }
}

function renderSettings(data) {
  const rowBox = $("dry-run-row");
  const info = document.createElement("div");
  info.className = "setting-info";
  const title = document.createElement("strong");
  title.textContent = "预演模式";
  const sub = document.createElement("small");
  sub.textContent = "开启后电脑端仅预演，云端运行状态不受影响";
  info.append(title, sub);
  const toggle = document.createElement("input");
  toggle.type = "checkbox";
  toggle.checked = Boolean(data.dry_run);
  toggle.disabled = readOnly;
  toggle.setAttribute("aria-label", "预演模式");
  toggle.addEventListener("change", async () => {
    const wanted = toggle.checked;
    toggle.disabled = true;
    try {
      const result = await request("/api/setting", "POST", {key:"dry_run", value:wanted});
      toast(result.message);
      $("restart-note").classList.remove("hidden");
    } catch (error) { toggle.checked = !wanted; toast(error.message, true); }
    finally { toggle.disabled = false; }
  });
  rowBox.replaceChildren(info, toggle);
  const limits = [];
  for (const [key, item] of Object.entries(data.limits || {})) {
    const line = document.createElement("div");
    line.className = "setting-row";
    const label = document.createElement("label");
    label.className = "setting-info";
    label.textContent = item.label;
    const input = document.createElement("input");
    input.type = "number"; input.min = String(item.min); input.max = String(item.max); input.step = "1";
    input.value = String(item.value); input.setAttribute("aria-label", item.label);
    input.disabled = readOnly;
    input.addEventListener("change", async () => {
      const value = Number(input.value);
      if (!Number.isInteger(value) || value < item.min || value > item.max) { input.value = String(item.value); toast(`请输入 ${item.min}～${item.max} 之间的整数`, true); return; }
      input.disabled = true;
      try { const result = await request("/api/setting", "POST", {key, value}); item.value = value; toast(result.message); $("restart-note").classList.remove("hidden"); }
      catch (error) { input.value = String(item.value); toast(error.message, true); }
      finally { input.disabled = false; }
    });
    line.append(label, input); limits.push(line);
  }
  $("limit-settings").replaceChildren(...limits);
}

async function refresh() {
  if (!csrf || $("refresh").disabled) return;
  $("refresh").disabled = true;
  try {
    if(nativePanel) {
      const data=await mobileCall("snapshot");
      features=data.features || [];
      $("feature-search").disabled=false;
      renderFeatures();
      const offline=!!data.offline;
      const cloudState={running:"运行中",stopped:"已暂停",partial:"需检查"}[data.cloud?.state]||"状态未知";
      $("session-role").textContent="本机授权管理 · 云端"+cloudState;
      $("restart-note").textContent="电脑配置已保存。重启电脑端机器人后生效。";
      for(const id of ["start-bot","restart-bot","stop-bot","log-health","log-supervisor"]) $(id).disabled=offline;
      if(offline) {
        $("overall-state").textContent="电脑未连接";
        $("state-light").className="state-light stopped";
        $("updated-at").textContent="云端"+cloudState+" · 仅显示云端开关";
        $("dry-run-row")?.replaceChildren();
        $("limit-settings").replaceChildren();
        $("tab-settings").querySelectorAll("input").forEach(el=>el.disabled=true);
        $("tab-overview").querySelectorAll("article,section").forEach(el=>el.hidden=true);
        $("alerts").textContent="电脑未连接，云端开关仍可管理。";
        $("alerts").classList.remove("hidden");
      } else {
        $("tab-overview").querySelectorAll("article,section").forEach(el=>el.hidden=false);
        renderStatus(data.status);
        renderSettings(data.settings);
        $("updated-at").textContent="云端"+cloudState+" · "+features.length+" 个开关";
      }
      return;
    }
    const [status, featureData, settings] = await Promise.all([request("/api/status"), request("/api/features"), request("/api/settings")]);
    renderStatus(status);
    features = featureData.features || [];
    renderFeatures();
    renderSettings(settings);
  } catch (error) {
    if(nativePanel) {
      $("overall-state").textContent="连接待确认";
      $("updated-at").textContent=error.message;
      $("state-light").className="state-light";
      document.querySelectorAll("#dashboard input:not([type=search])").forEach(el=>el.disabled=true);
      for(const id of ["start-bot","restart-bot","stop-bot"]) $(id).disabled=true;
    }
    toast(error.message, true);
  }
  finally { $("refresh").disabled = false; }
}

function switchTab(name) {
  activeTab = name;
  for (const button of document.querySelectorAll(".tabs button")) button.classList.toggle("active", button.dataset.tab === name);
  for (const section of document.querySelectorAll(".tab-content")) section.classList.toggle("hidden", section.id !== `tab-${name}`);
  $("feature-toolbar").classList.toggle("hidden", !FEATURE_PAGES.has(name));
  $("page-select").value = name;
  const page = PAGES[name] || PAGES.overview;
  $("hero-title").textContent = page.title;
  $("hero-subtitle").textContent = page.subtitle;
  $("hero-eyebrow").textContent = page.eyebrow;
  const stage = document.querySelector(".character-stage");
  stage.dataset.art = name;
  const selectedArt = name === "media" ? (mediaArt || page.art) : name === "persona" ? (personaArt || page.art) : page.art;
  for (const id of ["art-base", "art-hair", "art-sleeves", "art-skirt"]) $(id).src = selectedArt;
  stage.classList.remove("enter");
  void stage.offsetWidth;
  stage.classList.add("enter");
}

const PAGES = {
  overview: {title:"概况", subtitle:"看见今天发生的事", eyebrow:"KOISHI · CONTROL", art:"/koishi-dance.png"},
  private: {title:"私信", subtitle:"聊天与私信回复", eyebrow:"KOISHI · MESSAGE", art:"/koishi-interaction.png"},
  comments: {title:"评论", subtitle:"公开互动与 @ 回复", eyebrow:"KOISHI · TALK", art:"/koishi-welcome.png"},
  greetings: {title:"问候", subtitle:"早晚安与新粉", eyebrow:"KOISHI · HELLO", art:"/koishi-greetings.png"},
  birthdays: {title:"生日", subtitle:"提醒、故事和贺卡", eyebrow:"KOISHI · WISH", art:"/koishi-content.png"},
  content: {title:"创作", subtitle:"周期内容与素材", eyebrow:"KOISHI · CREATE", art:"/koishi-writing.png"},
  station: {title:"小站", subtitle:"小站内容和评论", eyebrow:"KOISHI · COMMUNITY", art:"/koishi-station.png"},
  persona: {title:"人格", subtitle:"恋恋的表达方式", eyebrow:"KOISHI · PERSONA", art:"/koishi-aristocrat.png"},
  knowledge: {title:"知识", subtitle:"东方资料与问答", eyebrow:"KOISHI · KNOW", art:"/koishi-learning.png"},
  learning: {title:"学习", subtitle:"长期积累与记忆", eyebrow:"KOISHI · LEARN", art:"/koishi-longlearning.png"},
  media: {title:"媒体", subtitle:"视频理解与下载", eyebrow:"KOISHI · MEDIA", art:"/koishi-swim-emerald.png"},
  recognition: {title:"识图", subtitle:"角色与样本识别", eyebrow:"KOISHI · VISION", art:"/koishi-media.png"},
  safety: {title:"安全", subtitle:"规则与内容检查", eyebrow:"KOISHI · GUARD", art:"/koishi-safety.png"},
  health: {title:"健康", subtitle:"运行巡检和心跳", eyebrow:"KOISHI · HEALTH", art:"/koishi-health.png"},
  settings: {title:"设置", subtitle:"调整节奏与限额", eyebrow:"KOISHI · TUNE", art:"/koishi-settings.png"},
  logs: {title:"日志", subtitle:"追踪运行痕迹", eyebrow:"KOISHI · HISTORY", art:"/koishi-logs.png"},
};
let mediaArt = "";
let personaArt = "";

document.querySelectorAll(".tabs button").forEach(button => button.addEventListener("click", () => switchTab(button.dataset.tab)));
$("page-select").addEventListener("change", event => switchTab(event.target.value));
document.querySelectorAll("[data-art-choice]").forEach(button => button.addEventListener("click", () => {
  mediaArt = button.dataset.artChoice;
  for (const item of document.querySelectorAll("[data-art-choice]")) item.classList.toggle("active", item === button);
  switchTab("media");
}));
document.querySelectorAll("[data-persona-art]").forEach(button => button.addEventListener("click", () => {
  personaArt = button.dataset.personaArt;
  for (const item of document.querySelectorAll("[data-persona-art]")) item.classList.toggle("active", item === button);
  switchTab("persona");
}));
$("feature-search").addEventListener("input", renderFeatures);
$("refresh").addEventListener("click", refresh);
$("login-form").addEventListener("submit", async event => {
  event.preventDefault();
  const button = event.currentTarget.querySelector("button");
  button.disabled = true;
  try {
    const result = await request("/api/login", "POST", {code: $("pairing-code").value, device_name: $("device-name").value, read_only: $("login-read-only").checked});
    csrf = result.csrf;
    readOnly = Boolean(result.read_only);
    $("pairing-code").value = "";
    showDashboard();
    await refresh();
    await refreshSessions();
  } catch (error) { toast(error.message, true); }
  finally { button.disabled = false; }
});
$("logout").addEventListener("click", async () => {
  try { await request("/api/logout", "POST", {}); showLogin(); toast("已退出登录"); }
  catch (error) { toast(error.message, true); }
});
$("refresh-sessions").addEventListener("click", refreshSessions);
for (const [id, action, label] of [["start-bot","start","启动"],["restart-bot","restart","重启"],["stop-bot","stop","停止"]]) {
  $(id).addEventListener("click", async () => {
    if (!confirm(`确定${label}电脑端社交机器人吗？`)) return;
    const button = $(id); button.disabled = true;
    try { const result = await request("/api/robot", "POST", {action}); toast(result.message); await refresh(); }
    catch (error) { toast(error.message, true); }
    finally { button.disabled = false; }
  });
}
async function loadLog(which) {
  try {
    const result = await request(`/api/logs?which=${encodeURIComponent(which)}`);
    $("log-content").textContent = (result.lines || []).join("\n") || "暂无日志。";
  } catch (error) { toast(error.message, true); }
}
$("log-supervisor").addEventListener("click", () => loadLog("supervisor"));
$("log-health").addEventListener("click", () => loadLog("health"));
if (!nativePanel) setInterval(() => { if (!document.hidden && csrf) refresh(); }, 30000);
if (!nativePanel && "serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
function openActivity(standalone=false) {
  const dialog = document.createElement("dialog");
  dialog.className = "interaction-feed";
  function add(parent, tag, text, className="") {
    const el = document.createElement(tag);
    if (className) el.className = className;
    el.textContent = text;
    parent.append(el);
    return el;
  }
  const head = add(dialog, "header", "");
  const bar = add(head, "div", "", "feed-row");
  const back = add(bar, "button", "返回");
  add(bar, "h2", "最近评论与回复");
  const refreshButton = add(bar, "button", "刷新");
  const filters = add(head, "div", "", "feed-row");
  const status = add(dialog, "p", "正在读取电脑端的公开互动…", "feed-note");
  const list = add(dialog, "section", "");
  let rows = [], mode = "all";
  const labels = {comment:"视频评论", reply:"评论区回复", dynamic:"动态回复", mention:"@ 回复"};
  function show() {
    const selected = rows.filter(row => mode==="all" || (mode==="comment") === (row.kind==="comment"));
    list.replaceChildren();
    for (const row of selected) {
      const item = add(list, "article", "");
      const meta = add(item, "div", "", "feed-row");
      add(meta, "strong", labels[row.kind] || "公开互动");
      add(meta, "time", row.time.slice(5,16).replace("T"," "));
      if (row.title) add(item, "h3", row.title);
      if (row.original) add(item, "blockquote", row.original);
      if (row.kind !== "comment") add(item, "small", row.excerpt ? "恋恋的回复 · 节选" : "恋恋的回复");
      add(item, "p", row.text);
    }
    status.textContent = selected.length ? "最近 " + selected.length + " 条 · 北京时间 · 仅展示可核对的公开互动"
      : "此分类暂时没有可核对的公开互动。";
  }
  for (const [name, label] of [["all","全部"],["comment","主动评论"],["replies","回复"]]) {
    const btn = add(filters, "button", label);
    btn.setAttribute("aria-pressed", String(mode===name));
    btn.onclick = () => {
      mode=name;
      for (const b of filters.children) b.setAttribute("aria-pressed", String(b===btn));
      show();
      dialog.scrollTop=0;
    };
  }
  async function load() {
    refreshButton.disabled = true;
    for (const b of filters.children) b.disabled=true;
    status.textContent="正在读取电脑端的公开互动…";
    rows=[];
    list.replaceChildren();
    try {
      const data = await mobileCall("comments");
      rows = data.items || [];
      show();
    } catch(error) {
      status.textContent = error.message;
    } finally {
      refreshButton.disabled=false;
      for (const b of filters.children) b.disabled=!rows.length;
    }
  }
  back.onclick=()=>dialog.close();
  dialog.onclose=()=>{
    dialog.remove();
    if(standalone) window.KoishiDevice.closeConsole();
  };
  refreshButton.onclick=load;
  document.body.append(dialog);
  dialog.showModal();
  load();
}
if (nativePanel) {
  const recentButton = document.createElement("button");
  recentButton.textContent="最近评论与回复  ›";
  recentButton.className="feed-open";
  recentButton.onclick=()=>openActivity();
  $("tab-comments").prepend(recentButton);
}
if (nativePanel && location.hash==="#comments") openActivity(true);
else request("/api/session").then(result => {
  if (result.logged_in) { csrf = result.csrf; readOnly = Boolean(result.read_only); showDashboard(); refresh(); refreshSessions(); }
  else showLogin();
}).catch(error => { showLogin(); toast(error.message, true); });
