/* OTA 控制台前端 — 零依赖，配套标准库 Web 服务 */
(function () {
"use strict";

var S = {
  meta: null, overview: null, instances: [], archives: [], runs: [], audit: null,
  auditRecent: null, auditPageData: null, bundleResult: null,
  plan: null, files: [], cfgFiles: [], scripts: null, rules: null, types: [], bundles: [],
  manifests: [], ops: null, cascadeProbe: {scope: {}, timeout: 30, jobId: "", result: null, polling: false},
  caps: null, catalog: [], current: null, view: "dash", auto: true, busy: false,
  filters: { inst: "", instState: "all", arch: "", run: "", runState: "all", runInstance: "",
             auditType: "", auditActor: "", auditQ: "", code: "" },
  auditPage: 0, auditPerPage: 50, auditScope: "active", simHistory: [], simResult: null, simScenario: "", timeline: null
};

var PAGES = {
  dash: ["仪表盘", "全局状态、级联视图与最近活动"],
  devices: ["设备清单", "按实例查看目标的活跃状态、版本与升级进度"],
  instances: ["实例", "同类型设备共享的 OTA 实例、策略与成员"],
  archives: ["版本档", "已发布版本、兼容性与版本集解析"],
  runs: ["升级中心", "按实例查看升级切换单、进度与异常设备"],
  audit: ["审计", "哈希链事件、分页检索、导出与集中对账"],
  config: ["配置中心", "规则、类型模板、实例、版本档与脚本集的查看与编辑"],
  ops: ["节点与运行监控", "远程预检、任务回执与执行状态"],
  system: ["系统能力", "错误码目录、插件 / 传输 / 通知与执行器状态"],
  bundle: ["迁移包", "实例定义打包、逐文件校验与导入"],
  simulation: ["模拟控制台", "确定性虚拟时钟与离散事件场景"]
};

var BADGE = {
  SUCCESS: "ok", FAILED: "err", DEGRADED: "err", ABORTED: "err", REJECTED: "err",
  CANCELLED: "", PENDING: "", RUNNING: "accent", RETRYING: "warn",
  WAIT_CONFIRM: "warn", APPROVED: "ok", UNKNOWN: "",
  INFO: "info", WARN: "warn", ERROR: "err", CRITICAL: "err"
};

var EVENT_LABEL = {
  campaign_unmatched: "未匹配的下级回执", campaign_received: "收到升级请求", campaign_result: "升级请求回执",
  run_created: "创建切换单", run_approved: "审批通过", run_rejected: "审批拒绝",
  run_closed: "切换单关闭", run_aborted: "切换单中止", task_success: "任务成功",
  task_failed: "任务失败", task_retry: "任务重试", task_timeout: "任务超时",
  wait_confirm: "转人工确认", alert_raised: "告警触发", precheck_passed: "前置校验通过",
  precheck_rejected: "前置校验拒绝", progress_reported: "进度上报",
  late_result_dropped: "迟到帧丢弃", duplicate_dropped: "幂等帧丢弃",
  stale_result_dropped: "旧帧丢弃", target_pointer_advanced: "版本指针推进",
  device_activity: "设备活跃状态变化", device_probe_failed: "设备探测失败",
  control_uncertain: "等待核实控制结果", program_stopped: "程序已停止",
  instance_checked: "实例接入检查", field_hold: "保留现场资源", field_resolved: "现场核实完成", field_query: "复查现场", field_observed: "复查结果",
  program_call: "调用程序", control_requested: "提交控制请求", program_hook: "执行回调",
  program_started: "开始执行脚本集", instance_unlocked: "实例解锁", instance_created: "实例创建",
  instance_registered: "实例注册", instance_update_rejected: "实例更新被拒",
  archive_published: "版本档发布", versions_gc: "版本回收",
  config_reloaded: "配置重载", config_saved: "配置保存",
  child_status_reported: "子节点上报", child_view_stale: "子节点过期",
  child_view_recovered: "子节点恢复", rollback_confirmed: "确认回退",
  // 自动回退（v2.12.7 让 rollback_mode=auto 真的生效后新增的两类事件）
  auto_rollback_started: "自动回退已发起", auto_rollback_failed: "自动回退未发起",
  wave_evaluated: "波次评估", result_rejected_no_precheck: "无前置校验回传被拒",
  instance_config_saved: "实例配置保存", instance_config_deleted: "实例配置删除",
  abort_requested: "请求中止", audit_batch_uploaded: "审计批次导入",
  config_changed: "配置变更", daemon_step: "守护循环", daemon_step_error: "守护异常",
  instance_locked: "实例锁定", run_aborted: "切换单中止", run_degraded: "切换单降级",
  task_claimed: "任务领取", task_released: "任务释放",
  config_file_saved: "配置文件保存", config_file_deleted: "配置文件删除",
  script_file_saved: "脚本文件保存", script_set_created: "脚本集创建",
  script_set_imported: "脚本集导入", script_set_deleted: "脚本集删除",
  // 表单保存模板（v2.12.8）：与"手改 YAML"区分开，否则审计里分不清
  // 这次改动是界面表单还是有人直接编辑了文件。
  config_template_saved: "模板表单保存",
    archive_deleted: "版本档删除",
    settings_updated: "设置变更",
  // v2.12 新增的事件：漏翻译会让审计列表直接显示英文原名。
  // tests/test_web_parity.py::EventLabels 会比对后端全部事件类型，漏了直接红。
  audit_segment_start: "审计段封存", audit_cursor_reset: "上报游标重置",
  cursor_save_failed: "游标保存失败", script_selftest_run: "脚本接入自检",
  notify_failed: "通知发送失败", retry_resumed: "重试恢复"
};

/* 状态枚举的中文名已全部挪到 text.js 的 ENUM（run_status / task_state /
   approval_state / alert_level）。界面是中文的，但排查时要能对回英文枚举 ——
   所以中文放可见文字，英文放 title（见 badge()），鼠标停一下就能看到。
   UNKNOWN 在级联语义里是"还没有子节点上报"，不是"出错"，text.js 里单独给说法。 */
/* 状态徽标的中文名。这张表原来在 app.js 里另写了一份（STATUS_LABEL），
   和 text.js 的 ENUM 三处重叠：加一个状态要记着改两张表，漏一边界面就冒英文。
   现在只保留 text.js 一处，这里只是转发 + 兜住空值。 */
function statusLabel(s) {
  if (!s) return "未上报";
  if (T.statusLabel) return T.statusLabel(s);
  return s;
}

var ICONS = {
  box: '<svg viewBox="0 0 24 24"><path d="M21 8l-9-5-9 5v8l9 5 9-5V8z"/><path d="M3 8l9 5 9-5"/><path d="M12 13v8"/></svg>',
  layers: '<svg viewBox="0 0 24 24"><path d="M12 2 2 7l10 5 10-5-10-5z"/><path d="M2 12l10 5 10-5"/><path d="M2 17l10 5 10-5"/></svg>',
  refresh: '<svg viewBox="0 0 24 24"><path d="M21 2v6h-6"/><path d="M3 12a9 9 0 0 1 15-6.7L21 8"/><path d="M3 22v-6h6"/><path d="M21 12a9 9 0 0 1-15 6.7L3 16"/></svg>',
  audit: '<svg viewBox="0 0 24 24"><path d="M9 5H7a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-2"/><rect x="9" y="3" width="6" height="4" rx="1"/><path d="M9 12h6M9 16h6"/></svg>',
  activity: '<svg viewBox="0 0 24 24"><path d="M22 12h-4l-3 9L9 3l-3 9H2"/></svg>',
  cpu: '<svg viewBox="0 0 24 24"><rect x="5" y="5" width="14" height="14" rx="2"/><rect x="9" y="9" width="6" height="6" rx="1"/><path d="M9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3"/></svg>',
  package: '<svg viewBox="0 0 24 24"><path d="M21 8l-9-5-9 5v8l9 5 9-5V8z"/><path d="M3.3 7.5 12 12l8.7-4.5"/><path d="M12 22V12"/></svg>',
  play: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M10 8.5l6 3.5-6 3.5v-7z"/></svg>',
  plus: '<svg viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg>',
  download: '<svg viewBox="0 0 24 24"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="M7 10l5 5 5-5"/><path d="M12 15V3"/></svg>',
  upload: '<svg viewBox="0 0 24 24"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="M17 8l-5-5-5 5"/><path d="M12 3v12"/></svg>',
  inbox: '<svg viewBox="0 0 24 24"><path d="M22 12h-6l-2 3h-4l-2-3H2"/><path d="M5.5 5h13l3.5 7v7a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2v-7L5.5 5z"/></svg>',
  shield: '<svg viewBox="0 0 24 24"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="M9 12l2 2 4-4"/></svg>',
  clock: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>',
  server: '<svg viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="7" rx="2"/><rect x="3" y="13" width="18" height="7" rx="2"/><path d="M7 7.5h.01M7 16.5h.01"/></svg>',
  alert: '<svg viewBox="0 0 24 24"><path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><path d="M12 9v4M12 17h.01"/></svg>',
  zap: '<svg viewBox="0 0 24 24"><path d="M13 2 3 14h7l-1 8 10-12h-7l1-8z"/></svg>'
};

function $(id) { return document.getElementById(id); }
function esc(v) {
  return String(v == null ? "" : v).replace(/[&<>"']/g, function (c) {
    return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
  });
}
function icon(name) { return ICONS[name] || ""; }

/* ---------- 文案与术语（数据在 text.js，逻辑在这里） ----------
   术语用「词 + 虚线下划线 + ?」，鼠标停住有解释、聚焦也读得到。
   为什么不做成点击弹窗：解释要"顺手看到"，点一下才能看的东西没人点。 */
var T = (typeof window !== "undefined" && window.OTA_TEXT) || {};
function enumT(group, v) {
  if (!T.enumLabel) return String(v == null ? "" : v);
  return T.enumLabel(group, v);
}
function statusHint(v) {
  return (T.ENUM && T.ENUM.status_hint && T.ENUM.status_hint[v]) || "";
}
/* 要不要在状态旁边补一句"这意味着什么"。只有需要人动手的状态才补：
   成功的单也补一句"已经完成，不用管"，表格会整体变高，反而更难扫。 */
function needsLook(v) { return v === "DEGRADED" || v === "ABORTED" || v === "FAILED"; }
/* 中止阈值是 0~1 的失败率上限，直接显示 `1` 没人看得懂。
   1 表示"失败率超过 100% 才停"，也就是永不因失败率中止 —— 这句话必须说出来，
   否则用户以为设了 1 就是"非常严格"。 */
function abortText(v) {
  var x = Number(v);
  if (!isFinite(x) || x >= 1) return "失败率不中止";
  if (x <= 0) return "一台失败就中止";
  return "失败率超 " + Math.round(x * 100) + "% 就中止";
}
/* 术语：term("run") → <span class="term" title="…">切换单<sup>?</sup></span>
   rel 那行也塞进 title，因为现场最常见的追问是"它跟谁有关"。 */
function term(key, text) {
  var t = (T.TERMS || {})[key];
  if (!t) return esc(text || key);
  var tip = t.name + "：" + t.what + "\n\n为什么要有它：" + t.why + "\n" + (t.rel || "");
  return '<span class="term" tabindex="0" title="' + esc(tip) + '">' +
    esc(text || t.name) + "<sup>?</sup></span>";
}
/* 一键把某个枚举值翻成中文，翻不出来时**带标记**显示原值。
   带标记是为了让漏翻译在界面上看得见、也让测试抓得到 —— 静默显示原值
   会让"界面里混英文"变成一种习惯。 */
function enumBadge(group, v) {
  if (v === undefined || v === null || v === "") return '<span class="faint">—</span>';
  var known = T.hasEnum ? T.hasEnum(group, v) : true;
  var label = enumT(group, v);
  return known
    ? '<span class="enum-ok">' + esc(label) + '</span>'
    : '<span class="enum-raw" title="这个值还没有中文名，请在 text.js 的 ENUM 里补上">' +
      esc(label) + "</span>";
}
function fmtTime(v) {
  if (!v) return "—";
  var d = new Date(v);
  if (isNaN(d.getTime())) return String(v);
  var p = function (n) { return String(n).padStart(2, "0"); };
  return d.getFullYear() + "-" + p(d.getMonth() + 1) + "-" + p(d.getDate()) + " " +
    p(d.getHours()) + ":" + p(d.getMinutes()) + ":" + p(d.getSeconds());
}
function relTime(v) {
  if (!v) return "—";
  var d = new Date(v);
  if (isNaN(d.getTime())) return String(v);
  var s = Math.round((Date.now() - d.getTime()) / 1000);
  if (s < 0) s = 0;
  if (s < 60) return s + " 秒前";
  if (s < 3600) return Math.floor(s / 60) + " 分钟前";
  if (s < 86400) return Math.floor(s / 3600) + " 小时前";
  return Math.floor(s / 86400) + " 天前";
}
function shortId(v) {
  v = String(v || "");
  // RUN-20261210164156-0004-T2 这种 ID 里，真正能区分的是**末段**（-T2 / -0004）：
  // 前 15 个字符是所有同类 ID 共有的时间戳，截前面等于把区分度截掉了。
  // 所以保留头部少量 + 末段完整，比等长截断有用。
  if (v.length <= 26) return v;
  var tail = v.slice(-8);
  return v.slice(0, 12) + "…" + tail;
}
function shortHash(v) {
  v = String(v || "");
  return v.length > 22 ? v.slice(0, 14) + "…" + v.slice(-6) : v;
}
function badge(state, label) {
  var k = BADGE[state] || "";
  // 缺省文字走中文映射：否则界面上会出现「UNKNOWN」和「有效」「可写」并排，
  // 同一列里只有它是英文。英文枚举放 title，排查时鼠标停一下仍能看到。
  var text = label || statusLabel(state);
  return '<span class="badge ' + k + '"' + (state ? ' title="' + esc(state) + '"' : "") +
    ">" + esc(text) + "</span>";
}
function eventLabel(t) { return EVENT_LABEL[t] || t; }
function operator() { return sessionStorage.getItem("ota.operator") || "web"; }
function writable() { return !!(S.meta && S.meta.writable); }

/* ---------- 基础交互 ---------- */
async function api(path, body) {
  var headers = {};
  var token = sessionStorage.getItem("ota.token");
  if (token) headers.Authorization = "Bearer " + token;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  var r = await fetch("/api/ota/" + path, {
    method: body === undefined ? "GET" : "POST", headers: headers,
    body: body === undefined ? undefined : JSON.stringify(body)
  });
  var d;
  try { d = await r.json(); } catch (e) { throw new Error("响应不是 JSON（HTTP " + r.status + "）"); }
  if (!d.ok) {
    if (r.status === 401 && token === sessionStorage.getItem("ota.token")) openAccess();
    throw new Error(d.error || ("HTTP " + r.status));
  }
  return d.data;
}

function openAccess() {
  if ($("login-token")) return;
  sessionStorage.removeItem("ota.token");
  openModal({
    title: "连接节点",
    body: '<form id="login-form"><div class="field"><label for="login-token">访问令牌</label>' +
      '<input id="login-token" class="input" type="password" autocomplete="off" required></div>' +
      '<p class="muted" id="login-note" role="status">输入该节点的 Web 令牌。令牌仅保存在当前标签页。</p></form>',
    foot: '<button class="btn btn-primary" id="login-connect" type="submit" form="login-form">连接</button>'
  });
  var form = $("login-form"), input = $("login-token"), note = $("login-note"), button = $("login-connect");
  form.addEventListener("submit", async function (event) {
    event.preventDefault();
    if (button.disabled) return;
    var value = input.value.trim();
    if (!value) { note.textContent = "请输入访问令牌"; return; }
    button.disabled = true;
    note.textContent = "正在验证…";
    try {
      var res = await fetch("/api/ota/health", {headers: {Authorization: "Bearer " + value}});
      if (!res.ok || !(await res.json()).ok) {
        note.textContent = res.status === 401 ? "令牌无效，请重新输入" : "无法连接节点，请稍后重试";
        input.select();
        return;
      }
      if ($("login-form") !== form) return;
      sessionStorage.setItem("ota.token", value);
      location.reload();
    } catch (e) {
      note.textContent = "无法连接节点，请检查服务或隧道";
    } finally { button.disabled = false; }
  });
}

function toast(kind, title, text, ms) {
  var box = $("toasts");
  var n = document.createElement("div");
  n.className = "toast " + (kind || "");
  n.innerHTML = '<div class="body"><strong>' + esc(title) + "</strong>" +
    (text ? "<p>" + esc(text) + "</p>" : "") + "</div>" +
    '<button type="button" aria-label="关闭">' + "\u00d7" + "</button>";
  var close = function () {
    n.classList.add("leaving");
    setTimeout(function () { if (n.parentNode) n.parentNode.removeChild(n); }, 200);
  };
  n.querySelector("button").addEventListener("click", close);
  box.appendChild(n);
  setTimeout(close, ms || (kind === "err" ? 8000 : 4200));
}

var modalCancel = null;
function openModal(opts) {
  $("modal-title").textContent = opts.title || "操作";
  $("modal-body").innerHTML = opts.body || "";
  $("modal-foot").innerHTML = opts.foot || "";
  $("modal").querySelector(".modal-card").classList.toggle("wide", !!opts.wide);
  $("modal").hidden = false;
  modalCancel = opts.onCancel || null;
  var first = $("modal-body").querySelector("input,select,textarea,button");
  if (first) setTimeout(function () { first.focus(); }, 30);
  if (opts.onOpen) opts.onOpen();
}
function closeModal() {
  var cancel = modalCancel;
  modalCancel = null;
  $("modal").hidden = true;
  $("modal-body").innerHTML = "";
  $("modal-foot").innerHTML = "";
  if (cancel) cancel();
}
function confirmAction(opts) {
  return new Promise(function (resolve) {
    var settled = false;
    var finish = function (v) { if (settled) return; settled = true; resolve(v); };
    openModal({
      title: opts.title || "确认操作",
      body: '<p class="muted" style="font-size:12.5px">' + esc(opts.text || "") + "</p>" +
        (opts.detail ? '<div class="code-block" style="margin-top:10px">' + esc(opts.detail) + "</div>" : ""),
      foot: '<button class="btn" data-close="1">取消</button>' +
        '<button class="btn ' + (opts.danger ? "btn-danger" : "btn-primary") + '" id="confirm-ok">' +
        esc(opts.ok || "确认") + "</button>",
      onCancel: function () { finish(false); }
    });
    $("confirm-ok").addEventListener("click", function () {
      finish(true);
      closeModal();
    });
    $("modal-foot").querySelector("[data-close]").addEventListener("click", function () {
      finish(false);
      closeModal();
    });
  });
}

function openDrawer(title, sub, body, foot) {
  $("drawer-title").textContent = title;
  $("drawer-sub").textContent = sub || "";
  $("drawer-body").innerHTML = body || "";
  $("drawer-foot").innerHTML = foot || "";
  $("drawer-foot").style.display = foot ? "flex" : "none";
  $("drawer").hidden = false;
  $("scrim").hidden = false;
  $("drawer").setAttribute("tabindex", "-1");
  $("drawer").focus();
  $("drawer-body").scrollTop = 0;
}
function closeDrawer() {
  $("drawer").hidden = true;
  $("drawer-body").innerHTML = "";
  $("drawer-foot").innerHTML = "";
  $("drawer-foot").style.display = "flex";
  var navOpen = document.querySelector(".app") && document.querySelector(".app").classList.contains("nav-open");
  $("scrim").hidden = !navOpen;
  S.current = null;
  S.timeline = null;
}
function drawerOpen() { return !$("drawer").hidden; }
function modalOpen() { return !$("modal").hidden; }

function copyText(text, btn) {
  var done = function () {
    if (btn) { var old = btn.innerHTML; btn.innerHTML = icon("shield"); setTimeout(function () { btn.innerHTML = old; }, 900); }
  };
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(function () { toast("ok", "已复制", shortHash(text)); done(); },
      function () { fallbackCopy(text); done(); });
  } else { fallbackCopy(text); done(); }
}
function fallbackCopy(text) {
  var ta = document.createElement("textarea");
  ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
  document.body.appendChild(ta); ta.select();
  try { document.execCommand("copy"); } catch (e) { /* 忽略 */ }
  document.body.removeChild(ta);
}
function copyBtn(text) {
  return '<button class="copy" type="button" data-copy="' + esc(text) + '" title="复制" aria-label="复制">' + icon("audit") + "</button>";
}

function emptyState(title, desc, action) {
  return '<div class="empty">' + icon("inbox") + "<strong>" + esc(title) + "</strong>" +
    (desc ? "<p>" + esc(desc) + "</p>" : "") + (action || "") + "</div>";
}
function skeletonCard() {
  return '<div class="card"><div class="card-body">' +
    '<div class="skeleton sk-line" style="width:34%"></div>' +
    '<div class="skeleton sk-line" style="width:88%"></div>' +
    '<div class="skeleton sk-line" style="width:76%"></div>' +
    '<div class="skeleton sk-line" style="width:81%"></div></div></div>';
}

/* ---------- 路由与主题 ---------- */
function go(view, skipHistory) {
  if (!PAGES[view]) view = "dash";
  if (drawerOpen()) closeDrawer();
  S.view = view;
  Object.keys(PAGES).forEach(function (v) {
    var sec = $("v-" + v);
    if (sec) sec.classList.toggle("on", v === view);
  });
  Array.prototype.forEach.call(document.querySelectorAll(".nav-item"), function (b) {
    b.classList.toggle("on", b.getAttribute("data-tab") === view);
    if (b.getAttribute("data-tab") === view) b.setAttribute("aria-current", "page");
    else b.removeAttribute("aria-current");
  });
  $("page-title").textContent = PAGES[view][0];
  $("page-desc").textContent = PAGES[view][1];
  document.querySelector(".app").classList.remove("nav-open");
  if (!skipHistory) {
    try { history.replaceState(null, "", "#/" + view); } catch (e) { /* 忽略 */ }
  }
  window.scrollTo({ top: 0, behavior: "instant" in window ? "instant" : "auto" });
  renderView(view);
  if (view === "config" && !S.plan) loadConfig();
  if (view === "bundle" && S.meta) refresh({ silent: true });
}

/* 每页顶部的引导条。
   用户的评价是「可理解性太差」，而"理解"的成本主要花在三件事上：
     这页是干什么的 / 我该按什么顺序点 / 出了这个状态意味着什么。
   引导条就回答前两件，第三件由状态徽标的 title 承担。

   做成可折叠而不是常驻大段文字：老手看过一次就该能收起来，否则每页顶部
   都压着一块说明，反而更难用。折叠状态记在 localStorage，按视图分别记。 */
function introBar(view) {
  var it = (T.VIEW_INTRO || {})[view];
  if (!it) return "";
  var collapsed = localStorage.getItem("ota.intro." + view) !== "on";
  var steps = (it.steps || []).map(function (x, i) {
    return '<li><b>' + (i + 1) + "</b>" + esc(x) + "</li>";
  }).join("");
  return '<div class="view-intro' + (collapsed ? " collapsed" : "") + '" data-intro="' + view + '">' +
    '<button class="intro-toggle" type="button" data-action="toggle-intro" data-view="' + view + '"' +
    ' aria-expanded="' + (collapsed ? "false" : "true") + '"' +
    ' title="' + (collapsed ? "展开本页说明" : "收起本页说明") + '">' +
    (collapsed ? "?" : "×") + "</button>" +
    '<p class="intro-what">' + esc(it.what) + "</p>" +
    (steps ? '<ol class="intro-steps">' + steps + "</ol>" : "") +
    (it.next ? '<p class="intro-next">下一步：' + esc(it.next) + "</p>" : "") +
    (it.first ? '<p class="intro-first">' + esc(it.first) + "</p>" : "") +
    "</div>";
}

function renderView(view) {
  if (view === "dash") renderDash();
  else if (view === "devices") loadDevices();
  else if (view === "instances") renderInstances();
  else if (view === "archives") renderArchives();
  else if (view === "runs") renderRuns();
  else if (view === "audit") renderAudit();
  else if (view === "config") renderConfig();
  else if (view === "ops") renderOps();
  else if (view === "system") renderSystem();
  else if (view === "bundle") renderBundle();
  else if (view === "simulation") renderSimulation();
  /* 引导条必须在渲染**之后**插入：各页的渲染函数都是直接给 section 赋 innerHTML，
     先插再渲染会被整段覆盖掉（第一版就是这样，统计脚本里 hasIntro 全是 False）。
     后续的局部重渲染（筛选、翻页）只动行容器，不会碰 section，所以只在切页时补齐。 */
  var sec = $("v-" + view);
  if (sec && !sec.querySelector(".view-intro") && (T.VIEW_INTRO || {})[view]) {
    sec.insertAdjacentHTML("afterbegin", introBar(view));
  }
}

function setTheme(theme) {
  S.theme = theme === "light" ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", S.theme);
  localStorage.setItem("ota.theme", S.theme);
  var btn = $("btn-theme");
  btn.innerHTML = S.theme === "dark"
    ? '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>'
    : '<svg viewBox="0 0 24 24"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg>';
  btn.title = S.theme === "dark" ? "切换浅色" : "切换深色";
}

/* ---------- 数据刷新 ---------- */
async function refresh(opts) {
  opts = opts || {};
  if (S.busy) return;
  S.busy = true;
  if (!opts.silent && !S.overview && S.view === "dash") {
    $("v-dash").innerHTML = '<div class="kpi-grid">' + skeletonCard() + "</div>" + skeletonCard();
  }
  try {
    var jobs = [
      api("meta"), api("overview"), api("instances"), api("archives"), api("runs"),
      api("audit?last=200"), api("operations"), api("capabilities"),
      api("simulation/catalog")
    ];
    // 配置类数据与 loadConfig 必须取同一组接口：15 秒自动刷新时若少取
    // config/list 与 scripts，配置页会在下一次刷新后突然变成"没有文件"。
    // 末尾加上 template-schema：类型卡片要显示"勾了几个入口 / 共几个"，
    // 总数必须来自后端契约，不能在界面里写死 7。
    // 新站点还没有规则文件，迁移包页面必须能独立完成首次导入。
    var cfgJobs = (S.view === "config" || (!S.plan && S.view !== "bundle")) ? [api("config/plan"), api("config/list"),
      api("config/rules"), api("config/types"), api("config/manifests"), api("scripts"),
      api("config/template-schema")] : [];
    // 迁移包页要列出已有的包：让用户手打文件名是这一页最不友好的地方，
    // 而后端本来就有 bundle/list。只在迁移包页取，别的页面不多付一次请求。
    var bJobs = S.view === "bundle" ? [api("bundle/list")] : [];
    var res = await Promise.all(jobs.concat(cfgJobs).concat(bJobs).concat([api("holds")]));
    S.holds = res.pop();
    S.meta = res[0]; S.overview = res[1]; S.instances = res[2]; S.archives = res[3];
    S.runs = res[4]; S.audit = res[5]; S.auditRecent = res[5];
    S.ops = res[6]; S.caps = res[7]; S.catalog = res[8];
    if (cfgJobs.length) {
      S.plan = res[9]; S.cfgFiles = res[10]; S.rules = res[11];
      S.types = res[12]; S.manifests = res[13]; S.scripts = res[14];
      S.schema = res[15];
    }
    if (bJobs.length) S.bundles = res[9 + cfgJobs.length] || [];
    syncChrome();
    if (!(opts.silent && isEditing())) renderView(S.view);
    if (drawerOpen() && S.current) openRun(S.current.run_id, true).catch(function () {});
    if (!opts.silent) toast("ok", "已刷新", "数据同步于 " + fmtTime(new Date().toISOString()));
  } catch (e) {
    if (!$("login-token")) toast("err", "加载失败", e.message);
    $("health-dot").className = "dot bad";
    $("node-meta").textContent = "连接失败";
  } finally {
    S.busy = false;
  }
}

function syncChrome() {
  var m = S.meta || {}, o = S.overview || {};
  $("health-dot").className = "dot " + (m.status === "ok" ? "ok" : "bad");
  $("node-name").textContent = m.node || ("L" + (m.level || 1));
  $("node-meta").textContent = "级别 L" + (m.level || 1) + " · " + (m.writable ? "可写" : "只读");
  var pill = $("mode-pill");
  pill.textContent = m.writable ? "可写" : "只读";
  pill.className = "pill " + (m.writable ? "writable" : "readonly");
  $("brand-sub").textContent = "管理编排层 · v" + (m.version || "2.7");
  // 每个有计数的页签都要在这里出现。漏一个的后果不是"少个数字"，而是同一页上
  // 仪表盘写"版本档 2"、侧边栏什么都不写 —— 两处对同一事实给了不同答案。
  var counts = {
    devices: S.instances.reduce(function (n, i) { return n + i.device_selector.member_snapshot.length; }, 0),
    instances: S.instances.length,
    archives: S.archives.length,
    // 用总数，不能只数未关闭的：仪表盘 KPI 主数字是 `o.runs`（全部单量），
    // 副文本才写"在途 N · 已关闭 M"。这里若 filter(!closed)，同一页上就会
    // 左边写「切换单 2」、中间写「切换单 4」—— 又是两个来源（v2.12.3 已踩过）。
    // 四个角标的语义统一为"这个列表里有几条记录"。
    runs: S.runs.length,
    audit: (S.auditRecent && S.auditRecent.total) || 0
  };
  Array.prototype.forEach.call(document.querySelectorAll(".nav-item"), function (b) {
    var k = b.getAttribute("data-tab");
    var span = b.querySelector(".count");
    if (!span) { span = document.createElement("span"); span.className = "count"; b.appendChild(span); }
    span.textContent = counts[k] == null ? "" : counts[k];
  });
}

/* ---------- 仪表盘 ---------- */
/* KPI 卡可点下钻。
   原来这四张卡只是数字 —— 用户看到「切换单 4」，想知道是哪 4 张，只能自己去
   左边导航再找一遍。能点的数字比不能点的数字有用得多，代价只是多一个 tabindex。 */
function kpi(label, value, foot, iconName, cls, text, goto) {
  var tag = goto ? "button" : "div";
  return "<" + tag + ' class="kpi ' + (cls || "") + (text ? " text" : "") +
    (goto ? " clickable" : "") + '"' +
    (goto ? ' type="button" data-action="go" data-tab="' + esc(goto) + '" title="查看详情"' : "") +
    // label 可能是 term() 生成的 HTML（带术语角标），含标签时不再转义 ——
    // 直接 esc() 会把 <span> 当文本显示出来。
    '><div class="kpi-label">' + icon(iconName) +
    (label.indexOf("<") >= 0 ? label : esc(label)) +
    // foot 同理：需要把"待审批 1""降级 2"这类要人动手的数字标红，
    // 所以含标签时按 HTML 透传，纯文本仍然转义。
    '</div><div class="kpi-value">' + esc(value) + '</div><div class="kpi-foot">' +
    (foot.indexOf("<") >= 0 ? foot : esc(foot)) + "</div></" + tag + ">";
}

var collapsedNodes = new Set();
function inspectNode(index) {
  var n = S.ops.nodes[index], path = n.path.join("/");
  var h = '<div class="drawer-section"><h3>共享的实例与版本</h3>';
  n.instances.forEach(function (x,j) {
    h += '<div class="node-resource"><strong>' + esc(x.instance) + '</strong> · 目标 ' + esc(x.current) +
      ' · 上报在线 ' + x.online + ' / ' + x.total + '<div class="sub">已发布 ' + esc(x.versions.join("、") || "无") + '</div>' +
      (writable() && n.status === "ONLINE" && !x.locked ? '<button class="flow-link" data-action="remote-plan" data-node="' +
        index + '" data-item="' + j + '">选择版本并预检</button>' : "") + '</div>';
  });
  if (!n.instances.length) h += '<p class="sub">该节点未提供本机实例清单。</p>';
  h += '</div><div class="drawer-section"><h3>本节点及下级的最近请求</h3>';
  var applied = new Set(S.ops.workspace.campaigns.map(function (x) {return x.check;}));
  var rows = S.ops.workspace.campaigns.filter(function (x) {
    return n.path.every(function (k,i) {return x.route[i] === k;});
  }).slice(0,12);
  rows.forEach(function (x) {
    h += '<div class="node-resource">' + esc(x.route.join(" → ")) + ' · ' + esc(x.instance) + ' → ' + esc(x.version) +
      '<div class="sub">' + esc(x.group) + ' · ' + esc(x.check === "preview" ? "预检" : "升级") +
      ' · ' + esc(campaignLabel(x, applied)) +
      ' · ' + esc(x.message || x.run_id || "") + '</div></div>';
  });
  openDrawer(path, "下级节点 · 最近一次上报", h + (rows.length ? "" : "暂无请求") + '</div>',
    '<button class="btn" data-action="close-drawer">关闭</button>');
}
function executionSummary(c) {
  var r = c.runtime;
  if (!r) return {executor:c.executor ? "已配置程序目录" : "按实例配置", daemon:c.daemon ? "已接入" : "未接入"};
  var observed = r.status === "ONLINE" || r.status === "ERROR";
  var label = {ONLINE:"最近一轮正常",ERROR:"最近一轮异常",STOPPED:"已停止",STALE:"心跳超时",UNKNOWN:"暂无心跳"}[r.status];
  var executor = c.automatic ? "已配置自动执行" : "未配置自动执行";
  if (observed) executor += r.executor ? " · 本轮已加载执行器" : " · 本轮仅编排";
  return {executor:executor, daemon:label + (r.observed ? " · " + fmtTime(r.observed * 1000) : "")};
}
function campaignLabel(x, applied) {
  if (x.recovering) return "恢复后待核实";
  var expired = x.expires <= Date.now() / 1000;
  if (x.check === "preview") {
    if (x.status === "REJECTED") return "预检拒绝";
    if (applied.has(x.id)) return "已确认";
    if (expired) return "预检已过期";
    return x.status === "READY" ? "预检通过" : "等待预检";
  }
  if (x.status === "QUEUED") return expired ? "已过期，待核实回执" :
    x.delivered ? "下级已接收，等待执行回执" : "等待下级领取";
  return statusLabel(x.status) + (!x.done && x.status !== "RUNNING" ? " · 在途" : "");
}
function fleetOverview() {
  var ops = S.ops || {}, nodes = ops.nodes || [], rollup = ops.cascade || {}, c = rollup.counts || {};
  if (!nodes.length) return "";
  var total = Object.values(c).reduce(function (a,b) { return a+b; },0);
  var html = '<div class="card fleet"><div class="card-head"><h2>全网升级概览</h2>' + badge(rollup.status) +
    '<div class="card-actions"><button class="btn btn-primary" data-tab="ops">跨节点升级</button></div></div><div class="card-body">' +
    '<div class="fleet-metrics">' + [["最近任务", total],["成功",c.success],["执行中",c.running],["异常",rollup.issue_count]].map(function (pair) {
      return '<div>' + pair[0] + '<strong>' + (pair[1] || 0) + '</strong></div>';
    }).join("") + '</div><div class="fleet-track"><div style="width:' + (total ? c.success*100/total : 0) +
    '%"></div></div><p class="sub">各实例最近一次切换单的任务数，含本机。心跳过期时保留最后上报值。</p>';
  (rollup.issues || []).slice(0,3).forEach(function (issue) {
    html += '<div class="fleet-issue"><strong>' + esc(issue.device_id || issue.code) + '</strong> · ' +
      esc(issue.message) + '<div class="sub">' + esc(issue.path.concat([issue.instance_id,issue.code]).filter(Boolean).join(" / ")) + '</div></div>';
  });
  html += '<div class="fleet-root">' + esc(S.meta.node) + ' · 下级节点及已共享实例</div>';
  nodes.forEach(function (n,i) {
    var active = n.status === "ONLINE";
    var pathKey = n.path.join("/");
    html += '<details class="fleet-branch" data-branch="' + esc(pathKey) + '" ' +
      (collapsedNodes.has(pathKey) ? "" : "open") + ' style="margin-left:' + Math.min(n.path.length-1,6)*18 + 'px"><summary><strong>' +
      esc(n.path.join(" → ")) + '</strong> ' + badge(active ? "SUCCESS" : "UNKNOWN",
      ({ONLINE:"在线",STALE:"心跳过期",MISSING:"未上报",UNKNOWN:"未共享目录"})[n.status]) +
      ' <span class="sub">共享 ' + n.instances.length + ' 个实例</span></summary>' +
      '<button class="flow-link" data-action="node-inspect" data-node="' + i + '">节点详情与远程记录</button>';
    n.instances.forEach(function (x,j) {
      var issue = (rollup.issues || []).find(function (a) {return a.instance_id === x.instance && a.path.slice(1).join("/") === n.path.join("/");});
      html += '<div class="fleet-entry"><b>' + esc(x.instance) + '</b><span>目标 ' + esc(x.current) +
        '</span><span>' + (active ? "在线 " : "上次在线 ") + x.online + ' / ' + x.total + '</span>' +
        '<span class="need">' + esc(issue ? issue.code : x.locked ? "执行中" : "") + '</span>' +
        (writable() ? '<button class="btn btn-sm" data-action="remote-plan" data-node="' + i + '" data-item="' + j + '"' +
        (!active || x.locked ? " disabled" : "") + '>选择版本</button>' : "") + '</div>';
    });
    html += '</details>';
  });
  return html + '</div></div><div class="fleet-root">本节点 · ' + esc(S.meta.node) + '</div>';
}
function campaignChoices() {
  var nodes = (S.ops || {}).nodes || [];
  function fill(id, values) {
    $(id).innerHTML = values.map(function (v) {return '<option value="' + esc(v) + '"></option>';}).join("");
  }
  function update() {
    var node = nodes.find(function (n) {return n.path.join("/") === $("cp-route").value;});
    var items = node ? node.instances : [];
    var item = items.find(function (x) {return x.instance === $("cp-inst").value;});
    fill("cp-instances",items.map(function (x) {return x.instance;}));
    fill("cp-versions",item ? item.versions : []);
    $("cp-scope").textContent = item ? "最近上报 · 目标 " + item.current + " · 在线 " + item.online + " / " + item.total +
      (node.status === "STALE" ? " · 心跳已过期" : "") + (item.locked ? " · 实例已锁定" : "") :
      "从已共享的下级目录选择，或手动填写路径、实例和版本。";
  }
  fill("cp-routes",nodes.map(function (n) {return n.path.join("/");}));
  $("cp-route").oninput = function () { $("cp-inst").value = $("cp-ver").value = ""; update(); };
  $("cp-inst").oninput = function () { $("cp-ver").value = ""; update(); };
  update();
}
function remotePlan(node, item) {
  var n = S.ops.nodes[node], x = n.instances[item];
  go("ops");
  $("cp-route").value = n.path.join("/");
  $("cp-inst").value = x.instance;
  $("cp-group").value = "batch-" + Date.now();
  campaignChoices();
  $("cp-ver").scrollIntoView({block:"center"});
  $("cp-ver").focus();
}

function renderDash() {
  var o = S.overview || {};
  var locked = S.instances.filter(function (i) { return i.locked_by; }).length;
  var members = S.instances.reduce(function (n, i) {
    return n + ((i.device_selector && i.device_selector.member_snapshot) || []).length;
  }, 0);
  var active = S.runs.filter(function (r) { return !r.closed; });
  // 副文本要能回答"这个数字里有没有需要我处理的"：只写"在途 2 · 已关闭 2"
  // 看不出有没有卡住的单，所以补上"待审批"和"降级"这两个要人动手的数。
  var pending = S.runs.filter(function (r) {
    return !r.closed && (r.approval_state === "PENDING" || r.approval_state === "WAIT_CONFIRM");
  }).length;
  var degraded = S.runs.filter(function (r) {
    return r.status === "DEGRADED" || r.status === "ABORTED";
  }).length;
  var h = '<div class="kpi-grid">' +
    kpi(term("instance", "OTA 实例"), o.instances || 0,
        "锁定 " + locked + " · 成员 " + members + " 台", "box", "accent", false, "instances") +
    kpi(term("archive", "版本档"), o.archives || 0, "已发布且不可变", "layers", "", false, "archives") +
    kpi(term("run", "切换单"), o.runs || 0,
        "在途 " + active.length +
        (pending ? ' · <span class="need">待审批 ' + pending + "</span>" : "") +
        (degraded ? ' · <span class="bad">降级 ' + degraded + "</span>" : ""), "refresh",
        degraded ? "danger" : (pending ? "warn" : ""), false, "runs") +
    kpi(term("audit_chain", "审计事件"), o.audit_events || 0,
        o.chain_valid ? "哈希链有效" : '<span class="bad">哈希链异常</span>', "audit",
        o.chain_valid ? "ok" : "danger", false, "audit") +
    "</div>";

  h += '<div class="card"><div class="card-head"><h2>最近切换单</h2>' +
    '<span class="sub">按创建时间倒序</span><div class="card-actions">' +
    '<button class="btn btn-sm btn-ghost" data-tab="runs" data-action="go">查看全部</button></div></div>' +
    '<div class="card-body tight">' + runTable(o.recent_runs || [], false) + "</div></div>";

  h += '<div class="grid-2">';
  h += '<div class="card"><div class="card-head"><h2>最近审计</h2><span class="sub">本地 WAL · 哈希链</span>' +
    '<div class="card-actions"><button class="btn btn-sm btn-ghost" data-tab="audit" data-action="go">审计视图</button></div></div>' +
    '<div class="card-body">' + auditTimeline(8) + "</div></div>";
  h += '<div class="stack">' + healthCard(o) + quickCard() + "</div>";
  h += "</div>";
  $("v-dash").innerHTML = fleetOverview() + h;
  document.querySelectorAll("[data-branch]").forEach(function (el) {
    el.ontoggle = function () {
      if (!el.isConnected) return;
      if (el.open) collapsedNodes.delete(el.dataset.branch);
      else collapsedNodes.add(el.dataset.branch);
    };
  });
}

function quickCard() {
  return '<div class="card"><div class="card-head"><h2>快捷操作</h2></div><div class="card-body">' +
    '<div class="detail-row"><span class="label">实例</span><span class="value muted">创建实例、锁定检查与建单</span>' +
    '<button class="btn btn-sm" data-action="new-instance"' + (writable() ? "" : " disabled") + '>新建实例</button></div>' +
    '<div class="detail-row"><span class="label">切换单</span><span class="value muted">灰度、审批与执行</span>' +
    '<button class="btn btn-sm" data-tab="runs" data-action="go">打开</button></div>' +
    '<div class="detail-row"><span class="label">配置校验</span><span class="value muted">规则 / 模板 / 版本档一致性</span>' +
    '<button class="btn btn-sm" data-action="reload-config"' + (writable() ? "" : " disabled") + '>重载配置</button></div>' +
    '<div class="detail-row"><span class="label">模拟验证</span><span class="value muted">' + S.catalog.length + ' 个确定性场景</span>' +
    '<button class="btn btn-sm" data-tab="simulation" data-action="go">运行</button></div>' +
    "</div></div>";
}

function healthCard(o) {
  var m = S.meta || {};
  var kids = Object.keys(o.child_views || {});
  var stale = (S.ops && S.ops.child_views) || {};
  var h = '<div class="card"><div class="card-head"><h2>运行健康</h2><div class="card-actions">' +
    '<button class="btn btn-sm btn-ghost" data-tab="ops" data-action="go">监控</button></div></div><div class="card-body">';
  h += '<dl class="kv-grid">' +
    "<dt>级联视图</dt><dd>" + badge(o.view_status || "UNKNOWN") + "</dd>" +
    "<dt>审计链</dt><dd>" + (o.chain_valid ? badge("SUCCESS", "有效") : badge("FAILED", "异常")) + "</dd>" +
    "<dt>节点</dt><dd>" + esc(m.node || "—") + " · 级别 " + esc(m.level == null ? "—" : m.level) + "</dd>" +
    "<dt>写模式</dt><dd>" + (m.writable ? badge("RUNNING", "可写") : badge("PENDING", "只读")) + "</dd>" +
    "<dt>执行器</dt><dd>" + esc(executionSummary(S.caps || {}).executor) + "</dd>" +
    "</dl>";
  if (kids.length) {
    h += '<div class="section-title" style="margin-top:16px">子节点视图</div><div class="chip-row">';
    kids.forEach(function (k) {
      var meta = stale[k] || {};
      h += '<span class="chip">' + esc(k) + " " + badge(o.child_views[k]) +
        (meta.stale ? ' <span class="badge err">过期</span>' : "") + "</span>";
    });
    h += "</div>";
  } else {
    h += '<p class="faint" style="font-size:11.5px;margin-top:14px">暂无子节点上报；最底层节点可只管理本机实例。</p>';
  }
  h += "</div></div>";
  return h;
}

function auditTimeline(limit) {
  var evs = (S.auditRecent && S.auditRecent.events) || [];
  if (!evs.length) return emptyState("暂无审计事件", "任何写操作都会形成哈希链事件。");
  var list = evs.slice(-limit).reverse();
  var h = '<div class="timeline">';
  list.forEach(function (e) {
    var p = e.payload || {};
    var kind = /fail|reject|abort|drop|stale|error/i.test(e.event_type) ? "err"
      : /success|approved|advanced|ok/i.test(e.event_type) ? "ok"
      : /wait|retry|alert|timeout|degraded/i.test(e.event_type) ? "warn" : "info";
    var detail = p.run_id ? "切换单 " + shortId(p.run_id) : (p.instance_id || p.task_id || "");
    var extra = p.error_code || p.reason || p.status || "";
    h += '<div class="tl-item ' + kind + '"><div class="tl-head"><strong>' +
      esc(eventLabel(e.event_type)) + "</strong><span class=\"tl-time\">" + esc(fmtTime(e.timestamp)) +
      "</span></div><div class=\"tl-body\">" + esc(e.actor) +
      (detail ? " · " + esc(detail) : "") + (extra ? " · " + esc(extra) : "") + "</div></div>";
  });
  return h + "</div>";
}

/* ---------- 切换单表格 ---------- */
/* 进度百分比单独看没有信息量：97% 可能是"一台在等确认"，也可能是"两台失败"。
   这行小字回答"剩下的在等什么"。 */
function progressTip(s, waves) {
  s = s || {};
  var total = s.total || 0;
  if (!total) return "没有设备任务";
  var parts = [];
  var names = { success: "成功", rejected: "被拒", wait_confirm: "待确认",
                cancelled: "已取消", running: "进行中", pending: "待下发",
                failed: "失败", retrying: "重试中" };
  Object.keys(names).forEach(function (k) {
    if (s[k]) parts.push(names[k] + " " + s[k]);
  });
  // s.waves 是「已完成波次/总波次」，不是台数 —— 早先写成"已完成 N 台"，
  // 那是把波次当设备数，比不显示更容易误导。
  var wv = waves ? " · 波次 " + waves : "";
  if (!parts.length) return "共 " + total + " 台" + wv;
  return "共 " + total + " 台：" + parts.join(" · ") + wv;
}

function runTable(runs, compact) {
  if (!runs || !runs.length) {
    return '<div class="table-empty">暂无切换单' + (writable() ? "，可在实例页创建。" : "。") + "</div>";
  }
  var h = '<div class="table-wrap"><table class="run-table"><thead><tr><th>切换单</th><th>实例</th><th>版本</th>' +
    (compact ? "" : "<th>" + term("rollout", "灰度") + "</th>") + "<th>进度</th><th>状态</th><th>审批</th>" +
    (compact ? "" : "<th>创建时间</th>") + '<th class="num">操作</th></tr></thead><tbody>';
  runs.forEach(function (r) {
    var s = r.summary || {};
    var done = (s.success || 0) + (s.rejected || 0) + (s.wait_confirm || 0) + (s.cancelled || 0);
    var total = s.total || 0;
    var pct = total ? Math.round(done / total * 100) : 0;
    var pc = r.status === "SUCCESS" ? "ok" : (r.status === "DEGRADED" || r.status === "ABORTED" ? "err" : "");
    var ro = r.rollout || {};
    h += '<tr class="clickable" data-open-run="' + esc(r.run_id) + '">' +
      '<td class="nowrap"><span class="mono">' + esc(shortId(r.run_id)) + "</span>" +
      (r.kind === "rollback" ? ' <span class="badge purple plain">回退</span>' : "") + "</td>" +
      '<td class="nowrap">' + esc(r.instance_id) + "</td>" +
      "<td class=\"nowrap\">" + esc(r.from_version) + ' <span class="faint">→</span> ' + esc(r.target_version) + "</td>" +
      // 原来这格显示 `all · 0/1`：模式是英文枚举、波次是 "已成功台数/总台数"，
      // 两个值用 · 粘在一起，没有任何文字说明，看的人只能猜。现在拆成
      // 「全量」+「0/1 台」，并给出卡在哪一步。
      // 灰度列只放模式。波次原本也挤在这一格（两行），把进度列压到读不出说明文字 ——
      // 而波次本来就是进度信息，挪到进度的小字里更合语义，也腾出了宽度。
      (compact ? "" : '<td class="nowrap">' + enumBadge("rollout_mode", ro.mode || "all") + "</td>") +
      '<td><div class="progress-row"><div class="progress ' + pc + '" role="progressbar" ' +
      'aria-valuenow="' + pct + '" aria-valuemin="0" aria-valuemax="100" ' +
      'title="' + esc(progressTip(s, s.waves)) + '"><i style="width:' + pct + '%"></i></div>' +
      '<span title="' + esc(progressTip(s, s.waves)) + '">' + pct + "%</span></div>" +
      '<div class="sub">' + esc(progressTip(s, s.waves)) + "</div></td>" +
      // 「降级 + 在途」并排看着像自相矛盾：降级说的是已有设备失败，在途说的是整单还没结束。
      // 这两句都得解释，否则用户不知道该不该动手。只有"要人处理"的状态才加副行，
      // 成功的单不加，免得表格整体变高、反而更难扫。
      '<td class="nowrap">' + badge(r.status) +
      (r.closed ? "" : ' <span class="badge info plain" title="切换单还没结束，任务仍在推进；这里的状态是「到目前为止」的结果">在途</span>') +
      (compact || !needsLook(r.status) ? "" : '<div class="sub">' + esc(statusHint(r.status)) + "</div>") +
      "</td>" +
      '<td class="nowrap">' + badge(r.approval_state) + "</td>" +
      (compact ? "" : '<td class="nowrap"><span title="' + esc(fmtTime(r.created_at)) + '">' +
        esc(relTime(r.created_at)) + "</span></td>") +
      '<td class="num"><div class="row-actions">' +
      '<button class="btn btn-sm" data-open-run="' + esc(r.run_id) + '">详情</button>' +
      "</div></td></tr>";
  });
  return h + "</tbody></table></div>";
}

function checkInstanceModal(id) {
  var inst = S.instances.find(function (i) { return i.instance_id === id; });
  openModal({title: "实例接入检查 · " + id,
    body: '<select class="select" id="check-device"><option value="">全部启用目标</option>' +
      inst.device_selector.member_snapshot.map(function (key) {
        return '<option value="' + esc(key) + '">' + esc(key) + '</option>';
      }).join("") + '</select><p>配置检查会合并目标参数并校验入口和依赖文件。真实自检会启动程序，请仅在支持 selftest 的测试环境使用。</p>' +
      '<pre id="check-results" role="status"></pre>',
    foot: '<button class="btn" id="check-invoke">真实自检</button><button class="btn btn-primary" id="check-static">检查配置</button>'});
  var output = $("check-results"), buttons = [$("check-static"), $("check-invoke")];
  async function check(invoke) {
    buttons.forEach(function (b) { b.disabled = true; });
    output.textContent = "正在检查…";
    try {
      var results = await api("instance-check", {instance_id:id, operator:operator(), device_id:$("check-device").value, invoke:invoke});
      output.textContent = results.map(function (row) {
        return row.device_id + " · " + (row.ok ? "通过" : row.errors.join(" / "));
      }).join("\n");
    } catch (e) { output.textContent = e.message; }
    finally { buttons.forEach(function (b) { b.disabled = false; }); }
  }
  buttons[0].onclick = function () { check(false); };
  buttons[1].onclick = function () { check(true); };
}

function reviewField(tid) {
  var run = S.current, task = run.tasks.find(function (t) { return t.task_id === tid; });
  var query = (run.program_snapshot.auxiliary || {}).query;
  openModal({title: "现场核实 · " + task.device_id,
    body: '<p>复查只查询原操作。确认现场操作已结束后，填写依据再释放资源。历史任务和目标版本指针保持原值。</p>' +
      '<div class="field"><label>处置结果</label><select class="select" id="field-decision"><option value="">请选择</option>' +
      '<option value="stopped">已停止</option><option value="failed">已失败</option><option value="success">已完成并验收</option></select></div>' +
      '<div class="field"><label>现场版本（验收时填写）</label><input class="input" id="field-version"></div>' +
      '<div class="field"><label>核实依据</label><textarea class="textarea" id="field-note"></textarea></div>',
    foot: (query ? '<button class="btn" id="field-query">按原编号复查</button>' : "") +
      '<button class="btn btn-danger" id="field-confirm">确认并解除占用</button>'});
  async function submit(decision) {
    try {
      var result = await api("runs/" + encodeURIComponent(run.run_id) + "/reconcile", {
        task_id: tid, operation_id: task.execution.id, operator: operator(), decision: decision,
        version: $("field-version").value.trim(), evidence: $("field-note").value.trim()
      });
      closeModal();
      toast("ok", decision === "query" ? "复查完成，保留资源" : "已记录并解除占用", result.status || task.device_id);
      S.holds = await api("holds");
      await refresh({silent:true});
      await openRun(run.run_id);
    } catch (e) { toast("err", "处置失败", e.message); }
  }
  if (query) $("field-query").onclick = function () { submit("query"); };
  $("field-confirm").onclick = function () { submit($("field-decision").value); };
}

function detail(id) { return openRun(id); }

async function openRun(id, silent) {
  try {
    var r = await api("runs/" + encodeURIComponent(id));
    S.current = r;
    var tl = null;
    try { tl = await api("runs/" + encodeURIComponent(id) + "/timeline"); } catch (e) { tl = null; }
    S.timeline = tl;
    renderRunDrawer(r, tl);
  } catch (e) {
    if (!silent) toast("err", "打开切换单失败", e.message);
  }
}

function renderRunDrawer(r, tl) {
  var s = r.summary || {};
  var body = '<div class="drawer-section"><h3>概览</h3><dl class="kv-grid">' +
    "<dt>实例</dt><dd>" + esc(r.instance_id) + "</dd>" +
    "<dt>操作者</dt><dd>" + esc(r.operator) + "</dd>" +
    // 抽屉里原来直接打英文原值（upgrade / switch / manual_confirm），
    // 这是"同一件事三个名字"最伤的一处：表格里已经是中文，点开详情反而看不懂了。
    "<dt>方向 / 类型</dt><dd>" + enumBadge("direction", r.direction) + " · " +
    enumBadge("kind", r.kind) + "</dd>" +
    "<dt>版本</dt><dd>" + esc(r.from_version) + " → " + esc(r.target_version) + "</dd>" +
    "<dt>目标哈希</dt><dd><span class=\"hash\">" + esc(r.target_hash) + "</span>" + copyBtn(r.target_hash || "") + "</dd>" +
    "<dt>状态</dt><dd>" + badge(r.status) + " · " + (r.closed ? "已关闭" : "在途") +
    (statusHint(r.status) ? ' · <span class="faint">' + esc(statusHint(r.status)) + "</span>" : "") + "</dd>" +
    "<dt>审批</dt><dd>" + badge(r.approval_state) + " · 级别 " + esc(r.approval_level || 0) +
    (r.approver ? " · " + esc(r.approver) : "") + "</dd>" +
    "<dt>" + term("rollout", "灰度") + "</dt><dd>" + enumBadge("rollout_mode", (r.rollout || {}).mode || "all") +
    " · 已推进 " + esc(s.waves || "—") + " 个波次" +
    ' · <span title="一批里失败的比例超过这个值，就不继续下一批了">' +
    abortText((r.rollout || {}).abort_threshold) + "</span></dd>" +
    "<dt>创建时间</dt><dd>" + esc(fmtTime(r.created_at)) + "（" + esc(relTime(r.created_at)) + "）</dd>" +
    (r.rollback_of ? "<dt>回退来源</dt><dd>" + esc(r.rollback_of) + "</dd>" : "") +
    "</dl></div>";

  body += '<div class="drawer-section"><h3>任务进度</h3><div class="progress-row" style="margin-bottom:10px">' +
    '<div class="progress ' + (r.status === "SUCCESS" ? "ok" : (r.status === "DEGRADED" ? "err" : "")) +
    '"><i style="width:' + (s.total ? Math.round((s.success || 0) / s.total * 100) : 0) + '%"></i></div>' +
    "<span>" + esc((s.success || 0) + "/" + (s.total || 0)) + "</span></div>" +
    '<div class="wave-strip">' + waveStrip(r) + "</div></div>";

  body += '<div class="drawer-section"><h3>设备任务</h3><div class="table-wrap"><table><thead><tr>' +
    "<th>设备 / 任务</th><th>状态</th><th>阶段</th><th>进度</th>" +
    "<th>尝试</th><th>错误码</th><th>" + term("lease", "租约") + "</th>" +
    "</tr></thead><tbody>";
  (r.tasks || []).forEach(function (t) {
    var p = t.state === "SUCCESS" ? 100 : (t.progress >= 0 ? Math.round(t.progress) : 0);
    var pc = t.state === "SUCCESS" ? "ok" : (t.state === "FAILED" || t.state === "REJECTED" ? "err"
      : (t.state === "WAIT_CONFIRM" || t.state === "RETRYING" ? "warn" : ""));
    body += "<tr><td><strong>" + esc(t.device_id) + "</strong><div class=\"sub mono\">" + esc(shortId(t.task_id)) + "</div></td>" +
      "<td>" + badge(t.state) + "</td>" +
      // 阶段是脚本自报的，可能冒出约定外的新值；enumBadge 会把没词条的值高亮，提醒补 text.js
      "<td>" + enumBadge("stage", t.stage) + "</td>" +
      '<td><div class="progress-row"><div class="progress ' + pc + '"><i style="width:' + p + '%"></i></div>' +
      "<span>" + p + "%</span></div></td>" +
      '<td class="num">' + esc(t.attempts || 0) + "</td>" +
      // 错误码原来只显示原样字符串（PRECHECK_REJECTED），现场得回文档查。
      // 后端已经带上归类后的中文说明、规范码与是否可重试，这里直接铺开：
      // 中文说明在前，规范码在后，可重试的口径一并给出 —— 决定要不要动手就看这句。
      '<td class="nowrap">' + (t.error_code
        ? '<strong class="bad">' + esc(t.error_text || t.error_code) + "</strong>" +
          '<div class="sub mono">' + esc(t.error_code_norm || t.error_code) +
          (t.error_retryable === true ? " · 可重试" : t.error_retryable === false ? " · 需人工处理" : "") +
          "</div>"
        : "—") + "</td>" +
      "</td><td>" + (t.claimed_by ? esc(t.claimed_by) + '<div class="sub">' + esc(relTime(t.lease_until ? new Date(t.lease_until * 1000).toISOString() : "")) + "</div>" : "—") + "</td></tr>";
  });
  body += "</tbody></table></div></div>";

  var controls = (r.program_snapshot || {}).auxiliary || {};
  (r.tasks || []).forEach(function (t) {
    var s = t.execution || {};
    if (s.resolution) {
      body += '<div class="drawer-section"><strong>' + esc(t.device_id) + ' · 已核实</strong><p>' +
        esc(s.resolution.actor + " · " + s.resolution.decision + " · " + s.resolution.evidence) + '</p></div>';
    }
    if ((S.holds || []).some(function (h) { return h.task_id === t.task_id; })) {
      body += '<div class="drawer-section"><strong>' + esc(t.device_id) + ' · 现场结果待核实</strong><p>资源占用中 ' +
        esc((t.resources || []).join(", ") || "当前设备") + '</p><p>' + esc(t.log_ref || t.error_code) + '</p>' +
        (s.field_query ? '<p>最近复查 ' + esc(s.field_query.status + " " + (s.field_query.version || s.field_query.error || "")) + '</p>' : "") +
        (writable() ? '<button class="btn" data-action="field-review" data-id="' + esc(t.task_id) + '">核实现场</button>' : "") + '</div>';
    }
    if (!s.phase || t.state !== "RUNNING") return;
    var names = {query: "立即查询", pause: "暂停", resume: "恢复", cancel: "取消操作"};
    var phases = {finishing: "正在收尾", waiting: "等待查询", paused: "已暂停", calling: "执行中", ready: "待执行"};
    body += '<div class="drawer-section"><strong>' + esc(t.device_id) + ' · ' +
      esc(phases[s.phase] || s.phase) + '</strong><p class="mono">' + esc(s.id) + '</p>';
    if (s.uncertain) body += '<p>操作结果待核实，执行器将按原编号查询。</p>';
    if (s.request) body += '<p>等待执行器处理 · ' + esc(names[s.request]) + '</p>';
    else if (writable() && (s.phase === "waiting" || s.phase === "paused")) {
      Object.keys(names).forEach(function (op) {
        if (r.status === "ABORTED" && (op === "pause" || op === "resume")) return;
        if (!controls[op] || (op === "pause" && s.phase === "paused") ||
            (op === "resume" && s.phase !== "paused")) return;
        body += '<button class="btn btn-sm" data-action="control" data-id="' + esc(r.run_id) +
          '" data-task="' + esc(t.task_id) + '" data-operation="' + esc(s.id) + '" data-op="' + op + '">' + names[op] + '</button>';
      });
    }
    body += '</div>';
  });
  body += '<div class="drawer-section"><h3>事件时间线</h3>' +
    (tl && tl.events && tl.events.length ? timelineHtml(tl.events, 30)
      : '<p class="faint" style="font-size:11.5px">暂无该切换单的时间线事件。</p>') + "</div>";

  var foot = "";
  if (writable()) {
    if (r.approval_state === "PENDING") {
      foot += '<button class="btn btn-primary" data-action="run" data-id="' + esc(r.run_id) + '" data-op="approve">批准</button>';
      foot += '<button class="btn btn-danger" data-action="run" data-id="' + esc(r.run_id) + '" data-op="reject">拒绝</button>';
    }
    if (!r.closed) {
      foot += '<button class="btn" data-action="run" data-id="' + esc(r.run_id) + '" data-op="execute">执行可调度任务</button>';
      if (r.status !== "ABORTED") foot += '<button class="btn btn-danger" data-action="run" data-id="' + esc(r.run_id) + '" data-op="abort">中止</button>';
    }
    if (r.closed && r.is_latest && !(S.holds || []).some(function (h) { return h.run_id === r.run_id; }) && (!r.program_snapshot || !r.program_snapshot.workflow || r.program_snapshot.workflow.rollback) &&
        (r.status === "DEGRADED" || r.status === "ABORTED")) {
      foot += '<button class="btn btn-danger" data-action="run" data-id="' + esc(r.run_id) + '" data-op="rollback">人工确认回退</button>';
    }
    foot += '<button class="btn btn-ghost" data-action="run" data-id="' + esc(r.run_id) + '" data-op="tick">超时扫描</button>';
  }
  foot += '<button class="btn btn-ghost" data-action="close-drawer">关闭</button>';
  openDrawer("切换单 " + shortId(r.run_id), r.instance_id + " · " + fmtTime(r.created_at), body, foot);
}

function waveStrip(r) {
  var tasks = r.tasks || [];
  var mode = (r.rollout || {}).mode || "all";
  var batch = (r.rollout || {}).batch_size || 0;
  var canary = (r.rollout || {}).canary_count || 0;
  var groups = [];
  if (mode === "canary") {
    var c = Math.max(1, canary);
    groups = [tasks.slice(0, c)];
    var rest = tasks.slice(c);
    if (batch > 0) { for (var i = 0; i < rest.length; i += batch) groups.push(rest.slice(i, i + batch)); }
    else if (rest.length) groups.push(rest);
  } else if (mode === "staged") {
    var b = Math.max(1, batch || 1);
    for (var j = 0; j < tasks.length; j += b) groups.push(tasks.slice(j, j + b));
  } else if (tasks.length) groups = [tasks];
  var doneWaves = r.waves_done || 0;
  var h = "";
  groups.forEach(function (g, idx) {
    var allDone = g.every(function (t) { return ["SUCCESS", "FAILED", "REJECTED", "CANCELLED", "WAIT_CONFIRM"].indexOf(t.state) >= 0; });
    var cls = allDone ? "done" : (idx === doneWaves ? "active" : "");
    h += '<div class="wave ' + cls + '"><div class="wave-head"><strong>第 ' + (idx + 1) + " 波</strong><span>" +
      g.length + " 台</span></div><div class=\"wave-bar\">";
    g.forEach(function (t) {
      var k = t.state === "SUCCESS" ? "ok" : (t.state === "FAILED" || t.state === "REJECTED" ? "err"
        : (t.state === "WAIT_CONFIRM" || t.state === "RETRYING" ? "warn" : (t.state === "RUNNING" ? "run" : "")));
      h += '<i class="' + k + '" title="' + esc(t.device_id + " · " + enumT("task_state", t.state)) + '"></i>';
    });
    h += "</div></div>";
  });
  return h || '<p class="faint" style="font-size:11.5px">无任务</p>';
}

function timelineHtml(events, limit) {
  var list = (events || []).slice(-(limit || 40)).reverse();
  var h = '<div class="timeline">';
  list.forEach(function (e) {
    var p = e.payload || {};
    var kind = /fail|reject|abort|drop|stale|error/i.test(e.event_type) ? "err"
      : /success|approved|advanced|unlocked/i.test(e.event_type) ? "ok"
      : /wait|retry|alert|timeout|degraded/i.test(e.event_type) ? "warn" : "info";
    h += '<div class="tl-item ' + kind + '"><div class="tl-head"><strong>' + esc(eventLabel(e.event_type)) +
      '</strong><span class="tl-time">' + esc(fmtTime(e.timestamp)) + "</span></div>" +
      '<div class="tl-body">' + esc(e.actor) +
      (p.task_id ? " · " + esc(p.task_id) : "") +
      (p.error_code ? " · " + esc(p.error_code) : "") +
      (p.reason ? " · " + esc(p.reason) : "") + "</div></div>";
  });
  return h + "</div>";
}

/* ---------- 实例 ---------- */
var deviceInstance = "", deviceActivity = "", deviceRequest = 0, probingDevices = false;
var activityLabels = {online:"在线", offline:"离线", stale:"已过期", unknown:"未知"};
var monitorModes = {disabled:"关闭", manual:"手动探测", polling:"定时探测", push:"外部上报", hybrid:"探测与上报"};

function monitorFields(m) {
  var current = m.enabled === false ? "disabled" : (m.mode || "disabled");
  function field(label, id, value, type) {
    return '<div class="field"><label for="mon-' + id + '">' + label +
      '</label><input class="input" id="mon-' + id + '" type="' + type + '" min="1" value="' + esc(value) + '"></div>';
  }
  return '<div class="field"><label for="mon-mode">设备监测</label><select class="select" id="mon-mode">' +
    Object.keys(monitorModes).map(function (key) {
      return '<option value="' + key + '"' + (key === current ? " selected" : "") + '>' + monitorModes[key] + '</option>';
    }).join("") + '</select></div>' +
    field("探测入口", "entry", m.entry || "probe", "text") +
    field("每轮探测数量", "batch", m.batch_size || 1, "number") +
    field("探测并发", "parallel", m.concurrency || 1, "number") +
    field("探测间隔（秒）", "interval", m.interval_sec || 30, "number") +
    field("探测超时（秒）", "timeout", m.timeout_sec || 5, "number") +
    field("状态有效期（秒）", "stale", m.stale_after_sec || 90, "number") +
    '<div class="field"><label class="check"><input type="checkbox" id="mon-pause"' +
    (m.pause_during_upgrade === false ? "" : " checked") + '>升级期间暂停探测</label>' +
    '<span class="sub">定时探测需要运行守护服务。</span></div>';
}

async function loadDevices() {
  var request = ++deviceRequest, panel = $("v-devices");
  try {
    var rows = await api("devices");
    if (request !== deviceRequest || S.view !== "devices") return;
    var ids = Array.from(new Set(rows.map(function (r) { return r.instance_id; })));
    if (!ids.includes(deviceInstance)) deviceInstance = "";
    var scoped = rows.filter(function (r) { return !deviceInstance || r.instance_id === deviceInstance; });
    var shown = scoped.filter(function (r) { if (deviceActivity === "different") return r.version_matches === false;
      if (deviceActivity === "attention") return r.latest && ["WAIT_CONFIRM","REJECTED","FAILED","CANCELLED"].includes(r.latest.status);
      return !deviceActivity || r.activity === deviceActivity; });
    function option(key, label, selected) {
      return '<option value="' + esc(key) + '"' + (key === selected ? ' selected' : '') + '>' + esc(label) + '</option>';
    }
    function time(ts) { return ts == null ? "—" : esc(fmtTime(new Date(ts * 1000).toISOString())); }
    var available = shown.filter(function (r) { return r.can_probe; });
    var h = '<div class="toolbar"><select class="select" aria-label="实例" id="device-scope"><option value="">全部实例</option>' +
      ids.map(function (k) { return option(k, k, deviceInstance); }).join("") +
      '</select><select class="select" aria-label="活跃状态" id="device-activity">' + option("", "全部状态 · " + scoped.length, deviceActivity) +
      Object.keys(activityLabels).map(function (k) {
        return option(k, activityLabels[k] + " · " + scoped.filter(function (r) { return r.activity === k; }).length, deviceActivity);
      }).join("") + option("different", "版本不一致", deviceActivity) + option("attention", "任务异常", deviceActivity) +
      '</select><button class="btn" id="devices-refresh">刷新清单</button>' +
      (writable() && available.length ? '<button class="btn btn-primary" id="devices-probe"' + (probingDevices ? " disabled" : "") +
       '>探测所列目标 · ' + available.length + '</button>' : "") + '</div>';
    h += '<p class="sub">显示 ' + shown.length + ' 个目标。探测失败会保留最近一次有效结果，超过有效期后标记为已过期。</p>';
    h += '<div class="table-wrap"><table><thead><tr><th>目标 / 实例</th><th>活跃状态</th><th>最近活跃</th><th>实测 / 实例目标</th>' +
      '<th>健康 / 升级许可</th><th>最近任务</th><th>监测</th><th>操作</th></tr></thead><tbody>';
    shown.forEach(function (r, index) {
      var color = {online:"ok", offline:"err", stale:"warn", unknown:""}[r.activity];
      h += '<tr><td><strong>' + esc(r.device_id) + '</strong>' + (r.enabled ? "" : " · 已停用或排除") +
        '<div><button class="flow-link" data-action="open-inst" data-id="' + esc(r.instance_id) + '">' + esc(r.instance_id) + '</button></div></td><td><span class="badge ' + color + '">' + activityLabels[r.activity] +
        '</span>' + (r.probe_error ? '<div class="sub">探测失败</div>' : "") +
        '</td><td>' + time(r.last_seen_at) + '</td><td>' + esc(r.current_version || "未知") + ' / ' + esc(r.target_version || "—") +
        '<div class="sub">' + (r.version_matches == null ? "待核实" : r.version_matches ? "一致" : '<span class="need">版本不一致</span>') + '</div></td><td>' +
        esc(r.activity === "online" ? r.health || "未知" : "—") + ' / ' +
        (r.upgrade_allowed == null ? "未知" : r.upgrade_allowed ? "允许" : "禁止") + '</td><td>' +
        (r.run_id ? '<button class="btn btn-sm" data-open-run="' + esc(r.run_id) + '">' + esc(T.statusLabel(r.task_state)) +
        (r.progress >= 0 ? " " + r.progress + "%" : "") + '</button>' : r.latest ?
          '<button class="flow-link" data-open-run="' + esc(r.latest.run_id) + '">' + esc(r.latest.version) + " · " +
          esc(T.statusLabel(r.latest.status)) + '</button><div class="sub">' + esc(r.latest.error || "") + '</div>' : "暂无任务") +
        '</td><td>' + monitorModes[r.mode] + '</td><td class="nowrap"><button class="btn btn-sm" data-observation="' + index + '">详情</button> ' +
        (writable() && r.can_probe ? '<button class="btn btn-sm" data-probe="' + index + '"' + (probingDevices ? " disabled" : "") + '>探测</button>' : "") +
        '</td></tr>';
    });
    if ((S.holds || []).length) {
      h = '<div class="drawer-section"><strong>待核实的现场操作</strong> ' + S.holds.map(function (item) {
        return '<button class="btn btn-sm" data-open-run="' + esc(item.run_id) + '">' +
          esc(item.device_id + " · " + (item.resources.join(", ") || "设备占用")) + '</button>';
      }).join(" ") + '</div>' + h;
    }
    panel.innerHTML = h + '</tbody></table></div>' + (!shown.length ? '<p class="faint">当前条件下没有目标。</p>' : "");
    $("device-scope").onchange = function () { deviceInstance = this.value; loadDevices(); };
    $("device-activity").onchange = function () { deviceActivity = this.value; loadDevices(); };
    $("devices-refresh").onclick = loadDevices;
    if ($("devices-probe")) $("devices-probe").onclick = function () { probeDevices(available); };
    panel.querySelectorAll("[data-probe]").forEach(function (b) {
      b.onclick = function () { probeDevices([shown[b.dataset.probe]]); };
    });
    panel.querySelectorAll("[data-observation]").forEach(function (b) {
      b.onclick = function () {
        var r = shown[b.dataset.observation];
        openDrawer(r.device_id, r.instance_id, '<dl class="kv-grid"><dt>版本采集</dt><dd>' + time(r.version_at) +
          '</dd><dt>最近任务更新</dt><dd>' + time(r.latest && r.latest.updated) +
          '</dd><dt>最近有效状态</dt><dd>' + time(r.observed_at) +
          '</dd><dt>来源</dt><dd>' + (r.source === "probe" ? "探测" : r.source === "push" ? "上报" : "—") +
          '</dd><dt>最近探测</dt><dd>' + time(r.last_probe_at) + '</dd><dt>最近上报</dt><dd>' + time(r.last_report_at) +
          '</dd><dt>设备反馈</dt><dd>' + esc((r.attributes && r.attributes.reason) || r.health || "—") +
          '</dd><dt>探测错误</dt><dd>' + esc(r.probe_error || "—") + '</dd></dl><pre>' +
          esc(JSON.stringify(r.attributes || {}, null, 2)) + '</pre>', '<button class="btn" data-action="close-drawer">关闭</button>');
      };
    });
  } catch (e) { toast("err", "读取设备清单失败", e.message); }
}

async function probeDevices(rows) {
  if (probingDevices) return;
  probingDevices = true;
  var online = 0, offline = 0, busy = 0, ignored = 0, failed = 0;
  document.querySelectorAll("[data-probe],#devices-probe").forEach(function (b) { b.disabled = true; });
  try {
    for (var r of rows) {
      try {
        var res = await api("devices/probe", {instance_id:r.instance_id, device_id:r.device_id, operator:operator()});
        if (res.result === "ok" && res.online === true) online++;
        else if (res.result === "ok" && res.online === false) offline++;
        else if (res.result === "busy") busy++;
        else if (res.result === "changed" || res.result === "expired") ignored++;
        else failed++;
      } catch (e) { failed++; }
    }
    toast(failed ? "err" : (offline || busy || ignored ? "warn" : "ok"), "设备探测结束",
      "在线 " + online + " · 离线 " + offline + " · 忙碌 " + busy +
      (ignored ? " · 未采纳 " + ignored : "") + " · 失败 " + failed);
  } finally { probingDevices = false; loadDevices(); }
}

function probeFormRead() {
  function value(id) { var input = $(id); return input ? input.value.trim() : ""; }
  function split(text) { return text ? text.split(/[,，;；\n]+/).map(function (x) {
    return x.trim();
  }).filter(Boolean) : []; }
  var scope = {};
  var nodeIds = split(value("probe-node-ids"));
  var levels = split(value("probe-levels")).map(Number);
  var instanceIds = split(value("probe-instance-ids"));
  var deviceIds = split(value("probe-device-ids"));
  if (nodeIds.length) scope.node_ids = nodeIds;
  if (levels.length) {
    if (levels.some(function (x) { return !Number.isInteger(x) || x < 1 || x > 256; }))
      throw new Error("层级需为 1 至 256 的整数");
    scope.levels = levels;
  }
  if (instanceIds.length) scope.instance_ids = instanceIds;
  if (deviceIds.length) scope.device_ids = deviceIds;
  var timeout = Number(value("probe-timeout"));
  if (!Number.isInteger(timeout) || timeout < 1 || timeout > 120)
    throw new Error("最长等待需为 1 至 120 秒");
  return {scope: scope, timeout: timeout};
}
function probeStatusText(value) {
  return ({pending:"进行中",complete:"完成",partial:"部分完成",timeout:"已超时",
    no_match:"无匹配目标",skipped:"未在范围",denied:"策略拒绝",failed:"读取失败"})
    [String(value || "").toLowerCase()] || String(value || "未知");
}
function renderProbeResult() {
  var host = $("cascade-probe-result"), p = S.cascadeProbe.result;
  if (!host) return;
  if (!p) {
    host.innerHTML = '<p class="sub" role="status">选择范围后开始单次只读调取。后台执行，不创建升级任务。</p>';
    return;
  }
  var sum = p.summary || {};
  var badgeType = p.status === "complete" ? "ok" :
    p.status === "pending" ? "warn" : p.status === "partial" || p.status === "timeout" ? "err" : "";
  var h = '<div class="probe-summary" role="status" aria-live="polite"><div><strong>状态</strong><span class="badge ' +
    badgeType + '">' + esc(probeStatusText(p.status)) + '</span></div>' +
    '<div><strong>已完成节点</strong>' + (sum.nodes || (p.tree || []).length) + '</div>' +
    '<div><strong>设备回报</strong>' + (sum.received || 0) + ' / ' + (sum.expected || 0) + '</div>' +
    '<div><strong>在线 / 离线</strong>' + (sum.online || 0) + ' / ' + (sum.offline || 0) + '</div>' +
    '<div><strong>失败 / 忙碌</strong>' + (sum.failed || 0) + ' / ' + (sum.busy || 0) + '</div>' +
    '<div><strong>拒绝 / 截断</strong>' + (sum.denied || 0) + ' / ' + (sum.truncated || 0) + '</div></div>';
  h += '<p class="sub">请求 <span class="mono">' + esc(p.request_id || "") + '</span> · 截止 ' +
    esc(p.expires_at ? fmtTime(new Date(p.expires_at * 1000).toISOString()) : "—") +
    (p.pending_children && p.pending_children.length ? ' · 等待下级 ' + esc(p.pending_children.join("、")) : "") + '</p>';
  var all = [];
  (p.tree || []).forEach(function (node) {
    h += '<div class="probe-node"><strong>' + esc((node.path || [node.node_id]).join(" → ")) +
      '</strong><span class="badge ' + (node.status === "complete" ? "ok" :
      node.status === "pending" || node.status === "timeout" ? "warn" : "err") + '">' +
      esc(probeStatusText(node.status)) + '</span>' +
      (node.message ? '<div class="probe-error">' + esc(node.message) + '</div>' : '') + '</div>';
    (node.devices || []).forEach(function (device) { all.push({node: node, device: device}); });
  });
  if (p.pending_nodes && p.pending_nodes.length) {
    h += '<p class="probe-error">尚未收到节点快照</p><ul class="probe-pending">';
    p.pending_nodes.forEach(function (x) {
      h += '<li>' + esc((x.path || [x.node_id]).join(" → ")) + ' · ' +
        esc(probeStatusText(x.status)) + '</li>';
    });
    h += '</ul>';
  }
  if (p.unmatched_nodes && p.unmatched_nodes.length)
    h += '<p class="probe-error">请求中的节点未匹配：' + esc(p.unmatched_nodes.join("、")) + '</p>';
  if (!all.length) {
    h += '<div class="table-empty">' + (p.status === "pending" ? "已开始调取，等待节点回报。" :
      p.status === "timeout" ? "已超时，保留当前收到的节点状态。" : "匹配范围内没有可探测目标。") + '</div>';
  } else {
    var shown = all.slice(0, 500);
    h += '<div class="table-wrap"><table class="probe-table"><thead><tr><th>节点路径</th><th>实例 / 目标</th>' +
      '<th>探测结果</th><th>在线</th><th>当前版本 → 目标版本</th><th>健康 / 观察时间</th><th>详情</th></tr></thead><tbody>';
    shown.forEach(function (entry) {
      var n = entry.node, d = entry.device, r = d.probe || {};
      var label = r.result === "ok" ? (d.online ? "成功" : "设备离线") :
        ({busy:"设备忙碌",changed:"配置已变化",expired:"已过期",interrupted:"节点重启中断",failed:"探测失败"}[r.result] || r.result || "无结果");
      var title = JSON.stringify(d.attributes || {});
      h += '<tr><td class="mono">' + esc((n.path || [n.node_id]).join(" → ")) + '</td><td><strong>' +
        esc(d.instance_id || "") + '</strong><div class="faint mono">' + esc(d.device_id || "") + '</div></td>' +
        '<td><span class="badge ' + (r.result === "ok" ? (d.online ? "ok" : "warn") : "err") +
        '">' + esc(label) + '</span></td><td>' + (d.online === true ? "在线" : d.online === false ? "离线" : "—") +
        '</td><td>' + esc(d.current_version || "未知") + ' → ' + esc(d.target_version || "—") +
        (d.version_matches == null ? "" : (d.version_matches ? " · 一致" : " · 不一致")) + '</td><td>' +
        esc(d.health || "—") + (d.observed_at ? '<div class="faint">' +
        esc(fmtTime(new Date(d.observed_at * 1000).toISOString())) + '</div>' : "") +
        '</td><td>' + (r.error ? '<span class="probe-error">' + esc(r.error) + '</span>' : "") +
        (d.truncated ? '<span class="probe-error">结果已截断</span>' : "") +
        (title && title !== "{}" ? '<span class="faint" title="' + esc(title) + '">属性 ⓘ</span>' : "") +
        '</td></tr>';
    });
    h += '</tbody></table></div>';
    if (all.length > shown.length)
      h += '<p class="sub">显示前 ' + shown.length + ' 台，共 ' + all.length + ' 台。摘要包括全部回报。</p>';
  }
  host.innerHTML = h;
}
async function probeCascadeDevices(resumeId) {
  var p = S.cascadeProbe;
  if (p.polling || (!resumeId && !writable())) return;
  p.polling = true;
  var button = $("cascade-probe-start");
  if (button) button.disabled = true;
  try {
    var job;
    if (resumeId) {
      job = {request_id: resumeId};
      p.jobId = resumeId;
    } else {
      p.jobId = "";
      var form = probeFormRead();
      p.scope = form.scope;
      p.timeout = form.timeout;
      job = await api("cascade/devices/probe",
        {scope: form.scope, timeout_sec: form.timeout, operator: operator()});
      p.jobId = job.request_id;
      sessionStorage.setItem("ota.cascade.probe", job.request_id);
    }
    var current = job, delay = 500, failures = 0, timeoutSeenAt = 0, keepForRecovery = false;
    for (;;) {
      if (current.status) { p.result = current; renderProbeResult(); }
      if (current.status === "complete" || current.status === "partial") break;
      if (current.status === "timeout") {
        if (!timeoutSeenAt) timeoutSeenAt = Date.now();
        if (Date.now() - timeoutSeenAt >= 15000) { keepForRecovery = true; break; }
      } else if (current.status && current.status !== "pending") break;
      await new Promise(function (resolve) { setTimeout(resolve, delay); });
      delay = Math.min(2000, Math.round(delay * 1.5));
      try {
        current = await api("cascade/devices/probe?request_id=" + encodeURIComponent(job.request_id));
        failures = 0;
      } catch (e) {
        failures += 1;
        if (failures >= 3) throw e;
      }
    }
    if (!keepForRecovery) sessionStorage.removeItem("ota.cascade.probe");
    toast(current.status === "complete" ? "ok" : "warn",
      current.status === "complete" ? "\u7ea7\u8054\u8bbe\u5907\u8c03\u53d6\u5b8c\u6210" :
      current.status === "partial" ? "\u7ea7\u8054\u8bbe\u5907\u8c03\u53d6\u90e8\u5206\u5b8c\u6210" :
      keepForRecovery ? "\u63a2\u6d4b\u8d85\u65f6\uff0c\u4efb\u52a1\u4ecd\u53ef\u6062\u590d\u67e5\u770b" : "\u7ea7\u8054\u8bbe\u5907\u8c03\u53d6\u7ed3\u675f",
      (current.summary && current.summary.received || 0) + " \u53f0\u8bbe\u5907\u5df2\u8fd4\u56de\uff0c\u660e\u7ec6\u89c1\u4e0b\u65b9");
    await refresh({silent: true});
  } catch (e) {
    if (p.jobId) {
      sessionStorage.setItem("ota.cascade.probe", p.jobId);
      toast("warn", "调取任务保留，可稍后恢复查看", e.message);
    } else toast("err", "级联设备调取失败", e.message);
  } finally {
    p.polling = false;
    var btn = $("cascade-probe-start");
    if (btn) btn.disabled = !writable();
  }
}
function probeInput(id, label, hint, value) {
  return '<div class="field"><label for="' + id + '">' + esc(label) + '</label><input class="input" id="' + id +
    '" value="' + esc(value) + '" placeholder="' + esc(hint) + '"' + (!writable() ? " disabled" : "") +
    '><div class="hint">' + esc(hint) + '</div></div>';
}
function renderCascadeProbe() {
  var p = S.cascadeProbe, text = function (items) { return (items || []).join(", "); };
  if ($("probe-node-ids")) {
    p.form = {
      nodes: $("probe-node-ids").value, levels: $("probe-levels").value,
      instances: $("probe-instance-ids").value, devices: $("probe-device-ids").value,
      timeout: $("probe-timeout").value
    };
  }
  p.form = p.form || {};
  return '<section class="card cascade-probe"><div class="card-head"><div><h2>级联设备即时调取</h2>' +
    '<p class="sub">通过现有级联通道逐级收集可达节点的只读探测结果。筛选条件可以组合。</p></div>' +
    '<button class="btn btn-primary" id="cascade-probe-start"' + (writable() && !p.polling ? "" : " disabled") +
    '>' + (p.polling ? "调取进行中…" : "开始调取") + '</button></div><div class="card-body"><div class="probe-scope">' +
    probeInput("probe-node-ids", "节点 ID", "留空表示全部可达节点",
      p.form.nodes != null ? p.form.nodes : text(p.scope.node_ids)) +
    probeInput("probe-levels", "层级", "例如 1, 2, 3",
      p.form.levels != null ? p.form.levels : text(p.scope.levels)) +
    probeInput("probe-instance-ids", "实例 ID", "留空表示授权范围内全部",
      p.form.instances != null ? p.form.instances : text(p.scope.instance_ids)) +
    probeInput("probe-device-ids", "设备 ID", "留空表示匹配实例内全部",
      p.form.devices != null ? p.form.devices : text(p.scope.device_ids)) +
    '<div class="field"><label for="probe-timeout">最长等待（秒）</label><input class="input" id="probe-timeout" type="number" min="1" max="120" value="' +
    esc(p.form.timeout || p.timeout || 30) + '"' + (!writable() ? " disabled" : "") + '></div></div>' +
    '<div id="cascade-probe-result" class="probe-output"></div></div></section>';
}
function bindCascadeProbe() {
  var button = $("cascade-probe-start");
  if (!button) return;
  button.addEventListener("click", function () { probeCascadeDevices(); });
  renderProbeResult();
  var saved = sessionStorage.getItem("ota.cascade.probe");
  if (saved && !S.cascadeProbe.polling) probeCascadeDevices(saved);
}

function renderInstances() {
  var h = '<div class="toolbar">' +
    '<div class="search"><svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></svg>' +
    '<input id="inst-search" placeholder="搜索实例 / 设备类型 / 成员" value="' + esc(S.filters.inst) + '"></div>' +
    '<div class="chip-row">' +
    instChip("all", "全部") + instChip("free", "可用") + instChip("locked", "锁定") + "</div>" +
    '<div class="grow"></div>' +
    '<button class="btn" data-action="refresh">' + icon("refresh") + "刷新</button>" +
    '<button class="btn btn-primary" data-action="new-instance"' + (writable() ? "" : " disabled") + ">" + icon("plus") + "新建实例</button>" +
    "</div><div id=\"inst-rows\"></div>";
  $("v-instances").innerHTML = h;
  var box = $("inst-search");
  if (box) box.addEventListener("input", function () { S.filters.inst = box.value; renderInstanceRows(); });
  renderInstanceRows();
}
function instChip(key, label) {
  return '<button class="chip ' + (S.filters.instState === key ? "on" : "") + '" data-action="inst-filter" data-key="' +
    key + '">' + label + "</button>";
}
function renderInstanceRows() {
  var q = S.filters.inst.toLowerCase();
  var list = S.instances.filter(function (i) {
    if (S.filters.instState === "locked" && !i.locked_by) return false;
    if (S.filters.instState === "free" && i.locked_by) return false;
    if (!q) return true;
    var members = ((i.device_selector || {}).member_snapshot || []).join(" ");
    return (i.instance_id + " " + i.device_type + " " + i.type_id + " " + members).toLowerCase().indexOf(q) >= 0;
  });
  if (!list.length) {
    $("inst-rows").innerHTML = emptyState("没有匹配的实例",
      S.instances.length ? "调整搜索或筛选条件。" : "实例由配置文件定义；新建或执行配置重载后出现。",
      writable() ? '<button class="btn btn-primary" data-action="new-instance">新建实例</button>' : "");
    return;
  }
  var h = '<div class="card"><div class="card-body tight"><div class="table-wrap"><table class="inst-table"><thead><tr>' +
    "<th>" + term("instance", "实例") + "</th><th>" + term("type_template", "类型模板") + "</th>" +
    "<th>" + term("archive", "目标版本") + "</th><th>成员</th>" +
    "<th>策略</th><th>状态</th>" +
    '<th class="num">操作</th></tr></thead><tbody>';
  list.forEach(function (i) {
    var members = ((i.device_selector || {}).member_snapshot || []);
    var st = i.strategy || {};
    var script = i.script_ref || {};
    var rehearsal = script.source === "rehearsal";
    h += '<tr class="clickable" data-open-inst="' + esc(i.instance_id) + '">' +
      '<td><strong>' + esc(i.instance_id) + "</strong><div class=\"sub mono\">" + esc(i.device_type) + "</div></td>" +
      "<td>" + esc(i.type_id) + "</td>" +
      '<td class="nowrap">' + esc(((i.target_version_ptr || {}).version) || "—") +
      '<div class="sub">' + esc(((i.target_version_ptr || {}).version_set) || "") + "</div></td>" +
      "<td>" + members.length + ' 台<div class="sub truncate" style="max-width:180px">' + esc(members.slice(0, 3).join(", ")) + (members.length > 3 ? "…" : "") + "</div></td>" +
      '<td><span class="sub" title="设备无响应超过这个时长就判为失效，允许重试">超时 ' +
      esc(st.timeout_sec) + "s</span> · " +
      '<span class="sub" title="单台失败后自动重试几次；0 表示不自动重试">重试 ' +
      esc(st.retry_count) + "</span> · " +
      '<span class="sub" title="同时下发几台；∞ 表示全量并行">并发 ' +
      esc(st.concurrency || "∞") + "</span>" +
      '<div class="sub">' + (st.require_approval
        ? "需审批 L" + esc(st.approval_level || 1) : "免审批") +
      " · " + enumBadge("rollback_mode", st.rollback_mode || "manual_confirm") + "</div></td>" +
      // 锁定要显示成"能被谁理解"的东西：原来是一串 RUN-2026...0003，看的人
      // 只知道"被锁了"，不知道该去哪。这里点一下直接跳到那张切换单。
      "<td>" + (i.locked_by
        ? '<span class="badge warn">������</span><div class="sub">�� <button class="link" ' +
          'data-open-run="' + esc(i.locked_by) + '" title="�㿪�����л���">' +
          esc(shortId(i.locked_by)) + " ռ��</div>"
        : rehearsal
          ? badge("UNKNOWN", "�������") + '<div class="sub">�����滻�����ʵ�����</div>'
          : badge("SUCCESS", "����")) + "</td>" +
      '<td class="num"><div class="row-actions">' +
      '<button class="btn btn-sm" data-action="new-run" data-instance="' + esc(i.instance_id) + '"' + (i.locked_by || !writable() ? " disabled" : "") + ">建单</button>" +
      '<button class="btn btn-sm btn-ghost" data-action="edit-instance" data-id="' + esc(i.instance_id) + '"' + (i.locked_by || !writable() ? " disabled" : "") + ">编辑</button>" +
      '<button class="btn btn-sm btn-ghost" data-action="open-inst" data-id="' + esc(i.instance_id) + '">详情</button>' +
      "</div></td></tr>";
  });
  h += "</tbody></table></div></div></div>";
  $("inst-rows").innerHTML = h;
}

function openInstance(id) {
  var i = S.instances.filter(function (x) { return x.instance_id === id; })[0];
  if (!i) { toast("err", "实例不存在", id); return; }
  var ptr = i.target_version_ptr || {}, sr = i.script_ref || {}, st = i.strategy || {};
  var ds = i.device_selector || {};
  var related = S.runs.filter(function (r) { return r.instance_id === id; }).slice(-5).reverse();
  var body = '<div class="drawer-section"><h3>定义</h3><dl class="kv-grid">' +
    "<dt>实例 ID</dt><dd>" + esc(i.instance_id) + copyBtn(i.instance_id) + "</dd>" +
    "<dt>设备类型</dt><dd>" + esc(i.device_type) + "</dd>" +
    "<dt>类型模板</dt><dd>" + esc(i.type_id) + " · 规则 " + esc(i.rule_version || "—") + "</dd>" +
    "<dt>版本集</dt><dd>" + esc(ptr.version_set || "—") + "</dd>" +
    "<dt>目标版本</dt><dd>" + esc(ptr.version || "—") + "</dd>" +
    "<dt>工件哈希</dt><dd><span class=\"hash\">" + esc(ptr.artifact_hash || "—") + "</span>" + copyBtn(ptr.artifact_hash || "") + "</dd>" +
    "<dt>脚本集</dt><dd>" + esc(sr.script_set_id || "—") + " v" + esc(sr.script_version || "—") +
    '<div class="sub">' + esc(sr.script_dir || sr.source || "运维维护") + "</div></dd>" +
    "<dt>锁定</dt><dd>" + (i.locked_by ? badge("RUNNING", "锁定于 " + shortId(i.locked_by)) : "未锁定") + "</dd>" +
    "</dl></div>";
  body += '<div class="drawer-section"><h3>策略</h3><dl class="kv-grid">' +
    "<dt>超时 / 重试</dt><dd>" + esc(st.timeout_sec) + " 秒 · " + esc(st.retry_count) + " 次</dd>" +
    "<dt>并发上限</dt><dd>" + esc(st.concurrency || "不限制") + "</dd>" +
    "<dt>允许降级</dt><dd>" + (st.allow_downgrade ? "是" : "否") + "</dd>" +
    "<dt>回退模式</dt><dd>" + esc(st.rollback_mode || "manual_confirm") + "</dd>" +
    "<dt>默认灰度</dt><dd>" + esc(st.default_rollout_mode || "all") + "</dd>" +
    "<dt>审批</dt><dd>" + (st.require_approval ? "需要 · 级别 " + esc(st.approval_level || 1) : "不需要") + "</dd>" +
    "</dl></div>";
  if (writable()) body += '<button class="btn btn-sm" data-action="instance-check" data-id="' + esc(id) + '">实例接入检查</button> ';
  body += '<button class="btn btn-sm" data-action="device-list" data-id="' + esc(id) + '">查看设备活跃状态</button>';
  body += ' <button class="btn btn-sm" data-action="series" data-id="' + esc(i.target_version_ptr.version_set) + '">关联版本档</button>';
  body += '<div class="drawer-section"><h3>成员（' + ((ds.member_snapshot || []).length) + " 台）</h3>" +
    (((ds.member_snapshot || []).length) ? '<div class="chip-row">' +
      ds.member_snapshot.map(function (d) { return '<span class="chip">' + esc(d) + "</span>"; }).join("") + "</div>" +
      '<p class="faint" style="font-size:11px;margin-top:8px">快照于 ' + esc(ds.captured_at || "—") +
      "；排除 " + esc((ds.exclude_device_ids || []).join(", ") || "无") + "</p>"
      : '<p class="faint">成员为空；建单会被拒绝。</p>') + "</div>";
  if ((i.targets || []).length) {
    body += '<div class="drawer-section"><h3>执行目标</h3>' + i.targets.map(function (row) {
      var enabled = row.enabled !== false && !(ds.exclude_device_ids || []).includes(row.id);
      return '<p>' + esc(row.id) + (enabled ? "" : " · 已停用或排除") +
        (row.resources ? " · 资源 " + esc(row.resources.join(", ")) : "") + '</p>';
    }).join("") + '</div>';
  }
  body += '<div class="drawer-section"><h3>最近切换单</h3>' +
    (related.length ? runTable(related, true) : '<p class="faint" style="font-size:11.5px">该实例暂无切换单。</p>') + "</div>";
  var foot = "";
  if (writable()) {
    foot += '<button class="btn btn-primary" data-action="new-run" data-instance="' + esc(id) + '"' +
      (i.locked_by ? " disabled" : "") + ">创建切换单</button>";
    foot += '<button class="btn" data-action="edit-instance" data-id="' + esc(id) + '"' + (i.locked_by ? " disabled" : "") + ">编辑配置</button>";
    foot += '<button class="btn btn-danger" data-action="delete-instance" data-id="' + esc(id) + '"' + (i.locked_by ? " disabled" : "") + ">删除</button>";
  }
  foot += '<button class="btn btn-ghost" data-action="close-drawer">关闭</button>';
  openDrawer("实例 " + id, i.device_type + " · " + (ds.member_snapshot || []).length + " 台设备", body, foot);
}

// OTA type IDs and device models are configuration data. The UI never
// enumerates a framework-owned type list.
var programActions = {query: "查询", pause: "暂停", resume: "恢复", cancel: "取消",
                      on_failure: "失败回调", finalize: "收尾回调"};

function programFields(program) {
  var h = '<div class="field full"><strong>实例流程 · 协议 2.0</strong>' +
    '<div class="sub">按调用顺序填写入口名，用逗号分隔。留空继承程序集。异步控制需要启用查询。</div></div>' +
    '<div class="field"><label for="flow-switch">升级步骤</label><input class="input" id="flow-switch" placeholder="继承"></div>' +
    '<div class="field"><label for="flow-rollback">回退步骤</label><input class="input" id="flow-rollback" placeholder="继承">' +
    '<label class="check"><input type="checkbox" id="disable-rollback">关闭回退</label></div>';
  Object.keys(programActions).forEach(function (key) {
    h += '<div class="field"><label for="entry-' + key + '">' + programActions[key] + '</label>' +
      '<select class="select" id="entry-' + key + '"><option value="">继承</option>' +
      '<option value="off">关闭</option><option value="on">启用 ' + key + '</option></select></div>';
  });
  return h + '<div class="field full"><details><summary>高级 JSON · 自定义映射、参数与查询策略</summary>' +
    '<textarea class="textarea" id="f-program" rows="7" aria-label="实例流程覆盖">' +
    esc(JSON.stringify(program, null, 2)) + '</textarea></details>' +
    '<div id="entry-palette" class="flow-actions"></div>' +
    '<button type="button" class="btn" id="preview-program">预览生效流程</button>' +
    '<div class="sub" role="status" id="program-preview" style="white-space:pre-wrap;overflow-wrap:anywhere"></div></div>';
}

function readProgram() {
  var p = JSON.parse($("f-program").value.trim() || "{}");
  function object(v) { return v && typeof v === "object" && !Array.isArray(v); }
  if (!object(p)) throw new Error("实例流程覆盖必须是 JSON 对象");
  ["workflow", "controls", "hooks"].forEach(function (key) {
    if (key in p && !object(p[key])) throw new Error(key + " 必须是对象");
  });
  ["switch", "rollback"].forEach(function (key) {
    var steps = (p.workflow || {})[key];
    if (steps !== undefined && (!Array.isArray(steps) || (!steps.length && key === "switch") ||
        !steps.every(function (name) { return typeof name === "string" && /^[a-zA-Z0-9_][a-zA-Z0-9_.-]*$/.test(name); })))
      throw new Error(key + " 需要有效的入口名列表");
  });
  return p;
}

function parameterControls(schema, area, target) {
  var parent = area.parentElement;
  var old = parent.querySelector(".schema-inputs");
  if (old) old.remove();
  var box = document.createElement("div");
  box.className = "schema-inputs form-grid";
  function values() {
    var src = target ? JSON.parse(area.value || "{}") : readProgram().parameters || {};
    if (!src || typeof src !== "object" || Array.isArray(src)) throw new Error("参数需要 JSON 对象");
    return src;
  }
  var initial = values();
  Object.keys(schema).forEach(function (key) {
    var rule = schema[key];
    if ((rule.scope === "target") !== target) return;
    var label = document.createElement("label");
    label.className = "field";
    label.textContent = (rule.title || key) + (rule.required ? " *" : "");
    var options = rule.enum || (rule.type === "boolean" ? [true, false] : null);
    var input = document.createElement(options ? "select" : "input");
    input.className = options ? "select" : "input";
    input.dataset.param = key;
    if (options) {
      input.add(new Option("继承", ""));
      options.forEach(function (v) { input.add(new Option(String(v), JSON.stringify(v))); });
    }
    var plain = rule.type === "string" && !options;
    if (Object.prototype.hasOwnProperty.call(initial, key))
      input.value = plain ? initial[key] : JSON.stringify(initial[key]);
    input.placeholder = rule.default === undefined ? "继承" : "默认 " + JSON.stringify(rule.default);
    input.onchange = function () {
      try {
        var obj = values();
        if (input.value === "") delete obj[key];
        else Object.defineProperty(obj, key, {value: plain ? input.value : JSON.parse(input.value),
          enumerable: true, configurable: true});
        var p = target ? obj : Object.assign(readProgram(), {parameters:obj});
        area.value = JSON.stringify(p, null, 2);
        if (!target) area.dispatchEvent(new Event("input"));
        $("program-preview").textContent = "参数已修改，重新预览可检查生效流程。";
      } catch (e) { toast("err", "参数无效", e.message); }
    };
    label.appendChild(input);
    box.appendChild(label);
  });
  if (box.children.length) {
    area.insertAdjacentElement("afterend", box);
    area.oninput = target ? function () { box.remove(); } : area.oninput;
  }
}

function setupProgram() {
  var json = $("f-program"), output = $("program-preview"), revision = 0;
  function invalidate() { revision++; output.textContent = ""; }
  function group(key) { return key === "on_failure" || key === "finalize" ? "hooks" : "controls"; }
  function render() {
    invalidate();
    try {
      var p = readProgram(), flows = p.workflow || {};
      $("flow-switch").value = (flows.switch || []).join(", ");
      $("flow-rollback").value = (flows.rollback || []).join(", ");
      $("disable-rollback").checked = $("flow-rollback").disabled = !!flows.rollback && !flows.rollback.length;
      Object.keys(programActions).forEach(function (key) {
        var el = $("entry-" + key), value = (p[group(key)] || {})[key];
        el.options.length = 3;
        if (value !== undefined && value !== false && value !== key) el.add(new Option("映射到 " + value, "custom"));
        el.value = value === false ? "off" : value === key ? "on" : value === undefined ? "" : "custom";
      });
    } catch (e) { output.textContent = e.message; }
  }
  function update(section, key, value) {
    invalidate();
    try {
      var p = readProgram(), obj = p[section] || {};
      if (value === undefined) delete obj[key];
      else obj[key] = value;
      if (Object.keys(obj).length) p[section] = obj;
      else delete p[section];
      json.value = JSON.stringify(p, null, 2);
      render();
    } catch (e) { output.textContent = e.message; }
  }
  function flow(key) {
    var steps = splitList($("flow-" + key).value);
    update("workflow", key, key === "rollback" && $("disable-rollback").checked ? [] : steps.length ? steps : undefined);
  }
  ["switch", "rollback"].forEach(function (key) {
    $("flow-" + key).onchange = function () { flow(key); };
    $("flow-" + key).oninput = invalidate;
  });
  $("disable-rollback").onchange = function () { flow("rollback"); };
  Object.keys(programActions).forEach(function (key) {
    $("entry-" + key).onchange = function () {
      update(group(key), key, this.value === "off" ? false : this.value === "on" ? key : undefined);
    };
  });
  json.oninput = render;
  $("f-dir").oninput = function () {
    invalidate();
    $("entry-palette").innerHTML = "";
    document.querySelectorAll("#modal-body .schema-inputs").forEach(function (el) {el.remove();});
  };
  $("f-dir").onchange = function () {if (this.value.trim()) $("preview-program").click();};
  $("preview-program").onclick = async function () {
    var request = ++revision;
    output.textContent = "正在校验入口文件…";
    try {
      var spec = await api("config/program-preview", {script_dir: $("f-dir").value.trim(), program: readProgram()});
      if (request !== revision || json !== $("f-program")) return;
      if (!spec.workflow) { output.textContent = "程序集采用同步协议，按原有入口配置执行。"; return; }
      var palette = $("entry-palette");
      palette.innerHTML = '<label>可用入口<select class="select" id="entry-choice">' +
        (spec.available || Object.keys(spec.files)).map(function (k) {return '<option>' + esc(k) + '</option>';}).join("") +
        '</select></label>';
      ["switch","rollback"].forEach(function (key) {
        var btn = document.createElement("button");
        btn.className = "btn btn-sm";
        btn.type = "button";
        btn.textContent = key === "switch" ? "追加到升级" : "追加到回退";
        btn.onclick = function () {
          var steps = splitList($("flow-" + key).value);
          if (!steps.length) steps = (spec.workflow[key] || []).slice();
          steps.push($("entry-choice").value);
          if (key === "rollback") $("disable-rollback").checked = false;
          $("flow-" + key).value = steps.join(", ");
          flow(key);
          $("preview-program").click();
        };
        palette.appendChild(btn);
        $("flow-" + key).placeholder = "继承 · " + (spec.workflow[key] || []).join(", ");
      });
      parameterControls(spec.schema || {}, json, false);
      document.querySelectorAll(".target-row textarea").forEach(function (area) {
        parameterControls(spec.schema || {}, area, true);
      });
      function describe(name) { return name + " (" + spec.files[name].file + ")"; }
      var lines = ["升级 · " + spec.workflow.switch.map(describe).join(" → "),
                   "回退 · " + (spec.workflow.rollback || []).map(describe).join(" → ")];
      if (!spec.workflow.rollback) lines[1] += "关闭";
      Object.keys(spec.auxiliary).forEach(function (key) {
        lines.push(programActions[key] + " · " + describe(spec.auxiliary[key]));
      });
      if (spec.auxiliary.query) lines.push("查询间隔 " + spec.interval + " 秒，每步最多 " + spec.max_queries + " 次");
      if (Object.keys(spec.schema || {}).length) {
        json.parentElement.open = true;
        lines.push("程序集参数已加载，可直接编辑或使用 JSON。");
      }
      lines.push("已核对依赖文件 " + Object.keys(spec.dependencies || {}).length + " 个");
      output.textContent = lines.join("\n");
    } catch (e) { if (request === revision) output.textContent = e.message; }
  };
  render();
  if ($("f-dir").value.trim()) $("preview-program").click();
}

function targetFields(inst, ds) {
  return '<div class="field full"><label>执行目标</label>' +
    '<select class="select" id="target-mode"><option value="ids">成员 ID 列表</option>' +
    '<option value="rows"' + ((inst.targets || []).length ? ' selected' : '') + '>逐目标配置</option>' +
    '<option value="local">单个本地目标</option></select>' +
    '<div id="target-ids"><input class="input" id="f-members" value="' +
    esc((ds.member_snapshot || []).join(", ")) + '" placeholder="DEV-001, DEV-002"></div>' +
    '<div id="target-editor" hidden><div class="sub">每行一个目标。参数填写 JSON 对象，共享资源用逗号分隔。同名资源互斥。</div>' +
    '<div id="target-rows"></div><button type="button" class="btn btn-sm" id="add-target">添加目标</button>' +
    '<details><summary>批量追加 JSON 数组</summary><textarea class="textarea" id="target-batch" rows="4" ' +
    'placeholder=\'[{"id":"A","parameters":{"address":1},"resources":["bus-A"]}]\'></textarea>' +
    '<button type="button" class="btn btn-sm" id="import-targets">追加到列表</button></details></div>' +
    '<div class="sub" id="target-count" role="status"></div></div>';
}

function readTargets() {
  return Array.from($("target-rows").children).map(function (row, index) {
    var item = {id: row.querySelector(".target-id").value.trim()};
    var params;
    try { params = JSON.parse(row.querySelector("textarea").value.trim() || "{}"); }
    catch (e) { throw new Error("第 " + (index + 1) + " 行参数 JSON 无效"); }
    if (!params || Array.isArray(params) || typeof params !== "object") throw new Error("目标参数需要 JSON 对象");
    if (Object.keys(params).length) item.parameters = params;
    var keys = splitList(row.querySelector(".target-res").value);
    if (keys.length) item.resources = keys;
    if (!row.querySelector("input[type=checkbox]").checked) item.enabled = false;
    return item;
  });
}

function setupTargets(inst) {
  var mode = $("target-mode"), rows = $("target-rows");
  function count() {
    var excluded = splitList($("f-exclude").value);
    var ids = mode.value === "ids" ? splitList($("f-members").value) :
      mode.value === "local" ? [$("f-id").value.trim() + "-local"] :
      Array.from(rows.children).map(function (r) {
        return r.querySelector("[type=checkbox]").checked && r.querySelector(".target-id").value.trim();
      });
    var active = ids.filter(function (id) { return id && excluded.indexOf(id) < 0; });
    $("target-count").textContent = "已配置 " + ids.length + " 个目标，预计创建 " + active.length + " 个任务";
  }
  function add(item) {
    var row = document.createElement("fieldset");
    row.className = "target-row";
    row.innerHTML = '<label><input type="checkbox" ' + (item.enabled === false ? "" : "checked") + '>启用</label>' +
      '<input class="input target-id" aria-label="目标 ID" placeholder="目标 ID" value="' + esc(item.id || "") + '">' +
      '<input class="input target-res" aria-label="共享资源" placeholder="共享资源（可选）" value="' +
      esc((item.resources || []).join(", ")) + '">' +
      '<button class="btn btn-sm" type="button">移除</button>' +
      '<textarea class="textarea" rows="2" aria-label="目标参数">' + esc(JSON.stringify(item.parameters || {})) + '</textarea>';
    row.querySelector("button").onclick = function () { row.remove(); count(); };
    rows.appendChild(row);
  }
  mode.onchange = function () {
    $("target-ids").hidden = mode.value !== "ids";
    $("target-editor").hidden = mode.value !== "rows";
    if (mode.value === "rows" && !rows.children.length)
      splitList($("f-members").value).forEach(function (id) { add({id: id}); });
    count();
  };
  $("add-target").onclick = function () { add({}); count(); };
  $("import-targets").onclick = function () {
    try {
      var items = JSON.parse($("target-batch").value);
      if (!Array.isArray(items) || !items.length || !items.every(function (i) {
        return i && typeof i.id === "string" && i.id.trim() &&
          Object.keys(i).every(function (key) { return ["id","parameters","resources","enabled"].includes(key); }) &&
          (!("enabled" in i) || typeof i.enabled === "boolean") &&
          (!("parameters" in i) || (i.parameters && typeof i.parameters === "object" && !Array.isArray(i.parameters))) &&
          (!("resources" in i) || (Array.isArray(i.resources) && i.resources.every(function (v) { return typeof v === "string"; })));
      })) throw new Error("请检查目标 ID、参数、资源和启用状态");
      items.forEach(add);
      $("target-batch").value = "";
      count();
    } catch (e) { toast("err", "追加失败", e.message); }
  };
  [rows, $("f-members"), $("f-exclude"), $("f-id")].forEach(function (el) { el.addEventListener("input", count); });
  (inst.targets || []).forEach(add);
  mode.onchange();
}

function instanceForm(inst) {
  inst = inst || {};
  var ds = inst.device_selector || {}, st = inst.strategy || {}, sr = inst.script_ref || {};
  var editing = !!inst.instance_id;
  var typeOpts = S.types.map(function (t) {
    return '<option value="' + esc(t.type_id) + '"' + (t.type_id === inst.type_id ? " selected" : "") + ">" +
      esc(t.type_id) + " · " + esc(t.artifact_format || "") + "</option>";
  }).join("");
  var vsList = {};
  S.archives.forEach(function (a) { vsList[a.version_set_id] = 1; });
  var ptr = inst.target_version_ptr || {};
  var h = '<div class="form-grid">' +
    '<div class="field"><label>实例 ID</label><input class="input" id="f-id" value="' + esc(inst.instance_id || "") + '"' +
    (editing ? " readonly" : "") + ' placeholder="instance-id"></div>' +
    '<div class="field"><label>设备型号 / 系列</label><input class="input" id="f-devtype" value="' + esc(inst.device_type || "") + '" placeholder="device-model-or-family"></div>' +
    '<div class="field"><label>类型模板</label><select class="select" id="f-type">' + (typeOpts || '<option value="">请先创建类型模板</option>') + "</select></div>" +
    '<div class="field"><label>版本集</label><input class="input" id="f-vs" value="' + esc(ptr.version_set || Object.keys(vsList)[0] || "vs-default") + '"></div>' +
    '<div class="field"><label>初始目标版本</label><input class="input" id="f-ver" value="' + esc(ptr.version || "1.0.0") + '"' +
    (editing ? " readonly" : "") + '><div class="hint">' + (editing ? "目标版本只能由切换单推进，配置不可覆盖" : "必须已发布，否则建单会被拒绝") + "</div></div>" +
    '<div class="field"><label>工件哈希</label><input class="input" id="f-hash" value="' + esc(ptr.artifact_hash || "") + '" placeholder="留空取版本档" ' + (editing ? "readonly" : "") + "></div>" +
    '<div class="field"><label>脚本集 ID</label><input class="input" id="f-scripts" value="' + esc(sr.script_set_id || ("scripts-" + (inst.type_id || "default") + "-v1")) + '"></div>' +
    '<div class="field"><label>脚本版本</label><input class="input" id="f-scriptver" value="' + esc(sr.script_version || "1.0.0") + '"></div>' +
    '<div class="field full"><label>程序目录（可选）</label><input class="input" id="f-dir" value="' + esc(sr.script_dir || "") + '"></div>' +
    '<div class="field full"><label>脚本哈希</label><input class="input" id="f-script-hash" value="' +
    esc(sr.script_hash == null ? "" : sr.script_hash) + '"></div>' +
    programFields(sr.program || {}) +
    targetFields(inst, ds) +
    monitorFields(inst.monitoring || {}) +
    '<div class="field full"><label>排除设备（逗号分隔）</label><input class="input" id="f-exclude" value="' +
    esc((ds.exclude_device_ids || []).join(", ")) + '" placeholder="可选"></div>' +
    '<div class="field"><label>超时（秒）</label><input class="input" id="f-timeout" type="number" min="1" value="' + esc(st.timeout_sec || 60) + '"></div>' +
    '<div class="field"><label>重试次数</label><input class="input" id="f-retry" type="number" min="0" value="' + esc(st.retry_count == null ? 1 : st.retry_count) + '"></div>' +
    '<div class="field"><label>并发上限（0 = 不限）</label><input class="input" id="f-conc" type="number" min="0" value="' + esc(st.concurrency || 0) + '"></div>' +
    '<div class="field"><label>默认灰度</label><select class="select" id="f-rollout">' +
    ["all", "canary", "staged"].map(function (m) { return '<option value="' + m + '"' + (st.default_rollout_mode === m ? " selected" : "") + ">" + m + "</option>"; }).join("") +
    "</select></div>" +
    '<div class="field"><label>回退模式</label><select class="select" id="f-rollback">' +
    ["manual_confirm", "auto"].map(function (m) { return '<option value="' + m + '"' + (st.rollback_mode === m ? " selected" : "") + ">" + m + "</option>"; }).join("") +
    "</select></div>" +
    '<div class="field"><label>审批</label><label class="check"><input type="checkbox" id="f-approval"' +
    (st.require_approval ? " checked" : "") + "> 需要审批</label></div>" +
    '<div class="field"><label>审批级别</label><input class="input" id="f-level" type="number" min="1" max="3" value="' + esc(st.approval_level || 1) + '"></div>' +
    '<div class="field full"><label class="check"><input type="checkbox" id="f-allowdown"' +
    (st.allow_downgrade ? " checked" : "") + "> 允许降级（不推荐；回退请走回退单）</label></div>" +
    "</div>";
  return h;
}

function newInstanceModal() {
  openModal({
    title: "新建实例", wide: true, body: instanceForm(null),
    foot: '<button class="btn" data-close="1">取消</button><button class="btn btn-primary" id="save-inst">创建</button>',
    onOpen: function () {
      $("modal-foot").querySelector("[data-close]").addEventListener("click", closeModal);
    }
  });
  setupProgram();
  setupTargets({});
  $("save-inst").addEventListener("click", function () { saveInstance(false); });
}

function editInstanceModal(id) {
  var inst = S.instances.filter(function (x) { return x.instance_id === id; })[0];
  if (!inst) return;
  openModal({
    title: "编辑实例 · " + id, wide: true, body: instanceForm(inst),
    foot: '<button class="btn" data-close="1">取消</button><button class="btn btn-primary" id="save-inst">保存</button>',
    onOpen: function () {
      $("modal-foot").querySelector("[data-close]").addEventListener("click", closeModal);
    }
  });
  setupProgram();
  setupTargets(inst);
  $("save-inst").addEventListener("click", function () { saveInstance(true, inst); });
}

function splitList(v) {
  return v.split(/[,，\n]/).map(function (x) { return x.trim(); }).filter(Boolean);
}

async function saveInstance(editing, inst) {
  var ds = (inst || {}).device_selector || {}, sr = (inst || {}).script_ref || {};
  try {
    var payload = {
      instance_id: $("f-id").value.trim(),
      device_type: $("f-devtype").value.trim(),
      type_id: $("f-type").value,
      version_set: $("f-vs").value.trim(),
      version: $("f-ver").value.trim(),
      artifact_hash: $("f-hash").value.trim(),
      script_dir: $("f-dir").value.trim(),
      program: readProgram(),
      monitoring: {
        batch_size: Number($("mon-batch").value), concurrency: Number($("mon-parallel").value),
        mode: $("mon-mode").value, entry: $("mon-entry").value.trim(),
        interval_sec: Number($("mon-interval").value), timeout_sec: Number($("mon-timeout").value),
        stale_after_sec: Number($("mon-stale").value), pause_during_upgrade: $("mon-pause").checked
      },
      script_set_id: $("f-scripts").value.trim(),
      script_version: $("f-scriptver").value.trim(),
      script_hash: $("f-script-hash").value.trim(),
      script_source: sr.source || "ops_maintained",
      match_labels: ds.match_labels || {},
      captured_at: ds.captured_at || "",
      member_snapshot: splitList($("f-members").value),
      exclude_device_ids: splitList($("f-exclude").value),
      strategy: {
        timeout_sec: parseInt($("f-timeout").value, 10) || 60,
        retry_count: parseInt($("f-retry").value, 10) || 0,
        concurrency: parseInt($("f-conc").value, 10) || 0,
        allow_downgrade: $("f-allowdown").checked,
        rollback_mode: $("f-rollback").value,
        default_rollout_mode: $("f-rollout").value,
        require_approval: $("f-approval").checked,
        approval_level: parseInt($("f-level").value, 10) || 1
      },
      operator: operator()
    };
    if (!payload.instance_id) throw new Error("实例 ID 不能为空");
    if ($("target-mode").value !== "ids") {
      payload.targets = $("target-mode").value === "local" ? [{id: payload.instance_id + "-local"}] : readTargets();
      delete payload.member_snapshot;
      if (!payload.targets.length) throw new Error("请添加执行目标");
    } else if (!payload.member_snapshot.length) throw new Error("至少需要一个成员设备");
    var r = await api("config/instances", payload);
    closeModal();
    toast("ok", editing ? "实例已更新" : "实例已创建", r.instance_id + " · " + r.device_selector.member_snapshot.length + " 个目标");
    await refresh({ silent: true });
    if (drawerOpen()) openInstance(r.instance_id);
  } catch (e) { toast("err", "保存失败", e.message); }
}

function createInstance() { newInstanceModal(); }

async function deleteInstance(id) {
  var ok = await confirmAction({
    title: "删除实例配置", danger: true, ok: "删除",
    text: "将删除 config/instances/" + id + ".yaml。已发布的版本档、审计与切换单记录不受影响。",
    detail: id
  });
  if (!ok) return;
  try {
    await api("config/instances/delete", { instance_id: id, operator: operator() });
    toast("ok", "已删除", id);
    if (drawerOpen()) closeDrawer();
    await refresh({ silent: true });
  } catch (e) { toast("err", "删除失败", e.message); }
}

/* ---------- 版本档 ---------- */
function renderArchives() {
  var h = '<div class="toolbar">' +
    '<div class="search"><svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></svg>' +
    '<input id="arch-search" placeholder="搜索版本 / 版本集 / 类型" value="' + esc(S.filters.arch) + '"></div>' +
    '<div class="grow"></div>' +
    '<button class="btn" data-action="resolve-version">解析版本</button>' +
    '<button class="btn" data-action="gc-version"' + (writable() ? "" : " disabled") + ">回收旧版本</button>" +
    '<button class="btn" data-action="upload-version"' + (writable() ? "" : " disabled") + ">" + icon("upload") + "上传版本档</button>" +
    '<button class="btn btn-primary" data-action="publish-version"' + (writable() ? "" : " disabled") + ">发布已落盘 manifest</button>" +
    "</div><div id=\"arch-rows\"></div>";
  $("v-archives").innerHTML = h;
  var box = $("arch-search");
  if (box) box.addEventListener("input", function () { S.filters.arch = box.value; renderArchiveRows(); });
  renderArchiveRows();
}
function seriesInstances(vs) {
  return S.instances.filter(function (i) { return i.target_version_ptr.version_set === vs; });
}
function upgradeLink(inst, v) {
  if (!writable()) return "";
  return '<button class="btn btn-sm btn-primary" data-action="new-run" data-instance="' + esc(inst.instance_id) +
    '" data-version="' + esc(v) + '"' + (inst.locked_by ? ' disabled' : '') + '>' + (inst.locked_by ? "已锁定" : "预览升级") + '</button>';
}
function renderArchiveRows() {
  var q = S.filters.arch.toLowerCase();
  var list = S.archives.filter(function (a) {
    if (!q) return true;
    return (a.version_set_id + " " + a.version + " " + a.type_id).toLowerCase().indexOf(q) >= 0;
  });
  if (!list.length) {
    $("arch-rows").innerHTML = S.archives.length
      ? emptyState("没有匹配的版本档", "当前筛选条件下没有结果。",
          '<div class="empty-action"><button class="btn btn-sm" data-action="reset-arch-filter">清空筛选</button></div>')
      : emptyState("还没有已发布的版本档",
          "版本档来自 config/manifests/ 下的 manifest 文件。发布后不可变；同版本改内容会被拒绝。",
          '<div class="empty-action"><button class="btn btn-sm btn-primary" data-action="publish-version"' +
          (writable() ? "" : " disabled") + ">发布版本档</button>" +
          '<button class="btn btn-sm btn-ghost" data-action="go" data-tab="config">打开配置中心看 manifests</button></div>');
    return;
  }
  var groups = {};
  list.forEach(function (a) { (groups[a.version_set_id] = groups[a.version_set_id] || []).push(a); });
  var h = "";
  Object.keys(groups).forEach(function (vs) {
    var linked = seriesInstances(vs);
    var rows = groups[vs].slice().sort(function (a, b) { return String(b.version).localeCompare(String(a.version), undefined, {numeric:true}); });
    h += '<div class="card"><div class="card-head"><h2>' + esc(vs) + "</h2><span class=\"sub\">" +
      rows.length + ' 个版本</span><div class="card-actions flow-actions">' + (linked.map(function (i) {
        return '<button class="flow-link" data-action="open-inst" data-id="' + esc(i.instance_id) + '">' + esc(i.instance_id) +
          '</button><button class="btn btn-sm" data-action="device-list" data-id="' + esc(i.instance_id) + '">' +
          i.device_selector.member_snapshot.length + ' 个成员</button>';
      }).join("") || '<span class="sub">暂无关联实例</span>') + '</div></div><div class="card-body tight"><div class="table-wrap"><table><thead><tr>' +
      // 列头一律写明单位或含义：原来「安全版本」显示一个 12、「工件」显示一个 1，
      // 两列都是裸数字，看的人不知道 12 是版本号还是补丁数，也不知道 1 是什么单位。
      "<th>版本</th><th>类型</th><th>兼容型号</th>" +
      '<th class="num" title="防回滚序号：升级时只能升不能降。它跟版本号无关，是单独一套单调递增的整数">防回滚</th>' +
      "<th>依赖</th>" +
      '<th class="num" title="这个版本包含几个文件（工件）">工件数</th><th>清单哈希</th>' +
      '<th class="num">操作</th></tr></thead><tbody>';
    rows.forEach(function (a) {
      var comp = (a.compatibility || {}).hardware_models || [];
      var nArt = (a.artifact_list || []).length;
      h += '<tr class="clickable" data-open-arch="' + esc(a.version_set_id + "/" + a.version) + '">' +
        // 「不可变」要说明为什么不可变，否则用户会以为是"暂时锁住了，等等能改"
        "<td><strong>" + esc(a.version) + "</strong>" +
        (a.immutable ? ' <span class="badge plain" title="已发布的版本档不能修改；要改只能发新版本号，' +
          '这样任何一次升级都能追到当时到底装了什么">不可变</span>' : "") + "</td>" +
        // type_id 是配置里定义的类型名（不是固定的后端枚举），保留原名但补一句它是哪来的
        '<td><span title="类型模板的 ID，决定用哪套脚本和校验规则">' + esc(a.type_id) + "</span></td>" +
        '<td><span class="sub">' + esc(comp.slice(0, 3).join(", ") || "—") + "</span></td>" +
        '<td class="num">' + esc(a.security_version || 0) + "</td>" +
        '<td><span class="sub">' + esc((a.dependencies || []).join(", ") || "无") + "</span></td>" +
        "<td class=\"num\">" + (nArt || '<span class="faint">0</span>') + "</td>" +
        '<td><span class="hash" title="' + esc(a.manifest_hash) + '">' + esc(shortHash(a.manifest_hash)) + "</span></td>" +
        '<td class="num nowrap">' + (linked.length === 1 ? upgradeLink(linked[0], a.version) : "") + ' <button class="btn btn-sm" data-action="open-arch" data-id="' + esc(a.version_set_id + "/" + a.version) + '">详情</button></td></tr>';
    });
    h += "</tbody></table></div></div></div>";
  });
  $("arch-rows").innerHTML = h;
}
function archiveInsights(a) {
  var versions = S.archives.filter(function (x) { return x.version_set_id === a.version_set_id; })
    .sort(function (x,y) {return String(x.version).localeCompare(String(y.version),undefined,{numeric:true});});
  var previous = versions[versions.indexOf(a)-1];
  var html = '<div class="drawer-section"><h3>发布说明</h3><p class="note-copy">' + esc(a.release_notes || "清单未填写发布说明") + '</p>';
  if (previous) {
    var oldFiles = new Map(previous.artifact_list.map(function (x) {return [x.name,x];}));
    var changes = [];
    a.artifact_list.forEach(function (x) {
      var old = oldFiles.get(x.name);
      if (!old) changes.push("新增 " + x.name);
      else if (x.hash !== old.hash || x.size !== old.size) changes.push("变更 " + x.name);
      oldFiles.delete(x.name);
    });
    oldFiles.forEach(function (x) {changes.push("移除 " + x.name);});
    html += '<p>对比 ' + esc(previous.version) + ' · ' + esc(changes.join("、") || "制品摘要和大小相同") + '</p>';
    if (a.security_version !== previous.security_version) html += '<p class="sub">防回滚序号 ' + esc(previous.security_version) + ' → ' + esc(a.security_version) + '</p>';
  }
  var ids = new Set(seriesInstances(a.version_set_id).map(function (i) {return i.instance_id;}));
  var history = S.runs.filter(function (r) {return ids.has(r.instance_id) && r.target_version === a.version && r.closed &&
    r.kind === "switch" && (!r.target_hash || r.target_hash === a.manifest_hash);});
  var total = 0, good = 0;
  history.forEach(function (r) {total += r.summary.total; good += r.summary.success;});
  return html + '<h3>历史升级成功率</h3><p>' + (total ? (100*good/total).toFixed(1) + '% · ' + good + ' / ' + total +
    ' 个任务 · ' + history.length + ' 张已关闭升级单' : "暂无已关闭的升级单") +
    '</p><h3>版本集设备分布</h3><div id="version-spread" class="flow-actions">正在读取设备观测…</div></div>';
}
async function versionSpread(a) {
  var box = $("version-spread");
  if (!box) return;
  try {
    var ids = new Set(seriesInstances(a.version_set_id).map(function (i) {return i.instance_id;}));
    var counts = new Map();
    (await api("devices")).forEach(function (d) {
      if (!ids.has(d.instance_id) || !d.enabled) return;
      var v = d.version_matches == null ? "待核实" : d.current_version;
      counts.set(v, (counts.get(v) || 0)+1);
    });
    box.innerHTML = Array.from(counts).map(function (pair) {
      return '<span class="chip">' + esc(pair[0]) + ' · ' + pair[1] + ' 台</span>';
    }).join("") || "没有启用的设备";
  } catch (e) {box.textContent = e.message;}
}
function openArchive(key) {
  var parts = key.split("/");
  var a = S.archives.filter(function (x) { return x.version_set_id === parts[0] && x.version === parts[1]; })[0];
  if (!a) return;
  var comp = a.compatibility || {};
  var body = '<div class="drawer-section"><h3>版本档</h3><dl class="kv-grid">' +
    "<dt>版本集</dt><dd>" + esc(a.version_set_id) + "</dd>" +
    "<dt>版本</dt><dd>" + esc(a.version) + "</dd>" +
    "<dt>类型</dt><dd>" + esc(a.type_id) + "</dd>" +
    "<dt>不可变</dt><dd>" + (a.immutable
      ? '是 <span class="faint">（发布后不可修改，要改只能发新版本号）</span>' : "否") + "</dd>" +
    "<dt>防回滚序号</dt><dd>" + esc(a.security_version || 0) +
    ' <span class="faint">（升级时只能升不能降，和版本号是两套编号）</span></dd>' +
    "<dt>清单哈希</dt><dd><span class=\"hash\">" + esc(a.manifest_hash) + "</span>" + copyBtn(a.manifest_hash || "") + "</dd>" +
    "<dt>发布时间</dt><dd>" + esc(fmtTime(a.published_at)) + "</dd>" +
    "</dl></div>";
  body += '<div class="drawer-section"><h3>兼容性</h3><dl class="kv-grid">' +
    "<dt>硬件型号</dt><dd>" + esc((comp.hardware_models || []).join(", ") || "—") + "</dd>" +
    "<dt>最低当前版本</dt><dd>" + esc(comp.min_current_version || "—") + "</dd>" +
    "<dt>依赖</dt><dd>" + esc((a.dependencies || []).join(", ") || "无") + "</dd></dl></div>";
  body += '<div class="drawer-section"><h3>工件清单（' + ((a.artifact_list || []).length) + "）</h3>";
  if ((a.artifact_list || []).length) {
    body += '<div class="table-wrap"><table><thead><tr><th>文件</th><th class="num">大小</th><th>哈希</th></tr></thead><tbody>';
    a.artifact_list.forEach(function (f) {
      body += "<tr><td>" + esc(f.name) + '</td><td class="num">' + esc(f.size) + " B</td>" +
        '<td><span class="hash">' + esc(shortHash(f.hash)) + "</span></td></tr>";
    });
    body += "</tbody></table></div>";
  } else { body += '<p class="faint">无工件</p>'; }
  body += "</div>";
  body = '<div class="drawer-section"><h3>关联实例</h3>' + (seriesInstances(a.version_set_id).map(function (i) {
    var last = S.runs.filter(function (r) {return r.instance_id === i.instance_id && r.target_version === a.version;}).pop();
    return '<div class="flow-actions"><button class="flow-link" data-action="open-inst" data-id="' + esc(i.instance_id) + '">' + esc(i.instance_id) +
      '</button> 目标 ' + esc(i.target_version_ptr.version) + ' · ' + esc(i.script_ref.script_set_id) +
      ' <button class="btn btn-sm" data-action="device-list" data-id="' + esc(i.instance_id) + '">设备清单</button>' + upgradeLink(i,a.version) +
      (last ? '<button class="flow-link" data-open-run="' + esc(last.run_id) + '">最近成功 ' + last.summary.success + ' / ' + last.summary.total + '</button>' : "") + '</div>';
  }).join("") || "暂无关联实例") + '</div>' + body;
  openDrawer("版本 " + a.version, a.version_set_id + " · " + a.type_id, archiveInsights(a) + body,
    '<button class="btn btn-ghost" data-action="close-drawer">关闭</button>' +
    '<button class="btn btn-danger" data-action="delete-arch" data-id="' +
    esc(a.version_set_id + "/" + a.version) + '"' + (writable() ? "" : " disabled") + ">删除版本档</button>");
  versionSpread(a);
}

function deleteArchive(key) {
  /* 删版本档没有「强制」选项，这是刻意的：脚本集删了还能改指向别的版本，
     版本档删了之后在途切换单只能作废重发。所以先让用户看到引用者，
     由人先把指针/在途单处理掉。 */
  var parts = key.split("/");
  var vs = parts[0], ver = parts[1];
  confirmAction({
    title: "删除版本档 · " + ver, danger: true, ok: "删除",
    text: "将删除 " + vs + " 下的版本 " + ver + "。被实例指针或在途切换单引用时会被拒绝，" +
      "错误里会点名引用者。",
    detail: vs + " / " + ver
  }).then(async function (yes) {
    if (!yes) return;
    try {
      var r = await api("versions/delete", { version_set: vs, version: ver, operator: operator() });
      closeDrawer();
      toast("ok", "已删除版本档", vs + " " + ver);
      await refresh({ silent: true });
    } catch (e) { toast("err", "删除失败", e.message); }
  });
}
function publishVersionModal() {
  var names = (S.manifests || []).map(function (m) {
    return '<option value="' + esc(m.name) + '">' + esc(m.name) + " · " + esc(m.version_set_id + " " + m.version) + "</option>";
  }).join("");
  var body = '<div class="field"><label>manifests 目录下的文件</label><select class="select" id="pub-file">' +
    (names || '<option value="">（无可用 manifest）</option>') + "</select>" +
    '<div class="hint">只接受文件名，禁止路径穿越；发布前按类型模板校验。</div></div>';
  openModal({
    title: "发布版本档", body: body,
    foot: '<button class="btn" data-close="1">取消</button><button class="btn btn-primary" id="do-publish">发布</button>',
    onOpen: function () { $("modal-foot").querySelector("[data-close]").addEventListener("click", closeModal); }
  });
  $("do-publish").addEventListener("click", async function () {
    try {
      var f = $("pub-file").value.trim();
      if (!f) throw new Error("请选择 manifest 文件");
      var a = await api("versions/publish", { path: f });
      closeModal(); toast("ok", "已发布", a.version_set_id + " " + a.version);
      await refresh({ silent: true });
    } catch (e) { toast("err", "发布失败", e.message); }
  });
}
function publishVersion() { publishVersionModal(); }

function resolveVersionModal() {
  var vs = {};
  S.archives.forEach(function (a) { vs[a.version_set_id] = 1; });
  var opts = Object.keys(vs).map(function (v) { return '<option value="' + esc(v) + '">' + esc(v) + "</option>"; }).join("");
  var body = '<div class="form-grid"><div class="field"><label>版本集</label><select class="select" id="res-vs">' +
    (opts || '<option value="vs-default">vs-default</option>') + "</select></div>" +
    '<div class="field"><label>策略</label><select class="select" id="res-policy"><option value="latest">latest</option>' +
    '<option value="exact">exact</option></select></div>' +
    '<div class="field full"><label>版本（exact 时必填）</label><input class="input" id="res-ver" placeholder="2.0.0"></div>' +
    '<div class="field full"><label>设备类型（可选）</label><input class="input" id="res-dev" placeholder="device-model-or-family"></div></div>' +
    '<div id="res-result" class="code-block" style="margin-top:12px">尚未解析</div>';
  openModal({
    title: "版本集解析", body: body,
    foot: '<button class="btn" data-close="1">关闭</button><button class="btn btn-primary" id="do-resolve">解析</button>',
    onOpen: function () {
      $("modal-foot").querySelector("[data-close]").addEventListener("click", closeModal);
      $("res-policy").addEventListener("change", function () {
        $("res-ver").disabled = $("res-policy").value !== "exact";
      });
      $("res-ver").disabled = true;
    }
  });
  $("do-resolve").addEventListener("click", async function () {
    try {
      var q = "versions/resolve?version_set=" + encodeURIComponent($("res-vs").value) +
        "&policy=" + $("res-policy").value + "&version=" + encodeURIComponent($("res-ver").value.trim()) +
        "&device_type=" + encodeURIComponent($("res-dev").value.trim());
      var a = await api(q);
      $("res-result").textContent = a
        ? "版本集: " + a.version_set_id + "\n版本: " + a.version + "\n类型: " + a.type_id +
          "\n清单哈希: " + a.manifest_hash + "\n防回滚序号: " + a.security_version +
          "\n兼容: " + ((a.compatibility || {}).hardware_models || []).join(", ")
        : "未找到匹配版本";
    } catch (e) { $("res-result").textContent = "解析失败: " + e.message; }
  });
}
function resolveVersion() { resolveVersionModal(); }

function gcVersionModal() {
  var vs = {};
  S.archives.forEach(function (a) { vs[a.version_set_id] = 1; });
  var opts = Object.keys(vs).map(function (v) { return '<option value="' + esc(v) + '">' + esc(v) + "</option>"; }).join("");
  var body = '<div class="form-grid"><div class="field"><label>版本集</label><select class="select" id="gc-vs">' +
    (opts || '<option value="vs-default">vs-default</option>') + "</select></div>" +
    '<div class="field"><label>保留数量</label><input class="input" id="gc-retain" type="number" min="1" value="5"></div>' +
    '<div class="field full"><label>保护版本（逗号分隔）</label><input class="input" id="gc-protect" placeholder="2.0.0"></div></div>' +
    '<p class="faint" style="font-size:11.5px;margin-top:6px">回收不可变版本档；目标版本与保护版本不会被删除。</p>';
  openModal({
    title: "回收旧版本", body: body,
    foot: '<button class="btn" data-close="1">取消</button><button class="btn btn-danger" id="do-gc">回收</button>',
    onOpen: function () { $("modal-foot").querySelector("[data-close]").addEventListener("click", closeModal); }
  });
  $("do-gc").addEventListener("click", async function () {
    try {
      var r = await api("versions/gc", {
        version_set: $("gc-vs").value, retain: parseInt($("gc-retain").value, 10) || 5,
        protect: splitList($("gc-protect").value)
      });
      closeModal();
      toast("ok", "回收完成", r.removed.length ? "已移除 " + r.removed.join(", ") : "没有可回收版本");
      await refresh({ silent: true });
    } catch (e) { toast("err", "回收失败", e.message); }
  });
}
function gcVersions() { gcVersionModal(); }

/* ---------- 切换单 ---------- */
function renderRuns() {
  var insts = {};
  S.runs.forEach(function (r) { insts[r.instance_id] = 1; });
  var opts = '<option value="">全部实例</option>' + Object.keys(insts).map(function (i) {
    return '<option value="' + esc(i) + '"' + (S.filters.runInstance === i ? " selected" : "") + ">" + esc(i) + "</option>";
  }).join("");
  var h = '<div class="toolbar">' +
    '<div class="search"><svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></svg>' +
    '<input id="run-search" placeholder="搜索切换单 / 实例 / 版本" value="' + esc(S.filters.run) + '"></div>' +
    '<select class="select sm" id="run-instance">' + opts + "</select>" +
    '<div class="chip-row">' + runChip("all", "全部") + runChip("active", "在途") + runChip("success", "成功") +
    runChip("degraded", "降级") + runChip("pending", "待审批") + "</div>" +
    '<div class="grow"></div>' +
    '<button class="btn" data-action="refresh">' + icon("refresh") + "刷新</button>" +
    "</div><div id=\"run-rows\"></div>";
  $("v-runs").innerHTML = h;
  $("run-search").addEventListener("input", function () { S.filters.run = $("run-search").value; renderRunRows(); });
  $("run-instance").addEventListener("change", function () { S.filters.runInstance = $("run-instance").value; renderRunRows(); });
  renderRunRows();
}
function runChip(key, label) {
  return '<button class="chip ' + (S.filters.runState === key ? "on" : "") + '" data-action="run-filter" data-key="' +
    key + '">' + label + "</button>";
}
function renderRunRows() {
  var q = S.filters.run.toLowerCase();
  var list = S.runs.filter(function (r) {
    if (S.filters.runInstance && r.instance_id !== S.filters.runInstance) return false;
    if (S.filters.runState === "active" && r.closed) return false;
    if (S.filters.runState === "success" && r.status !== "SUCCESS") return false;
    if (S.filters.runState === "degraded" && r.status !== "DEGRADED" && r.status !== "ABORTED") return false;
    if (S.filters.runState === "pending" && r.approval_state !== "PENDING") return false;
    if (!q) return true;
    return (r.run_id + " " + r.instance_id + " " + r.target_version + " " + r.status)
      .toLowerCase().indexOf(q) >= 0;
  }).slice().reverse();
  if (!list.length) {
    // 两种"空"要给不同的出路：筛掉了 → 清条件；真没有 → 去建单。
    // 只显示一句"暂无切换单"等于把用户丢在原地，他还得自己回去找入口。
    $("run-rows").innerHTML = S.runs.length
      ? emptyState("没有匹配的切换单", "当前筛选条件下没有结果。", 
          '<div class="empty-action"><button class="btn btn-sm" data-action="reset-run-filter">清空筛选</button></div>')
      : emptyState("还没有切换单",
          "切换单是「一次升级」的记录：选实例、选目标版本、批准后执行。",
          '<div class="empty-action">' +
          '<button class="btn btn-sm" data-action="go" data-tab="instances">去实例页选一台</button>' +
          (writable() ? '<button class="btn btn-sm btn-ghost" data-action="go" data-tab="archives">先确认版本已发布</button>' : "") +
          "</div>");
    return;
  }
  $("run-rows").innerHTML = runTable(list, false);
}

function createRun(instId, preset) {
  var inst = S.instances.filter(function (i) { return i.instance_id === instId; })[0];
  if (!inst) { toast("err", "实例不存在", instId); return; }
  var vs = (inst.target_version_ptr || {}).version_set || "vs-default";
  var versions = S.archives.filter(function (a) { return a.version_set_id === vs; })
    .map(function (a) { return a.version; });
  var opts = versions.map(function (v) { return '<option value="' + esc(v) + '">' + esc(v) + "</option>"; }).join("");
  var current = (inst.target_version_ptr || {}).version || "1.0.0";
  var st = inst.strategy || {};
  var body = '<div class="form-grid">' +
    '<div class="field full"><label>实例</label><input class="input" value="' + esc(instId) + '" readonly></div>' +
    '<div class="field"><label>目标版本</label><select class="select" id="cr-ver">' + (opts || '<option value="">无已发布版本</option>') + "</select>" +
    '<div class="hint">当前 ' + esc(current) + " · 版本集 " + esc(vs) + "</div></div>" +
    '<div class="field"><label>操作者</label><input class="input" id="cr-op" value="' + esc(operator()) + '"></div>' +
    '<div class="field"><label>灰度模式</label><select class="select" id="cr-mode">' +
    // 原来 option 文字是 all / canary / staged 三个英文枚举，建单的人得先记住
    // 它们分别是什么意思才能选。改成中文名 + 括号里保留英文（排查时还能对上）。
    ["all", "canary", "staged"].map(function (m) {
      return '<option value="' + m + '"' + (st.default_rollout_mode === m ? " selected" : "") + ">" +
        esc(enumT("rollout_mode", m)) + "（" + m + "）</option>";
    }).join("") + "</select>" +
    '<div class="hint">全量一次推完；金丝雀先挑几台；分批按波次推进</div></div>' +
    '<div class="field"><label>每批台数</label><input class="input" id="cr-batch" type="number" min="0" value="1">' +
    '<div class="hint">「全量」忽略此项；金丝雀填首批台数；分批填每批台数</div></div>' +
    '<div class="field full"><label>失败率超过多少就停止推进</label>' +
    '<input class="input" id="cr-threshold" type="number" min="0" max="1" step="0.05" value="' +
    esc((st.default_rollout_mode && st.default_rollout_mode !== "all") ? 0.2 : 0.1) + '">' +
    '<div class="hint">0.1 = 一批里失败超过 10% 就不继续下一批；填 1 表示不因失败率停止</div></div>' +
    "</div>" +
    '<div id="cr-plan" class="plan-box" aria-live="polite">预览只检查编排条件，不会下发任务。</div>';
  openModal({
    title: "升级计划 · " + instId, wide: true, body: body,
    foot: '<button class="btn" data-close="1">取消</button><button class="btn btn-primary" id="do-run">检查并预览</button>'
  });
  if (preset) $("cr-ver").value = preset;
  var btn = $("do-run"), plan = $("cr-plan"), ready = null, generation = 0;
  function reset() {
    generation++; ready = null; btn.disabled = false;
    btn.textContent = "检查并预览";
    plan.textContent = "预览只检查编排条件，不会下发任务。";
  }
  ["cr-ver","cr-op","cr-mode","cr-batch","cr-threshold"].forEach(function (key) { $(key).oninput = reset; });
  btn.onclick = async function () {
    var seq = generation;
    try {
      var ver = $("cr-ver").value, mode = $("cr-mode").value;
      var batch = $("cr-batch").valueAsNumber, threshold = $("cr-threshold").valueAsNumber;
      if (!ver) throw new Error("请选择已发布版本");
      if (mode !== "all" && !(Number.isInteger(batch) && batch > 0)) throw new Error("每批台数应为正整数");
      if (!(threshold >= 0 && threshold <= 1)) throw new Error("停止阈值应在 0 到 1 之间");
      var request = {instance_id:instId, operator:$("cr-op").value.trim() || operator(), target_version:ver,
        rollout:{mode:mode, canary_count:mode === "canary" ? batch : 0, batch_size:mode === "all" ? 0 : batch, abort_threshold:threshold}};
      btn.disabled = true;
      if (!ready || ready.key !== JSON.stringify(request)) {
        var p = await api("runs/preview",request);
        if (generation !== seq || btn !== $("do-run")) return;
        var rows = p.targets, online = rows.filter(function (r) { return r.activity === "online"; }).length;
        var denied = rows.filter(function (r) {return r.allowed === false;}).length;
        plan.innerHTML = '<strong>' + esc(instId) + ' · ' + esc(p.current) + ' → ' + esc(ver) + '</strong>' +
          '<p>共 ' + rows.length + ' 台 · 在线 ' + online + ' · 离线或待核实 ' + (rows.length-online) + ' · 上报禁止升级 ' + denied + '</p>' +
          '<p>' + esc(inst.script_ref.script_set_id) + ' · 并发 ' + (p.concurrency || "不限") + ' · ' + p.waves.length + ' 个波次 · 首批 ' + p.waves[0] + ' 台</p>' +
          '<details><summary>核对设备和升级许可</summary><div class="flow-scroll">' + rows.map(function (t) {
            return '<div>' + esc(t.device) + ' · ' + esc(activityLabels[t.activity]) + ' · ' + (t.allowed == null ? "许可未知" : t.allowed ? "允许" : "禁止") + '</div>';
          }).join("") + '</div></details><p class="need">以上目标均会建单。设备状态仅供参考，现场预检由程序执行。' +
          (p.approval ? "审批通过后才可执行。" : "提交后执行器可立即领取。") + '</p>';
        ready = {key:JSON.stringify(request), hash:p.target_hash, fingerprint:p.fingerprint};
        btn.textContent = p.approval ? "提交审批" : "确认创建升级任务";
        return;
      }
      request.target_hash = ready.hash;
      request.preview_fingerprint = ready.fingerprint;
      var r = await api("runs", request);
      closeModal();
      toast("ok", "切换单已创建", r.run_id);
      await refresh({ silent: true });
      go("runs", true);
      openRun(r.run_id);
    } catch (e) {
      if (generation === seq) { reset(); plan.textContent = e.message; toast("err", "请检查升级计划", e.message); }
    } finally { btn.disabled = false; }
  };
}

var OP_LABEL = { approve: "批准", reject: "拒绝", abort: "中止", execute: "执行",
                 rollback: "人工确认回退", tick: "超时扫描" };
async function actRun(id, action, extra) {
  var label = action === "control" ? "提交控制请求" : OP_LABEL[action] || action;
  if (action === "abort" || action === "rollback" || action === "reject") {
    var ok = await confirmAction({
      title: label + "切换单", danger: action !== "tick", ok: label,
      text: action === "abort" ? "中止后不再启动新任务。已启用取消入口时，执行器将请求取消在途操作。所有任务到达终态后才会关闭切换单。"
        : action === "rollback" ? "将基于原切换单的 from_version 新建回退切换单。"
        : "拒绝审批会取消全部任务并关闭切换单。",
      detail: id
    });
    if (!ok) return;
  }
  try {
    var payload = Object.assign({ operator: operator() }, extra || {});
    if (action === "approve") payload.level = (S.current && S.current.approval_level) || 1;
    var r = await api("runs/" + encodeURIComponent(id) + "/" + action, payload);
    var msg = action === "execute" && Array.isArray(r) ? "已执行 " + r.length + " 项可调度任务"
      : action === "tick" ? "超时扫描完成" + (r && r.timeouts && r.timeouts.length ? " · " + r.timeouts.length + " 项超时" : "")
      : label + " 成功";
    toast("ok", msg, id);
    await refresh({ silent: true });
    if (drawerOpen()) openRun(id);
  } catch (e) { toast("err", label + "失败", e.message); }
}

/* ---------- 审计 ---------- */
/* 范围文字：轮转后"共 N 条"必须给分母，否则读起来就是"全部只有 N 条"。
   实测踩过：8 条事件（7 封存 + 1 活动）界面写"共 1 条"。 */
function auditScopeText(meta) {
  meta = meta || {};
  var total = meta.total || 0;
  var all = meta.total_all == null ? total : meta.total_all;
  var segs = meta.segments || 1;
  return (meta.scope === "all" ? "全部 " + total + " 条（含封存段）"
      : meta.scope === "recent" ? "最近 " + total + " 条 / 全部 " + all + " 条"
      : "本段 " + total + " / 全部 " + all + " 条") +
    " · 每页 " + (meta.limit || 50) +
    (segs > 1 ? " · " + segs + " 段" : "") +
    (meta.audit_bytes ? " · " + Math.round(meta.audit_bytes / 1024) + " KB" : "") +
    (meta.truncated ? " · 活动段曾被截断" : "");
}

/* 只同步 card-head 的范围文字。
   为什么需要：切换"含封存段"时先整卡重渲染（刷新范围文字），随后 loadAudit
   换上新数据，但它只刷表格 —— 头部仍停在旧数据算出的"本段 1"。整卡再渲染一次
   会把筛选输入框重建，正在输入时丢焦点，所以单独同步这一行文字。 */
function syncAuditHead() {
  var el = $("audit-scope-text");
  if (el) el.textContent = auditScopeText(S.auditPageData);
}

function renderAudit() {
  var total = (S.auditPageData && S.auditPageData.total) || (S.auditRecent && S.auditRecent.total) || 0;
  var meta = S.auditPageData || S.auditRecent || S.audit || {};
  // 三态：true / false / null(未知)。未知时不能显示"链有效" —— 数据还没到位就
  // 报绿，比不显示更糟；也不能直接算异常，那会在加载中闪一下红。
  var chain = typeof meta.chain_valid === "boolean" ? meta.chain_valid : null;
  var segs = meta.segments || 1;
  var types = {};
  var src = (S.auditRecent && S.auditRecent.events) || [];
  src.forEach(function (e) { types[e.event_type] = 1; });
  if (S.filters.auditType) types[S.filters.auditType] = 1;
  var typeOpts = '<option value="">全部类型</option>' + Object.keys(types).sort().map(function (t) {
    return '<option value="' + esc(t) + '"' + (S.filters.auditType === t ? " selected" : "") + ">" +
      esc(eventLabel(t)) + " · " + esc(t) + "</option>";
  }).join("");
  // 轮转后"链有效"只覆盖活动段：段数和范围必须写在界面上，不能让一个 True
  // 被读成"全部历史都验过了"。全链校验要点按钮才跑（要读全部封存段）。
  var ok = chain === true && !meta.truncated;
  var bad = chain === false || !!meta.truncated;
  // 范围必须写清：轮转后列表默认只含活动段，而"共 N 条"若不给分母，读起来
  // 就是"全部只有 N 条"—— 实测 8 条事件（7 封存 + 1 活动）界面上写的就是"共 1 条"。
  var scope = auditScopeText(meta);
  var chainBadge = ok ? badge("SUCCESS", "本视图链有效")
    : bad ? badge("FAILED", meta.truncated ? "活动段被截断" : "哈希链异常")
    : badge("UNKNOWN", "链状态未知");
  var h = '<div class="card"><div class="card-head"><h2>审计事件</h2>' + chainBadge +
    '<span class="sub" id="audit-scope-text">' + scope + '</span><div class="card-actions">' +
    '<button class="btn btn-sm" data-action="verify-audit">' + icon("audit") + "校验全链</button>" +
    // 封存当前段 = 归档流程第一步。没有它，Web 上想把这一段归档就得回命令行。
    '<button class="btn btn-sm" data-action="rotate-audit"' + (writable() ? "" : " disabled") +
    ">" + icon("box") + "封存当前段</button>" +
    '<button class="btn btn-sm" data-action="export-audit">' + icon("download") + "导出批次</button>" +
    '<button class="btn btn-sm" data-action="import-audit"' + (writable() ? "" : " disabled") + ">" +
    icon("upload") + "导入批次</button>" +
    '<button class="btn btn-sm btn-ghost" data-action="refresh">' + icon("refresh") + "刷新</button></div></div>" +
    '<div class="card-body"><div class="toolbar">' +
    '<select class="select sm" id="audit-type" style="min-width:190px">' + typeOpts + "</select>" +
    '<input class="input sm" id="audit-actor" placeholder="操作者" value="' + esc(S.filters.auditActor) + '" style="width:130px">' +
    '<input class="input sm" id="audit-q" placeholder="关键字（切换单 / 任务 / 错误码 / 负载）" value="' +
    esc(S.filters.auditQ) + '" style="width:280px">' +
    '<label class="chip' + (S.auditScope === "all" ? " on" : "") + '" style="cursor:pointer">' +
    '<input type="checkbox" id="audit-scope"' + (S.auditScope === "all" ? " checked" : "") +
    ' style="margin-right:5px">含封存段</label>' +
    '<div class="grow"></div><span class="faint" style="font-size:11px">按时间倒序 · 点击行查看负载</span>' +
    '</div><div id="audit-verify" class="hint" style="margin:8px 0 0"></div>' +
    '<div id="audit-rows"></div></div></div>';
  $("v-audit").innerHTML = h;
  var typeSel = $("audit-type");
  typeSel.addEventListener("change", function () {
    S.filters.auditType = typeSel.value; S.auditPage = 0; loadAudit();
  });
  var actor = $("audit-actor");
  var q = $("audit-q");
  var timer = null;
  var onFilter = function () {
    S.filters.auditActor = actor.value.trim();
    S.filters.auditQ = q.value.trim();
    S.auditPage = 0;
    clearTimeout(timer);
    timer = setTimeout(loadAudit, 260);
  };
  actor.addEventListener("input", onFilter);
  q.addEventListener("input", onFilter);
  var scopeBox = $("audit-scope");
  if (scopeBox) {
    scopeBox.addEventListener("change", function () {
      S.auditScope = scopeBox.checked ? "all" : "active";
      S.auditPage = 0;
      // 必须整卡重渲染：范围文字（本段 N / 全部 M）在 card-head 里，只刷表格
      // 会让"勾了含封存段、行数变了、范围还写本段 1"—— 又一次自相矛盾。
      renderAudit();
    });
  }
  loadAudit();
}

async function loadAudit() {
  var box = $("audit-rows");
  if (!box) return;
  box.innerHTML = '<div class="table-empty">加载审计事件…</div>';
  var qs = "audit?offset=" + (S.auditPage * S.auditPerPage) + "&limit=" + S.auditPerPage +
    (S.auditScope === "all" ? "&scope=all" : "");
  if (S.filters.auditType) qs += "&type=" + encodeURIComponent(S.filters.auditType);
  if (S.filters.auditActor) qs += "&actor=" + encodeURIComponent(S.filters.auditActor);
  if (S.filters.auditQ) qs += "&q=" + encodeURIComponent(S.filters.auditQ);
  try {
    S.auditPageData = await api(qs);
    renderAuditRows();
    syncAuditHead();
  } catch (e) {
    box.innerHTML = emptyState("审计加载失败", e.message);
  }
}

function rotateAudit() {
  confirmAction({
    title: "封存当前审计段",
    text: "把 audit.wal 封存为下一个 audit-0000NN.wal，并开一个新段继续写。"
      + "封存后即可把要归档的段整段拷走。链在文件边界上保持连续，不影响校验。",
    ok: "封存"
  }).then(async function (yes) {
    if (!yes) return;
    try {
      var r = await api("audit/rotate", { operator: operator() });
      toast("ok", "已封存", "共 " + r.segments + " 段 · 新段内 " + r.active_events + " 条");
      refresh();
    } catch (e) { toast("err", "封存失败", e.message); }
  });
}

function deleteScriptSet(sid, ver) {
  /* 删除脚本集是**有引用后果**的操作：实例的 script_ref 指向它，删掉之后下一次
     执行会以 SCRIPT_NOT_FOUND 失败，而现场常常几小时后才发现。
     所以这里不直接删：先让用户看清"这会影响到哪些实例"，再决定。 */
  var users = (S.instances || []).filter(function (i) {
    var r = i.script_ref || {};
    return r.script_set_id === sid && String(r.script_version) === String(ver);
  }).map(function (i) { return i.instance_id; });
  var text = users.length
    ? "以下实例正在引用该脚本集，删除后其执行会失败：" + users.join("、") +
      "。请先把这些实例改指向别的版本。"
    : "将删除 scripts/" + sid + "/" + ver + " 整个目录，不可恢复（配置文件删除会备份，脚本集不会）。";
  confirmAction({
    title: "删除脚本集 · " + sid + "/" + ver, danger: true,
    ok: users.length ? "仍然删除" : "删除", text: text, detail: sid + "/" + ver
  }).then(async function (yes) {
    if (!yes) return;
    try {
      // force 只在用户已确认引用清单后使用；后端仍会把引用清单写进审计
      await api("scripts/delete", { set_id: sid, version: ver,
                                    force: !!users.length, operator: operator() });
      toast("ok", "已删除", sid + "/" + ver + (users.length ? "（含被引用版本）" : ""));
      await refresh({ silent: true });
    } catch (e) { toast("err", "删除失败", e.message); }
  });
}

function checkScriptSet(sid, ver) {
  openModal({
    title: "脚本契约校验 · " + sid + "/" + ver, wide: true,
    body: '<div id="chk-body" class="hint">校验中…</div>',
    foot: '<button class="btn" data-close="1">关闭</button>',
    onOpen: function () {
      $("modal-foot").querySelector("[data-close]").addEventListener("click", closeModal);
      api("scripts/check?set=" + encodeURIComponent(sid) + "&version=" + encodeURIComponent(ver))
        .then(function (r) {
          var box = $("chk-body");
          if (!box) return;
          if (r.ok) {
            box.innerHTML = '<span style="color:var(--ok)">契约校验通过</span>' +
              (r.rules_applied ? "（已按元规则模板校验必需入口）" : "（未找到规则模板，仅校验七入口与 script.yaml）");
            return;
          }
          box.innerHTML = '<div style="color:var(--danger);margin-bottom:8px">校验未通过 ' +
            r.errors.length + " 项：</div>" + r.errors.map(function (e) {
              return '<div class="code-block" style="margin-bottom:6px">' + esc(e) + "</div>";
            }).join("");
        })
        .catch(function (e) {
          var box = $("chk-body");
          if (box) { box.style.color = "var(--danger)"; box.textContent = "校验失败：" + e.message; }
        });
    }
  });
}

function selftestScriptSet(sid, ver) {
  openModal({
    title: "接入自检 · " + sid + "/" + ver, wide: true,
    body: '<div id="stt-body" class="hint">正在调用脚本集入口，可能需要几十秒…</div>',
    foot: '<button class="btn" data-close="1">关闭</button>',
    onOpen: function () {
      $("modal-foot").querySelector("[data-close]").addEventListener("click", closeModal);
      api("scripts/selftest", { set_id: sid, version: ver, operator: operator() })
        .then(function (r) {
          var box = $("stt-body");
          if (!box) return;
          // 自检判的是**回传帧契约**，不是脚本跑成功没有。MOCK 在 9.9.9 版本下
          // 回传 status=FAILED 是预期行为（版本不符），契约仍然合规。
          // 早先把 status 直接塞进徽标：errors 为空 -> 绿徽标 + "FAILED" 文字，
          // 标题写"自检通过"、表格全是 FAILED，读起来像自相矛盾。
          var h = r.ok
            ? '<div style="color:var(--ok);margin-bottom:4px">已检查的入口回传符合协议</div>'
            : '<div style="color:var(--danger);margin-bottom:4px">契约不合规 ' +
              (r.errors || []).length + " 项</div>";
          h += '<p class="faint" style="font-size:11.5px;margin-bottom:10px">' +
            "「回传状态」是脚本自报的业务状态，与契约是否合规无关；" +
            "MOCK 在自检版本号下回传 FAILED 属预期。</p>";
          var entries = r.entries || {};
          var keys = Object.keys(entries);
          if (keys.length) {
            h += '<div class="table-wrap"><table><thead><tr><th>入口</th>' +
              "<th class=\"num\">契约</th><th>回传状态</th><th>问题</th></tr></thead><tbody>";
            keys.forEach(function (k) {
              var it = entries[k] || {};
              var errs = (it.errors || []);
              h += "<tr><td class=\"mono\">" + esc(k) + "</td><td class=\"num\">" +
                (errs.length ? badge("FAILED", "不合规") : badge("SUCCESS", "合规")) +
                "</td><td>" + (it.status ? '<span class="mono">' + esc(it.status) + "</span>"
                  : '<span class="faint">—</span>') + "</td><td>" +
                (errs.length ? esc(errs.slice(0, 3).join("; ")) : "—") + "</td></tr>";
            });
            h += "</tbody></table></div>";
          }
          var struct = r.structure || [];
          if (struct.length) {
            h += '<div style="margin-top:10px;color:var(--danger)">结构问题：</div>';
            struct.forEach(function (e) {
              h += '<div class="code-block" style="margin-bottom:6px">' + esc(e) + "</div>";
            });
          }
          box.innerHTML = h;
        })
        .catch(function (e) {
          var box = $("stt-body");
          if (box) { box.style.color = "var(--danger)"; box.textContent = "自检失败：" + e.message; }
        });
    }
  });
}

async function verifyAudit() {
  var box = $("audit-verify");
  if (box) {
    box.style.color = "var(--text-3)";
    box.textContent = "跨段校验中…（逐条重算全部封存段的哈希）";
  }
  try {
    var r = await api("audit/verify");
    if (!box) return;
    if (r.ok) {
      box.style.color = "var(--ok)";
      box.textContent = "全链校验通过：" + r.events + " 条事件 / " + (r.segments || 0) +
        " 段，跨文件无断裂。";
    } else {
      box.style.color = "var(--danger)";
      box.textContent = "全链校验失败：第 " + ((r.first_bad || 0) + 1) + " 条" +
        (r.file ? "（" + r.file + "）" : "") + " — " + (r.reason || "未知原因");
    }
  } catch (e) {
    if (box) {
      box.style.color = "var(--danger)";
      box.textContent = "校验请求失败：" + e.message;
    }
  }
}

/* 审计摘要：把 payload 变成一句人话。
   原来这里硬编码 6 个键（run_id/task_id/instance_id/status/error_code/reason），
   而实测 42 条事件里出现过 38 个不同的键 —— archive_published 用的是
   version/version_set，于是那一整行的「摘要」是空的，页面上看着像"没记录到东西"。
   改成通用渲染：优先展示"针对谁 / 结果如何"，其余键按原名列在后面。
   ID 类值走 shortId，中文状态走 statusLabel，避免摘要列里冒出英文枚举。 */
function payloadSummary(p) {
  var order = (T.PAYLOAD_ORDER || []);
  var names = (T.PAYLOAD_KEY || {});
  var keys = Object.keys(p || {});
  var used = {};
  var bits = [];
  function fmt(k, v) {
    if (v === null || v === undefined || v === "") return "";
    if (typeof v === "object") {
      // 对象（rollout / verification / devices）压成 JSON 会挤爆一行，取键值对更像人话
      if (Array.isArray(v)) return v.length + " 项";
      var sub = Object.keys(v).slice(0, 3).map(function (kk) { return kk + "=" + v[kk]; });
      return sub.join(", ") + (Object.keys(v).length > 3 ? " …" : "");
    }
    if (/^(run_id|task_id)$/.test(k)) return shortId(String(v));
    // 这几个键的取值是枚举，必须走中文名：statusLabel 只查状态类分组，
    // 方向和类型要显式指定 ENUM 组，否则摘要里会冒出 "方向 upgrade"。
    if (k === "status") return statusLabel(String(v));
    if (k === "direction") return enumT("direction", v);
    if (k === "kind") return enumT("kind", v);
    return String(v);
  }
  order.forEach(function (k) {
    if (!Object.prototype.hasOwnProperty.call(p, k)) return;
    used[k] = 1;
    var v = fmt(k, p[k]);
    if (!v) return;
    bits.push((names[k] || k) + " " + v);
  });
  keys.forEach(function (k) {
    if (used[k]) return;
    var v = fmt(k, p[k]);
    if (!v) return;
    bits.push((names[k] || k) + " " + v);
  });
  return bits.join(" · ");
}

function renderAuditRows() {
  var d = S.auditPageData;
  var box = $("audit-rows");
  if (!d || !box) return;
  var evs = d.events || [];
  if (!evs.length) {
    box.innerHTML = emptyState("没有匹配的审计事件", "调整类型、操作者或关键字后重试。");
    return;
  }
  var h = '<div class="table-wrap"><table><thead><tr><th>时间</th><th>事件</th><th>操作者</th>' +
    '<th>摘要</th><th>哈希</th></tr></thead><tbody>';
  evs.forEach(function (e) {
    var p = e.payload || {};
    var summary = payloadSummary(p);
    h += '<tr class="clickable" data-open-event="' + esc(e.event_id) + '">' +
      '<td class="nowrap"><span title="' + esc(fmtTime(e.timestamp)) + '">' + esc(fmtTime(e.timestamp)) + "</span></td>" +
      "<td>" + esc(eventLabel(e.event_type)) + '<div class="sub mono">' + esc(e.event_type) + "</div></td>" +
      "<td>" + esc(e.actor) + "</td>" +
      '<td class="truncate" style="max-width:420px" title="' + esc(summary) + '">' +
      (summary || '<span class="faint">（这条事件没有附加字段）</span>') + "</td>" +
      '<td><span class="hash">' + esc(shortHash(e.hash)) + "</span></td></tr>";
  });
  h += "</tbody></table></div>";
  var pages = Math.max(1, Math.ceil(d.total / S.auditPerPage));
  var page = Math.floor(d.offset / S.auditPerPage);
  var from = d.total ? d.offset + 1 : 0;
  var to = d.offset + evs.length;
  h += '<div class="pager"><span>第 ' + from + "–" + to + " 条 / 共 " + d.total + " 条 · 第 " +
    (page + 1) + " / " + pages + " 页</span><div class=\"right\">" +
    '<button class="btn btn-sm" data-action="audit-page" data-page="prev"' + (page <= 0 ? " disabled" : "") + ">上一页</button>" +
    '<button class="btn btn-sm" data-action="audit-page" data-page="next"' + (page >= pages - 1 ? " disabled" : "") + ">下一页</button>" +
    "</div></div>";
  box.innerHTML = h;
}

function openEvent(id) {
  var list = (S.auditPageData && S.auditPageData.events) || [];
  var e = list.filter(function (x) { return x.event_id === id; })[0];
  if (!e) return;
  var body = '<div class="drawer-section"><h3>事件</h3><dl class="kv-grid">' +
    "<dt>事件 ID</dt><dd><span class=\"mono\">" + esc(e.event_id) + "</span>" + copyBtn(e.event_id) + "</dd>" +
    "<dt>类型</dt><dd>" + esc(eventLabel(e.event_type)) + " <span class=\"faint mono\">" + esc(e.event_type) + "</span></dd>" +
    "<dt>操作者</dt><dd>" + esc(e.actor) + "</dd>" +
    "<dt>时间</dt><dd>" + esc(fmtTime(e.timestamp)) + "</dd>" +
    "<dt>来源级别</dt><dd>" + esc(e.origin_level == null ? "—" : e.origin_level) + "</dd>" +
    "<dt>前序哈希</dt><dd><span class=\"hash\">" + esc(e.prev_hash) + "</span></dd>" +
    "<dt>本事件哈希</dt><dd><span class=\"hash\">" + esc(e.hash) + "</span>" + copyBtn(e.hash) + "</dd>" +
    "</dl></div>" +
    '<div class="drawer-section"><h3>负载</h3><pre class="code-block">' +
    esc(JSON.stringify(e.payload || {}, null, 2)) + "</pre></div>";
  openDrawer("审计事件", e.event_type + " · " + fmtTime(e.timestamp), body,
    '<button class="btn btn-ghost" data-action="close-drawer">关闭</button>');
}

async function exportAudit() {
  try {
    var b = await api("audit/batch?since=0");
    downloadJson("ota-audit-batch-" + new Date().toISOString().slice(0, 19).replace(/[:T]/g, "") + ".json", b);
    toast("ok", "已导出审计批次", b.count + " 条 · " + shortHash(b.batch_hash));
  } catch (e) { toast("err", "导出失败", e.message); }
}

function importAudit() {
  var body = '<div class="field"><label>批次 JSON</label><textarea class="textarea" id="imp-json" rows="9" placeholder="粘贴 audit/batch 导出的 JSON"></textarea></div>' +
    '<div class="field"><label>或选择文件</label><input class="input" type="file" id="imp-file" accept=".json,application/json"></div>' +
    '<p class="faint" style="font-size:11.5px">导入按事件哈希去重；链校验失败会拒绝。</p>';
  openModal({
    title: "导入审计批次", wide: true, body: body,
    foot: '<button class="btn" data-close="1">取消</button><button class="btn btn-primary" id="do-import">导入</button>',
    onOpen: function () {
      $("modal-foot").querySelector("[data-close]").addEventListener("click", closeModal);
      $("imp-file").addEventListener("change", function () {
        var f = this.files && this.files[0];
        if (!f) return;
        var fr = new FileReader();
        fr.onload = function () { $("imp-json").value = String(fr.result || ""); };
        fr.readAsText(f);
      });
    }
  });
  $("do-import").addEventListener("click", async function () {
    try {
      var raw = $("imp-json").value.trim();
      if (!raw) throw new Error("批次 JSON 为空");
      var r = await api("audit/import", { batch: JSON.parse(raw) });
      closeModal();
      toast(r.accepted ? "ok" : "err", r.accepted ? "导入成功" : "导入被拒", r.message);
      await refresh({ silent: true });
    } catch (e) { toast("err", "导入失败", e.message); }
  });
}

function downloadJson(name, obj) {
  var blob = new Blob([JSON.stringify(obj, null, 2)], { type: "application/json" });
  var url = URL.createObjectURL(blob);
  var a = document.createElement("a");
  a.href = url; a.download = name; document.body.appendChild(a); a.click();
  setTimeout(function () { document.body.removeChild(a); URL.revokeObjectURL(url); }, 50);
}

/* ---------- 配置中心 ---------- */
async function loadConfig(force) {
  if (S.plan && !force) { renderConfig(); return; }
  try {
    var res = await Promise.all([api("config/plan"), api("config/list"), api("config/rules"),
      api("config/types"), api("config/manifests"), api("scripts"),
      api("config/template-schema")]);
    S.plan = res[0]; S.cfgFiles = res[1]; S.rules = res[2];
    S.types = res[3]; S.manifests = res[4]; S.scripts = res[5];
    S.schema = res[6];
    renderConfig();
  } catch (e) { toast("err", "配置加载失败", e.message); }
}

function renderConfig() {
  if (!S.plan) {
    $("v-config").innerHTML = skeletonCard() + skeletonCard();
    loadConfig(false);
    return;
  }
  $("v-config").innerHTML = planCard() + cfgFilesCard() + rulesCard() + typesCard() + scriptsCard();
}

function planCard() {
  var p = S.plan;
  var bad = p.items.filter(function (x) { return x.errors.length; });
  var h = '<div class="card"><div class="card-head"><h2>配置校验</h2>' +
    (p.ok ? badge("SUCCESS", "全部通过") : badge("FAILED", bad.length + " 项问题")) +
    '<span class="sub">' + p.items.length + " 项 · 契约 / 类型 / 实例 / 版本档</span>" +
    '<div class="card-actions">' +
    '<button class="btn btn-sm" data-action="plan-recheck">重新校验</button>' +
    '<button class="btn btn-sm btn-primary" data-action="reload-config"' + (writable() ? "" : " disabled") + ">重载配置</button>" +
    "</div></div><div class=\"card-body tight\"><div class=\"table-wrap\"><table><thead><tr>" +
    "<th>类别</th><th>名称</th><th>结果</th></tr></thead><tbody>";
  p.items.forEach(function (x) {
    h += "<tr><td>" + esc(x.kind) + "</td><td>" + esc(x.name) + "</td><td>" +
      (x.errors.length ? '<span class="badge err">' + esc(x.errors.join("; ")) + "</span>" : badge("SUCCESS", "通过")) +
      "</td></tr>";
  });
  return h + "</tbody></table></div></div></div>";
}

function cfgFilesCard() {
  var files = S.cfgFiles || [];
  var h = '<div class="card"><div class="card-head"><h2>配置文件</h2><span class="sub">' +
    files.length + " 个 · 就地编辑，保存前校验" + "</span><div class=\"card-actions\">" +
    '<button class="btn btn-sm" data-action="new-config-file"' + (writable() ? "" : " disabled") +
    ">" + icon("plus") + "新建</button></div></div><div class=\"card-body tight\">" +
    '<div class="table-wrap"><table><thead><tr><th>路径</th><th>类别</th>' +
    '<th class="num">大小</th><th>修改时间</th><th class="num">操作</th></tr></thead><tbody>';
  if (!files.length) {
    h += '<tr><td colspan="5" class="faint">配置目录下没有可管理文件</td></tr>';
  }
  KIND_ORDER.forEach(function (kind) {
    files.filter(function (f) { return f.kind === kind; }).forEach(function (f) {
      h += '<tr><td><span class="mono">' + esc(f.path) + "</span></td>" +
        "<td>" + esc(KIND_LABEL[kind] || kind) + "</td>" +
        '<td class="num">' + (f.size ? f.size + " B" : "—") + "</td>" +
        '<td class="sub">' + (f.mtime ? relTime(new Date(f.mtime * 1000).toISOString()) : "—") + "</td>" +
        '<td class="num"><button class="btn btn-sm" data-action="edit-config" data-kind="' +
        esc(f.kind) + '" data-name="' + esc(f.name) + '">编辑</button>' +
        (kind === "rules" ? "" :
          ' <button class="btn btn-sm btn-danger" data-action="delete-config" data-kind="' +
          esc(f.kind) + '" data-name="' + esc(f.name) + '">删除</button>') +
        "</td></tr>";
    });
  });
  return h + "</tbody></table></div></div></div>";
}

function rulesCard() {
  var rules = S.rules || {};
  var sm = (rules.task_state_machine || {}).states || [];
  var term = (rules.task_state_machine || {}).terminal || [];
  var se = (rules.script_result_schema || {}).status_enum || [];
  var lc = rules.run_lifecycle || {};
  var tts = rules.type_template_schema || {};
  // 契约项逐条列出，而不是只报"通过"：现场最常问的是「到底校验了哪几道门」。
  // 建单前置校验以前是"声明了没人读"，现在 validate_contract 会逐条比对。
  return '<div class="card"><div class="card-head"><h2>元规则模板</h2><span class="sub">规则版本 ' +
    esc(rules.rule_version || "—") + ' · 单份（框架只加载 rules.schema.yaml）</span>' +
    '<div class="card-actions">' +
    '<button class="btn btn-sm btn-primary" data-action="rule-form"' +
    (writable() ? "" : " disabled") + ">表单编辑</button>" +
    '<button class="btn btn-sm" data-action="edit-config" data-kind="rules" data-name="rules"' +
    (writable() ? "" : " disabled") + ">手改 YAML</button></div></div>" +
    '<div class="card-body"><dl class="kv-grid">' +
    "<dt>规则版本</dt><dd>" + esc(rules.rule_version || "—") + "</dd>" +
    "<dt>强制脚本入口</dt><dd>" + esc((rules.required_script_entrypoints || []).join(", ") || "—") + "</dd>" +
    "<dt>类型必须声明</dt><dd>" + esc((tts.required_declarations || []).join(", ") || "—") + "</dd>" +
    "<dt>任务状态机</dt><dd>" + esc(sm.join(" → ") || "—") + "</dd>" +
    "<dt>终态</dt><dd>" + esc(term.join(", ") || "—") + "</dd>" +
    "<dt>回传状态枚举</dt><dd>" + esc(se.join(", ") || "—") + "</dd>" +
    "<dt>建单前置校验</dt><dd>" + esc((lc.create_requires || []).join(", ") || "—") + "</dd>" +
    "</dl></div></div>";
}

function typesCard() {
  var h = '<div class="card"><div class="card-head"><h2>类型模板</h2><span class="sub">' +
    (S.types || []).length + " 类设备 · 每种类型的工件格式、前置条件与脚本链路" +
    '</span><div class="card-actions">' +
    '<button class="btn btn-sm btn-primary" data-action="type-form"' +
    (writable() ? "" : " disabled") + ">" + icon("plus") + "新建类型</button></div></div>" +
    '<div class="card-body tight">';
  if (!(S.types || []).length) {
    h += '<p class="faint" style="padding:12px">还没有类型模板。新建一种类型，' +
      "先描述它的工件格式、应用/回退方式与脚本入口，再据此建实例。</p>";
  } else {
    h += '<div class="table-wrap"><table>' +
      '<thead><tr><th>类型</th><th>工件格式</th><th>应用 / 回退</th><th>自验收</th>' +
      '<th>脚本入口</th><th>允许型号</th><th class="num">操作</th></tr></thead><tbody>';
    S.types.forEach(function (t) {
      var pre = t.preconditions || {};
      var am = (t.apply_method || {}).mode || "—";
      var rm = (t.rollback_method || {}).mode || "—";
      var probe = (t.self_accept_probe || {}).type || "—";
      h += "<tr><td><strong>" + esc(t.type_id) + "</strong>" +
        (pre.min_current_version ? '<div class="sub">≥ ' + esc(pre.min_current_version) + "</div>" : "") +
        "</td><td>" + esc(t.artifact_format || "—") +
        '<div class="sub">' + esc(t.hash_algorithm || "—") + " / " +
        esc((t.verification || {}).method || "hash") + "</div></td>" +
        '<td class="sub">' + esc(am) + "<br>" + esc(rm) + "</td>" +
        '<td class="sub">' + esc(probe) + "</td>" +
        '<td class="num">' + (t.script_entrypoints || []).length + " / " +
        ((S.schema || {}).entrypoints || []).length + "</td>" +
        '<td class="sub">' + esc((pre.hardware_models || []).join(", ") || "不限") + "</td>" +
        '<td class="num nowrap">' +
        '<button class="btn btn-sm" data-action="type-form" data-name="' + esc(t.type_id) + '">表单</button> ' +
        '<button class="btn btn-sm" data-action="edit-config" data-kind="type" data-name="' +
        esc(t.type_id) + '"' + (writable() ? "" : " disabled") + ">YAML</button></td></tr>";
    });
    h += "</tbody></table></div>";
  }
  return h + "</div></div>";
}

function scriptsCard() {
  var sc = S.scripts || {};
  var sets = sc.sets || [];
  var h = '<div class="card"><div class="card-head"><h2>脚本集</h2><span class="sub">' +
    esc(sc.root || "scripts") + " · " + sets.length + " 个版本 · 七入口契约</span>" +
    '<div class="card-actions">' +
    '<button class="btn btn-sm" data-action="new-script-set"' + (writable() ? "" : " disabled") +
    ">新建空集</button>" +
    '<button class="btn btn-sm" data-action="upload-script-set"' + (writable() ? "" : " disabled") +
    ">" + icon("upload") + "上传 zip</button>" +
    '<button class="btn btn-sm btn-primary" data-action="import-scripts"' + (writable() ? "" : " disabled") +
    ">选脚本导入</button></div></div><div class=\"card-body tight\">";
  if (!sets.length) {
    h += '<p class="faint" style="padding:12px">还没有脚本集。最省事的是「选脚本导入」：' +
      "一次多选目录里的脚本，入口名会自动规范化（precheck.py → precheck）并补 shebang。" +
      "也可以上传 zip，或新建空集后逐个填入口。</p>";
  } else {
    h += '<div class="table-wrap"><table><thead><tr><th>脚本集</th><th>版本</th>' +
      '<th class="num">入口</th><th>契约校验</th><th>脚本哈希</th><th class="num">操作</th>' +
      "</tr></thead><tbody>";
    sets.forEach(function (s) {
      var have = (s.entrypoints || []).filter(function (e) { return e.exists; }).length;
      h += "<tr><td><strong>" + esc(s.set_id) + "</strong>" +
        (s.has_sim ? ' <span class="badge plain">模拟</span>' : "") +
        ((s.extra || []).length ? ' <span class="badge plain">+' + s.extra.length + " 模块</span>" : "") +
        "</td><td>" + esc(s.version) + "</td>" +
        '<td class="num">' + have + "/" + (s.entrypoints || []).length + "</td><td>" +
        (s.ok ? badge("SUCCESS", "通过")
          : '<span class="badge err">' + esc((s.errors || []).slice(0, 2).join("; ")) + "</span>") +
        "</td>" +
        '<td><span class="hash" title="' + esc(s.script_hash || "") + '">' +
        esc(s.script_hash ? shortHash(s.script_hash) : "—") + "</span></td>" +
        '<td class="num nowrap">' +
        '<button class="btn btn-sm" data-action="check-script-set" data-set="' +
        esc(s.set_id) + '" data-version="' + esc(s.version) + '">校验</button> ' +
        '<button class="btn btn-sm" data-action="selftest-script-set" data-set="' +
        esc(s.set_id) + '" data-version="' + esc(s.version) + '"' +
        (writable() ? "" : " disabled") + ">自检</button> " +
        '<button class="btn btn-sm" data-action="open-script-set" data-set="' +
        esc(s.set_id) + '" data-version="' + esc(s.version) + '">管理文件</button> ' +
        '<button class="btn btn-sm btn-danger" data-action="delete-script-set" data-set="' +
        esc(s.set_id) + '" data-version="' + esc(s.version) + '"' +
        (writable() ? "" : " disabled") + ">删除</button></td></tr>";
    });
    h += "</tbody></table></div>";
  }
  return h + "</div></div>";
}

/* ---------- 文件编辑器 ---------- */
var KIND_LABEL = { rules: "元规则", type: "类型模板", instance: "实例", manifest: "版本档" };
var KIND_ORDER = ["rules", "type", "instance", "manifest"];

function b64Of(buf) {
  var bytes = new Uint8Array(buf), chunk = 0x8000, out = "";
  for (var i = 0; i < bytes.length; i += chunk) {
    out += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
  }
  return btoa(out);
}

function fileEditor(opts) {
  var body = '<div class="field"><label>' + esc(opts.sub || "") + "</label>" +
    '<textarea class="textarea" id="fx-text" spellcheck="false" style="min-height:50vh"></textarea></div>' +
    '<p class="faint" style="font-size:11.5px;margin-top:6px">' + esc(opts.hint || "") + "</p>" +
    '<div id="fx-msg" class="code-block" style="margin-top:8px;display:none;white-space:pre-wrap"></div>';
  openModal({
    title: opts.title, body: body, wide: true,
    foot: '<button class="btn" data-close="1">取消</button>' +
      '<button class="btn btn-primary" id="fx-save">' + esc(opts.saveLabel || "保存并校验") + "</button>",
    onOpen: function () {
      $("fx-text").value = opts.content || "";
      $("modal-foot").querySelector("[data-close]").addEventListener("click", closeModal);
      $("fx-save").addEventListener("click", function () {
        var btn = $("fx-save");
        btn.disabled = true;
        btn.textContent = "校验中…";
        var restore = function () {
          if (!$("modal").hidden) { btn.disabled = false; btn.textContent = opts.saveLabel || "保存并校验"; }
        };
        opts.onSave($("fx-text").value).then(function (r) {
          closeModal();
          if (opts.after) opts.after(r);
        }).catch(function (e) {
          var box = $("fx-msg");
          if (box) { box.style.display = "block"; box.textContent = "拒绝写入：" + e.message; }
        }).then(restore, restore);
      });
    }
  });
}

async function editConfig(kind, name) {
  try {
    var f = await api("config/file?kind=" + encodeURIComponent(kind) +
      "&name=" + encodeURIComponent(name));
    fileEditor({
      title: "编辑 " + f.path,
      sub: (KIND_LABEL[kind] || kind) + " · " + f.size + " B · " + f.hash,
      content: f.content,
      hint: "保存前按规则/类型模板完整校验，不通过不会落盘；旧内容备份在状态目录 _config_backups/。",
      onSave: function (text) {
        return api("config/file", { kind: kind, name: name, content: text, operator: operator() });
      },
      after: async function (r) {
        var w = r.warnings || [];
        var rl = r.reload || {};
        toast("ok", "已保存", r.path + (rl.loaded ? " · 已重载 " + rl.loaded.length + " 个实例" : ""));
        if (w.length) toast("warn", "提示（不影响运行）", w.join("; "), 9000);
        await loadConfig(true);
        refresh({ silent: true });
      }
    });
  } catch (e) { toast("err", "读取配置失败", e.message); }
}

async function deleteConfig(kind, name) {
  var ok = await confirmAction({
    title: "删除配置文件", danger: true, ok: "删除",
    text: "确认删除 " + (KIND_LABEL[kind] || kind) + " " + name + "？旧内容会先备份到 _config_backups/。",
    detail: kind === "instance" ? "删除后该实例不再参与调度；引用了它的切换单不会自动清理。" : ""
  });
  if (!ok) return;
  try {
    var r = await api("config/file/delete", { kind: kind, name: name, operator: operator() });
    toast("ok", "已删除", r.deleted + (r.backup ? " · 备份 " + r.backup : ""));
    loadConfig(true);
    refresh({ silent: true });
  } catch (e) { toast("err", "删除失败", e.message); }
}

// 新建配置：以现有文件为模板复制，而不是凭空生成 —— 各类模板的必填字段
// 由加载器定义，凭空猜一份"看起来对"的骨架比让用户改一份真的更容易错。
function newConfigFileModal() {
  var kinds = ["type", "instance", "manifest"].map(function (k) {
    return '<option value="' + k + '">' + KIND_LABEL[k] + "</option>";
  }).join("");
  var body = '<div class="form-grid"><div class="field"><label>类别</label>' +
    '<select class="select" id="nc-kind">' + kinds + "</select></div>" +
    '<div class="field"><label>新名称（不含扩展名）</label>' +
    '<input class="input" id="nc-name" placeholder="vendor.package-x-v3"></div>' +
    '<div class="field full"><label>以现有文件为模板</label>' +
    '<select class="select" id="nc-src"></select>' +
    '<div class="hint">选择后会把该文件内容填入编辑器，改完名称再保存。</div></div></div>';
  openModal({
    title: "新建配置文件", body: body,
    foot: '<button class="btn" data-close="1">取消</button>' +
      '<button class="btn btn-primary" id="nc-go">下一步</button>',
    onOpen: function () {
      var fill = function () {
        var kind = $("nc-kind").value;
        var opts = (S.cfgFiles || []).filter(function (f) { return f.kind === kind; })
          .map(function (f) { return '<option value="' + esc(f.name) + '">' + esc(f.path) + "</option>"; })
          .join("");
        $("nc-src").innerHTML = opts || '<option value="">（无模板，使用空骨架）</option>';
      };
      $("nc-kind").addEventListener("change", fill);
      fill();
      $("modal-foot").querySelector("[data-close]").addEventListener("click", closeModal);
    }
  });
  $("nc-go").addEventListener("click", async function () {
    var kind = $("nc-kind").value;
    var name = $("nc-name").value.trim();
    var src = $("nc-src").value;
    if (!name) { toast("err", "缺少名称", "请填写新名称"); return; }
    var content = "";
    if (src) {
      try {
        var f = await api("config/file?kind=" + encodeURIComponent(kind) +
          "&name=" + encodeURIComponent(src));
        content = f.content;
      } catch (e) { toast("err", "读取模板失败", e.message); return; }
    } else {
      content = "# 新建 " + (KIND_LABEL[kind] || kind) + "\n# 必填字段见同目录现有文件\n";
    }
    closeModal();
    fileEditor({
      title: "新建 " + (KIND_LABEL[kind] || kind) + ": " + name,
      sub: "保存时会校验；名称与内容里的 id 需一致",
      content: content,
      onSave: function (text) {
        return api("config/file", { kind: kind, name: name, content: text,
          create: true, operator: operator() });
      },
      after: function (r) {
        toast("ok", "已创建", r.path);
        (r.warnings || []).forEach(function (w) { toast("warn", "提示", w, 9000); });
        loadConfig(true);
        refresh({ silent: true });
      }
    });
  });
}

/* ---------- 模板表单（类型 / 元规则） ----------

   表单不是第二种配置格式：它最终仍生成同样的 yaml，走同一套校验与备份。
   选项全部来自后端 config/template-schema —— 七个入口、执行阶段、状态名、
   引擎锁定常量都是框架契约，前端抄一份就是第二个真相源（后端加入口，
   勾选框不跟着出现，用户建出来的类型模板永远缺那一个）。

   自由文本字段用 datalist 而不是 select：artifact_format 这类取值框架不校验
   集合，编一个"合法取值表"会让界面撒谎。下拉里只放"别的模板用过的值"。
------------------------------------------------------------------------- */

async function templateSchema() {
  // 每次打开都取：模板可能刚被改过，"建议取值"必须反映磁盘现状。
  S.schema = await api("config/template-schema");
  return S.schema;
}

function datalist(id, values) {
  return '<datalist id="' + id + '">' + (values || []).map(function (v) {
    return '<option value="' + esc(v) + '"></option>';
  }).join("") + "</datalist>";
}

// 自由文本 + 建议值快捷按钮。
//
// 为什么不用裸 input[list]：datalist 的候选项在**点开输入框之前完全不可见**，
// 新建表单上五个字段全是空白框，用户不知道能填什么、也不知道有个下拉。
// 实测截图里那一排输入框看起来像"还没做完的功能"。所以把建议值摊在外面做
// 成可点的 chip：一眼看见有哪些、点一下填进去，同时仍然可以自己敲。
function freeField(id, value, suggestions, placeholder) {
  var sug = suggestions || [];
  var h = '<input class="input" id="' + id + '" value="' + esc(value || "") +
    '" placeholder="' + esc(placeholder || (sug[0] || "")) + '"' +
    (sug.length ? ' list="dl-' + id + '"' : "") + ">" +
    (sug.length ? datalist("dl-" + id, sug) : "");
  if (sug.length) {
    h += '<div class="sug" data-for="' + id + '">' + sug.map(function (v) {
      return '<button type="button" class="sug-chip" data-val="' + esc(v) + '">' +
        esc(v) + "</button>";
    }).join("") + "</div>";
  }
  return h;
}

// 候选值 = 建议值 ∪ 当前值。只给建议值会**静默丢数据**：某个型号是手写进去的、
// 不在别处出现过，打开表单保存一次它就不在勾选框里了，然后被覆盖掉。
function unionPick(suggest, current) {
  var out = (suggest || []).slice();
  (current || []).forEach(function (v) {
    var s = String(v);
    if (out.indexOf(s) < 0) out.push(s);
  });
  return out;
}

function pickList(id, options, selected) {
  var sel = {};
  (selected || []).forEach(function (x) { sel[String(x)] = 1; });
  var h = '<div class="pick" id="' + id + '">';
  (options || []).forEach(function (o) {
    var val = typeof o === "string" ? o : String(o.value);
    var label = typeof o === "string" ? o : (o.label || String(o.value));
    var note = typeof o === "string" ? "" : (o.note || "");
    var dis = typeof o === "string" ? false : !!o.disabled;
    h += '<label class="pick-item"' +
      (dis ? ' title="这一项由框架实现锁定，改不了"' : "") + ">" +
      '<input type="checkbox" value="' + esc(val) + '"' +
      (sel[val] ? " checked" : "") + (dis ? " disabled" : "") + ">" +
      '<span class="pick-main">' + esc(label) +
      (note ? "<em>" + esc(note) + "</em>" : "") + "</span></label>";
  });
  return h + "</div>";
}

function pickValues(id) {
  var box = $(id);
  return box ? Array.prototype.slice.call(box.querySelectorAll("input:checked"))
    .map(function (i) { return i.value; }) : [];
}

function sameSet(a, b) {
  var x = (a || []).map(String).sort();
  var y = (b || []).map(String).sort();
  if (x.length !== y.length) return false;
  for (var i = 0; i < x.length; i++) if (x[i] !== y[i]) return false;
  return true;
}

function syncTag(a, b) {
  return sameSet(a, b)
    ? '<span class="tag-ok">与引擎一致</span>'
    : '<span class="tag-bad">与引擎不一致</span>';
}

// 锁定项一行：标题 + 一致性标记 + 实际取值。
// 只写"与引擎一致"而不写值，等于让人相信一个看不见的结论 —— 现场要的正是
// "现在这份文件里，建单到底校验哪几道门"。
function lockRow(label, cur, eng) {
  var v = (cur || []).join(", ") || "（空）";
  return "<div style=\"margin-top:7px\">" + esc(label) + syncTag(cur, eng) + "</div>" +
    '<div style="margin-left:10px" class="mono">' + esc(v) + "</div>";
}

// 一个委托监听搞定全部建议值按钮。
function bindSugChips() {
  var body = $("modal-body");
  if (!body || body.__sugBound) return;
  body.__sugBound = 1;
  body.addEventListener("click", function (ev) {
    var btn = ev.target.closest ? ev.target.closest(".sug-chip") : null;
    if (!btn) return;
    ev.preventDefault();
    var box = btn.parentNode;
    var input = box && $(box.getAttribute("data-for"));
    if (input) {
      input.value = btn.getAttribute("data-val");
      input.focus();
    }
  });
}

function formMsg(id, msg, kind) {
  var box = $(id);
  if (!box) return;
  box.style.display = msg ? "block" : "none";
  box.textContent = msg || "";
  box.style.color = kind === "warn" ? "var(--warn)" : "";
}

/* ---------- 类型模板 ---------- */
var RANGE_KEYS = [["timeout_sec", "超时（秒）"],
  ["retry_count", "重试次数"], ["concurrency", "并发上限"]];

function typeTemplateForm(t, sch) {
  t = t || {};
  var editing = !!t.type_id;
  var pre = t.preconditions || {}, am = t.apply_method || {};
  var rm = t.rollback_method || {}, probe = t.self_accept_probe || {};
  var rng = t.allowed_strategy_range || {};
  var sug = sch.suggest || {}, sd = sch.strategy_defaults || {};
  var ents = sch.entrypoints || [];
  // 新建默认七个入口全勾：真实工程里它们是配套的（缺 apply_update 只会在
  // 执行到 apply 阶段才炸）。必需项由后端标的 required 决定，不在这里猜。
  var curEnt = (t.script_entrypoints && t.script_entrypoints.length)
    ? t.script_entrypoints : ents.map(function (e) { return e.name; });
  var hw = pre.hardware_models || [], kv = pre.kernel_versions || [];
  var du = pre.dependency_units || [];

  var h = '<div class="form-sec"><h3>基本声明</h3>' +
    "<p>type_id 同时是文件名（types/&lt;type_id&gt;.yaml），也是实例与版本档的引用键，" +
    "建好后不建议改。</p><div class=\"form-grid\">";
  h += '<div class="field"><label>类型 ID</label><input class="input" id="t-id" value="' +
    esc(t.type_id || "") + '"' + (editing ? " readonly" : "") +
    ' placeholder="vendor.package-x"><div class="hint">' +
    (editing ? "文件名即类型 ID，改名等于新建一种类型" : "配置定义的安全标识符，可使用字母、数字、点、短横线与下划线") +
    "</div></div>";
  h += '<div class="field"><label>基于规则版本</label><select class="select" id="t-rv">' +
    (sch.rule_versions || ["1.0.0"]).map(function (v) {
      var on = t.based_on_rule_version ? t.based_on_rule_version === v : v === sch.rule_version;
      return '<option value="' + esc(v) + '"' + (on ? " selected" : "") + ">" + esc(v) + "</option>";
    }).join("") +
    '</select><div class="hint">必须与元规则模板版本一致，否则校验不通过</div></div>';
  h += '<div class="field"><label>工件格式</label>' +
    freeField("t-af", t.artifact_format, sug.artifact_format, "ko_or_dtb") +
    '<div class="hint">自由文本（框架不校验取值集合）；点是其它类型用过的值</div></div>';
  h += '<div class="field"><label>哈希算法</label>' +
    freeField("t-ha", t.hash_algorithm || "sha256", sug.hash_algorithm, "sha256") +
    '<div class="hint">版本档清单哈希与脚本产物校验都用它</div></div>';
  h += '<div class="field"><label>验签方式</label>' +
    freeField("t-ver", (t.verification || {}).method || "hash", sug.verification, "hash") +
    '<div class="hint">留 hash 表示只比哈希；签名字段由脚本自行校验</div></div></div>';

  h += '<div class="form-sec"><h3>前置条件</h3>' +
    "<p>这里写的是<strong>声明</strong>：真正拒绝不匹配机型的是 precheck 入口。" +
    "填了不生效，等于让人以为配上了。</p><div class=\"form-grid\">";
  h += '<div class="field full"><label>适用硬件型号</label>' +
    pickList("t-hw", unionPick(sug.hardware_models, hw), hw) +
    '<input class="input" id="t-hw-x" style="margin-top:7px" placeholder="其它型号，逗号分隔（可选）">' +
    '<div class="hint">来自现有模板 + 手工追加；precheck 按 hw_model 比对的就是这张表</div></div>';
  h += '<div class="field"><label>内核版本</label>' +
    pickList("t-kv", unionPick(sug.kernel_versions, kv), kv) +
    '<input class="input" id="t-kv-x" style="margin-top:7px" placeholder="其它版本，逗号分隔"></div>';
  h += '<div class="field"><label>依赖单元</label>' +
    pickList("t-du", unionPick(sug.dependency_units, du), du) +
    '<input class="input" id="t-du-x" style="margin-top:7px" placeholder="其它单元，逗号分隔"></div>';
  h += '<div class="field"><label>最低当前版本</label><input class="input" id="t-minver" value="' +
    esc(pre.min_current_version || "") + '" placeholder="1.0.0"><div class="hint">留空表示不限制起点</div></div>';
  h += '<div class="field"><label class="check"><input type="checkbox" id="t-mono"' +
    (pre.monotonic_version_required ? " checked" : "") +
    "> 要求版本单调递增</label></div></div></div>";

  h += '<div class="form-sec"><h3>应用与回退</h3>' +
    "<p>回退方式是<b>承诺</b>而不是保证：选 best_effort 就必须接受回退本身可能失败，" +
    "失败后走人工确认。</p><div class=\"form-grid\">";
  h += '<div class="field"><label>应用方式</label>' +
    freeField("t-am", am.mode, sug.apply_mode, "install_module_and_update_initramfs") +
    '<div class="hint">交给脚本的语义标签，框架不解释它</div></div>';
  h += '<div class="field"><label>回退方式</label>' +
    freeField("t-rm", rm.mode, sug.rollback_mode, "reinstall_previous_module") +
    '<div class="hint">回退单执行时脚本据此选路径</div></div>';
  h += '<div class="field"><label>原子性</label><label class="check"><input type="checkbox" id="t-atomic"' +
    (am.atomic ? " checked" : "") +
    "> 应用是原子的（失败不留半套）</label></div>";
  h += '<div class="field"><label>回退保障</label><select class="select" id="t-rg">' +
    ["best_effort", "guaranteed"].map(function (v) {
      return '<option value="' + v + '"' + ((rm.guarantee || "best_effort") === v ? " selected" : "") +
        ">" + (v === "guaranteed" ? "guaranteed（保证可回退）" : "best_effort（尽力而为）") + "</option>";
    }).join("") + "</select></div></div></div>";

  h += '<div class="form-sec"><h3>自验收探针</h3>' +
    "<p>脚本报成功不算成功：探针必须能独立回答「这台设备真的跑起来了吗」。</p>" +
    '<div class="form-grid">';
  h += '<div class="field"><label>探针类型</label>' +
    freeField("t-pt", probe.type, sug.probe_type, "device_probe_and_dmesg") +
    '<div class="hint">self_accept 入口按它判断"设备真的好了"</div></div>';
  h += '<div class="field"><label>探针超时（秒）</label><input class="input" id="t-pto" type="number" min="1" value="' +
    esc(probe.timeout_sec || 60) + '"><div class="hint">设备重启类操作要留够时间</div></div></div></div>';

  h += '<div class="form-sec"><h3>允许的策略范围</h3>' +
    "<p>模板默认值须在区间内。实例可单独设置超时、重试和并发，范围仅供参考。</p>";
  h += '<div class="rng">';
  RANGE_KEYS.forEach(function (pair) {
    var k = pair[0], cur = rng[k] || sd[k] || { min: 0, max: 0, default: 0 };
    h += '<div class="field"><label>' + esc(pair[1]) + ' · 最小</label>' +
      '<input class="input" id="t-r-' + k + '-min" type="number" min="0" value="' + esc(cur.min) + '"></div>';
    h += '<div class="field"><label>最大</label>' +
      '<input class="input" id="t-r-' + k + '-max" type="number" min="0" value="' + esc(cur.max) + '"></div>';
    h += '<div class="field"><label>默认</label>' +
      '<input class="input" id="t-r-' + k + '-default" type="number" min="0" value="' + esc(cur.default) + '"></div>';
  });
  h += "</div></div>";

  h += '<div class="form-sec"><h3>脚本入口</h3>' +
    "<p>执行器按阶段顺序调用。没勾的入口不会出现在这条链路上，" +
    "但脚本集本身仍必须能通过整目录契约校验。</p>" +
    pickList("t-ent", ents.map(function (e) {
      return {
        value: e.name,
        label: e.name + (e.required ? " *" : ""),
        note: "阶段 " + (e.stage || "—") + " · 第 " + e.order + " 位 · " + (e.flow || "")
      };
    }), curEnt) +
    '<div class="hint" style="margin-top:6px">带 * 的是元规则模板强制的入口（缺了校验直接失败）</div></div>';
  h += '<div class="form-sec"><h3>业务扩展字段</h3>' +
    '<p>可放入本类型专属的 JSON 对象。核心会保留字段并随迁移包传递，不会解释其安装语义。</p>' +
    '<textarea class="textarea" id="t-ext" rows="6" aria-label="类型业务扩展字段">' +
    esc(JSON.stringify(t.extensions || {}, null, 2)) + '</textarea></div>';

  return h;
}

async function typeTemplateModal(typeId) {
  var sch;
  try { sch = await templateSchema(); } catch (e) {
    toast("err", "读取模板选项失败", e.message); return;
  }
  var t = null;
  if (typeId) {
    t = (S.types || []).filter(function (x) { return x.type_id === typeId; })[0];
    if (!t) { toast("err", "找不到类型模板", typeId); return; }
  }
  var body = typeTemplateForm(t, sch) +
    '<div id="t-msg" class="code-block" style="margin-top:12px;display:none;white-space:pre-wrap"></div>';
  openModal({
    title: t ? "编辑类型模板 · " + t.type_id : "新建类型模板",
    wide: true, body: body,
    foot: '<button class="btn" data-close="1">取消</button>' +
      '<button class="btn btn-primary" id="t-save">' + (t ? "保存并校验" : "创建并校验") + "</button>",
    onOpen: function () {
      $("modal-foot").querySelector("[data-close]").addEventListener("click", closeModal);
      bindSugChips();
    }
  });
  $("t-save").addEventListener("click", function () { saveTypeTemplate(!!t); });
}

async function saveTypeTemplate(editing) {
  var btn = $("t-save");
  var f = {
    type_id: $("t-id").value.trim(),
    based_on_rule_version: $("t-rv").value,
    artifact_format: $("t-af").value.trim(),
    hash_algorithm: $("t-ha").value.trim(),
    verification: $("t-ver").value.trim(),
    hardware_models: pickValues("t-hw").concat(splitList($("t-hw-x").value)),
    kernel_versions: pickValues("t-kv").concat(splitList($("t-kv-x").value)),
    dependency_units: pickValues("t-du").concat(splitList($("t-du-x").value)),
    min_current_version: $("t-minver").value.trim(),
    monotonic_version_required: $("t-mono").checked,
    apply_mode: $("t-am").value.trim(),
    apply_atomic: $("t-atomic").checked,
    rollback_mode: $("t-rm").value.trim(),
    rollback_guarantee: $("t-rg").value,
    probe_type: $("t-pt").value.trim(),
    probe_timeout_sec: $("t-pto").value,
    script_entrypoints: pickValues("t-ent")
  };
  RANGE_KEYS.forEach(function (pair) {
    var k = pair[0];
    f["range_" + k + "_min"] = $("t-r-" + k + "-min").value;
    f["range_" + k + "_max"] = $("t-r-" + k + "-max").value;
    f["range_" + k + "_default"] = $("t-r-" + k + "-default").value;
  });
  try {
    f.extensions = JSON.parse($("t-ext").value || "{}");
    if (!f.extensions || Array.isArray(f.extensions) || typeof f.extensions !== "object") {
      throw new Error("扩展字段必须是 JSON 对象");
    }
  } catch (e) {
    formMsg("t-msg", "扩展字段 JSON 无效：" + e.message);
    return;
  }
  btn.disabled = true;
  btn.textContent = "校验中…";
  try {
    var r = await api("config/template", {
      kind: "type", name: f.type_id, fields: f, operator: operator()
    });
    closeModal();
    toast("ok", editing ? "类型模板已保存" : "类型模板已创建", r.path);
    (r.warnings || []).forEach(function (w) { toast("warn", "提示", w, 9000); });
    await loadConfig(true);
    refresh({ silent: true });
  } catch (e) {
    // 校验错误留在面板里：关掉弹窗再让人重新打开一遍填过的表单，
    // 是最容易让人放弃的情况（尤其策略范围这种三列数字）。
    formMsg("t-msg", "拒绝写入：" + e.message);
    toast("err", "保存失败", e.message);
    btn.disabled = false;
    btn.textContent = editing ? "保存并校验" : "创建并校验";
  }
}

/* ---------- 元规则模板 ----------
   规则文件不是"随便配的策略"：状态机、回传字段、终态、建单校验都与引擎实现
   逐条比对（validate_contract）。所以这里分成两半——
     可改：版本号、强制入口、类型声明要求、实例/回传必填字段、关闭语义
     锁定：状态集合、终态、回传状态、成功条件、视图状态、建单校验
   锁定项照样显示，并标出"当前文件是否与引擎一致"。能看不能改，比"能改但改了
   整个框架起不来"诚实得多。
*/
var RULE_PASS = {};

function ruleTemplateForm(r, sch) {
  var sm = r.task_state_machine || {};
  var rs = r.script_result_schema || {};
  var lc = r.run_lifecycle || {};
  var tts = r.type_template_schema || {};
  var eng = sch.engine || {};
  var declLabels = {
    artifact_format: "工件格式", hash_algorithm: "哈希算法", preconditions: "前置条件",
    apply_method: "应用方式", rollback_method: "回退方式",
    self_accept_probe: "自验收探针", allowed_strategy_range: "策略范围",
    script_entrypoints: "脚本入口"
  };
  var entNames = (sch.entrypoints || []).map(function (e) { return e.name; });

  var h = '<div class="form-sec"><h3>可改项</h3>' +
    "<p>这些只是<b>声明与要求</b>，改它们不会改引擎行为，但会改变" +
    "「哪些配置算合法」。</p><div class=\"form-grid\">";
  h += '<div class="field"><label>规则版本</label><input class="input" id="r-ver" value="' +
    esc(r.rule_version || "1.0.0") + '"><div class="hint">类型模板的 based_on_rule_version 必须等于它</div></div>';
  h += '<div class="field"><label>关闭条件 / 成功动作</label><div class="rng" style="grid-template-columns:1fr 1fr">' +
    '<input class="input" id="r-close" value="' + esc(lc.close_when || "all_tasks_terminal") + '">' +
    '<input class="input" id="r-onsuccess" value="' + esc(lc.on_success_close || "advance_target_pointer") + '"></div>' +
    '<div class="hint">左：何时算关闭；右：关闭后做什么</div></div>';
  h += '<div class="field full"><label>脚本集强制入口</label>' +
    pickList("r-ent", entNames, r.required_script_entrypoints || []) +
    '<div class="hint">脚本集缺这些入口即校验失败（precheck 是所有类型的最小要求）</div></div>';
  h += '<div class="field full"><label>类型模板必须声明的项</label>' +
    pickList("r-decl", (sch.declarations || []).map(function (k) {
      return { value: k, label: declLabels[k] || k };
    }), tts.required_declarations || []) +
    '<div class="hint">勾了又不填某项，新建的类型模板会校验失败</div></div>';
  h += '<div class="field full"><label>类型模板强制入口</label>' +
    pickList("r-tent", entNames, tts.required_script_entrypoints || []) +
    '<div class="hint">与上面的「脚本集强制入口」不是一回事：那个管脚本集，这个管类型</div></div>';
  h += '<div class="field full"><label>实例必填字段</label><input class="input" id="r-inst" value="' +
    esc((r.instance_schema || {}).required_fields ? (r.instance_schema.required_fields || []).join(", ") : "") +
    '"><div class="hint">逗号分隔。少一项，建单前的校验就少一道</div></div>';
  h += '<div class="field full"><label>回传必填字段</label><input class="input" id="r-res" value="' +
    esc((rs.required_fields || []).join(", ")) +
    '"><div class="hint">脚本输出必须含这些键，否则整帧被拒</div></div>';
  h += "</div></div>";

  h += '<div class="form-sec"><h3>引擎锁定项</h3>' +
    "<p>这些是<b>实现事实</b>，不是配置项：写错/漏写会让框架起不来或任务永远关不掉。" +
    "这里只显示与核对，保存时按当前值原样提交。</p>";
  var tr = eng.transitions || {};
  // 渲染顺序按 sch.states（来自规则文件，PENDING 打头），不按对象的键序：
  // 键序取决于序列化实现，状态迁移表的顺序是业务语义 —— 起点排第一行，
  // 否则读的人得自己在字母序里找 PENDING。
  var order = (sch.states || []).slice();
  Object.keys(tr).forEach(function (k) { if (order.indexOf(k) < 0) order.push(k); });
  h += '<div class="locked-box"><div><span class="mono">任务状态迁移</span>' +
    '<span style="margin-left:8px;color:var(--text-3);font-size:10.5px">' +
    "左为当前状态，右为允许迁移到的状态</span></div>" +
    order.filter(function (k) { return k in tr; }).map(function (k) {
      return '<div style="margin-left:10px"><span class="mono">' + esc(k) + "</span> → " +
        esc((tr[k] || []).join(" / ") || "（终态，不可再迁移）") + "</div>";
    }).join("") + "</div>";
  h += '<div class="locked-box" style="margin-top:8px">' +
    lockRow("状态集合", sm.states || [],
            eng.transitions ? Object.keys(eng.transitions) : []) +
    lockRow("终态", sm.terminal || [], eng.terminal) +
    lockRow("回传状态枚举", rs.status_enum || [], eng.result_statuses) +
    lockRow("成功条件", rs.success_requires || [], eng.success_requires) +
    lockRow("视图状态", lc.view_status || [], eng.run_statuses) +
    lockRow("建单前置校验", lc.create_requires || [], eng.create_requires) +
    "</div>";
  h += '<div class="form-sec"><h3>表单未覆盖的契约</h3>' +
    "<p>哈希链（audit_event_schema）与清单语义（manifest_semantics）不在表单上，" +
    "保存时<b>原样保留</b>；要改请用手改 YAML 入口。</p></div>";
  return h;
}

async function ruleTemplateModal() {
  var sch;
  try { sch = await templateSchema(); } catch (e) {
    toast("err", "读取模板选项失败", e.message); return;
  }
  var r = S.rules || {};
  var sm = r.task_state_machine || {}, rs = r.script_result_schema || {};
  var lc = r.run_lifecycle || {};
  // 不渲染但必须原样提交：留空会被后端按空列表写回，等于把状态机清空。
  RULE_PASS = {
    states: sm.states || [],
    terminal: sm.terminal || [],
    status_enum: rs.status_enum || [],
    success_requires: rs.success_requires || [],
    view_status: lc.view_status || [],
    create_requires: lc.create_requires || [],
    timestamp_monotonic: rs.timestamp_monotonic !== false
  };
  var marks = [
    ["状态集合", RULE_PASS.states, (sch.engine || {}).transitions ? Object.keys(sch.engine.transitions) : []],
    ["终态", RULE_PASS.terminal, (sch.engine || {}).terminal],
    ["回传状态枚举", RULE_PASS.status_enum, (sch.engine || {}).result_statuses],
    ["成功条件", RULE_PASS.success_requires, (sch.engine || {}).success_requires],
    ["视图状态", RULE_PASS.view_status, (sch.engine || {}).run_statuses],
    ["建单前置校验", RULE_PASS.create_requires, (sch.engine || {}).create_requires]
  ].filter(function (x) { return !sameSet(x[1], x[2]); });
  var body = ruleTemplateForm(r, sch) +
    '<div id="r-msg" class="code-block" style="margin-top:12px;display:none;white-space:pre-wrap"></div>';
  openModal({
    title: "编辑元规则模板", wide: true, body: body,
    foot: '<button class="btn" data-close="1">取消</button>' +
      '<button class="btn btn-primary" id="r-save">保存并校验</button>',
    onOpen: function () {
      $("modal-foot").querySelector("[data-close]").addEventListener("click", closeModal);
      if (marks.length) {
        formMsg("r-msg", "注意：当前文件与引擎实现已有 " + marks.length +
          " 处不一致（" + marks.map(function (x) { return x[0]; }).join("、") +
          "），保存不会自动修好它，配置校验页会继续报契约错误。", "warn");
      }
    }
  });
  $("r-save").addEventListener("click", saveRuleTemplate);
}

async function saveRuleTemplate() {
  var btn = $("r-save");
  var f = {
    rule_version: $("r-ver").value.trim(),
    close_when: $("r-close").value.trim(),
    on_success_close: $("r-onsuccess").value.trim(),
    required_script_entrypoints: pickValues("r-ent"),
    required_declarations: pickValues("r-decl"),
    type_required_script_entrypoints: pickValues("r-tent"),
    instance_required_fields: splitList($("r-inst").value),
    result_required_fields: splitList($("r-res").value),
    states: RULE_PASS.states,
    terminal: RULE_PASS.terminal,
    status_enum: RULE_PASS.status_enum,
    success_requires: RULE_PASS.success_requires,
    view_status: RULE_PASS.view_status,
    create_requires: RULE_PASS.create_requires,
    timestamp_monotonic: RULE_PASS.timestamp_monotonic
  };
  btn.disabled = true;
  btn.textContent = "校验中…";
  try {
    var r = await api("config/template", {
      kind: "rules", name: "rules", fields: f, operator: operator()
    });
    closeModal();
    toast("ok", "规则模板已保存", r.path);
    (r.warnings || []).forEach(function (w) { toast("warn", "提示", w, 9000); });
    await loadConfig(true);
    refresh({ silent: true });
  } catch (e) {
    formMsg("r-msg", "拒绝写入：" + e.message);
    toast("err", "保存失败", e.message);
    btn.disabled = false;
    btn.textContent = "保存并校验";
  }
}

/* ---------- 脚本集：多选文件导入 ----------
   "选脚本导入"是主推方式：现场手里就是一目录脚本文件，先打包成 zip 再上传
   是多出来的一步。落盘前做两件事（与后端一致，后端仍会重判一遍）：
     1. 入口名规范化 —— 框架的契约名是无扩展名的 precheck，工程里几乎都叫
        precheck.py。直接照原名落盘，导入完就报"缺七个入口"。
     2. 缺哪个入口当场列出来，而不是等保存后再看校验结果。
------------------------------------------------------------------------- */
var IMPORT_ENTRIES = [];

function importScriptsModal() {
  var sch = S.schema;
  var go = function (schema) {
    IMPORT_ENTRIES = (schema.entrypoints || []).map(function (e) { return e.name; });
    var body = '<div class="form-sec"><h3>目标脚本集</h3>' +
      "<p>目录 scripts/&lt;脚本集 ID&gt;/&lt;版本&gt;/ 。已存在的同名文件默认不覆盖。</p>" +
      '<div class="form-grid">' +
      '<div class="field"><label>脚本集 ID</label><input class="input" id="im-set" placeholder="mcu-v3"></div>' +
      '<div class="field"><label>版本</label><input class="input" id="im-ver" value="1.0.0"></div>' +
      "</div></div>" +
      '<div class="form-sec"><h3>选择脚本文件</h3>' +
      "<p>一次多选（可在对话框里按 Ctrl+A 全选整个目录）。只取文件名，不按目录结构落盘。" +
      "入口名会自动规范化：<span class=\"mono\">precheck.py → precheck</span>，缺 shebang 的行首补一行。</p>" +
      '<input class="input" type="file" id="im-files" multiple>' +
      '<label class="check" style="margin-top:9px"><input type="checkbox" id="im-ow"> 覆盖已存在的同名文件</label>' +
      "</div><div id=\"im-prev\"></div>" +
      '<div id="im-msg" class="code-block" style="margin-top:10px;display:none;white-space:pre-wrap"></div>';
    openModal({
      title: "导入脚本文件", wide: true, body: body,
      foot: '<button class="btn" data-close="1">取消</button>' +
        '<button class="btn btn-primary" id="im-go">导入</button>',
      onOpen: function () {
        $("modal-foot").querySelector("[data-close]").addEventListener("click", closeModal);
        $("im-files").addEventListener("change", function () { renderImportPreview(); });
      }
    });
    $("im-go").addEventListener("click", doImportScripts);
  };
  if (sch) { go(sch); return; }
  templateSchema().then(go).catch(function (e) {
    toast("err", "读取入口清单失败", e.message);
  });
}

// 预览是"帮忙判断"，不是最终裁决：后端仍按 script_file_ok 与七入口重判一遍，
// 差异会在导入结果的 renamed / rejected / skipped 里如实出现。
async function renderImportPreview() {
  var box = $("im-prev");
  var files = Array.prototype.slice.call(($("im-files").files || []));
  if (!files.length) { box.innerHTML = ""; return; }
  var rows = [], covered = {}, rejected = 0;
  for (var i = 0; i < files.length; i++) {
    var f = files[i], name = f.name;
    var m = /\.(py|sh)$/i.exec(name);
    var stem = m ? name.slice(0, name.length - m[0].length) : name;
    var text = "";
    try { text = await f.text(); } catch (e) { text = ""; }
    var body = text.replace(/^\ufeff/, "");
    var isEntry = IMPORT_ENTRIES.indexOf(name) >= 0 || (m && IMPORT_ENTRIES.indexOf(stem) >= 0);
    var target = name, note = "", okFile = true;
    if (isEntry) {
      target = IMPORT_ENTRIES.indexOf(name) >= 0 ? name : stem;
      covered[target] = 1;
      var hasHash = /^\s*#!/.test(body);
      note = "入口 · " + (m ? (hasHash ? "已带 shebang" : "将补 shebang") : "原样");
    } else if (name === "script.yaml" || name === "simulation.yaml") {
      note = "元数据";
    } else if (m) {
      note = "辅助模块（不调用，可被脚本 import）";
    } else {
      note = "将被拒绝（不是入口也不是 .py/.sh）";
      okFile = false;
      rejected++;
    }
    rows.push('<tr><td class="imp-name">' + esc(name) + "</td>" +
      '<td><span class="imp-arrow">→</span></td>' +
      '<td class="imp-name">' + esc(target) + "</td>" +
      "<td>" + (okFile ? "" : '<span class="badge err">拒</span> ') + esc(note) + "</td></tr>");
  }
  var missing = IMPORT_ENTRIES.filter(function (e) { return !covered[e]; });
  box.innerHTML = '<div class="form-sec"><h3>落盘预览</h3>' +
    '<div class="table-wrap"><table class="imp-table"><tbody>' + rows.join("") + "</tbody></table></div>" +
    "<p style=\"margin-top:8px\">" +
    (missing.length
      ? '<span class="badge warn">缺 ' + missing.length + " 个入口</span> " + esc(missing.join(", "))
      : '<span class="badge ok">七入口齐全</span>') +
    (rejected ? ' <span class="badge err">' + rejected + " 个将被拒</span>" : "") +
    "</p></div>";
}

async function doImportScripts() {
  var btn = $("im-go");
  var files = Array.prototype.slice.call(($("im-files").files || []));
  if (!files.length) { toast("err", "没有选择文件", "请选择脚本文件"); return; }
  var sid = $("im-set").value.trim(), ver = $("im-ver").value.trim();
  if (!sid || !ver) { toast("err", "缺少目标", "脚本集 ID 与版本都要填"); return; }
  btn.disabled = true;
  btn.textContent = "读取中…";
  try {
    var payload = [];
    for (var i = 0; i < files.length; i++) {
      payload.push({ name: files[i].name, content: await files[i].text() });
    }
    btn.textContent = "导入中…";
    var r = await api("scripts/import-files", {
      set_id: sid, version: ver, files: payload,
      overwrite: $("im-ow").checked, operator: operator()
    });
    closeModal();
    toast((r.missing || []).length ? "warn" : "ok",
      "已写入 " + (r.written || []).length + " 个文件",
      (r.missing || []).length ? "仍缺入口：" + r.missing.join(", ") : "七入口齐全");
    if ((r.renamed || []).length) {
      toast("warn", "入口名已规范化", r.renamed.join("; "), 9000);
    }
    if ((r.rejected || []).length) {
      toast("err", "被拒绝", r.rejected.join("; "), 9000);
    }
    await loadConfig(true);
    openScriptSet(r.set_id, r.version);
  } catch (e) {
    formMsg("im-msg", "导入失败：" + e.message);
    toast("err", "导入失败", e.message);
    btn.disabled = false;
    btn.textContent = "导入";
  }
}

/* ---------- 脚本集 ---------- */
function openScriptSet(setId, version) {
  var s = ((S.scripts || {}).sets || []).filter(function (x) {
    return x.set_id === setId && x.version === version;
  })[0];
  if (!s) return;
  var rows = [{ name: "script.yaml", exists: s.has_meta, size: 0 }]
    .concat(s.entrypoints || [])
    .concat([{ name: "simulation.yaml", exists: s.has_sim, size: 0 }])
    .concat((s.extra || []).map(function (e) { return { name: e.name, exists: true, size: e.size }; }));
  var body = '<div class="drawer-section"><h3>目录</h3><p class="mono faint">' + esc(s.dir) + "</p></div>";
  body += '<div class="drawer-section"><h3>文件（' + rows.length + "）</h3>" +
    '<div class="table-wrap"><table><thead><tr><th>文件</th><th class="num">大小</th>' +
    '<th class="num">操作</th></tr></thead><tbody>';
  rows.forEach(function (f) {
    body += '<tr><td><span class="mono">' + esc(f.name) + "</span>" +
      (f.exists ? "" : ' <span class="badge plain">缺失</span>') + "</td>" +
      '<td class="num">' + (f.size ? f.size + " B" : "—") + "</td>" +
      '<td class="num"><button class="btn btn-sm" data-action="edit-script" data-set="' +
      esc(setId) + '" data-version="' + esc(version) + '" data-file="' + esc(f.name) + '"' +
      (writable() ? "" : " disabled") + ">编辑</button></td></tr>";
  });
  body += "</tbody></table></div></div>";
  if (!s.ok) {
    body += '<div class="drawer-section"><h3>契约校验</h3><div class="code-block">' +
      esc((s.errors || []).join("\n")) + "</div></div>";
  }
  openDrawer("脚本集 " + setId, version + " · " + s.dir, body,
    '<button class="btn btn-ghost" data-action="close-drawer">关闭</button>');
}

function entryStub(filename) {
  if (filename === "script.yaml") {
    return "script_set_id: \nscript_version: \nscript_hash: \"sha256:\"\nfiles: []\n";
  }
  if (filename === "simulation.yaml") {
    return "# 模拟参数，键值自由；模拟控制台会把它交给脚本入口\nfail_at: \"\"\n";
  }
  return '#!/usr/bin/env python3\n' +
    '# -*- coding: utf-8 -*-\n' +
    '"""入口 ' + filename + '：stdin 读 JSON 上下文，stdout 写 JSON 结果。\n\n' +
    '上下文键见 ota/script_contract.py 的 CONTEXT_FIELDS；结果必须含\n' +
    'task_id / status / timestamp / nonce。\n"""\n' +
    'import json\nimport sys\n\n\n' +
    'def main():\n' +
    '    ctx = json.load(sys.stdin)\n' +
    '    return {"task_id": ctx.get("task_id", ""), "status": "SUCCESS",\n' +
    '            "timestamp": "", "nonce": ""}\n\n\n' +
    'if __name__ == "__main__":\n' +
    '    print(json.dumps(main(), ensure_ascii=False))\n';
}

async function editScript(setId, version, filename) {
  var q = "scripts/file?set=" + encodeURIComponent(setId) +
    "&version=" + encodeURIComponent(version) + "&filename=" + encodeURIComponent(filename);
  var content = "", exists = true;
  try {
    var f = await api(q);
    content = f.content;
  } catch (e) {
    if (!/不存在/.test(e.message)) { toast("err", "读取脚本失败", e.message); return; }
    exists = false;
    content = entryStub(filename);
  }
  fileEditor({
    title: (exists ? "编辑 " : "新建 ") + filename,
    sub: "脚本集 " + setId + " / " + version,
    content: content,
    hint: "框架不判断业务逻辑，但 Python 语法错误会当场拒绝；保存后按整目录重新做一次契约校验。",
    onSave: function (text) {
      return api("scripts/file", { set_id: setId, version: version, filename: filename,
        content: text, create: true, operator: operator() });
    },
    after: async function (r) {
      var de = r.dir_errors || [];
      toast(de.length ? "warn" : "ok", "已保存 " + filename,
        de.length ? "整目录校验仍有 " + de.length + " 项问题" : "契约校验通过");
      await loadConfig(true);
      openScriptSet(setId, version);
    }
  });
}

function newScriptSetModal() {
  var body = '<div class="form-grid">' +
    '<div class="field"><label>脚本集 ID</label><input class="input" id="ns-set" placeholder="mcu-v3"></div>' +
    '<div class="field"><label>版本</label><input class="input" id="ns-ver" value="1.0.0"></div>' +
    '<div class="field full"><label>script.yaml（可选，先留空则稍后填）</label>' +
    '<textarea class="textarea" id="ns-meta" rows="5" placeholder="script_set_id: mcu-v3&#10;script_version: 1.0.0&#10;script_hash: &quot;sha256:&quot;&#10;files: []"></textarea>' +
    "</div></div>" +
    '<p class="faint" style="font-size:11.5px;margin-top:6px">' +
    "不会预建七个空入口：空文件会让「校验通过」失去意义。建完后逐个填入口，缺哪个会如实列出。</p>";
  openModal({
    title: "新建脚本集", body: body,
    foot: '<button class="btn" data-close="1">取消</button>' +
      '<button class="btn btn-primary" id="ns-go">创建</button>',
    onOpen: function () { $("modal-foot").querySelector("[data-close]").addEventListener("click", closeModal); }
  });
  $("ns-go").addEventListener("click", async function () {
    try {
      var r = await api("scripts/create", {
        set_id: $("ns-set").value.trim(), version: $("ns-ver").value.trim(),
        meta: $("ns-meta").value, operator: operator()
      });
      closeModal();
      toast("ok", "已创建", r.dir + " · 缺 " + r.missing.length + " 个入口");
      await loadConfig(true);
      openScriptSet(r.set_id, r.version);
    } catch (e) { toast("err", "创建失败", e.message); }
  });
}

function uploadScriptSetModal() {
  var body = '<div class="form-grid">' +
    '<div class="field full"><label>zip 文件</label>' +
    '<input class="input" type="file" id="us-file" accept=".zip"></div>' +
    '<div class="field"><label>脚本集 ID</label><input class="input" id="us-set" placeholder="mcu-v3"></div>' +
    '<div class="field"><label>版本</label><input class="input" id="us-ver" value="1.0.0"></div>' +
    '<div class="field full"><label class="hint" style="display:flex;gap:6px;align-items:center">' +
    '<input type="checkbox" id="us-ow"> 覆盖已存在的同名文件</label></div></div>' +
    '<p class="faint" style="font-size:11.5px;margin-top:6px">' +
    "只取 zip 内文件的<b>文件名</b>，不按内部目录落盘（因此不存在路径穿越）；" +
    "只接受七个入口、script.yaml、simulation.yaml 与 .py/.sh 辅助模块，" +
    "其余文件跳过并如实列出。</p>";
  openModal({
    title: "上传脚本集", body: body, wide: true,
    foot: '<button class="btn" data-close="1">取消</button>' +
      '<button class="btn btn-primary" id="us-go">上传导入</button>',
    onOpen: function () {
      $("modal-foot").querySelector("[data-close]").addEventListener("click", closeModal);
      $("us-file").addEventListener("change", function () {
        var f = $("us-file").files[0];
        if (f && !$("us-set").value) {
          $("us-set").value = (f.name.replace(/\.zip$/i, "").replace(/[^A-Za-z0-9._-]/g, "-"));
        }
      });
    }
  });
  $("us-go").addEventListener("click", async function () {
    var file = $("us-file").files[0];
    if (!file) { toast("err", "缺少文件", "请选择 zip 文件"); return; }
    var btn = $("us-go");
    btn.disabled = true;
    try {
      var r = await api("scripts/upload", {
        set_id: $("us-set").value.trim(), version: $("us-ver").value.trim(),
        zip: b64Of(await file.arrayBuffer()), overwrite: $("us-ow").checked,
        operator: operator()
      });
      closeModal();
      toast("ok", "已导入 " + r.written.length + " 个文件",
        (r.skipped.length ? "跳过 " + r.skipped.join(", ") + " · " : "") +
        (r.missing.length ? "仍缺 " + r.missing.length + " 个入口" : "七入口齐全"));
      if (r.rejected.length) toast("warn", "部分文件被拒", r.rejected.join("; "), 9000);
      await loadConfig(true);
      openScriptSet(r.set_id, r.version);
    } catch (e) {
      toast("err", "导入失败", e.message);
      btn.disabled = false;
    }
  });
}

/* ---------- 版本档上传 ---------- */
function uploadVersionModal() {
  var body = '<div class="form-grid">' +
    '<div class="field full"><label>manifest JSON 文件</label>' +
    '<input class="input" type="file" id="uv-file" accept=".json,application/json"></div>' +
    '<div class="field"><label>保存文件名</label>' +
    '<input class="input" id="uv-name" placeholder="vendor.package-x-2.1.0.json"></div>' +
    '<div class="field"><label class="hint" style="display:flex;gap:6px;align-items:center">' +
    '<input type="checkbox" id="uv-pub" checked> 保存后立即发布到版本库</label></div></div>' +
    '<div id="uv-msg" class="code-block" style="margin-top:10px;display:none;white-space:pre-wrap"></div>' +
    '<p class="faint" style="font-size:11.5px;margin-top:6px">' +
    "写入前按类型模板校验（工件格式、哈希、兼容性、依赖）；" +
    "不勾选发布则只落盘，之后可在版本档页发布。</p>";
  openModal({
    title: "上传版本档", body: body, wide: true,
    foot: '<button class="btn" data-close="1">取消</button>' +
      '<button class="btn btn-primary" id="uv-go">上传</button>',
    onOpen: function () {
      $("modal-foot").querySelector("[data-close]").addEventListener("click", closeModal);
      $("uv-file").addEventListener("change", function () {
        var f = $("uv-file").files[0];
        if (f) $("uv-name").value = f.name;
      });
    }
  });
  $("uv-go").addEventListener("click", async function () {
    var file = $("uv-file").files[0];
    var msg = $("uv-msg");
    var fail = function (t) { msg.style.display = "block"; msg.textContent = t; };
    if (!file) { fail("请选择 manifest JSON 文件"); return; }
    var name = $("uv-name").value.trim();
    if (!/\.json$/.test(name)) { fail("保存文件名必须以 .json 结尾"); return; }
    var btn = $("uv-go");
    btn.disabled = true;
    try {
      var text = await file.text();
      JSON.parse(text);
    } catch (e) {
      btn.disabled = false;
      fail("不是合法 JSON：" + e.message);
      return;
    }
    try {
      var r = await api("versions/upload", {
        filename: name, content: await file.text(),
        publish: $("uv-pub").checked, operator: operator()
      });
      closeModal();
      toast("ok", r.published ? "已上传并发布" : "已保存（未发布）",
        r.path + (r.published ? " · " + r.published : ""));
      (r.warnings || []).forEach(function (w) { toast("warn", "提示", w, 9000); });
      await refresh({ silent: true });
      loadConfig(true);
    } catch (e) {
      btn.disabled = false;
      fail("拒绝写入：" + e.message);
    }
  });
}

/* ---------- 运行监控 ---------- */
function renderOps() {
  var o = S.ops || {};
  var locks = o.locks || {};
  var leases = o.leases || [];
  var disp = o.dispatchable || {};
  var kids = o.child_views || {};
  var h = '<div class="kpi-grid">' +
    kpi("实例锁",
        Object.keys(locks).filter(function (k) { return locks[k]; }).length,
        "在途切换单占用；锁住时不能改配置", "shield", "") +
    kpi("活动租约", leases.length, "执行器领走还没干完的任务", "clock", leases.length ? "warn" : "") +
    kpi("可调度任务", Object.keys(disp).reduce(function (n, k) { return n + disp[k].length; }, 0),
        "已批准、轮到波次、并发没满", "zap", "accent") +
    // 这三格都是数字，前三个 KPI 也是数字；级联视图是状态词，必须用 text 变体，
    // 否则英文 UNKNOWN 会以 27px 数字字号铺满卡片，是整行里唯一一个非数字、
    // 也是唯一一个英文形状的格子，视觉上特别突兀。
    kpi("级联视图", statusLabel(o.view_status),
        Object.keys(kids).length ? Object.keys(kids).length + " 个子节点在上报"
          : "还没有下级上报，单机部署时正常", "server", "text") +
    "</div>";
  h += renderCascadeProbe();
  h += '<div class="grid-2"><div class="card"><div class="card-head"><h2>实例锁</h2>' +
    '<div class="card-actions"><button class="btn btn-sm" data-action="tick"' + (writable() ? "" : " disabled") +
    ">超时扫描</button><button class=\"btn btn-sm\" data-action=\"cascade\"" + (writable() && S.meta.level > 1 ? "" : " disabled") +
    ">级联上报</button></div></div><div class=\"card-body tight\">";
  var lockRows = Object.keys(locks);
  if (!lockRows.length) {
    h += '<div class="table-empty">无实例</div>';
  } else {
    h += '<div class="table-wrap"><table><thead><tr><th>实例</th><th>锁定切换单</th><th>状态</th></tr></thead><tbody>';
    lockRows.forEach(function (k) {
      h += "<tr><td>" + esc(k) + "</td><td>" + (locks[k] ? '<span class="mono">' + esc(locks[k]) + "</span>" : "—") +
        "</td><td>" + (locks[k] ? badge("RUNNING", "锁定") : badge("SUCCESS", "空闲")) + "</td></tr>";
    });
    h += "</tbody></table></div>";
  }
  h += "</div></div>";

  h += '<div class="card"><div class="card-head"><h2>任务租约</h2>' +
    '<span class="sub" title="执行器领取任务后独占它；到期没续期，别的执行器就可以接手">' +
    "SQLite CAS 租约 · 到期未续则允许他人接手</span></div>" +
    '<div class="card-body tight">';
  if (!leases.length) {
    h += '<div class="table-empty">无活动租约' +
      (writable() ? "。有任务积压时会在这里出现。" : "。") + "</div>";
  } else {
    h += '<div class="table-wrap"><table><thead><tr><th>任务</th><th>持有者</th><th>到期</th>' +
      '<th class="num" title="还剩多久这个执行器独占该任务">剩余</th></tr></thead><tbody>';
    leases.forEach(function (x) {
      // 原来只写 "0s"：0 秒到底是"刚好到期"还是"早该被接手了"，看不出来。
      // 租约过期意味着任务卡在这里，必须明说并标红 —— 这是"卡住"的最常见原因。
      var raw = (x.until || 0) - Date.now() / 1000;
      var left = Math.max(0, Math.round(raw));
      var expired = x.until && raw <= 0;
      h += '<tr><td><span class="mono" title="' + esc(x.task_id) + '">' + esc(shortId(x.task_id)) + "</span></td><td>" +
        esc(x.owner || "—") +
        '</td><td class="nowrap">' + esc(x.until ? fmtTime(new Date(x.until * 1000).toISOString()) : "—") +
        '</td><td class="num">' + (expired
          ? '<span class="badge err" title="租约已过期，任务可被其它执行器接手；如果一直没人接手，说明执行器没在跑">已过期</span>'
          : left + " 秒") + "</td></tr>";
    });
    h += "</tbody></table></div>";
  }
  h += "</div></div></div>";

  h += '<div class="grid-2"><div class="card"><div class="card-head"><h2>可调度任务</h2>' +
    '<span class="sub">审批通过 + 当前波次 + 并发限制</span></div><div class="card-body tight">';
  var dkeys = Object.keys(disp);
  if (!dkeys.length) {
    h += '<div class="table-empty">当前没有可调度任务' +
      '<div class="faint" style="margin-top:4px">任务要满足三个条件才会出现在这里：切换单已批准、轮到它所在的波次、并发没占满。</div></div>';
  } else {
    // 「可调度」原来是个裸数字 2，没有单位；「任务」列把 4 个 26 字符的任务 ID
    // 挤成两行，而这一行的「切换单」列已经显示过 RUN-... 前缀 —— 重复的部分占了
    // 大部分宽度。这里只留任务 ID 的末段（T1 / T2），完整 ID 进 title。
    h += '<div class="table-wrap"><table><thead><tr><th>切换单</th><th>实例</th>' +
      '<th class="num" title="这个切换单此刻能派给执行器的任务个数">待派任务</th>' +
      "<th>任务</th></tr></thead><tbody>";
    dkeys.forEach(function (k) {
      var run = S.runs.filter(function (r) { return r.run_id === k; })[0] || {};
      var seg = function (t) {
        var s = String(t || "");
        var i = s.lastIndexOf("-");
        return i > 0 ? s.slice(i + 1) : s;
      };
      h += '<tr><td><a href="#/runs" data-open-run="' + esc(k) + '" class="mono">' + esc(shortId(k)) + "</a></td><td>" +
        esc(run.instance_id || "—") + '</td><td class="num">' + disp[k].length + " 个</td><td>" +
        '<span class="mono" title="' + esc(disp[k].join("\n")) + '">' +
        esc(disp[k].slice(0, 6).map(seg).join(", ")) +
        (disp[k].length > 6 ? " 等 " + disp[k].length + " 个" : "") + "</span></td></tr>";
    });
    h += "</tbody></table></div>";
  }
  h += "</div></div>";

  var ws = o.workspace;
  if (ws) {
    var free = (ws.free_bytes / 1073741824).toFixed(1);
    h += '<div class="card"><div class="card-head"><h2>节点工作空间</h2>' +
      '<span class="sub">磁盘可用 ' + free + ' GB · 待同步快照 ' + ws.pending + '</span></div>' +
      '<div class="card-body"><div class="mono">' + esc(ws.home) + '</div><p>' +
      esc(ws.parent ? ws.parent + " → " + ws.node : ws.node) + ' · L' + ws.level +
      ' · ' + esc(executionSummary(S.caps || {}).executor) +
      '</p><p>守护循环 · ' + esc(executionSummary(S.caps || {}).daemon) + '</p><div class="chip-row">';
    (ws.children || []).forEach(function (child) {
      var health = {MISSING:"未上报", ONLINE:"在线", STALE:"过期"};
      h += '<span class="chip">' + esc(child.id) + (child.required ? ' · 必选' : ' · 可选') +
        ' · ' + esc(health[child.health]) + '</span>';
    });
    h += '</div></div></div>';
    h += '<div class="card"><div class="card-head"><h2>跨节点升级任务</h2></div><div class="card-body">';
    if (writable()) {
      h += '<div class="flow-actions"><label>任务组<input class="input" id="cp-group" placeholder="任务组 ID"></label>' +
        '<label>下级路径<input class="input" list="cp-routes" id="cp-route" placeholder="line/edge"></label><datalist id="cp-routes"></datalist>' +
        '<label>实例<input class="input" id="cp-inst" list="cp-instances" placeholder="实例 ID"></label><datalist id="cp-instances"></datalist>' +
        '<label>已发布版本<input class="input" id="cp-ver" list="cp-versions" placeholder="选择版本"></label><datalist id="cp-versions"></datalist>' +
        '<button class="btn btn-primary" data-action="campaign">发起远程预检</button></div><p id="cp-scope" class="sub"></p>';
    }
    if (ws.unmatched_count) {
      h += '<details class="fleet-branch"><summary>未匹配回执 ' + ws.unmatched_count +
        ' 条 · 最近 20 条，按请求编号到下级核实</summary>';
      ws.unmatched.forEach(function (r) {
        h += '<div class="node-resource">' + esc(r.child + " · " + r.id + " · " + r.reason) +
          '<div class="sub">' + esc([fmtTime(r.observed * 1000), campaignLabel(r, new Set()),
          r.run_id, r.message].filter(Boolean).join(" · ")) + '</div></div>';
      });
      h += '</details>';
    }
    if ((ws.campaigns || []).length) {
      h += '<div class="table-wrap"><table><thead><tr><th>任务组</th><th>路径</th><th>实例 / 版本</th><th>状态</th><th>切换单 / 原因</th></tr></thead><tbody>';
      var applied = new Set(ws.campaigns.map(function (x) {return x.check;}));
      ws.campaigns.forEach(function (x) {
        var preview = x.check === "preview", expired = x.expires <= Date.now()/1000;
        var action = preview && x.plan && !x.source && !applied.has(x.id) && !expired && writable() ?
          '<button class="btn btn-primary btn-sm" data-action="remote-confirm" data-id="' + esc(x.id) + '">核对并下发</button>' : "";
        var label = campaignLabel(x, applied);
        var detail = x.recovering ? "仅查询原回执，未重新下发 · " + x.id : x.message || x.run_id || "—";
        h += '<tr><td>' + esc(x.group) + '</td><td>' + esc([ws.node].concat(x.route).join(' → ')) +
          '</td><td>' + esc(x.instance + ' / ' + x.version) + '</td><td>' +
          (x.recovering || preview || x.status === "QUEUED" ? esc(label) : badge(x.status, label)) + '</td><td>' +
          (x.plan ? '<div class="plan-line">' + esc(planText(x.plan)) + '</div>' + action : esc(detail)) + '</td></tr>';
      });
      h += '</tbody></table></div>';
    } else h += '<div class="table-empty">暂无跨节点升级请求</div>';
    h += '</div></div>';
  }

  var rollup = o.cascade || {}, counts = rollup.counts || {}, examples = rollup.issues || [];
  h += '<div class="card"><div class="card-head"><h2>级联汇总</h2>' + badge(rollup.status || "UNKNOWN") +
    '</div><div class="card-body"><p>按实例取最近一次切换单，含下级最后上报的任务。成功 ' +
    (counts.success || 0) + ' · 在途 ' + (counts.running || 0) + ' · 失败 ' + (counts.failed || 0) +
    ' · 拒绝 ' + (counts.rejected || 0) + ' · 取消 ' + (counts.cancelled || 0) + '</p>';
  if (examples.length) {
    h += '<p class="sub">共 ' + rollup.issue_count + ' 条异常，显示 ' + examples.length +
      ' 条。心跳过期时，任务计数保留最后一次上报值。</p>' +
      '<div class="chip-row">' + Object.keys(rollup.reasons || {}).map(function (key) {
        return '<span class="chip">' + esc(key) + " × " + esc(rollup.reasons[key]) + '</span>';
      }).join("") + (rollup.other_reasons ? '<span class="chip">其他 × ' + rollup.other_reasons + '</span>' : "") + '</div>' +
      '<div class="table-wrap"><table><thead><tr><th>节点路径</th><th>设备 / 步骤</th><th>原因</th><th>来源任务</th></tr></thead><tbody>';
    examples.forEach(function (item) {
      h += '<tr><td>' + esc(item.path.join(" → ")) + '</td><td>' +
        esc([item.device_id, item.stage].filter(Boolean).join(" / ") || "—") + '</td><td>' +
        esc(item.code) + '<div class="sub">' + esc(item.message) + '</div></td><td>' +
        esc(item.task_id || item.run_id || "—") + '</td></tr>';
    });
    h += '</tbody></table></div>';
  }
  h += '</div></div>';
  h += '<div class="card"><div class="card-head"><h2>子节点视图</h2>' +
    '<span class="sub" title="本节点合并本地任务与各直属子节点的最新报告。' +
    '心跳超过设置里的判死阈值就不再更新，标为「过期」">' +
    "下级节点上报 · 心跳过期会标为「过期」</span></div>" +
    '<div class="card-body tight">';
  var nkeys = Object.keys(kids);
  if (!nkeys.length) {
    // 「暂无子节点上报」对单机部署是**正常状态**，不是故障 ——
    // 不说明的话，现场会一直在找"为什么是空的"。
    h += '<div class="table-empty">还没有下级节点上报' +
      '<div class="faint" style="margin-top:4px">单机部署时这里是空的，属正常。' +
      "只有多机级联部署（下级运行 ota serve --cascade 并配置上报目标）才会有数据。</div></div>";
  } else {
    h += '<div class="table-wrap"><table><thead><tr><th>节点</th><th>级别</th><th>状态</th><th>最后上报</th><th>心跳</th></tr></thead><tbody>';
    nkeys.forEach(function (n) {
      var m = kids[n] || {};
      h += "<tr><td>" + esc(n) + "</td><td>L" + esc(m.level == null ? "—" : m.level) + "</td><td>" +
        badge(m.status || "UNKNOWN") + '</td><td class="nowrap">' +
        (m.last_seen ? esc(fmtTime(new Date(m.last_seen * 1000).toISOString())) : "—") + "</td><td>" +
        (m.missing ? badge("FAILED", "未上报") : m.stale ? badge("FAILED", "过期") : badge("SUCCESS", "正常")) + "</td></tr>";
    });
    h += "</tbody></table></div>";
  }
  h += "</div></div></div>";
  $("v-ops").innerHTML = h;
  bindCascadeProbe();
  if ($("cp-route")) campaignChoices();
}

/* ---------- 系统能力 ---------- */
function renderSystem() {
  var c = S.caps || {};
  var codes = c.error_codes || [];
  var sev = S.filters.codeSev || "all";
  var h = '<div class="kpi-grid">' +
    kpi("错误码", codes.length, "稳定编码目录", "alert", "") +
    kpi("插件", (c.plugins || []).length, "已注册扩展", "cpu", "") +
    kpi("传输", c.transport || "—", "默认单机进程内", "server", "") +
    kpi("审计链", c.audit_chain ? "有效" : "异常", chainsDesc(), "audit", c.audit_chain ? "ok" : "danger") +
    "</div>";
  h += '<div class="card"><div class="card-head"><h2>能力状态</h2></div><div class="card-body"><dl class="kv-grid">' +
    "<dt>执行器</dt><dd>" + esc(executionSummary(c).executor) + "</dd>" +
    "<dt>守护循环</dt><dd>" + esc(executionSummary(c).daemon) + "</dd>" +
    "<dt>插件</dt><dd>" + esc((c.plugins || []).join(", ") || "无") + "</dd>" +
    "<dt>传输</dt><dd>" + esc(c.transport || "—") + "</dd>" +
    "<dt>通知</dt><dd>" + esc(c.notifier || "—") + "</dd>" +
    "<dt>审计导出</dt><dd><button class=\"btn btn-sm\" data-action=\"export-audit\">导出批次 JSON</button></dd>" +
    "</dl></div></div>";
  var meta = S.meta || {};
  var identity = meta.identity || {};
  var identityText = Object.keys(identity).sort().map(function (key) {
    return '<span class="mono">' + esc(key) + ' = ' + esc(String(identity[key])) + '</span>';
  }).join(' · ') || '未配置';
  var streamNames = {disabled: '已关闭', upstream: '仅向上汇报',
    downstream: '仅接收下级', bidirectional: '双向'};
  var streamMode = streamNames[meta.stream_mode] || meta.stream_mode || '未配置';
  h += '<div class="card"><div class="card-head"><h2>运行节点身份</h2>' +
    '<span class="sub">来自当前工作空间配置</span></div><div class="card-body"><dl class="kv-grid">' +
    '<dt>节点</dt><dd>' + esc(meta.node || '—') + ' · L' + esc(String(meta.level || '—')) + '</dd>' +
    '<dt>级联方向</dt><dd>' + esc(streamMode) + '</dd>' +
    '<dt>识别属性</dt><dd>' + identityText + '</dd>' +
    '</dl></div></div>';
  h += '<div class="card"><div class="card-head"><h2>错误码目录</h2><span class="sub">按严重级别分类</span></div>' +
    '<div class="card-body"><div class="toolbar">' +
    '<input class="input sm" id="code-search" placeholder="搜索错误码 / 说明" value="' + esc(S.filters.code) + '" style="width:240px">' +
    '<div class="chip-row">' + codeChip("all", "全部") + codeChip("INFO", "INFO") +
    codeChip("WARN", "WARN") + codeChip("CRITICAL", "CRITICAL") + "</div></div>" +
    '<div id="code-rows"></div></div></div>';
  $("v-system").innerHTML = h;
  var box = $("code-search");
  box.addEventListener("input", function () { S.filters.code = box.value; renderCodeRows(); });
  renderCodeRows();
}
function chainsDesc() {
  var a = S.auditRecent || S.audit || {};
  // 这里给的是"最近 N 条"的条数，不是总数；总数用 overview.audit_events。
  // 早先它其实等于活动段条数，轮转后看着像审计丢了数据。
  var total = (S.overview && S.overview.audit_events) || a.total_all || a.total || 0;
  var shown = a.events ? a.events.length : 0;
  return "共 " + total + " 条 · 本次显示最近 " + shown + " 条";
}
function codeChip(key, label) {
  return '<button class="chip ' + ((S.filters.codeSev || "all") === key ? "on" : "") +
    '" data-action="code-filter" data-key="' + key + '">' + label + "</button>";
}
function renderCodeRows() {
  var box = $("code-rows");
  if (!box) return;
  var codes = ((S.caps || {}).error_codes) || [];
  var q = (S.filters.code || "").toLowerCase();
  var sev = S.filters.codeSev || "all";
  var list = codes.filter(function (e) {
    if (sev !== "all" && e.severity !== sev) return false;
    return !q || (e.code + " " + e.description).toLowerCase().indexOf(q) >= 0;
  });
  if (!list.length) {
    box.innerHTML = emptyState("没有匹配的错误码", "调整筛选条件。");
    return;
  }
  var h = '<div class="table-wrap"><table><thead><tr><th>错误码</th><th>级别</th><th>可重试</th><th>说明</th></tr></thead><tbody>';
  list.forEach(function (e) {
    h += '<tr><td><span class="mono">' + esc(e.code) + "</span></td><td>" + badge(e.severity) +
      "</td><td>" + (e.retryable ? "是" : "否") + "</td><td>" + esc(e.description) + "</td></tr>";
  });
  box.innerHTML = h + "</tbody></table></div>";
}

/* ---------- 迁移包 ---------- */
function renderBundle() {
  var opts = S.instances.map(function (i) {
    return '<option value="' + esc(i.instance_id) + '">' + esc(i.instance_id) + "</option>";
  }).join("");
  // 包名原来是**手打**的输入框，placeholder 写着"状态目录 bundles/ 下的文件名"——
  // 等于要求用户先记住磁盘上有哪些包。后端本来就有 bundle/list，改成下拉 + 大小。
  var packs = (S.bundles || []).map(function (x) {
    return '<option value="' + esc(x.name) + '">' + esc(x.name) +
      "（" + Math.max(1, Math.round((x.size || 0) / 1024)) + " KB）</option>";
  }).join("");
  var h = '<div class="grid-2"><div class="card"><div class="card-head"><h2>创建迁移包</h2>' +
    '<span class="sub">打包定义，不打包现场事实</span></div><div class="card-body">' +
    '<div class="field"><label>实例</label><select class="select" id="b-inst">' +
    (opts || '<option value="">无实例</option>') + "</select>" +
    '<div class="hint">按当前实例选择类型模板、程序集和对应版本集的清单</div></div>' +
    '<div class="field"><label>输出包名</label>' +
    '<input class="input" id="b-out" placeholder="留空则用 &lt;实例&gt;.tar.gz">' +
    '<div class="hint">固定落在状态目录 bundles/ 下；同名会覆盖</div></div>' +
    '<div class="field"><label>脚本根目录</label><input class="input" id="b-scripts" placeholder="留空使用配置目录下的 scripts">' +
    '<div class="hint">按脚本集 ID 和版本查找。已指定实例程序目录时优先使用它</div></div>' +
    '<div class="field"><label class="check"><input type="checkbox" id="b-arc"> ' +
    "携带本地升级文件<span class=\"faint\">（版本清单始终包含，缺失文件会提示）</span></label>" +
    '<label class="check" style="margin-top:4px"><input type="checkbox" id="b-mem"> ' +
    "保留成员快照<span class=\"faint\">（带过去但标记为待核对，导入后要自己确认设备清单）</span></label></div>" +
    '<button class="btn btn-primary" data-action="bundle-create"' + (writable() ? "" : " disabled") + ">" +
    icon("package") + "创建包</button></div></div>" +
    '<div class="card"><div class="card-head"><h2>检查 / 导入</h2>' +
    '<span class="sub">逐文件 SHA-256 校验，篡改即拒绝</span></div><div class="card-body">' +
    '<div class="field"><label>要处理的包</label>' +
    (packs
      ? '<select class="select" id="b-path">' + packs + "</select>"
      : '<input class="input" id="b-path" placeholder="还没有已创建的包，先在左边创建一个">') +
    '<div class="hint">' + (packs ? "共 " + (S.bundles || []).length + " 个包" :
      "bundle/list 为空：创建之后这里会自动出现") + "</div></div>" +
    '<div class="row" style="display:flex;gap:8px;flex-wrap:wrap">' +
    '<button class="btn" data-action="bundle-inspect">查看内容</button>' +
    '<button class="btn" data-action="bundle-verify">校验完整性</button>' +
    '<button class="btn" data-action="bundle-preview"' + (writable() ? "" : " disabled") + '>导入预检</button>' +
    '<button class="btn btn-primary" data-action="bundle-import"' + (writable() ? "" : " disabled") + '>导入</button></div>' +
    '<div class="field"><label>目标现场清单（可选，选择 JSON 文件）</label><input id="b-targets" type="file" accept=".json,application/json">' +
    '<div class="hint">使用文件中的 targets 数组替换包内设备。留空时沿用包内清单。</div></div>' +
    '<p class="faint" style="font-size:11.5px;margin-top:10px">' +
    "「查看内容」只读清单，不改任何东西；「校验完整性」会逐文件比对哈希，" +
    "「导入预检」检查设备、程序与版本冲突。点击「导入」并确认后才写入，" +
    "且只落地该实例用到的类型模板与版本档。</p>" +
    '<div id="b-result" style="margin-top:14px"></div></div></div></div>' +
    '<div class="card"><div class="card-head"><h2>迁移边界</h2>' +
    '<span class="sub">哪些东西过去了、哪些必须重新做</span></div><div class="card-body"><dl class="kv-grid">' +
    "<dt>包含</dt><dd>实例定义、类型模板、规则、所选程序集、版本清单、可选升级文件</dd>" +
    "<dt>不包含</dt><dd>切换单、实例锁、任务租约、审计链、设备实时状态 —— " +
    "这些都是现场事实，搬到别的机器上没有意义</dd>" +
    "<dt>导入后</dt><dd>需重新对齐成员与目标版本；审计从新节点本地重新累积，" +
    "两边的审计链不会接上</dd>" +
    "</dl></div></div>";
  $("v-bundle").innerHTML = h;
  if (S.bundleResult) $("b-result").innerHTML = S.bundleResult;
}
function renderBundleResult(html) {
  S.bundleResult = html;
  var box = $("b-result");
  if (box) box.innerHTML = html;
}
async function bundleCreate() {
  try {
    var inst = $("b-inst").value;
    var out = $("b-out").value.trim() || (inst + ".tar.gz");
    if (!inst) throw new Error("请选择实例");
    var r = await api("bundle/create", {
      instance_id: inst, output: out,
      scripts_root: $("b-scripts").value.trim(), with_archives: $("b-arc").checked,
      with_members: $("b-mem").checked, operator: operator()
    });
    // 刚创建的包要能立刻被选中：包名控件可能是下拉（有历史包时），
    // 直接 .value = out 会因为选项不存在而被浏览器忽略，下面三个按钮就都点了没反应。
    var pick = $("b-path");
    if (pick && pick.tagName === "SELECT") {
      var has = Array.prototype.some.call(pick.options, function (o) { return o.value === out; });
      if (!has) pick.add(new Option(out + "（刚创建）", out));
    }
    if (pick) pick.value = out;
    toast("ok", "迁移包已创建", r.files + " 个文件 · " + shortHash(r.bundle_hash));
    renderBundleResult('<dl class="kv-grid">' +
      "<dt>实例</dt><dd>" + esc(r.instance_id) + "</dd>" +
      "<dt>文件数</dt><dd>" + esc(r.files) + "</dd>" +
      "<dt>版本档 / 制品</dt><dd>" + r.versions.length + " / " + r.artifacts.length + "</dd>" +
      (r.has_program ? "" : "<dt>注意</dt><dd>包内无程序，请核对脚本目录</dd>") +
      (r.missing_artifacts.length ? "<dt>未随包提供</dt><dd>" + esc(r.missing_artifacts.join("、")) + "</dd>" : "") +
      "<dt>包哈希</dt><dd><span class=\"hash\">" + esc(r.bundle_hash) + "</span></dd>" +
      "<dt>包名</dt><dd><span class=\"mono\">" + esc(out) + "</span></dd></dl>");
  } catch (e) { toast("err", "创建失败", e.message); }
}
async function bundleInspect(verify) {
  try {
    var p = $("b-path").value.trim();
    if (!p) throw new Error("请填写包名");
    var r = await api("bundle/inspect?path=" + encodeURIComponent(p) + (verify ? "&verify=1" : ""));
    var m = r.manifest || {};
    var h = '<dl class="kv-grid">' +
      "<dt>实例</dt><dd>" + esc(r.instance_id) + "</dd>" +
      "<dt>包版本</dt><dd>" + esc(r.bundle_version) + "</dd>" +
      "<dt>文件数</dt><dd>" + esc(r.files) + "</dd>" +
      "<dt>校验</dt><dd>" + (r.valid ? badge("SUCCESS", "通过") : badge("FAILED", "失败")) + "</dd>" +
      (m.versions ? "<dt>版本清单</dt><dd>" + esc(m.versions.join("、") || "未提供") + "</dd>" : "") +
      (m.artifacts ? "<dt>升级文件</dt><dd>" + m.artifacts.length + " 个</dd>" : "") +
      (m.missing_artifacts && m.missing_artifacts.length ? "<dt>未随包提供</dt><dd>" +
        esc(m.missing_artifacts.join("、")) + "</dd>" : "") +
      (m.has_program === false ? "<dt>注意</dt><dd>包内无程序</dd>" : "") +
      (m.created_at ? "<dt>创建时间</dt><dd>" + esc(fmtTime(m.created_at)) + "</dd>" : "") +
      (m.script_set_id ? "<dt>脚本集</dt><dd>" + esc(m.script_set_id) + " v" + esc(m.script_version || "") + "</dd>" : "") +
      "</dl>";
    if ((r.problems || []).length) {
      h += '<div class="code-block" style="margin-top:10px">' +
        esc(r.problems.slice(0, 20).map(function (x) { return x.path + ": " + x.reason; }).join("\n")) + "</div>";
    }
    renderBundleResult(h);
    toast(verify ? (r.valid ? "ok" : "err") : "info", verify ? (r.valid ? "校验通过" : "校验失败") : "已读取包信息",
      r.files + " 个文件");
  } catch (e) { toast("err", "读取失败", e.message); }
}
async function sendCampaign() {
  var req = {group:$("cp-group").value.trim(), route:$("cp-route").value.trim().split("/"),
    instance:$("cp-inst").value.trim(), version:$("cp-ver").value.trim()};
  if (!req.group || !req.instance || !req.version || req.route.some(function (p) {return !p;})) {
    toast("err", "请填写任务组、下级路径、实例和目标版本"); return;
  }
  var button = document.querySelector('[data-action="campaign"]');
  if (button.disabled) return;
  button.disabled = true;
  try {
    var result = await api("campaign/preview", req);
    if (result.status === "REJECTED") throw new Error(result.message);
    toast("ok", "已请求远程预检", "收到回执后可在任务表确认升级。");
    ["cp-group","cp-route","cp-inst","cp-ver"].forEach(function (id) {$(id).value = "";});
    await refresh({silent:true});
    var polls = 0;
    async function poll() {
      if (S.view !== "ops" || ++polls > 40) return;
      try {
        var rows = await api("campaign?group=" + encodeURIComponent(req.group));
        var found = rows.find(function (x) { return x.id === result.id; });
        if (found && found.done) {
          if (!modalOpen() && !$("cp-group").value && !$("cp-route").value) await refresh({silent:true});
          if (found.status === "READY") toast("ok","预检已返回","请核对范围后确认升级");
          else toast("err","预检失败",found.message);
          return;
        }
        setTimeout(poll,1500);
      } catch (e) {toast("err","获取预检回执失败",e.message);}
    }
    setTimeout(poll,1200);
  } catch (e) {toast("err","预检提交失败",e.message);}
  finally {button.disabled = false;}
}
function planText(p) {
  return "共 " + p.total + " 台 · 在线 " + p.online + " · 许可未知 " + p.unknown +
    " · 禁止 " + p.denied + " · 并发 " + (p.concurrency || "不限") + " · " + p.waves +
    " 个波次 · 首批 " + p.first + " 台 · " + (p.approval ? "需审批" : "免审批");
}
async function confirmRemote(id) {
  var row = S.ops.workspace.campaigns.find(function (x) {return x.id === id;});
  if (!row || !row.plan) return;
  if (!await confirmAction({title:"确认远程升级",ok:"确认下发",
      text:row.route.join(" → ") + " · " + row.instance + " → " + row.version,
      detail:planText(row.plan) + "。全部目标均会建单。设备状态只供核对，执行节点将复核范围，现场预检由业务程序负责。"})) return;
  try {
    var result = await api("campaign/confirm",{id:id});
    if (result.status === "REJECTED") throw new Error(result.message);
    toast("ok","已登记升级请求",result.id);
    await refresh({silent:true});
  } catch (e) {toast("err","下发失败",e.message);}
}
async function bundleImport(preview) {
  var p = $("b-path").value.trim();
  if (!p) { toast("err", "导入失败", "请填写包名"); return; }
  try {
    var body = { path: p, operator: operator(), dry_run: true };
    var file = $("b-targets").files[0];
    if (file) {
      var data = JSON.parse((await file.text()).replace(/^\uFEFF/, ""));
      body.targets = Array.isArray(data) ? data : data.targets;
      if (!Array.isArray(body.targets)) throw new Error("请提供 targets 数组");
    }
    var plan = await api("bundle/import", body);
    var summary = "启用设备 " + plan.enabled_targets + " 台 · 版本档 " + plan.versions.length +
      " 个 · 升级文件 " + plan.artifacts.length + " 个 · 计划写入 " + plan.planned.length + " 项";
    renderBundleResult("<p>" + esc(summary) + "</p><p>" + esc(plan.note) + "</p>" +
      '<div class="code-block">' + esc(plan.planned.join("\n")) + "</div>");
    if (preview) return;
    if (!await confirmAction({title: "导入迁移包", ok: "导入", text: summary,
        detail: p + " · " + (file ? file.name : "使用包内清单") + " · 同名实例不会覆盖，仅导入配置与文件。"})) return;
    body.dry_run = false;
    var r = await api("bundle/import", body);
    S.plan = null;
    toast("ok", "已导入实例 " + r.instance_id,
      "配置 " + (r.landed || []).length + " 项 · 脚本 " + r.scripts_copied.length + " 个" +
      (r.needs_members ? " · 需补齐成员快照" : ""));
    renderBundleResult('<div class="code-block">' + esc(JSON.stringify(r, null, 2)) + "</div>");
    await refresh({ silent: true });
  } catch (e) { toast("err", "导入失败", e.message); }
}

/* ---------- 模拟控制台 ---------- */
function renderSimulation() {
  // 场景名带内部模块前缀（extended. / multi. / feature.），直接摆出来用户只看到
  // 一串英文。按前缀分组，每组一句人话；选项文字只用中文描述，英文名放 title。
  var groups = {};
  S.catalog.forEach(function (c) {
    var g = T.simLabel ? T.simLabel(c.name, c.description).group : "";
    (groups[g] = groups[g] || []).push(c);
  });
  var order = ["feature", "extended", "multi"];
  var gkeys = Object.keys(groups).sort(function (a, b) {
    var ia = order.indexOf(a), ib = order.indexOf(b);
    return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib);
  });
  var opts = gkeys.map(function (g) {
    var meta = (T.SIM_GROUP || {})[g] || { name: "其它", hint: "" };
    var items = groups[g].map(function (c) {
      return '<option value="' + esc(c.name) + '"' + (S.simScenario === c.name ? " selected" : "") +
        ' title="' + esc(c.name + "\n共 " + (c.assertions || 0) + " 项检查") + '">' +
        esc(c.description || c.name) + "</option>";
    }).join("");
    return '<optgroup label="' + esc(meta.name + (meta.hint ? " — " + meta.hint : "")) + '">' +
      items + "</optgroup>";
  }).join("");
  var h = '<div class="card"><div class="card-head"><h2>模拟场景</h2><span class="sub">' +
    S.catalog.length + ' 个确定性场景 · 虚拟时钟</span></div><div class="card-body">' +
    '<div class="row" style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">' +
    '<select class="select" id="sim-scene" style="min-width:340px">' +
    (opts || '<option value="">无可用场景</option>') + "</select>" +
    '<button class="btn btn-primary" data-action="sim-run">' + icon("play") + "运行场景</button>" +
    '<span class="faint" style="font-size:11.5px">在临时沙箱里跑，不碰真实数据与设备</span></div>' +
    '<div id="sim-result" style="margin-top:14px">' + (S.simResult ||
      '<p class="faint" style="font-size:12px">' +
      "选一个场景点「运行场景」：它会搭一套临时环境，把故障注入进去跑完整流程，" +
      "然后检查该发生的有没有发生。结果不通过说明策略或脚本有问题，不是模拟器坏了。</p>") +
    "</div></div></div>" +
    '<div class="card"><div class="card-head"><h2>运行历史</h2><span class="sub">本次会话</span></div><div class="card-body tight">';
  if (!S.simHistory.length) {
    h += '<div class="table-empty">还没有跑过场景' +
      '<div class="faint" style="margin-top:4px">改策略前先跑一遍相关场景，比在真机上试安全。运行记录只留在本次会话里。</div></div>';
  } else {
    h += '<div class="table-wrap"><table><thead><tr><th>场景</th><th class="num">耗时</th>' +
      '<th class="num" title="这个场景内置了多少项自动检查；通过就是预期的现象都发生了">检查项</th>' +
      "<th>时间</th></tr></thead><tbody>";
    S.simHistory.forEach(function (x) {
      var lb = T.simLabel ? T.simLabel(x.scenario, x.label).label : x.scenario;
      h += '<tr><td>' + esc(lb) + '<div class="sub mono">' + esc(x.scenario) + "</div></td>" +
        '<td class="num">' + esc(x.elapsed) + " 秒</td>" +
        '<td class="num">' + esc(x.assertions) + "</td><td>" + esc(fmtTime(x.at)) + "</td></tr>";
    });
    h += "</tbody></table></div>";
  }
  h += "</div></div>";
  $("v-simulation").innerHTML = h;
}
async function runSimulation() {
  var sel = $("sim-scene");
  if (!sel || !sel.value) { toast("err", "无可用场景", "请先确认模拟注册表"); return; }
  var name = sel.value;
  var meta = S.catalog.filter(function (c) { return c.name === name; })[0] || {};
  S.simScenario = name;
  var box = $("sim-result");
  box.innerHTML = '<p class="faint">正在运行「' + esc(meta.description || name) + "」…</p>";
  try {
    var r = await api("simulation/run", { scenario: name });
    S.simHistory.unshift({ scenario: r.scenario, label: r.description || meta.description,
                           elapsed: r.elapsed_sec, assertions: r.expected_assertions,
                           at: r.ran_at || new Date().toISOString() });
    S.simHistory = S.simHistory.slice(0, 12);
    // 结果卡的主数字别再放英文场景名：用户刚选的是「审批门禁」，
    // 跑完却看到一个 extended.approval，等于换了个名字问他同一个东西。
    S.simResult = '<div class="kpi-grid" style="margin-bottom:12px">' +
      kpi("模拟场景", r.description || r.scenario,
          r.scenario, "play", "accent", true) +
      kpi("耗时", r.elapsed_sec + " 秒", "虚拟时钟，不等待真实超时", "clock", "") +
      kpi("检查项", r.expected_assertions,
          "这个场景内置的自动检查数；全过说明预期的现象都发生了", "shield", "ok") + "</div>" +
      '<details><summary class="muted" style="cursor:pointer;font-size:12px">结构化结果（给排查用）</summary>' +
      '<pre class="code-block" style="margin-top:8px">' + esc(JSON.stringify(r.data, null, 2)) + "</pre></details>";
    box.innerHTML = S.simResult;
    toast("ok", "模拟完成", name + " · " + r.elapsed_sec + "s");
    renderSimulationHistoryOnly();
  } catch (e) {
    box.innerHTML = emptyState("模拟失败", e.message);
    toast("err", "模拟失败", e.message);
  }
}
function renderSimulationHistoryOnly() {
  var h = '<div class="card"><div class="card-head"><h2>运行历史</h2><span class="sub">本次会话</span></div>' +
    '<div class="card-body tight">';
  if (!S.simHistory.length) {
    h += '<div class="table-empty">还没有跑过场景' +
      '<div class="faint" style="margin-top:4px">改策略前先跑一遍相关场景，比在真机上试安全。运行记录只留在本次会话里。</div></div>';
  } else {
    h += '<div class="table-wrap"><table><thead><tr><th>场景</th><th class="num">耗时</th>' +
      '<th class="num" title="这个场景内置了多少项自动检查；通过就是预期的现象都发生了">检查项</th>' +
      "<th>时间</th></tr></thead><tbody>";
    S.simHistory.forEach(function (x) {
      var lb = T.simLabel ? T.simLabel(x.scenario, x.label).label : x.scenario;
      h += '<tr><td>' + esc(lb) + '<div class="sub mono">' + esc(x.scenario) + "</div></td>" +
        '<td class="num">' + esc(x.elapsed) + " 秒</td>" +
        '<td class="num">' + esc(x.assertions) + "</td><td>" + esc(fmtTime(x.at)) + "</td></tr>";
    });
    h += "</tbody></table></div>";
  }
  h += "</div></div>";
  var cards = document.querySelectorAll("#v-simulation > .card");
  if (cards.length > 1) cards[1].outerHTML = h;
}

