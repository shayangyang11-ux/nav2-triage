for (const b of all("[data-icon]")) {
  b.prepend(icon(b.dataset.icon));
  if (b.ariaLabel) b.title = b.ariaLabel;
}
for (const b of all("[data-view]")) b.onclick = () => view(b.dataset.view);
$("steering").hidden = !hasSteering;
if (
  profile?.kinematics === "omnidirectional" &&
  records.some((e) => Math.abs(e.sample.velocity?.linear_y_m_s ?? 0) > rules.zero_linear_m_s) &&
  !records.some((e) => Math.abs(e.sample.velocity?.linear_x_m_s ?? 0) > rules.zero_linear_m_s)
)
  state.field = "linear_y_m_s";
for (const b of all("[data-field]"))
  b.onclick = () => {
    state.field = b.dataset.field;
    drawSignals();
  };
$("plus").onclick = () => zoom(true);
$("minus").onclick = () => zoom(false);
$("reset").onclick = () => {
  resetRange();
  drawSignals();
};
$("history-label").hidden = pre >= start;
$("history").onchange = () => {
  resetRange();
  if (!$("history").checked && state.selected.phase === "history") {
    const first =
      samples[state.selected.role].find((e) => e.phase === "event") ??
      records.find((e) => e.phase === "event");
    selectRecord(first);
  } else drawSignals();
};
$("chart").onkeydown = (e) => {
  if (!["ArrowRight", "ArrowLeft", "ArrowDown", "ArrowUp"].includes(e.key)) return;
  e.preventDefault();
  const vertical = e.key === "ArrowUp" || e.key === "ArrowDown";
  if (vertical && !comparable) return;
  moveRecord(e.key === "ArrowLeft" || e.key === "ArrowUp" ? -1 : 1, vertical);
};
for (const role of channels) $("role").add(new Option(roles[role][0], role));
function filter() {
  state.page = 0;
  drawTable();
}
for (const id of ["query", "role", "phase", "finding", "cited"]) $(id).oninput = filter;
function resetFilters() {
  $("query").value = $("role").value = $("phase").value = $("finding").value = "";
  $("cited").checked = false;
  state.page = 0;
}
$("clear").onclick = () => {
  resetFilters();
  drawTable();
};
$("proof").hidden = !decision;
$("proof").onclick = showProof;
for (const [key, group] of groups) $("finding").add(new Option(group.label + "依据", key));
$("finding").hidden = !groups.size;
$("download").onclick = download;
$("details").onclick = info;
$("close").onclick = () => document.querySelector("dialog").close();
overview();
agentView();
selectRecord(events());
view(location.hash === "#agent" ? "agent" : "overview");
new ResizeObserver(() => drawSignals()).observe($("chart"));
