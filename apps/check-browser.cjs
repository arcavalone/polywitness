// Run from the repository root with Playwright and Chrome installed.
const { chromium } = require("playwright");
const fs = require("node:fs"),
  http = require("node:http"),
  path = require("node:path");
const assert = require("node:assert/strict");
const folder = path.join(__dirname, "phone");
const server = http.createServer((req, res) => {
  const file = req.url === "/" ? "index.html" : req.url.slice(1);
  if (!fs.readdirSync(folder).includes(file)) {
    res.writeHead(404);
    res.end();
    return;
  }
  res.setHeader(
    "Content-Type",
    {
      ".html": "text/html",
      ".js": "text/javascript",
      ".png": "image/png",
      ".webmanifest": "application/manifest+json",
    }[path.extname(file)],
  );
  res.end(fs.readFileSync(path.join(folder, file)));
});
async function test(width) {
  const ctx = await chromium.launchPersistentContext("", {
    channel: "chrome",
    viewport: { width, height: 844 },
    hasTouch: true,
    isMobile: true,
  });
  try {
    const p = await ctx.newPage(),
      errors = [];

    if (width === 390) {
      await p.addInitScript(() => {
        // Simulate a parser that passes only key and value to the reviver.
        const parse = JSON.parse;
        JSON.parse = (text, fn) =>
          parse(
            text,
            typeof fn === "function"
              ? function (key, value) {
                  return fn.call(this, key, value);
                }
              : fn,
          );
        delete AbortSignal.any;
        delete AbortSignal.timeout;
        delete Array.prototype.findLast;
      });
    }
    p.setDefaultTimeout(7000);
    p.on("pageerror", (e) => errors.push(e.message));
    const address = "0x" + "0".repeat(39) + "1";
    let count = 0,
      solCalls = 0;
    await ctx.route("**/*", async (route) => {
      const url = new URL(route.request().url());
      if (url.hostname === "127.0.0.1") return route.continue();
      if (url.hostname === "api.mainnet-beta.solana.com") {
        solCalls++;
        assert.equal(route.request().postDataJSON().method, "getBalance");
        return route.fulfill({
          status: 403,
          headers: { "Access-Control-Allow-Origin": "*" },
          body: "",
        });
      }
      if (
        url.hostname === "polymarket.com" &&
        url.searchParams.get("address") === address
      ) {
        return route.fulfill({
          headers: { "Access-Control-Allow-Origin": "*" },
          json: {
            name: "Wallet test",
            profileImage: "https://polymarket.com/not-allowed",
          },
        });
      }
      if (
        url.hostname !== "data-api.polymarket.com" ||
        url.searchParams.get("user") !== address
      ) {
        errors.push("unexpected endpoint");
        return route.abort();
      }
      count++;
      if (count > 14)
        return route.fulfill({
          status: 429,
          headers: { "Access-Control-Allow-Origin": "*" },
          body: "",
        });
      const k = url.pathname.split("/").pop();
      const data = {
        value: { value: 52.38 },
        "user-stats": {
          all_time_pnl: {
            position_pnl: 19.75,
            fees_paid: 0,
            maker_rebate: "0.12",
            taker_rebate: "0.23",
            reward_income: "5.75",
          },
        },
        "user-pnl": { points: [{ timestamp: 4, position_pnl: 0 }] },
        leaderboard: { rank_pnl: 2 },
      }[k] || [
        {
          proxy_wallet: address,
          title: "<img src=x>",
          size: 5,
          usdc_size: "2.34",
          redeemable: true,
          current_value: 0,
          entry_fees_usdc: 1,
          total_cost_usdc: 3,
          entry_cost_usdc: 2,
        },
      ];
      const has_more =
        k === "positions" &&
        url.searchParams.get("status") === "OPEN" &&
        !url.searchParams.has("cursor");
      return route.fulfill({
        headers: { "Access-Control-Allow-Origin": "*" },
        json: {
          data,
          pagination: { has_more, next_cursor: has_more ? "more" : null },
        },
      });
    });
    await p.goto("http://127.0.0.1:" + server.address().port + "/");
    await p.waitForFunction(() => navigator.serviceWorker.controller);
    const session = await ctx.newCDPSession(p);
    console.log((await session.send("Browser.getVersion")).product);
    assert.deepEqual(
      (await session.send("Page.getInstallabilityErrors")).installabilityErrors,
      [],
    );
    assert.deepEqual(errors, []);
    assert.equal(count, 0);
    const fits = async () =>
      assert(
        await p.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
      );
    await fits();
    assert.deepEqual(
      await p.locator(".payments h2:visible").allTextContents(),
      ["Fees", "Rebates", "Redeems", "Rewards"],
    );
    assert(await p.isVisible("#fees"));
    for (const key of ["steps", "bars", "line"]) {
      await p.tap("#as-" + key);
      assert.equal(await p.getAttribute("#as-" + key, "aria-pressed"), "true");
    }
    await p.evaluate(() => scrollTo(0, 0));
    if (process.env.PW_PREVIEWS)
      await p.screenshot({
        path: path.join(process.env.PW_PREVIEWS, "pw08-" + width + ".png"),
        fullPage: width > 740,
      });
    if (width <= 740) {
      await p.tap("#see-payments");
      await p.evaluate(() =>
        document.getElementById("paymentsCard").scrollIntoView(),
      );
      await p.waitForTimeout(200);
      if (process.env.PW_PREVIEWS)
        await p.screenshot({
          path: path.join(
            process.env.PW_PREVIEWS,
            "pw08-payments-" + width + ".png",
          ),
        });
      await p.tap("#see-overview");
    }
    for (const venue of ["hyperliquid", "pumpfun", "polymarket"]) {
      await p.selectOption("#site", venue);
      await p.waitForFunction(
        (v) =>
          document.querySelector("#board").dataset.site === v &&
          !document.querySelector("#board").hidden,
        venue,
      );
      await fits();
      if (process.env.PW_PREVIEWS)
        await p.screenshot({
          path: path.join(
            process.env.PW_PREVIEWS,
            venue + "-" + width + ".png",
          ),
        });
      if (venue === "hyperliquid") {
        for (const period of ["day", "week", "month", "all"]) {
          await p.tap("#range-" + period);
          assert.equal(await p.evaluate(key =>
            Number(points[points.length-1][1]) === Number(shown.changes[key].pnl), period), true);
          assert.match(await p.innerText("#chartTitle"), period === "all" ? /PnL history/ : /Profit since/);
          await fits();
        }
      }
      if (venue !== "polymarket") {
        if (width <= 740) await p.tap("#see-records");
        await p.tap(venue === "pumpfun" ? "#swaps" : "#fills");
        if (venue === "pumpfun") {
          assert.equal(await p.locator("#rows tbody tr").count(), 0);
          await p.tap("#more");
        }
        await p.waitForSelector("#rows tbody tr");
        if (venue === "hyperliquid") {
          const before = await p.innerText("#rows");
          await p.tap("#positions");
          await p.tap("#fills");
          assert.equal(await p.innerText("#rows"), before);
          assert.match(await p.innerText("#rowsNote"), /Read /);
          await p.evaluate(() => showFees([{fee:"-0.25", fee_token:"USDC", time:1}]));
          assert.match(await p.textContent("#spent"), /Received 0.25 USDC/);
        }
        await fits();
      }
    }
    assert.match(await p.evaluate(async () => {
      const old = availableAt;
      availableAt = Date.now() + 5000;
      try {
        await request("stats", "", new AbortController().signal);
      } catch (error) {
        return error.message;
      } finally {
        availableAt = old;
      }
    }), /before contacting Polymarket/);
    assert.equal(count, 0);
    await p.tap("#mode");
    await p.fill("#address", " " + address + " ");
    await p.tap("#load");
    await p.waitForFunction(
      () =>
        document.querySelector("#extrasNote").textContent.includes("read ") &&
        document.querySelector("#name").textContent === "Wallet test",
    );
    assert.equal(count, 13);
    for (const [id, expected] of Object.entries({
      fees: "$0.00",
      rebates: "$0.35",
      redeems: "$2.34",
      rewards: "$5.75",
      pnl: "$19.75",
      portfolio: "$52.38",
    }))
      assert.equal(await p.textContent("#" + id), expected);
    assert((await p.textContent("#ready")).includes("worth $0"));
    assert((await p.textContent("#feesOpen")).includes("largest"));
    if (width <= 740) await p.tap("#see-records");
    await p.evaluate(async () => {
      const savedTime = availableAt;
      const cursor = list.next;
      try {
        availableAt = Date.now() + 5000;
        await loadRows();
        if (!cursor || list.next !== cursor || el("more").hidden) throw Error("Lost page");
        await loadExtras();
        if (!el("extrasNote").textContent.includes("paused")) throw Error("Missing pause");
        for (const name of ["feesOpen","maker","taker","redeemsNote","ready","rewardsCount"]) {
          if (/Loading/.test(el(name).textContent)) throw Error(name);
        }
      } finally { availableAt = savedTime; }
    });
    await p.tap("#more");
    await p.waitForSelector("#more", { state: "hidden" });
    assert.equal(await p.locator("#rows tbody tr").count(), 2);
    assert.equal(await p.locator("#rows img").count(), 0);
    assert(!(await p.content()).includes("NaN"));
    if (width <= 740)
      for (const b of await p.locator("#parts button").all()) {
        await b.tap();
        await fits();
      }
    assert(!p.url().includes(address));
    assert(
      await p.evaluate(
        async () =>
          (await caches.keys()).length === 1 &&
          (await (await caches.open((await caches.keys())[0])).keys()).every(
            (r) =>
              new URL(r.url).origin === location.origin &&
              !new URL(r.url).search,
          ),
      ),
    );
    if (width === 390) {
      await p.waitForTimeout(1550);

      await p.fill("#address", " " + address + " ");
      await p.tap("#load");
      await p.waitForFunction(() =>
        document.querySelector("#status").textContent.includes("busy"),
      );
      assert.equal(count, 15);
      assert(await p.locator("#board").isHidden());

      await p.tap("#reset");
      assert(await p.isVisible("#sample"));
    }
    await p.selectOption("#site", "pumpfun");
    await p.fill("#address", "1".repeat(32));
    await p.tap("#load");
    await p.waitForFunction(() =>
      document.querySelector("#status").textContent.includes("refused"),
    );
    assert.equal(solCalls, 1);
    assert(await p.isHidden("#board"));
    await p.selectOption("#site", "hyperliquid");
    assert.equal(await p.inputValue("#address"), "");
    assert.equal(await p.textContent("#shown"), "");
    await ctx.setOffline(true);
    await p.reload();
    await p.waitForSelector("#pnl");
    assert(await p.isVisible("#sample"));
    assert.equal(await p.locator("html").getAttribute("data-theme"), "light");
    assert.deepEqual(errors, []);
    console.log("Passed", width);
  } finally {
    await ctx.close();
  }
}
server.listen(0, "127.0.0.1", async () => {
  try {
    for (const w of [390, 320, 768, 1440]) await test(w);
  } catch (e) {
    console.error(e);
    process.exitCode = 1;
  } finally {
    server.close();
  }
});
