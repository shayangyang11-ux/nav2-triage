// Exercise the same file:// report an engineer opens, with no web server or network.
const { chromium } = require("playwright-core");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { tmpdir } = require("node:os");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { execFileSync } = require("node:child_process");
const examples = path.resolve(__dirname, "../../examples/incidents");
const channel = process.env.REPORT_BROWSER || (process.platform === "win32" ? "msedge" : "chrome");

async function run() {
  const browser = await chromium.launch({ channel, headless: true });
  const dir = fs.mkdtempSync(path.join(tmpdir(), "nav2-view-"));
  try {
    const page = await browser.newPage({ offline: true, viewport: { width: 1440, height: 960 } });
    const failures = [];
    page.setDefaultTimeout(4500);
    page.on("pageerror", (e) => failures.push(e.message));
    page.on("console", (e) => {
      if (e.type() === "error") failures.push(e.text());
    });
    page.on("request", (r) => {
      if (!r.url().startsWith("file:") && !r.url().startsWith("blob:")) failures.push(r.url());
    });
    const open = (file) => page.goto(pathToFileURL(file).href);
    const el = (s) => page.locator(s);
    const contains = async (s, value) =>
      assert.ok((await el(s).innerText()).includes(value), s + " missing " + value);
    const click = async (s) => el(s).click();
    const cli = (...args) => execFileSync("nav2-triage", args, { encoding: "utf8" });
    const fixture = (name, manifest, ...args) => {
      const file = path.join(dir, name + ".html");
      cli("report", manifest, "-o", file, ...args);
      return open(file);
    };
    const investigations = path.resolve(examples, "../investigation");
    const config = path.resolve(examples, "../configuration");
    const tfCases = path.resolve(examples, "../transforms");
    await fixture("chain", path.join(tfCases, "covered.json"));
    await click("[data-view=agent]");
    await contains(".runtime", "分步耗时与用量");
    assert.equal(await el(".runtime-row").count(), 7);
    await el(".runtime-row").nth(5).click();
    await contains("#content", "inspect_tf_chain");
    await click("#close");
    const [ledgerFile] = await Promise.all([page.waitForEvent("download"), click(".runtime .btn")]);
    assert.deepEqual(
      JSON.parse(fs.readFileSync(await ledgerFile.path(), "utf8")),
      JSON.parse(await el("#report-data").textContent()).runtime,
    );
    await click("[data-view=overview]");
    await contains("#planning", "核实查询时刻各条边的覆盖");
    await contains("#capture", "补充节点查询返回值");
    await click('.plan-step[data-step="1"]');
    await contains("#planning", "尚未检查");
    assert.ok(!(await el("#planning").innerText()).includes("录制侧可计算"));
    await click('.plan-step[data-step="7"]');
    await contains("#planning", "录制侧可计算");
    const [ticket] = await Promise.all([page.waitForEvent("download"), click("#capture .btn")]);
    assert.deepEqual(
      JSON.parse(fs.readFileSync(await ticket.path(), "utf8")),
      JSON.parse(await el("#report-data").textContent()).capture_plan,
    );
    await contains("#transforms", "录制侧可计算");
    await contains("#transforms", "1985 ms");
    await contains("#transforms", "逆变换");
    assert.equal(await el(".tf-leg").count(), 2);
    await el(".tf-edge .ref").first().click();
    await contains("#selection", "/tf_static");
    await contains("#selection", "850000000");
    await click("#transforms .link");
    await contains("#content", "rotation_xyzw");
    await click("#close");
    await page.setViewportSize({ width: 375, height: 850 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await page.setViewportSize({ width: 1440, height: 960 });
    await fixture("future", path.join(tfCases, "future.json"));
    await contains("#transforms", "向未来外推");
    assert.equal(await el(".tf-pose").count(), 0);
    await fixture("zone", path.join(config, "conflict.json"));
    await contains("#configuration", "配置冲突");
    await contains("#configuration", "FrontStop.enabled");
    await click("#configuration .ref");
    await contains("#selection", "collision_monitor_state");
    await fixture("multi", path.join(config, "multiple.json"));
    await contains("#capture", "/demo/rear_points");
    await contains("#capture", "部署参数");
    await contains("#configuration", "无法唯一归因");
    await contains("#hypotheses", "500 ms");
    await click("#configuration .link");
    await contains("#content", "transform_tolerance_ns");
    await click("#close");
    await page.setViewportSize({ width: 375, height: 850 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await page.setViewportSize({ width: 1440, height: 960 });
    await fixture("tf", path.join(investigations, "tf.json"));
    await contains("#hypotheses", "提前 3 ms");
    await el("#hypotheses .ref").last().click();
    await contains("#selection", "/rosout");
    await contains("#selection", "1992000000");
    await fixture("delayed", path.join(investigations, "first-frame.json"));
    await contains("#hypotheses", "晚到 85 ms");
    await el("#hypotheses .ref").last().click();
    await contains("#selection", "2080000000");
    await open(path.join(examples, "stale.report.html"));
    assert.equal(await el("#hypotheses").isVisible(), false);
    await contains("#selection", "2000000000");
    assert.equal(await el(".event").count(), 5);
    await click(".event.observation");
    await contains("#selection", "1410000000");
    await click("#proof");
    await contains(".formula", "1995000000 − 1410000000 = 585000000");
    await el(".formula .ref").first().click();
    await contains("#selection", "invalid source");
    await click("#proof");
    await el(".proof-row .ref").last().click();
    assert.equal(await el("#rows tr").count(), 7);
    await click("#clear");
    await el("#role").selectOption("output");
    await el("#phase").selectOption("event");
    await el("#cited").check();
    await el("#query").fill("2000000000");
    assert.equal(await el("#rows tr").count(), 1);
    await click("#rows button");
    await contains("#selection", "/demo/cmd_vel");
    await click("#selection .primary");
    await contains("#content", "nav2-triage locate");
    await page.keyboard.press("Escape");
    await click("#selection .ref");
    assert.equal(await el(".receipt[open]").count(), 2);
    assert.equal(await el(".log").count(), 25);
    await click(".log:first-of-type");
    await contains("#content", "started");
    await click("#close");
    await el(".receipt[open] .ref").last().click();
    await contains("#selection", "/demo/scan");
    await click(".event.output");
    await click("#plus");
    await contains("#hint", "450 ms");
    await click("#reset");
    await el("#history").check();
    await contains("#hint", "1500 ms");
    await click("[data-field=angular_z_rad_s]");
    await contains("#chart", "rad/s");
    await el("#chart").press("ArrowRight");
    await contains("#selection", "2100000000");
    await el("#chart").press("ArrowDown");
    await contains("#selection", "/demo/odom");
    await el("#chart svg").click({ position: { x: 150, y: 60 } });
    await contains("#selection", "/demo/cmd_vel_nav");
    const [download] = await Promise.all([page.waitForEvent("download"), click("#download")]);
    assert.deepEqual(
      JSON.parse(fs.readFileSync(await download.path(), "utf8")),
      JSON.parse(await el("#report-data").textContent()),
    );
    for (const width of [320, 390, 768, 1024, 1440]) {
      await page.setViewportSize({ width, height: 850 });
      for (const name of ["library", "agent", "overview"]) {
        await click("[data-view=" + name + "]");
        assert.ok(
          await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
          name + " overflows " + width,
        );
      }
    }
    await fixture("blocked", path.join(examples, "uncertain.json"));
    assert.equal(await el("#chart svg[role=img]").count(), 0);
    await contains("#events", "mixed_domains");
    await el(".source").last().click();
    await contains("#selection", "other_host");
    await fixture("protection", path.join(examples, "protection.json"));
    await contains("#title", "保护区域");
    await click("#proof");
    await contains(".formula", "35 ms");
    const manifest = JSON.parse(fs.readFileSync(path.join(examples, "stale.json"), "utf8"));
    const hostile = '</script><img src=x onerror="window.injected=true"><script>';
    manifest.deployment.stop_polygons.push(hostile);
    fs.copyFileSync(path.join(examples, "stale.mcap"), path.join(dir, "stale.mcap"));
    const source = path.join(dir, "incident.json");
    fs.writeFileSync(source, JSON.stringify(manifest));
    await fixture("untrusted", source);
    await click("#details");
    await contains("#content", "</script><img");
    assert.equal(await el("img").count(), 0);
    assert.equal(await page.evaluate(() => window.injected), undefined);
    const db = path.join(dir, "runs.sqlite");
    let failed;
    try {
      cli("investigate", source, "--max-tools", "0", "--db", db, "--json");
    } catch (error) {
      assert.equal(error.status, 3);
      failed = JSON.parse(error.stdout);
    }
    await fixture("failed", source, "--db", db, "--run-id", failed.trace.run_id);
    await contains("#title", "未发布");
    assert.equal(await el("#proof").isVisible(), false);
    manifest.topics = {};
    manifest.role_clocks = {};
    fs.writeFileSync(source, JSON.stringify(manifest));
    await fixture("empty", source);
    await contains("#selection", "没有");
    const offlineFailure = path.join(dir, "provider.html");
    execFileSync("python", [path.join(__dirname, "failed_provider.py"), offlineFailure]);
    await open(offlineFailure);
    await contains("#title", "未发布");
    await contains(".blocker", "仅为本地规则结果");
    await click("[data-view=agent]");
    await contains("#agent", "不完整");
    await contains("#agent", "deepseek-flash");
    await click("#agent .links .link");
    await contains("#content", "input_microcny_per_token");
    if (process.argv[2]) {
      await open(path.resolve(process.argv[2]));
      await contains("h1", "本地回归通过");
      assert.equal(await el('table:has(a[href="scripted/A01.html"]) tbody tr').count(), 12);
      for (const width of [375, 1440]) {
        await page.setViewportSize({ width, height: 850 });
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      }
      await click('a[href="scripted/A01.html"]');
      await contains("#title", "速度指令中断");
      await contains("body", "录制丢包");
      await open(path.resolve(process.argv[2]));
      if (await el(".followups").count()) {
        assert.equal(await el('table:has-text("原脚本顺序") tbody tr').count(), 2);
        await click('a[href="transforms/covered.html#agent"]');
        await contains(".runtime", "分步耗时与用量");
        assert.ok(await el(".runtime").isVisible());
        await open(path.resolve(process.argv[2]));
        await click('a[href="transforms/gap.html"]');
        await contains("#transforms", "采样间隙过大");
        await open(path.resolve(process.argv[2]));
        await click('a[href="configuration/conflict.html"]');
        await contains("#configuration", "FrontStop.enabled");
        await open(path.resolve(process.argv[2]));
        await click('a[href="followups/tf.html"]');
        await contains("#hypotheses", "提前 3 ms");
      }
    }
    assert.deepEqual(failures, []);
    console.log("Offline browser checks passed: " + channel + " | 13 reports | 5 viewport widths");
  } finally {
    await browser.close();
    for (const file of fs.readdirSync(dir)) fs.unlinkSync(path.join(dir, file));
    fs.rmdirSync(dir);
  }
}
run().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