/* ---------- 系统设置 ----------
   v2.12.6 之前这一页只有 Token 和操作者两个输入框，都只存在 sessionStorage 里：
   关掉浏览器就没了，也跟系统行为无关。真正决定「能不能写、任务多久判死、审计
   怎么轮转」的参数只能靠 `ota web --writable` 命令行传 —— 而现场单机部署、没有
   终端。所以这一页现在的结构是：

     运行参数   真的能改，改完立即生效，写 config/settings.yaml
     部署参数   只能看 + 告诉你用什么命令改（给了输入框却不生效更坏）
     本标签页   Token / 操作者，会话级，不落盘

   界面上每个可改项都标出「谁在读它」：设置页必须能回答"我改这项影响什么"。
   写进文件却没人读的项，这个项目已经踩过不止一次。 */
function openSettings(hint) {
  var body = (hint ? '<p class="badge err" style="display:block;margin-bottom:10px">' + esc(hint) + "</p>" : "") +
    '<div id="set-body" class="faint">正在读取设置…</div>';
  openModal({
    title: "系统设置", body: body,
    foot: '<button class="btn" data-close="1">关闭</button>' +
      '<button class="btn" id="test-conn">测试连接</button>' +
      '<button class="btn btn-primary" id="save-settings">保存设置</button>',
    onOpen: function () {
      $("modal-foot").querySelector("[data-close]").addEventListener("click", closeModal);
    }
  });
  $("test-conn").addEventListener("click", function () {
    var t = $("set-token") ? $("set-token").value.trim() : (sessionStorage.getItem("ota.token") || "");
    fetch("/api/ota/health", { headers: t ? { Authorization: "Bearer " + t } : {} })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (d.ok) toast("ok", "连接正常", "节点 " + d.data.node + " · L" + d.data.level + " · " + (d.data.writable ? "可写" : "只读"));
        else toast("err", "连接失败", d.error || "未知错误");
      })
      .catch(function (e) { toast("err", "连接失败", e.message); });
  });
  $("save-settings").addEventListener("click", saveSettings);
  loadSettings();
}

