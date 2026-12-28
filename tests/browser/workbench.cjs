const { chromium } = require("playwright-core");
const { spawn } = require("child_process"),
  fs = require("fs"),
  assert = require("node:assert/strict");
const out = process.env.WORKBENCH_OUTPUT || "runs/workbench-browser";
fs.mkdirSync(out, { recursive: true });
const port = Number(process.env.WORKBENCH_TEST_PORT || 18576);
const serv = spawn(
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
    out + "/" + Date.now() + ".sqlite",
    "--port",
    String(port),
  ],
  {
    windowsHide: true,
    env: Object.fromEntries(
      Object.entries(process.env).filter(
        ([name]) =>
          ![
            "DEEPSEEK_API_KEY",
            "DASHSCOPE_API_KEY",
            "PYTHONPATH",
            "VIRTUAL_ENV",
          ].includes(name.toUpperCase()),
      ),
    ),
  },
);
let log = "",
  browser,
  page;
const ready = new Promise((resolve, reject) => {
  serv.stderr.on("data", (chunk) => {
    log += chunk.toString();
    if (log.includes("Uvicorn running"))
      resolve(log.match(/One-time code: (\S+)/)[1]);
  });
  serv.on("exit", () => reject(Error(log.replace(/One-time code: .+/g, ""))));
});
async function reviewWorkflow(p) {
  const click = (name) => p.getByRole("button", { name, exact: true }).click();
  const opinion = async (choice, reason) => {
    await p.fill(".opinion input:first-of-type >> nth=0", "现场复核员");
    if (choice) await p.locator(".opinion select").first().selectOption(choice);
    await p.locator(".opinion input").last().fill(reason);
    await click(choice ? "预览决定" : "预览重开");
    await click("确认提交");
  };
  await click("人工复核");
  await p.waitForSelector(".plan");
  const old = await p.context().newPage();
  await old.goto(p.url());
  await old.locator(".opinion input").first().fill("旧页复核员");
  await old.locator(".opinion select").first().selectOption("close");
  await old.locator(".opinion input").last().fill("待核对的复核草稿");
  await old.getByRole("button", { name: "预览决定" }).click();
  await opinion("collect", "已定位控制输出归零，补充变换和参数记录。");
  await p.waitForSelector(".heading .collect");
  await p.waitForSelector(".audit");
  const stale = old.waitForResponse(
    (r) => r.url().endsWith("/reviews") && r.request().method() === "POST",
  );
  await old.getByRole("button", { name: "确认提交" }).click();
  assert.equal((await stale).status(), 412);
  await old.getByText(/草稿保留/).waitFor();
  assert.equal(
    await old.locator(".opinion input").last().inputValue(),
    "待核对的复核草稿",
  );
  await old.close();
  console.log("Stale review rejected and draft preserved");
  await p.screenshot({ path: out + "/review.png", fullPage: true });
  await click("登记补采资料");
  for (const [field, name] of [
    ["manifest", "covered.json"],
    ["recording", "motion.mcap"],
    ["parameters", "shift.yaml"],
  ])
    await p.setInputFiles(
      "[name=" + field + "]",
      "examples/transforms/" + name,
    );
  await p.click("dialog footer .primary");
  await p.waitForSelector(".assess");
  await p.fill("[name=actor]", "采集员");
  await p.fill(
    "[name=reason]",
    "补录坐标变换并提供参数快照，仍缺节点侧查询记录。",
  );
  for (const row of await p.locator(".assess").all()) {
    await row.locator("select").selectOption("covered");
    await row.locator("input").fill("录制可查，待复核");
  }
  await click("确认追加");
  await p.waitForSelector(".heading .investigate");
  await click("开始调查");
  await p.waitForSelector(".canvas svg");
  await click("版本对照");
  await p.waitForSelector(".matrix");
  assert.ok(await p.getByRole("button", { name: "同步游标" }).isDisabled());
  await p.screenshot({ path: out + "/compare.png", fullPage: true });
  await p.setViewportSize({ width: 390, height: 870 });
  assert.equal(
    await p.evaluate(() => document.documentElement.scrollWidth - innerWidth),
    0,
  );
  await p.setViewportSize({ width: 1440, height: 980 });
  await p.waitForURL(/left=.*right=/);
  const pair = p.url();
  await p.locator(".anchor").filter({ hasText: "/rosout" }).first().click();
  await p.waitForSelector(".inspector .kv");
  assert.match(await p.locator(".stamp").innerText(), /1992 ms/);
  await p.goto(pair);
  await p.locator(".anchor").filter({ hasText: "/tf" }).first().click();
  await p.waitForSelector(".inspector .kv");
  await click("人工复核");
  await p.waitForSelector(".opinion");
  await opinion("close", "未取得节点查询返回值，仅按录制侧范围结案。");
  await p.waitForSelector(".heading .closed");
  await p.reload();
  await p.waitForSelector(".heading .closed");
  await opinion(null, "收到现场复查申请");
  await p.waitForSelector(".heading .review");
  assert.equal(await p.locator(".audit").count(), 3);
  console.log(
    "Review, handoff, comparison, evidence links, closure and reopening passed",
  );
}
async function render() {
  const timeout = setTimeout(() => serv.kill(), 90000);
  try {
    const token = await ready;
    browser = await chromium.launch({
      channel:
        process.env.REPORT_BROWSER ||
        (process.platform === "win32" ? "msedge" : "chrome"),
      headless: true,
      chromiumSandbox: true,
    });
    const context = await browser.newContext({
      viewport: { width: 1440, height: 980 },
    });
    const remote = [];
    await context.route("**/*", (route) => {
      const url = new URL(route.request().url());
      if (url.origin === "http://127.0.0.1:" + port) return route.continue();
      remote.push(url.origin);
      return route.abort();
    });
    page = await context.newPage();
    const p = page;
    const failures = [];
    p.on("pageerror", (e) => failures.push(e.message));
    p.on("response", async (r) => {
      if (r.status() >= 400 && !r.url().includes("/session"))
        console.log(r.status(), r.url(), (await r.text()).slice(0, 180));
    });
    p.setDefaultTimeout(12000);
    await p.goto("http://127.0.0.1:" + port);
    await p.waitForSelector("input[type=password]");
    await p.screenshot({ path: out + "/login.png" });
    await p.fill("input[type=password]", token);
    await p.click("form button");
    for (const [folder, name, file] of [
      ["investigation", "tf", "tf"],
      ["transforms", "covered", "motion"],
    ]) {
      await p.click(".crumb button");
      await p.setInputFiles(
        "[name=manifest]",
        "examples/" + folder + "/" + name + ".json",
      );
      await p.setInputFiles(
        "[name=recording]",
        "examples/" + folder + "/" + file + ".mcap",
      );
      if (name === "covered")
        await p.setInputFiles(
          "[name=parameters]",
          "examples/transforms/shift.yaml",
        );
      await p.click("dialog footer .primary");
      await p.waitForSelector("#confirm");
      await p.fill(
        "#confirm input",
        name === "tf"
          ? "导航执行中，底盘输出突然归零"
          : "导航停车 · 核查时序变换与监测信号",
      );
      await p.click("dialog footer .primary");
      await p.click(".heading button.primary");
      await p.waitForSelector(".canvas svg");
      await p.waitForSelector(".inspector .kv");
      await p.screenshot({ path: out + "/" + name + ".png", fullPage: true });
      assert.match(await p.locator(".stamp").innerText(), /2000 ms/);
      const box = await p.locator(".canvas").boundingBox();
      await p.mouse.click(box.x + box.width * 0.56, box.y + 218);
      await p.waitForURL(/evidence=/);
      await p.waitForSelector(".inspector .kv");
      const url = p.url();
      await p.reload();
      await p.waitForSelector(".inspector .kv");
      assert.equal(p.url(), url);
      assert.match(await p.locator(".stamp").innerText(), /2100 ms/);
      await p.locator(".tabs button").nth(1).click();
      await p.waitForSelector(".step");
      await p.locator(".tabs button").first().click();
      await p.waitForSelector(".canvas svg");
      await p.setViewportSize({ width: 390, height: 870 });
      await p.waitForTimeout(350);
      assert.equal(
        await p.evaluate(
          () => document.documentElement.scrollWidth - innerWidth,
        ),
        0,
      );
      await p.screenshot({ path: out + "/mobile.png", fullPage: true });
      await p.setViewportSize({ width: 1440, height: 980 });
      if (name === "tf") await reviewWorkflow(p);
      await p.locator(".bar nav a").first().click();
      await p.waitForSelector("a.listing");
    }
    await p.screenshot({ path: out + "/cases.png" });
    const capture = process.env.WORKBENCH_CAPTURE;
    if (capture) {
      await p.click(".crumb button");
      await p.getByRole("button", { name: "采集证据包" }).click();
      await p.setInputFiles("[name=bundle]", capture);
      await p.click("dialog footer .primary");
      await p.waitForSelector("#confirm .captureCard");
      const card = p.locator("#confirm .captureCard");
      assert.match(await card.innerText(), /离线回放/);
      assert.match(await card.innerText(), /46 条消息/);
      assert.match(await card.innerText(), /时间戳重复/);
      await card.locator("summary").click();
      await p.screenshot({ path: out + "/capture-preview.png" });
      await p.click("dialog footer .primary");
      await p.click(".heading button.primary");
      await p.waitForSelector(".canvas svg");
      await p.reload();
      await p.waitForSelector(".inspector .kv");
      assert.match(await p.locator(".captureCard").innerText(), /离线回放/);
      await p.screenshot({ path: out + "/capture.png", fullPage: true });
      await p.getByRole("button", { name: "人工复核", exact: true }).click();
      await p.waitForSelector(".plan");
      assert.match(await p.locator(".plan").first().innerText(), /里程计/);
      await p.screenshot({ path: out + "/capture-review.png", fullPage: true });
      await p.locator(".opinion input").first().fill("回放复核员");
      await p.locator(".opinion select").first().selectOption("collect");
      await p.locator(".opinion input").last().fill("核对停止前后的连续反馈");
      await p.getByRole("button", { name: "预览决定" }).click();
      await p.getByRole("button", { name: "确认提交" }).click();
      const saving = p.waitForEvent("download");
      await p.getByRole("button", { name: "下载补采单" }).click();
      await (await saving).saveAs(out + "/capture-plan.json");
      const plan = JSON.parse(
        fs.readFileSync(out + "/capture-plan.json", "utf8"),
      );
      assert.equal(plan.purpose, "motion_coverage");
      assert.equal(plan.streams.length, 4);
      console.log(
        "Capture preview, confirmation, investigation and reload passed",
      );
    }
    if (process.env.WORKBENCH_FIELD) {
      await p.locator(".bar nav a").first().click();
      await p.waitForSelector("a.listing");
      await p.click(".crumb button");
      await p.getByRole("button", { name: "采集证据包" }).click();
      await p.setInputFiles("[name=bundle]", process.env.WORKBENCH_FIELD);
      await p.click("dialog footer .primary");
      await p.getByRole("button", { name: "设置时间段与运动对照" }).click();
      await p.fill("#incident [name=start]", "0.62");
      await p.fill("#incident [name=end]", "1.420000001");
      await p.fill("#incident [name=history]", "0.6");
      await p.selectOption("#incident [name=motion]", "stopped");
      await p.fill("#incident [name=ref]", "A03");
      await p.click("#incident summary");
      await p.fill("#incident [name=timeout]", "0.5");
      await p.fill("#incident [name=software]", "synthetic-v1");
      await p.check("#incident [name=aligned]");
      await p.screenshot({ path: out + "/field-editor.png" });
      await p.click("dialog footer .primary");
      await p.waitForSelector(".fieldWindow");
      assert.match(await p.locator(".fieldWindow").innerText(), /2400000001/);
      await p.click("dialog footer .primary");
      await p.click(".heading button.primary");
      await p.waitForSelector(".canvas svg");
      await p.getByRole("button", { name: "人工复核", exact: true }).click();
      await p.waitForSelector(".fieldCompare.agrees");
      assert.match(await p.locator(".fieldCompare").innerText(), /合成标注/);
      await p.screenshot({ path: out + "/field-review.png",fullPage:true });
      await p.getByRole("button", {name:"查看里程计证据"}).click();
      await p.waitForSelector(".inspector .kv");
      assert.match(await p.locator(".stamp").innerText(), /2100 ms/);
      console.log("Field review, precise window and odometry evidence passed");
      const press = (name) => p.getByRole("button", { name, exact: true }).click();
      await press("实验验证");
      await press("批准并入队");
      await press("启动实验");
      await p.waitForSelector(".xp-plot img");
      await p.waitForFunction(() => document.querySelector(".xp-plot img")?.naturalWidth > 0);
      assert.match(await p.locator(".xp-metrics").innerText(), /49 [/] 81/);
      await p.reload();
      await p.waitForSelector(".xp-plot img");
      await p.waitForSelector(".xp-comparison");
      assert.match(await p.locator(".xp-patterns").innerText(), /时间戳重复/);
      assert.match(await p.locator(".xp-patterns").innerText(), /\+320 ms/);
      assert.equal(await p.locator(".xp-comparison tbody tr").count(), 4);
      assert.match(await p.locator(".xp-interpretation").innerText(), /减少 49 个超时检查点/);
      await p.screenshot({ path: out + "/experiment.png", fullPage:true });
      const feedback = p.getByRole("region", { name: "假设复核" });
      assert.match(await feedback.innerText(), /585 ms → 85 ms/);
      await press("查看监控事件");
      await p.waitForSelector(".inspector .kv");
      assert.match(await p.locator(".stamp").innerText(), /1995 ms/);
      await p.goBack();
      await press("查看事件前扫描");
      await p.waitForSelector(".inspector .kv");
      assert.match(await p.locator(".stamp").innerText(), /1980 ms/);
      await p.goBack();
      await press("进入人工复核");
      await p.waitForSelector(".fieldCompare.agrees");
      await p.goBack();
      await feedback.waitFor();
      await press("新建实验");
      await press("20 ms");
      await press("批准并入队");
      p.once("dialog", (d) => d.accept());
      await press("取消实验");
      await p.waitForSelector(".xp-body .xp-cancelled");
      console.log("Experiment approval, run, reload, chart and cancellation passed");
    }
    assert.deepEqual(failures, []);
    assert.deepEqual(remote, []);
    console.log("Browser import, run, timeline and deep links passed");
  } finally {
    clearTimeout(timeout);
  }
}
render()
  .catch(async (e) => {
    console.log(e.message);
    if (page) console.log((await page.locator("body").innerText()).slice(-550));
    process.exitCode = 1;
  })
  .finally(async () => {
    serv.kill();
    if (browser) await browser.close();
  });
