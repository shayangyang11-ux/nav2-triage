// Default to inspection. --execute runs a fresh isolated simulation pair.
const { chromium } = require("playwright-core");
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const assert = require("node:assert/strict");
const dir = path.resolve(process.argv[2]);
const guided = process.argv[3] === "--guided";
const execute = guided || process.argv[3] === "--execute";
const experiment = JSON.parse(
  fs.readFileSync(path.join(dir, "experiment.json"), "utf8"),
);
const { case_id, run_id } = experiment.plan.request;
const basis = { run_id, experiment_id: experiment.experiment_id };
const expected = execute
  ? "consistent"
  : JSON.parse(fs.readFileSync(path.join(dir, "campaign.json"), "utf8")).finding
      .assessment;
const origin = "http://127.0.0.1:18749";
const host = spawn(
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
    path.join(dir, "workbench.sqlite"),
    "--port",
    "18749",
  ],
  {
    windowsHide: true,
    env: {
      ...process.env,
      NAV2_TRIAGE_PLANNER: "offline",
      NAV2_TRIAGE_NAVIGATION_ROOT: process.cwd(),
    },
  },
);
const ready = new Promise((resolve, reject) => {
  let log = "";
  host.stderr.on("data", (chunk) => {
    log += chunk;
    if (log.includes("Uvicorn running"))
      resolve(log.match(/One-time code: (\S+)/)[1]);
  });
  host.on("exit", () => reject(new Error("Workbench stopped before test")));
});
(async () => {
  let browser;
  const timeout = setTimeout(() => host.kill(), execute ? 365000 : 45000);
  try {
    const token = await ready;
    browser = await chromium.launch({
      channel: process.env.REPORT_BROWSER || "msedge",
      headless: true,
      chromiumSandbox: true,
    });
    const context = await browser.newContext({
      viewport: { width: 1440, height: 980 },
    });
    await context.route("**/*", (route) =>
      new URL(route.request().url()).origin === origin
        ? route.continue()
        : route.abort(),
    );
    const page = await context.newPage();
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    page.setDefaultTimeout(10000);
    await page.goto(origin);
    await page.fill("input[type=password]", token);
    await page.click("form button");
    await page.locator("input[type=password]").waitFor({ state: "hidden" });
    await page.goto(
      origin +
        "/#/cases/" +
        case_id +
        "?view=experiments&run=" +
        basis.run_id +
        "&experiment=" +
        basis.experiment_id,
    );
    const panel = page.locator(".nl");
    if (execute) {
      await panel
        .getByRole("button", {
          name: guided ? "批准离线规划" : "批准并执行两轮",
        })
        .click();
      await panel.locator(".nl-result").waitFor({ timeout: 340000 });
      if (guided)
        await panel
          .getByText("复核完成", { exact: true })
          .waitFor({ timeout: 30000 });
      await page.reload();
    }
    await panel.locator(".nl-result").waitFor();
    assert.equal(
      await panel.locator(".nl-result").getAttribute("data-status"),
      expected,
    );
    assert.equal(await panel.getByRole("link").count(), 2);
    if (guided) {
      assert.equal(await panel.locator(".na-steps li").count(), 3);
      const download = page.waitForEvent("download");
      await panel.getByRole("button", { name: "导出决策记录" }).click();
      const file = await download;
      const target = path.join(dir, "campaign.json");
      await file.saveAs(target);
      const saved = JSON.parse(fs.readFileSync(target, "utf8"));
      assert.equal(saved.state, "completed");
      assert.equal(saved.plan.advisor.provider, "offline");
      assert.equal(saved.decisions.length, 3);
      assert.equal(saved.rounds.length, 2);
    }
    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: 950 });
      assert.ok(
        await panel.evaluate((e) => e.scrollWidth <= e.clientWidth + 1),
      );
      await panel.screenshot({ path: path.join(dir, "lab-" + width + ".png") });
    }
    assert.deepEqual(errors, []);
    console.log("Browser navigation report passed");
  } finally {
    if (browser) await browser.close();
    clearTimeout(timeout);
    host.kill();
  }
})().catch((e) => {
  console.error(e.message);
  process.exitCode = 1;
});