function settingInput(it) {
  var v = it.value;
  var id = "set-" + it.key.replace(/\./g, "-");
  if (it.kind === "bool") {
    return '<label style="display:flex;gap:8px;align-items:center;cursor:pointer">' +
      '<input type="checkbox" id="' + id + '" data-key="' + esc(it.key) + '" data-kind="bool"' +
      (v ? " checked" : "") + "> <span>" + (v ? "已开启" : "已关闭") + "</span></label>";
  }
  if (it.kind === "num") {
    return '<input class="input" type="number" id="' + id + '" data-key="' + esc(it.key) +
      '" data-kind="num" min="' + esc(it.lo === null ? 0 : it.lo) + '" max="' +
      esc(it.hi === null ? 999999 : it.hi) + '" value="' + esc(v) + '">';
  }
  return '<input class="input" id="' + id + '" data-key="' + esc(it.key) +
    '" data-kind="str" value="' + esc(v) + '">';
}

function renderSettings(d) {
  var h = "";
  if ((d.problems || []).length) {
    h += '<div class="badge err" style="display:block;margin-bottom:12px;white-space:pre-wrap">' +
      "配置文件有问题（已回落默认值）：\n" + esc(d.problems.join("\n")) + "</div>";
  }
  h += '<div class="drawer-section"><h3>运行参数</h3>' +
    '<p class="faint" style="font-size:11.5px;margin-bottom:8px">保存在 <span class="hash">' +
    esc(d.file) + "</span>，保存后立即生效。</p>";
  (d.items || []).forEach(function (it) {
    var drift = it.live && String(it.disk) !== String(it.value);
    h += '<div class="field"><label>' + esc(it.key) + "</label>" + settingInput(it) +
      '<div class="hint">' + esc(it.desc) + "</div>" +
      '<div class="hint" style="opacity:.75">读取点: ' + esc(it.applied) + "</div>" +
      (drift ? '<div class="hint" style="color:var(--warn)">文件里写的是 ' + esc(it.disk) +
        "，当前生效的是 " + esc(it.value) + "（" +
        (it.source ? "由" + esc(it.source) + "指定，保存后会以文件为准"
                   : "文件被手工改过？保存后以本页为准") + "）</div>" : "") +
      "</div>";
  });
  h += "</div>";

  h += '<div class="drawer-section"><h3>部署参数（需重启，界面上不可改）</h3>' +
    '<p class="faint" style="font-size:11.5px;margin-bottom:8px">' +
    "这些值在进程启动时定死，运行期改只会出现「界面显示 L2、实际按 L1 跑」这种假象，" +
    "所以只显示怎么改。</p><div class=\"table-wrap\"><table class=\"set-table\">" +
    '<colgroup><col class="c-key"><col class="c-val"><col class="c-how"></colgroup>' +
    "<thead><tr><th>项</th><th>当前值</th><th>怎么改</th></tr></thead><tbody>";
  (d.readonly || []).forEach(function (r) {
    h += "<tr><td>" + esc(r.key) + '</td><td><span class="hash">' + esc(r.value === "" ? "（空）" : r.value) +
      "</span></td><td><span class=\"sub\">" + esc(r.how) + "</span></td></tr>";
  });
  h += "</tbody></table></div></div>";

  h += '<div class="drawer-section"><h3>本标签页（不落盘）</h3>' +
    '<div class="field"><label>访问 Token（Bearer）</label><input class="input" id="set-token" type="password" autocomplete="off" placeholder="服务端 --token 的值；未启用则留空" value="' +
    esc(sessionStorage.getItem("ota.token") || "") + '"></div>' +
    '<div class="field"><label>操作者</label><input class="input" id="set-op" value="' +
    esc(sessionStorage.getItem("ota.operator") || d.operator_default || "web") + '"></div>' +
    '<p class="faint" style="font-size:11.5px">Token 与操作者只保存在本标签页 sessionStorage，关掉浏览器即失效。</p></div>';

  $("set-body").className = "";
  $("set-body").innerHTML = h;
  (d.items || []).forEach(function (it) {
    var el = $("set-" + it.key.replace(/\./g, "-"));
    if (el && it.kind === "bool") {
      el.addEventListener("change", function () {
        el.parentNode.querySelector("span").textContent = el.checked ? "已开启" : "已关闭";
      });
    }
  });
}

