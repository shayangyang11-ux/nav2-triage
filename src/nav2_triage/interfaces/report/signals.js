// Convert only deltas to screen coordinates. All record identity and range logic stays in ns.
const axisStart = () => ($("history").checked ? pre : start);
const unit = () =>
  state.field === "steering_angle_rad"
    ? "rad"
    : state.field === "angular_z_rad_s"
      ? "rad/s"
      : "m/s";
function signalValue(e, field) {
  const drive = e.sample.drive;
  if (drive) return field === "linear_x_m_s" ? drive.speed_m_s : drive[field];
  return e.sample.velocity?.[field];
}
function resetRange() {
  state.from = axisStart();
  state.to = end;
}
function zoom(inward) {
  const span = state.to - state.from;
  const full = end - axisStart();
  const width = inward ? (span + 1n) / 2n : span * 2n > full ? full : span * 2n;
  const left = stamp(state.selected) - width / 2n;
  state.from = left < axisStart() ? axisStart() : left + width > end ? end - width : left;
  state.to = state.from + width;
  drawSignals();
}
function nearest(rows, t) {
  let best, dist;
  for (const e of rows) {
    const delta = stamp(e) - t;
    const d = delta < 0n ? -delta : delta;
    if (!best || d < dist) {
      best = e;
      dist = d;
    }
  }
  return best;
}
function moveRecord(step, vertical = false) {
  const row = state.selected;
  if (!row) return;
  if (vertical && comparable) {
    for (let i = channels.indexOf(row.role) + step; channels[i]; i += step) {
      const next = nearest(
        samples[channels[i]].filter((e) => stamp(e) >= axisStart()),
        stamp(row),
      );
      if (next) return selectRecord(next);
    }
  } else {
    const rows = samples[row.role];
    const next = rows[rows.indexOf(row) + step];
    if (next) selectRecord(next);
  }
}
function blockedChart() {
  const table = node(
    "div",
    "blocked",
    node("h3", "", "无法建立公共时间轴"),
    node("p", "", "按通道检查时钟声明和独立记录。跨通道先后关系未验证。"),
  );
  for (const b of snap.bindings) {
    const rows = samples[b.role];
    const line = button(
      "",
      () => selectRecord(rows.find((e) => e.phase === "event") ?? rows[0]),
      "source",
    );
    line.disabled = !rows.length;
    line.setAttribute("aria-pressed", String(b.role === state.selected?.role));
    line.append(
      node("b", "", roles[b.role][0]),
      node("span", "mono", b.clock.domain + " / " + b.clock.source),
      node("span", "", rows.length + " 条"),
      icon("right"),
    );
    table.append(line);
  }
  $("chart").replaceChildren(table);
  $("hint").textContent = snap.clock.blockers.join(" · ");
}
function drawSignals() {
  const box = $("chart");
  if ($("overview").hidden) return;
  $("controls").hidden = !comparable;
  if (!comparable) return blockedChart();
  const { from, to, field, selected } = state;
  const span = to - from;
  $("minus").disabled = span >= end - axisStart();
  $("plus").disabled = span <= 1n;
  $("reset").disabled = $("minus").disabled;
  for (const b of all("[data-field]"))
    b.setAttribute("aria-pressed", String(b.dataset.field === field));
  const w = Math.max(260, box.clientWidth);
  const small = w < 550;
  const left = small ? 102 : 148,
    right = w - (small ? 16 : 29),
    width = right - left;
  const top = 37,
    pitch = 60,
    strip = 35,
    count = motionRoles.length,
    bottom = top + pitch * count + strip * (channels.length - count);
  const x = (t) => left + (Number(t - from) / Number(span)) * width;
  const rowTop = (i) => top + Math.min(i, count) * pitch + Math.max(0, i - count) * strip;
  const paper = svg("svg", {
    width: "100%",
    height: bottom + 34,
    viewBox: "0 0 " + w + " " + (bottom + 34),
    role: "img",
    "aria-label": "相对事件窗口起点，速度分量 " + field + " 和消息采样点",
  });
  box.replaceChildren(paper);
  const defs = svg("defs", {}, paper);
  const ink = "#182c46",
    muted = "#61748b",
    grid = "#e0e7ef";
  function text(x, y, value, fill = muted, anchor = "start", size = 11, bold = 500, root = paper) {
    const item = svg(
      "text",
      { x, y, fill, "text-anchor": anchor, "font-size": size, "font-weight": bold },
      root,
    );
    item.textContent = value;
  }
  function line(x1, y1, x2, y2, stroke, extra = {}) {
    svg("line", { x1, y1, x2, y2, stroke, ...extra }, paper);
  }
  if (from < start) {
    const edge = start > to ? right : x(start);
    svg(
      "rect",
      { x: left, y: top, width: edge - left, height: bottom - top, fill: "#f3f6fa" },
      paper,
    );
    line(edge, top, edge, bottom, "#899db5", { "stroke-dasharray": "5 4" });
  }
  const approx = Number(span) / Math.max(2, Math.floor(width / (small ? 68 : 87)));
  const factor = 10 ** Math.floor(Math.log10(approx));
  const step = BigInt(
    Math.max(1, Math.round(factor * ([1, 2, 5, 10].find((a) => a * factor >= approx) ?? 10))),
  );
  const first = from - start;
  const offset = ((-first % step) + step) % step;
  for (let t = from + offset; t <= to; t += step) {
    const pos = x(t);
    line(pos, top, pos, bottom, grid, { "stroke-dasharray": "3 4" });
    const label = scaled(t - start);
    if (label.length < 13)
      text(pos, bottom + 21, label, muted, pos > right - 22 ? "end" : "middle");
  }
  text(small ? 12 : 20, bottom + 21, "Δt (ms)");
  text(
    small ? 12 : 20,
    23,
    (field === "steering_angle_rad" ? "转角 · " : "速度 · ") + unit(),
    muted,
    "start",
    12,
  );
  const values = records.map((e) => signalValue(e, field)).filter((n) => n != null);
  const lo = Math.min(0, ...values),
    hi = Math.max(0, ...values) || (lo < 0 ? 0 : 1);
  const inRange = (e) => stamp(e) >= from && stamp(e) < to;
  const hit = [];
  channels.forEach((role, i) => {
    const [label, color] = roles[role],
      y = rowTop(i),
      h = i < count ? pitch : strip;
    const track = samples[role].filter(inRange);
    const base = (v) => y + h - 11 - ((v - lo) / (hi - lo)) * (h - 22);
    const center = y + h / 2;
    if (role === selected.role)
      svg("rect", { x: 0, y, width: w, height: h, fill: "#edf5ff", opacity: 0.68 }, paper);
    line(0, y, w, y, "#e9eef4");
    svg(
      "rect",
      { x: small ? 8 : 19, y: center - 7, width: 3, height: 14, rx: 1.5, fill: color },
      paper,
    );
    text(small ? 16 : 30, center + 4, label, ink, "start", small ? 12 : 13, 600);
    if (i < count) {
      text(left - 10, y + 15, fmt(hi), muted, "end", 10);
      text(left - 10, y + h - 7, fmt(lo), muted, "end", 10);
      line(left, base(0), right, base(0), grid);
      const grad = svg("linearGradient", { id: role, x1: 0, x2: 0, y1: 0, y2: 1 }, defs);
      for (const [offset, opacity] of [
        [0, 0.19],
        [1, 0.025],
      ]) {
        svg("stop", { offset, "stop-color": color, "stop-opacity": opacity }, grad);
      }
      let path = "",
        fill = "",
        prev = null;
      for (const e of track) {
        const value = signalValue(e, field);
        if (value == null) {
          prev = null;
          continue;
        }
        const px = x(stamp(e)),
          py = base(value);
        if (prev && stamp(e) - stamp(prev) <= BigInt(rules.max_gap_ns)) {
          const last = x(stamp(prev));
          const level = base(signalValue(prev, field));
          path += "H" + px + "V" + py;
          fill += "M" + last + " " + base(0) + "V" + level + "H" + px + "V" + base(0) + "Z";
        } else path += "M" + px + " " + py;
        prev = e;
      }
      svg("path", { d: fill, fill: "url(#" + role + ")" }, paper);
      svg(
        "path",
        { d: path, stroke: color, "stroke-width": 2.2, fill: "none", "stroke-linejoin": "round" },
        paper,
      );
    } else line(left, center, right, center, grid);
    if (!track.length) text(left + 8, center + 4, "当前范围无采样");
    const available = track.filter(
      (e) =>
        i >= count ||
        signalValue(e, field) != null ||
        (field !== "steering_angle_rad" && !e.sample.drive),
    );
    if (i < count && track.length && !available.length)
      text(left + 8, center + 4, "此信号无该分量");
    const points = available.map((e) => {
      const val = signalValue(e, field);
      const px = x(stamp(e)),
        py = i < count && val != null ? base(val) : center;
      const bad = i < count && val == null;
      if (i < count)
        svg(
          "circle",
          {
            cx: px,
            cy: py,
            r: track.length > 100 ? 1.7 : 3.4,
            fill: bad ? "white" : color,
            stroke: bad ? "#c94336" : "white",
            "stroke-width": 1,
          },
          paper,
        );
      else if (role === "observation")
        svg("rect", { x: px - 2, y: py - 7, width: 4, height: 14, rx: 2, fill: color }, paper);
      else svg("path", { d: "M" + px + " " + (py - 6) + "l6 6-6 6-6-6Z", fill: color }, paper);
      return { e, px, py, color };
    });
    hit.push({ y, h, points });
  });
  line(0, bottom, w, bottom, grid);
  const point = hit.flatMap((r) => r.points).find((p) => p.e === selected);
  if (point) {
    const { px, py, color } = point;
    const caption = relative(selected);
    const len = caption.length * 7.3 + 16,
      bx = Math.max(2, Math.min(px - len / 2, w - len - 2));
    line(px, 28, px, bottom, "#1c55c7", { "stroke-dasharray": "4 3", "stroke-width": 1.3 });
    svg("rect", { x: bx, y: 6, width: len, height: 22, rx: 5, fill: "#2356bd" }, paper);
    text(bx + len / 2, 21, caption, "white", "middle", 12, 600);
    svg("circle", { cx: px, cy: py, r: 9, fill: color, opacity: 0.16 }, paper);
    svg("circle", { cx: px, cy: py, r: 5, fill: color, stroke: "white", "stroke-width": 2 }, paper);
  }
  const tip = svg("g", { "pointer-events": "none" }, paper);
  function pick(event) {
    const rect = paper.getBoundingClientRect();
    const pos = ((event.clientX - rect.left) * w) / rect.width;
    const target = event.clientY - rect.top;
    const row = hit.find((r) => target >= r.y && target < r.y + r.h);
    if (!row || pos < left - 10) return;
    return row.points.reduce(
      (a, b) => (!a || Math.abs(b.px - pos) < Math.abs(a.px - pos) ? b : a),
      null,
    );
  }
  paper.onpointermove = (event) => {
    tip.replaceChildren();
    const p = pick(event);
    if (!p) return;
    const { e, px, py, color } = p;
    const val = signalValue(e, field);
    const caption =
      relative(e) + "  ·  " + (val != null ? fmt(val) + " " + unit() : "#" + e.sample.ordinal);
    const len = Math.min(w - 8, caption.length * 7.4 + 16);
    const bx = Math.max(4, Math.min(px - len / 2, w - len - 4));
    svg("circle", { cx: px, cy: py, r: 6, stroke: color, fill: "white", "stroke-width": 2 }, tip);
    svg("rect", { x: bx, y: py - 35, width: len, height: 25, rx: 5, fill: ink }, tip);
    text(bx + len / 2, py - 18, caption, "white", "middle", 12, 500, tip);
  };
  paper.onpointerleave = () => tip.replaceChildren();
  paper.onclick = (event) => {
    const p = pick(event);
    if (p) {
      box.focus({ preventScroll: true });
      selectRecord(p.e);
    }
  };
  $("hint").replaceChildren(
    icon("focus"),
    node("span", "", "相对窗口起点 · 点击采样定位 · 方向键切换"),
    node("span", "mono", ms(span)),
  );
}
