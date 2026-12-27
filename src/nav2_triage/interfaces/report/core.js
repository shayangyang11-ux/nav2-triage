"use strict";
const $ = (id) => document.getElementById(id);
const all = (selector) => document.querySelectorAll(selector);
const doc = JSON.parse($("report-data").textContent);
const { snapshot: snap, investigation: run, diagnosis: diag } = doc;
const { trace, decision, rules } = run;
const comparable = snap.clock.comparable;
const start = BigInt(snap.window.start_ns);
const end = BigInt(snap.window.end_ns);
const pre = BigInt(snap.history_start_ns);
const records = snap.evidence;
const profile = snap.deployment?.motion;
const hasSteering = records.some((e) => e.sample.drive);
const byId = new Map(records.map((row) => [row.evidence_id, row]));
const cited = new Set(trace.receipts.flatMap((r) => r.result.evidence_ids));
const roles = {
  upstream: ["上游指令", "#3464db"],
  smoothed: ["平滑指令", "#7655d9"],
  arbiter: ["仲裁输出", "#a0468c"],
  output: ["输出指令", "#e46823"],
  odometry: ["里程计", "#008d86"],
  observation: ["激光扫描", "#3284cb"],
  monitor: ["碰撞监测", "#cd4864"],
  navigation: ["导航目标", "#6756cb"],
  rosout: ["节点日志", "#a05a19"],
  tf: ["动态变换", "#087c9e"],
  tf_static: ["静态变换", "#56704a"],
};
const motionRoles = snap.bindings
  .map((b) => b.role)
  .filter(
    (r) => !["observation", "monitor", "navigation", "rosout", "tf", "tf_static"].includes(r),
  );