async function loadSettings() {
  try {
    var d = await api("settings");
    if ($("set-body")) renderSettings(d);
  } catch (e) {
    if ($("set-body")) $("set-body").textContent = "读取设置失败: " + e.message;
  }
}

async function saveSettings() {
  var values = {};
  Array.prototype.forEach.call(document.querySelectorAll("#set-body [data-key]"), function (el) {
    var k = el.getAttribute("data-key");
    var kind = el.getAttribute("data-kind");
    values[k] = kind === "bool" ? el.checked : (kind === "num" ? parseInt(el.value, 10) || 0 : el.value.trim());
  });
  var op = $("set-op") ? $("set-op").value.trim() : operator();
  var body = { values: values, operator: op };
  var wasWritable = writable();

  /* 只读模式下开启写操作是一次权限变更，不随手做：界面上要一次确认，
     请求里也带 unlock，后端才认（见 web.py _set_settings 的说明）。
     注意 confirmAction 会**替换掉**当前弹窗 —— 设置页在它返回时已经不在 DOM 里了，
     所以后面的收尾必须按"页面还在不在"分别处理（第一版就是在这里抛
     Cannot set properties of null，用户填的东西全丢）。 */
  if (!wasWritable && values["web.writable"] === true) {
    var ok = await confirmAction({
      title: "开启写操作", danger: true, ok: "确认开启",
      text: "开启后，本界面就能改实例配置、发布/删除版本档、执行切换单。" +
        "现场单机部署时这是必要的，但也意味着误点一下就会改到真实配置。",
      detail: "web.writable: false → true（写入 config/settings.yaml，重启后仍生效）"
    });
    if (!ok) return;
    /* 先单独提交 unlock 这一次：只读模式下后端只接受「仅把 writable 打开」。
       表单里往往还带着用户先前改过的别的项，一起提交会被拒（实测踩到过）。 */
    try {
      await api("settings", { values: { "web.writable": true }, unlock: true, operator: op });
      wasWritable = true;
    } catch (e) {
      toast("err", "开启写操作失败", e.message);
      return;
    }
    await refresh({ silent: true });
  }

  try {
    var r = await api("settings", body);
    sessionStorage.setItem("ota.token", $("set-token") ? $("set-token").value.trim() : "");
    sessionStorage.setItem("ota.operator", op || "web");
    var n = Object.keys(r.changed || {}).length;
    toast("ok", n ? "设置已保存（" + n + " 项变更）" : "设置无变化",
      (r.restart_required || []).length ? "需重启: " + r.restart_required.join(", ") : "已立即生效");
    await refresh({ silent: true });
    /* 设置页可能已经被确认框替换掉了：还在就原地刷新，不在就重新打开 ——
       否则用户会以为"保存之后页面自己关了"。 */
    if ($("set-body")) loadSettings(); else openSettings();
  } catch (e) { toast("err", "保存失败", e.message); }
}

