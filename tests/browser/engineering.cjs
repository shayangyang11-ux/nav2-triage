// Use only a fresh engineering_catalog --demo directory. No review is submitted.
const { chromium } = require("playwright-core");
const { spawn } = require("node:child_process");
const assert = require("node:assert/strict");
const path = require("node:path");
const dir = path.resolve(process.argv[2]);
const port = process.env.WORKBENCH_TEST_PORT || "18584";
const origin = "http://127.0.0.1:" + port;
const server = spawn(
  process.env.WORKBENCH_PYTHON || "python",
  [
    "-I",
    "-B",
    "-X",
    "utf8",
    "-c",
    "from nav2_triage.bootstrap import main;raise SystemExit(main())",
    "serve",
    "--db",
    path.join(dir, "desk.sqlite"),
    "--port",
    port,
  ],
  {
    windowsHide: true,
    env: {
      ...process.env,
      NAV2_TRIAGE_ENGINEERING: path.join(dir, "project.json"),
    },
  },
);
async function run() {
  const timeout = setTimeout(() => server.kill(), 60000);
  let browser;
  try {
    const code = await new Promise((resolve, reject) => {
      let log = "";
      server.stderr.on("data", (chunk) => {
        log += chunk;
        if (log.includes("Uvicorn running"))
          resolve(log.match(/One-time code: (\S+)/)[1]);
      });
      server.on("error", reject);
      server.on("exit", () =>
        reject(Error(log.replace(/One-time code: .+/g, ""))),
      );
    });
    browser = await chromium.launch({
      channel:
        process.env.REPORT_BROWSER ||
        (process.platform === "win32" ? "msedge" : "chrome"),
      headless: true,
      chromiumSandbox: true,
    });
    const page = await browser.newPage({
      viewport: { width: 1440, height: 1060 },
    });
    await page.route("**/*", (route) =>
      new URL(route.request().url()).origin === origin
        ? route.continue()
        : route.abort(),
    );
    const errors = [];
    page.on("pageerror", (err) => errors.push(err.message));
    page.on("response", (r) => {
      if (r.status() >= 400 && !r.url().endsWith("/session"))
        errors.push(r.url() + " " + r.status());
    });
    page.setDefaultTimeout(8000);
    const click = (name) =>
      page.getByRole("button", { name, exact: true }).click();
    await page.goto(origin);
    await page.fill("input[type=password]", code);
    await page.click("form button");
    await page
      .getByText("AMR-01 · 激光扫描时间戳异常", { exact: true })
      .first()
      .click();
    await click("修复与回归");
    await page.waitForSelector(".eng");
    await page.getByText("发现时间戳复用候选", { exact: true }).waitFor();
    await page
      .locator(".sr-panel")
      .screenshot({ path: path.join(dir, "inquiry.png") });
    await click("加入冲突读回");
    await page.getByText("部署声明冲突", { exact: true }).waitFor();
    assert.equal(
      await page.getByRole("button", { name: "生成隔离补丁" }).count(),
      0,
    );
    assert.equal(await page.locator(".eng-review").count(), 0);
    await page
      .locator(".sr-panel")
      .screenshot({ path: path.join(dir, "conflict.png") });
    await click("返回工单证据");
    await click("带入人工复核");
    assert.match(
      await page.getByLabel("复核理由").inputValue(),
      /585 ms.*同步采集/,
    );
    assert.equal(await page.getByLabel("处理意见").inputValue(), "");
    assert.match(
      await page.getByLabel("依据记录").inputValue(),
      /^[a-f0-9]{64}$/,
    );
    await click("修复与回归");
    await page.locator(".sr-panel").waitFor();
    const prepare = page.getByRole("button", { name: "生成隔离补丁" });
    if (await prepare.isVisible()) await prepare.click();
    await page.getByRole("button", { name: /retime_v2/ }).click();
    await page.getByText("过期帧未触发停车").waitFor();
    await page.getByLabel("只看未通过").check();
    assert.equal(await page.locator(".eng-trials tbody tr").count(), 2);
    await page.screenshot({
      path: path.join(dir, "regression.png"),
      fullPage: true,
    });
    await page.getByRole("button", { name: /freeze_v2/ }).click();
    await page
      .getByRole("button", { name: "障碍物保护", exact: true })
      .first()
      .click();
    await page.getByText("障碍物停车条件未满足").waitFor();
    assert.match(
      await page.locator(".eng-trials aside").innerText(),
      /数据无效\s*\/\s*数据无效/,
    );
    await page.getByText("查看补丁差异与审核记录").click();
    await page.locator(".eng-review pre").waitFor();
    assert.equal(
      await page.getByRole("button", { name: "批准隔离试验" }).count(),
      0,
    );
    await page.screenshot({
      path: path.join(dir, "patch.png"),
      fullPage: true,
    });
    // Exercise an open approval form across a refetch. Only the GET projection
    // is simulated. The real service remains in demo mode and cannot approve.
    const route = origin + "/api/v1/cases/*/runs/*/engineering";
    let unavailable = false;
    await page.route(route, async (request) => {
      assert.equal(request.request().method(), "GET");
      const response = await request.fetch();
      const json = await response.json();
      json.demo = false;
      if (unavailable) {
        json.source_error = "git_read";
        json.versions = [];
        json.catalog = "inactive";
        json.inquiry = null;
      }
      await request.fulfill({ response, json });
    });
    const reload = () =>
      page
        .locator(".eng")
        .getByRole("button", { name: "刷新", exact: true })
        .click();
    await reload();
    await click("批准隔离试验");
    await page.getByLabel("补丁审核人").fill("test");
    unavailable = true;
    await reload();
    await page.getByText("源码暂时无法核验").waitFor();
    assert.equal(await page.getByLabel("补丁审核人").count(), 0);
    assert.equal(
      await page.getByRole("button", { name: /批准隔离试验/ }).count(),
      0,
    );
    assert.equal(await page.locator(".eng-trials").count(), 0);
    await click("拒绝补丁");
    await click("取消");
    await page.unroute(route);
    await reload();
    await page.locator(".eng-trials").waitFor();
    assert.equal(await page.locator(".eng-unavailable").count(), 0);
    await page.getByText("查看补丁差异与审核记录").click();
    await page.locator(".eng-review pre").waitFor();
    await click("扫描帧");
    await page.waitForURL(/evidence=[a-f0-9]{64}/);
    await click("修复与回归");
    await page.locator(".eng-trials").waitFor();
    await page.setViewportSize({ width: 390, height: 844 });
    await page.getByText("核对帧戳、来源与调查记录").click();
    await page.locator(".sr-frames").waitFor();
    await page.screenshot({
      path: path.join(dir, "mobile.png"),
      fullPage: true,
    });
    assert.equal(
      await page.evaluate(() => document.documentElement.scrollWidth),
      390,
    );
    assert.deepEqual(errors, []);
    console.log("Engineering UI OK");
  } finally {
    if (browser) await browser.close();
    server.kill();
    clearTimeout(timeout);
  }
}
run().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