const channels = [
  ...motionRoles,
  "observation",
  "monitor",
  "navigation",
  ...(snap.deployment?.investigation ? ["rosout"] : []),
  ...(snap.deployment?.transform_query ? ["tf", "tf_static"] : []),
];
const samples = Object.fromEntries(channels.map((k) => [k, records.filter((e) => e.role === k)]));
const state = { field: "linear_x_m_s", selected: null, from: start, to: end, page: 0 };
const paths = {
  layout: "M3 3h7v8H3z M14 3h7v5h-7z M3 15h7v6H3z M14 12h7v9h-7z",
  database:
    "M3 6a9 3.5 0 1 0 18 0a9 3.5 0 1 0 -18 0 M3 6v12a9 3.5 0 0 0 18 0V6 M3 12a9 3.5 0 0 0 18 0",
  branch:
    "M6 8v8 M6 16c0-6 12-1 12-8 M3 5a3 3 0 1 0 6 0a3 3 0 1 0-6 0 M3 19a3 3 0 1 0 6 0a3 3 0 1 0-6 0 M15 5a3 3 0 1 0 6 0a3 3 0 1 0-6 0",
  download: "M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5",
  file: "M5 3h9l5 5v13H5z M14 3v6h5 M9 13h6m-6 4h5",
  pulse: "M2 12h5l3-9 4 18 3-9h5",
  path: "M4 5h12a3.5 3.5 0 1 1 0 7H8a3.5 3.5 0 1 0 0 7h12 M17 16l3 3-3 3",
  plus: "M5 12h14M12 5v14",
  minus: "M5 12h14",
  fit: "M4 9V4h5m6 0h5v5m0 6v5h-5m-6 0H4v-5",
  close: "M6 6l12 12M6 18 18 6",
  left: "M15 5l-7 7 7 7",
  right: "M9 5l7 7-7 7",
  clock: "M21 12a9 9 0 1 1-18 0a9 9 0 1 1 18 0M12 7v5l3 2",
  focus: "M3 12h4m10 0h4M12 3v4m0 10v4M19 12a7 7 0 1 1-14 0a7 7 0 1 1 14 0",
  alert: "M12 3 2 21h20L12 3z M12 10v4m0 3v.1",
  check: "M4 12l5 5L20 6",
  arrow: "M3 12h17m-6-6 6 6-6 6",
  code: "M8 6l-6 6 6 6m8-12 6 6-6 6M14 3l-4 18",
  copy: "M8 8h12v13H8z M4 16V3h12",
};
function node(tag, cls = "", ...children) {
  const el = document.createElement(tag);
  if (cls) el.className = cls;
  el.append(...children);
  return el;
}
function svg(tag, attrs, parent) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  if (parent) parent.append(el);
  return el;
}
function icon(name) {
  const el = svg("svg", {
    viewBox: "0 0 24 24",
    width: 17,
    height: 17,
    fill: "none",
    stroke: "currentColor",
    "stroke-width": 1.8,
    "stroke-linecap": "round",
    "stroke-linejoin": "round",
    "aria-hidden": "true",
  });
  svg("path", { d: paths[name] }, el);
  return el;
}
function button(text, fn, cls = "btn", glyph) {
  const b = node("button", cls, text);
  if (glyph) b.prepend(icon(glyph));
  b.onclick = fn;
  return b;
}
function heading(text, glyph) {
  return node("h2", "", icon(glyph), text);
}
function dialog(title, ...items) {
  $("dialog-title").textContent = title;
  $("content").replaceChildren(...items);
  document.querySelector("dialog").showModal();
  $("content").scrollTop = 0;
}
function pretty(value) {
  return node("pre", "", JSON.stringify(value, null, 2));
}
function pair(key, value) {
  return node("div", "pair", node("span", "", key), node("strong", "", String(value ?? "—")));
}
function stamp(e) {
  return BigInt(e.sample.log_ns);
}
function scaled(ns, digits = 6, min = 0) {
  const n = BigInt(ns);
  const s = (n < 0n ? -n : n).toString().padStart(digits + 1, "0");
  const fraction = s.slice(-digits).replace(/0+$/, "").padEnd(min, "0");
  return (n < 0n ? "−" : "") + s.slice(0, -digits) + (fraction ? "." + fraction : "");
}
function ms(ns) {
  return scaled(ns) + " ms";
}
function relative(e) {
  return (stamp(e) >= start ? "+" : "") + ms(stamp(e) - start);
}
function fmt(n) {
  return n == null ? "—" : Number(n.toPrecision(5)).toString();
}
function summary(e) {
  if (e.sample.transforms) {
    const transforms = e.sample.transforms;
    return (
      transforms.length +
      " 条变换 · " +
      transforms
        .slice(0, 3)
        .map((t) => t.child + " → " + t.parent)
        .join("、") +
      (transforms.length > 3 ? " …" : "")
    );
  }
  if (e.sample.tf_log_match != null)
    return e.sample.tf_log_match ? "匹配指定日志源与坐标系的 TF 错误" : "未命中指定 TF 错误格式";
  const drive = e.sample.drive;
  if (drive)
    return "车速 " + fmt(drive.speed_m_s) + " m/s · 转角 " + fmt(drive.steering_angle_rad) + " rad";
  const { velocity: v, monitor: m, scan: s, goals: g } = e.sample;
  if (v)
    return (
      "Vx " +
      fmt(v.linear_x_m_s) +
      " · Vy " +
      fmt(v.linear_y_m_s) +
      " m/s · ωz " +
      fmt(v.angular_z_rad_s) +
      " rad/s"
    );
  if (m) return "动作 " + m.action_type + " · " + (m.polygon_name || "无区域");
  if (s) return "有效 " + s.valid_count + "/" + s.ray_count + " · 最近 " + fmt(s.nearest_m) + " m";
  if (g) return g.length ? "目标状态码 " + g.map((x) => x.status).join(", ") : "目标列表为空";
  return e.sample.quality_flags.join(" · ") || "无解码值";
}
function recordLink(e) {
  return button(
    roles[e.role][0] + " #" + e.sample.ordinal,
    () => selectRecord(e, true),
    "ref",
    "focus",
  );
}
function view(name) {
  all("nav button").forEach((b) => {
    const active = b.dataset.view === name;
    $(b.dataset.view).hidden = !active;
    b.setAttribute("aria-pressed", String(active));
  });
  if (name === "library") drawTable();
  if (name === "overview") drawSignals();
}