/* 帮助面板：快捷键 + 术语表。
   放在一个面板里而不是两处，是因为用户的心智是"我不懂这个系统"，
   而不是"我要查快捷键"或"我要查术语" —— 分开他就得点两次、猜两次。 */
function openHelp() {
  var keys = [
    ["/", "聚焦全局搜索"], ["R", "刷新数据"], ["Esc", "关闭弹窗 / 详情"],
    ["?", "打开本帮助"], ["g 然后 d", "跳到仪表盘"], ["g 然后 i", "跳到实例"],
    ["g 然后 a", "跳到版本档"], ["g 然后 r", "跳到切换单"], ["g 然后 u", "跳到审计"],
    ["g 然后 c", "跳到配置中心"]
  ];
  var kt = keys.map(function (k) {
    return "<tr><td><kbd>" + esc(k[0]) + "</kbd></td><td>" + esc(k[1]) + "</td></tr>";
  }).join("");
  var terms = Object.keys(T.TERMS || {}).map(function (k) {
    var t = T.TERMS[k];
    return '<div class="help-term"><h4>' + esc(t.name) + "</h4>" +
      "<p>" + esc(t.what) + "</p>" +
      '<p class="muted">' + esc(t.why) + "</p>" +
      '<p class="faint">' + esc(t.rel || "") + "</p></div>";
  }).join("");
  var body = '<div class="help-grid">' +
    '<div class="drawer-section"><h3>键盘快捷键</h3>' +
    '<div class="table-wrap"><table><tbody>' + kt + "</tbody></table></div></div>" +
    '<div class="drawer-section"><h3>术语表</h3>' +
    '<p class="faint" style="margin-bottom:8px">界面里带下划线的词，鼠标停住也能看到同样的解释。</p>' +
    terms + "</div></div>";
  openModal({
    title: "帮助与术语", body: body, wide: true,
    foot: '<button class="btn" data-close="1">关闭</button>',
    onOpen: function () {
      $("modal-foot").querySelector("[data-close]").addEventListener("click", closeModal);
    }
  });
}

