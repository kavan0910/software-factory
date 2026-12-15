// Records the fallback video of a demo run: walks the demo console (read-only: it only opens pages and tabs, never
// presses an action) while the golden ticket moves. Uses the pilot's own Playwright (no extra install).
//   node demo/record.cjs http://127.0.0.1:8788 FACT-1 out-dir [minutes]
const { chromium } = require(process.env.PLAYWRIGHT_PKG || `${process.env.HOME}/code/pilot-tasktracker/e2e/node_modules/playwright`);

const [base = "http://127.0.0.1:8788", ticket = "FACT-1", out = "demo/recording", minutes = "12"] = process.argv.slice(2);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

(async () => {
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, recordVideo: { dir: out, size: { width: 1440, height: 900 } } });
  const page = await ctx.newPage();
  const go = async (hash, ms = 4000) => { await page.goto(`${base}/console/#/${hash}`); await sleep(ms); };
  const tab = async (name, ms = 3000) => { const t = page.getByRole("tab", { name: new RegExp(`^${name}`) }); if (await t.count()) { await t.first().click(); await sleep(ms); } };
  const state = async () => (await (await fetch(`${base}/api/tickets/${ticket}`)).json()).state;
  const end = Date.now() + Number(minutes) * 60_000;
  // 1) the line, live, while the golden ticket moves (Blueprint, then its Runs page), until it reaches review+
  while (Date.now() < end) {
    const s = await state().catch(() => "");
    await go("blueprint", 6000);
    await go(`runs/${ticket}`, 2500);
    await tab("Timeline", 2500);
    await tab("Agents", 2500);
    if (["monitor", "done", "released"].includes(s)) break;
  }
  // 2) the finished run: thread, artifacts (versioned, commentable), scores
  await go(`runs/${ticket}`, 2000);
  for (const t of ["Thread", "Artifacts", "Scores", "Predictions"]) await tab(t, 3500);
  // 3) the factory's view: dashboard tabs, scorers, benchmarks, definition
  await go("dashboard", 2500);
  for (const t of ["Productivity", "Spending", "Outcomes", "Charters", "Scorers"]) await tab(t, 3500);
  await go("scorers", 4000);
  await go("benchmarks", 4000);
  await go("definition", 3000);
  await ctx.close();
  await browser.close();
  console.log(`recorded to ${out}`);
})().catch((e) => { console.error(e); process.exit(1); });
