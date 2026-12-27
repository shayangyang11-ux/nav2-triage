import { useEffect, useRef } from "react";
import { init, use } from "echarts/core";
import { LineChart } from "echarts/charts";
import { GridComponent } from "echarts/components";
import { SVGRenderer } from "echarts/renderers";
import type { S } from "../shared/api";
import { ms, roles } from "../shared/labels";
use([LineChart, GridComponent, SVGRenderer]);
const colors = ["#4772d0", "#148e91", "#e08b31", "#825dcb", "#46647a"];
export default function Chart({
  data,
  selected,
  pick,
  unit,
}: {
  data: S["Timeline"];
  selected?: S["Record"];
  pick: (id: string) => void;
  unit: string;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const onPick = useRef(pick);
  onPick.current = pick;
  const start = BigInt(data.window.start_ns),
    end = BigInt(data.window.end_ns);
  const pos = (t: string) => Number(BigInt(t) - start) / Number(end - start);
  const cursor =
    selected?.phase === "event" && data.comparable ? selected : null;
  const map = new Map(data.records.map((r) => [r.evidence_id, r]));
  const tracks = data.tracks.map((t) => ({
    ...t,
    rows: t.points.map((id) => (id ? map.get(id) : null)),
  }));
  const height = 63 * tracks.length;
  useEffect(() => {
    const chart = init(ref.current!, undefined, { renderer: "svg" });
    const grid = tracks.map((_, i) => ({
      top: i * 63 + 12,
      height: 38,
      left: 4,
      right: 4,
    }));
    const min = Math.min(0, ...data.records.map((r) => r.value ?? 0)),
      max = Math.max(0, ...data.records.map((r) => r.value ?? 0)) || 0.01;
    chart.setOption({
      animation: false,
      grid,
      xAxis: grid.map((_, i) => ({
        type: "value",
        min: 0,
        max: 1,
        show: false,
        gridIndex: i,
      })),
      yAxis: grid.map((_, i) => ({
        type: "value",
        min,
        max,
        show: false,
        gridIndex: i,
      })),
      series: tracks.map((t, i) => ({
        type: "line",
        xAxisIndex: i,
        yAxisIndex: i,
        step: "end",
        showSymbol: true,
        symbol: "circle",
        color: colors[i],
        lineStyle: { width: 2.2 },
        data: t.rows.map((r) =>
          r
            ? {
                name: r.evidence_id,
                value: [pos(r.log_ns), r.value],
                symbolSize: r === selected ? 11 : t.rows.length > 100 ? 2 : 6,
                itemStyle: {
                  borderWidth: r === selected ? 2 : 0,
                  borderColor: "#fff",
                },
              }
            : null,
        ),
      })),
    });
    chart.getZr().on("click", (e) => {
      const t = tracks[Math.floor(e.offsetY / 63)];
      if (!t) return;
      const x = (e.offsetX - 4) / (chart.getWidth() - 8);
      const nearest = t.rows.reduce<S["Record"] | null>(
        (n, r) =>
          r && (!n || Math.abs(pos(r.log_ns) - x) < Math.abs(pos(n.log_ns) - x))
            ? r
            : n,
        null,
      );
      if (nearest) onPick.current(nearest.evidence_id);
    });
    const observer = new ResizeObserver(() => chart.resize());
    observer.observe(ref.current!);
    return () => {
      observer.disconnect();
      chart.dispose();
    };
  }, [data, selected]);
  return (
    <div className="plot">
      <div className="trackLabels">
        {tracks.map((t, i) => {
          const row = cursor
            ? data.records.findLast(
                (r) =>
                  r.role === t.role &&
                  r.phase === "event" &&
                  BigInt(r.log_ns) <= BigInt(cursor.log_ns),
              )
            : null;
          return (
            <div key={t.role}>
              <b>
                <i style={{ background: colors[i] }} />
                {roles[t.role]}
              </b>
              <small>
                {row?.value != null ? row.value.toFixed(2) + " " + unit : "—"}
              </small>
            </div>
          );
        })}
        <small>录制时间 · ms</small>
      </div>
      <div className="canvas">
        <div
          ref={ref}
          style={{ height }}
          aria-label="点击信号轨道可定位最近采样"
        />
        {tracks.map(
          (t, i) =>
            !t.rows.length && (
              <span className="noSignal" key={i} style={{ top: i * 63 + 20 }}>
                {t.status === "resolved"
                  ? "无该分量采样"
                  : "信号缺失 · " + t.status}
              </span>
            ),
        )}
        {cursor && (
          <div
            className="cursor"
            style={{
              left:
                "calc(" +
                pos(cursor.log_ns) * 100 +
                "% + " +
                (4 - 8 * pos(cursor.log_ns)) +
                "px)",
              height,
            }}
          >
            <span
              style={{
                transform:
                  pos(cursor.log_ns) < 0.18
                    ? "none"
                    : pos(cursor.log_ns) > 0.82
                      ? "translateX(-100%)"
                      : "translateX(-50%)",
              }}
            >
              {ms(cursor.log_ns)} ms
            </span>
          </div>
        )}
        <div className="axis">
          {[0, 1, 2, 3, 4].map((i) => (
            <span key={i}>
              {ms(String(start + ((end - start) * BigInt(i)) / 4n))}
            </span>
          ))}
        </div>
      </div>
    </div>
  );
}