function toggleIntro(view) {
  var box = document.querySelector('.view-intro[data-intro="' + view + '"]');
  if (!box) return;
  var off = !box.classList.contains("collapsed");
  box.classList.toggle("collapsed", off);
  localStorage.setItem("ota.intro." + view, off ? "off" : "on");
  var btn = box.querySelector(".intro-toggle");
  btn.textContent = off ? "?" : "×";
  btn.setAttribute("aria-expanded", off ? "false" : "true");
  btn.title = off ? "展开本页说明" : "收起本页说明";
}

/* ---------- 动作分发 ---------- */
function handleAction(action, el) {
  var id = el.getAttribute("data-id") || "";
  switch (action) {
    case "refresh": refresh(); break;
    case "settings": openSettings(); break;
    case "close-drawer": closeDrawer(); break;
    case "new-instance": newInstanceModal(); break;
    case "edit-instance": editInstanceModal(id); break;
    case "delete-instance": deleteInstance(id); break;
    case "open-inst": openInstance(id); break;
    case "instance-check": checkInstanceModal(id); break;
    case "field-review": reviewField(id); break;
    case "device-list": deviceInstance = id; deviceActivity = ""; go("devices"); break;
    case "inst-filter": S.filters.instState = el.getAttribute("data-key") || "all"; renderInstances(); break;
    case "series": S.filters.arch = id; go("archives"); break;
    case "new-run": if (drawerOpen()) closeDrawer(); createRun(el.getAttribute("data-instance") || id, el.dataset.version); break;
    case "control": actRun(id, "control", {task_id: el.dataset.task, operation_id: el.dataset.operation, action: el.dataset.op}); break;
    case "run": actRun(id, el.getAttribute("data-op")); break;
    case "run-filter": S.filters.runState = el.getAttribute("data-key") || "all"; renderRuns(); break;
    case "open-arch": openArchive(id); break;
    case "publish-version": publishVersionModal(); break;
    case "resolve-version": resolveVersionModal(); break;
    case "gc-version": gcVersionModal(); break;
    case "audit-page": {
      var dir = el.getAttribute("data-page");
      S.auditPage = Math.max(0, S.auditPage + (dir === "next" ? 1 : -1));
      loadAudit();
      break;
    }
    case "verify-audit": verifyAudit(); break;
    case "rotate-audit": rotateAudit(); break;
    case "check-script-set":
      checkScriptSet(el.getAttribute("data-set"), el.getAttribute("data-version")); break;
    case "selftest-script-set":
      selftestScriptSet(el.getAttribute("data-set"), el.getAttribute("data-version")); break;
    case "delete-script-set":
      deleteScriptSet(el.getAttribute("data-set"), el.getAttribute("data-version")); break;
    case "delete-arch": deleteArchive(id); break;
    case "toggle-intro": toggleIntro(el.getAttribute("data-view")); break;
    case "export-audit": exportAudit(); break;
    case "import-audit": importAudit(); break;
    case "reload-config": postSimple("config/reload", "配置重载"); break;
    case "edit-config": editConfig(el.getAttribute("data-kind"), el.getAttribute("data-name")); break;
    case "delete-config": deleteConfig(el.getAttribute("data-kind"), el.getAttribute("data-name")); break;
    case "new-config-file": newConfigFileModal(); break;
    case "type-form": typeTemplateModal(el.getAttribute("data-name") || ""); break;
    case "rule-form": ruleTemplateModal(); break;
    case "import-scripts": importScriptsModal(); break;
    case "open-script-set": openScriptSet(el.getAttribute("data-set"), el.getAttribute("data-version")); break;
    case "edit-script":
      editScript(el.getAttribute("data-set"), el.getAttribute("data-version"), el.getAttribute("data-file"));
      break;
    case "new-script-set": newScriptSetModal(); break;
    case "upload-script-set": uploadScriptSetModal(); break;
    case "upload-version": uploadVersionModal(); break;
    case "plan-recheck": loadConfig(true); break;
    case "tick": postSimple("tick", "超时扫描"); break;
    case "cascade": postSimple("cascade-report", "级联上报"); break;
    case "cascade-probe": probeCascadeDevices(); break;
    case "code-filter": S.filters.codeSev = el.getAttribute("data-key") || "all"; renderSystem(); break;
    case "bundle-create": bundleCreate(); break;
    case "bundle-inspect": bundleInspect(false); break;
    case "bundle-verify": bundleInspect(true); break;
    case "node-inspect": inspectNode(el.dataset.node); break;
    case "remote-plan": remotePlan(el.dataset.node, el.dataset.item); break;
    case "campaign": sendCampaign(); break;
    case "remote-confirm": confirmRemote(id); break;
    case "bundle-preview": bundleImport(true); break;
    case "bundle-import": bundleImport(); break;
    case "sim-run": runSimulation(); break;
    case "go": go(el.getAttribute("data-tab")); break;
    case "reset-run-filter":
      S.filters.run = ""; S.filters.runState = "all"; S.filters.runInstance = "";
      renderRuns(); break;
    case "reset-arch-filter": S.filters.arch = ""; renderArchives(); break;
    default: break;
  }
}

async function postSimple(path, label) {
  try {
    var r = await api(path, { operator: operator() });
    var extra = (r && r.timeouts && r.timeouts.length) ? " · " + r.timeouts.length + " 项超时"
      : (r && r.loaded ? " · 已加载 " + r.loaded.length + " 个实例" : "");
    toast("ok", label + " 完成", extra.replace(/^ · /, ""));
    await refresh({ silent: true });
  } catch (e) { toast("err", label + "失败", e.message); }
}

/* ---------- 事件绑定 ---------- */
function isEditing() {
  var el = document.activeElement;
  return !!(el && /INPUT|TEXTAREA|SELECT/.test(el.tagName));
}

function bind() {
  $("btn-theme").addEventListener("click", function () { setTheme(S.theme === "dark" ? "light" : "dark"); });
  $("btn-refresh").addEventListener("click", function () { refresh(); });
  $("btn-settings").addEventListener("click", function () { openSettings(); });
  // 顶部与侧边各一个入口：设置藏在左下角时，很多人找不到；帮助同理。
  // 同一件事两个入口不是冗余 —— 是承认"人会往不同地方找"。
  ["btn-settings-top"].forEach(function (id) {
    var b = $(id); if (b) b.addEventListener("click", function () { openSettings(); });
  });
  ["btn-help", "btn-help-top"].forEach(function (id) {
    var b = $(id); if (b) b.addEventListener("click", openHelp);
  });
  $("btn-drawer-close").addEventListener("click", closeDrawer);
  $("btn-modal-close").addEventListener("click", closeModal);
  $("btn-menu").addEventListener("click", function () {
    var app = document.querySelector(".app");
    app.classList.toggle("nav-open");
    $("scrim").hidden = !app.classList.contains("nav-open") && !drawerOpen();
  });
  $("auto-refresh").addEventListener("change", function () {
    S.auto = this.checked;
    toast("info", S.auto ? "自动刷新已开启" : "自动刷新已暂停", "间隔 15 秒");
  });
  var gs = $("global-search");
  var searchTimer = null;
  gs.addEventListener("input", function () {
    var v = gs.value.trim();
    clearTimeout(searchTimer);
    searchTimer = setTimeout(function () {
      if (!v) { S.filters.inst = ""; S.filters.arch = ""; S.filters.run = ""; renderView(S.view); return; }
      if (S.view === "instances") { S.filters.inst = v; renderInstances(); }
      else if (S.view === "archives") { S.filters.arch = v; renderArchives(); }
      else if (S.view === "audit") { S.filters.auditQ = v; S.auditPage = 0; loadAudit(); }
      else { S.filters.run = v; go("runs"); }
    }, 220);
  });
  $("scrim").addEventListener("click", function () {
    var app = document.querySelector(".app");
    if (drawerOpen()) closeDrawer();
    app.classList.remove("nav-open");
    $("scrim").hidden = !drawerOpen() && !app.classList.contains("nav-open");
  });
  document.addEventListener("click", function (e) {
    var copyEl = e.target.closest("[data-copy]");
    if (copyEl) { copyText(copyEl.getAttribute("data-copy"), copyEl); return; }
    var tabEl = e.target.closest("[data-tab]");
    if (tabEl) { go(tabEl.getAttribute("data-tab")); return; }
    var closeEl = e.target.closest("[data-close]");
    if (closeEl) { closeModal(); return; }
    // 按钮动作必须先于行级详情，否则行内按钮会被行点击吞掉
    var actEl = e.target.closest("[data-action]");
    if (actEl) { handleAction(actEl.getAttribute("data-action"), actEl); return; }
    var runEl = e.target.closest("[data-open-run]");
    if (runEl) { openRun(runEl.getAttribute("data-open-run")); return; }
    var instEl = e.target.closest("[data-open-inst]");
    if (instEl) { openInstance(instEl.getAttribute("data-open-inst")); return; }
    var archEl = e.target.closest("[data-open-arch]");
    if (archEl) { openArchive(archEl.getAttribute("data-open-arch")); return; }
    var evEl = e.target.closest("[data-open-event]");
    if (evEl) { openEvent(evEl.getAttribute("data-open-event")); }
  });
  document.addEventListener("keydown", function (e) {
    var typing = isEditing();
    if (e.key === "/" && !typing) {
      e.preventDefault();
      $("global-search").focus();
    } else if (e.key === "Escape") {
      if (modalOpen()) closeModal();
      else if (drawerOpen()) closeDrawer();
      else document.querySelector(".app").classList.remove("nav-open");
    } else if ((e.key === "r" || e.key === "R") && !typing && !e.metaKey && !e.ctrlKey) {
      refresh();
    } else if (e.key === "?" && !typing) {
      // 快捷键要能被发现。只有 / 和 R 印在按钮角上，其余靠猜 —— 给一个 ? 面板，
      // 顺便把术语表放进去，用户不必再回文档找。
      e.preventDefault();
      openHelp();
    } else if (e.key === "g" && !typing && !e.metaKey && !e.ctrlKey) {
      // g 前缀跳转（g d / g i / g r）：五秒内按第二个键
      S.gPending = Date.now();
      return;
    } else if (S.gPending && Date.now() - S.gPending < 1500 && !typing) {
      var jump = { d: "dash", i: "instances", a: "archives", r: "runs",
                   u: "audit", c: "config", o: "ops", s: "system",
                   b: "bundle", m: "simulation" }[e.key.toLowerCase()];
      S.gPending = 0;
      if (jump) { e.preventDefault(); go(jump); return; }
    }
    S.gPending = 0;
  });
  window.addEventListener("hashchange", function () {
    var v = (location.hash || "").replace(/^#\/?/, "");
    if (PAGES[v] && v !== S.view) go(v, true);
  });
}

async function init() {
  var saved = localStorage.getItem("ota.theme");
  var prefersLight = window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches;
  setTheme(saved || (prefersLight ? "light" : "dark"));
  var hash = (location.hash || "").replace(/^#\/?/, "");
  var view = PAGES[hash] ? hash : "dash";
  bind();
  // Ask once before the parallel dashboard requests. A successful login reloads this route.
  try { await api("health"); } catch (e) { if ($("login-token")) return; }
  go(view, true);
  refresh({ silent: true });
  setInterval(function () {
    if ($("b-targets") && $("b-targets").files.length) return;
    if (["cp-group", "cp-route", "cp-inst", "cp-ver"].some(function (id) {
      return $(id) && $(id).value;
    })) return;
    if (S.auto && !document.hidden && !modalOpen() && !drawerOpen() && !isEditing()) {
      refresh({ silent: true });
    }
  }, 15000);
}

init();
})();

