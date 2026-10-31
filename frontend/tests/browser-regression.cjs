// POL-45: requires task-local Playwright via NODE_PATH, built Next at BASE_URL,
// a fresh synthetic API behind the real Next rewrite, and TILE_PNG (256px PNG).
// Never point this harness at production: it creates synthetic accounts/data.
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const BASE = process.env.BASE_URL,
  OUT = process.env.EVIDENCE_DIR;
assert(BASE?.startsWith("http://127.0.0.1:") && OUT && process.env.TILE_PNG);
fs.mkdirSync(OUT, { recursive: true });
const API = BASE + "/denik/api/v1";
const report = {
  geometry: [],
  scenarios: [],
  pageErrors: [],
  externalBlocked: 0,
};
async function until(fn, label) {
  for (let n = 0; n < 120; n++) {
    if (await fn()) return;
    await new Promise((r) => setTimeout(r, 100));
  }
  throw new Error("Timed out: " + label);
}
async function request(url, method = "GET", data, token) {
  const r = await fetch(API + url, {
    method,
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: "Bearer " + token } : {}),
    },
    body: data ? JSON.stringify(data) : undefined,
  });
  assert(r.ok, `${method} ${url}: ${r.status}`);
  return r.json();
}
async function account(name) {
  const user = "pol45_" + name + "_" + Date.now();
  const password = "Synthetic-only-45!";
  await request("/auth/register", "POST", {
    username: user,
    email: user + "@example.invalid",
    password,
  });
  const t = await request("/auth/login/json", "POST", {
    username: user,
    password,
  });
  const vessel = await request(
    "/vessels",
    "POST",
    { name: "POL45 " + name },
    t.access_token,
  );
  const book = await request(
    "/logbooks",
    "POST",
    {
      vessel_id: vessel.id,
      title: "POL45 " + name,
      is_public: false,
      started_at: "2026-10-31T00:00:00",
    },
    t.access_token,
  );
  return {
    token: t.access_token,
    refresh: t.refresh_token,
    vessel: vessel.id,
    book: book.id,
    user,
    password,
  };
}
async function fill(page, notes) {
  await page.locator("textarea").fill(notes);
  await page.locator("input[type=datetime-local]").fill("2026-10-31T10:00");
  await page.getByRole("button", { name: "Uložit zápis", exact: true }).click();
}
async function geometry(page, label, width) {
  const g = await page.evaluate(() => ({
    viewport: innerWidth,
    scroll: document.documentElement.scrollWidth,
    canvas: (() => {
      const r = document.querySelector("canvas")?.getBoundingClientRect();
      return r ? { width: r.width, height: r.height } : null;
    })(),
  }));
  report.geometry.push({ label, width, ...g });
  if (g.scroll !== width) {
    report.overflow = await page.evaluate(() =>
      Array.from(document.querySelectorAll("body *"))
        .filter((e) => e.getBoundingClientRect().right > innerWidth + 1)
        .map((e) => ({
          tag: e.tagName,
          cls: e.className,
          text: e.textContent.slice(0, 120),
          right: e.getBoundingClientRect().right,
        })),
    );
    await page.screenshot({
      path: path.join(OUT, "overflow.png"),
      fullPage: true,
    });
  }
  assert.equal(g.scroll, width, JSON.stringify({ label, ...g }));
  return g;
}
(async () => {
  let browser;
  try {
    const owner = await account("owner"),
      stranger = await account("stranger");
    browser = await chromium.launch({
      headless: true,
      args: [
        "--no-sandbox",
        "--use-gl=angle",
        "--use-angle=swiftshader",
        "--enable-unsafe-swiftshader",
      ],
    });
    const tile = fs.readFileSync(process.env.TILE_PNG);
    async function context(width, stored = true) {
      const c = await browser.newContext({
        viewport: { width, height: 844 },
        geolocation: { latitude: 38.83, longitude: 20.715 },
        permissions: ["geolocation"],
      });
      await c.route("**/*", (r) => {
        const u = r.request().url();
        if (u.startsWith(BASE + "/")) return r.continue();
        if (/tile\.openstreetmap|openseamap|MapServer\/tile/.test(u))
          return r.fulfill({ contentType: "image/png", body: tile });
        report.externalBlocked++;
        return r.abort();
      });
      if (stored)
        await c.addInitScript(
          (o) => {
            if (location.origin !== o.origin) return;
            localStorage.setItem("token", o.token);
            localStorage.setItem("refresh_token", o.refresh);
            localStorage.setItem("selectedLogbookId", o.book);
            localStorage.setItem("selectedVesselId", o.vessel);
          },
          { ...owner, origin: BASE },
        );
      c.on("page", (p) =>
        p.on("pageerror", (e) => report.pageErrors.push(e.message)),
      );
      return c;
    }
    for (const width of [360, 390, 1440]) {
      console.log("Viewport", width);
      const c = await context(width),
        p = await c.newPage();
      for (const url of ["/denik", "/denik/logbook"]) {
        console.log("Navigate", url);
        await p.goto(BASE + url);
        await p
          .getByRole("button", { name: "Odhlásit", exact: true })
          .waitFor();
        await geometry(p, url, width);
        await p.screenshot({
          path: path.join(
            OUT,
            `${url.endsWith("logbook") ? "logbook" : "home"}-${width}.png`,
          ),
          fullPage: true,
        });
      }
      const tiles = [];
      p.on("request", (r) => {
        if (/tile\.openstreetmap/.test(r.url())) tiles.push(r.url());
      });
      await p.goto(BASE + "/denik/map");
      await p.locator(".maplibregl-canvas").waitFor();
      await p
        .getByText("Načítám trasu a GPS body...")
        .waitFor({ state: "hidden" });
      await until(() => tiles.length > 0, "rendered tile requests");
      const g = await geometry(p, "map", width);
      assert(g.canvas.width >= (width < 1024 ? width - 2 : 1000));
      assert(g.canvas.height >= 350);
      await p.screenshot({
        path: path.join(OUT, `map-${width}.png`),
        fullPage: true,
      });
      await p.waitForTimeout(500);
      const z = (t) => Number(new URL(t).pathname.split("/")[1]);
      const beforeZoom = Math.max(...tiles.map(z));
      const before = tiles.length;
      await p.locator(".maplibregl-ctrl-zoom-in").click();
      await until(
        () => tiles.slice(before).some((t) => z(t) > beforeZoom),
        "pointer zoom increased requested tile zoom",
      );
      report.scenarios.push(
        `map ${width}: tile zoom ${beforeZoom} -> ${Math.max(...tiles.slice(before).map(z))}`,
      );
      const zoom = p.locator(".maplibregl-ctrl-zoom-out");
      await zoom.focus();
      await p.keyboard.press("Enter");
      await p.getByRole("button", { name: "Windy Radar" }).click();
      await geometry(p, "map-windy-open", width);
      await p.locator(".maplibregl-ctrl-zoom-in").click();
      await p.getByRole("button", { name: "Zavřít" }).click();
      await p.getByRole("button", { name: "SeaMap Overlay" }).click();
      await p.getByRole("button", { name: "OSM Style" }).click();
      report.scenarios.push(
        `layout/pointer/keyboard/layers/Windy ${width} PASS`,
      );
      await c.close();
    }
    const c = await context(390),
      p = await c.newPage();
    const newURL =
      BASE +
      `/denik/logbook/new?logbook_id=${owner.book}&vessel_id=${owner.vessel}`;
    await p.goto(newURL);
    await fill(p, "POL45 online form");
    await p.getByText("Zápis byl úspěšně vytvořen! Přesměrovávám...").waitFor();
    assert.equal(
      (
        await request(
          "/entries/logbook/" + owner.book,
          "GET",
          undefined,
          owner.token,
        )
      ).filter((x) => x.notes === "POL45 online form").length,
      1,
    );
    await p.screenshot({
      path: path.join(OUT, "entry-online-390.png"),
      fullPage: true,
    });
    report.scenarios.push("real online form + HTTP readback PASS");
    // Warm the destination and JS before disconnecting; no cold-offline claim.
    await p.goto(BASE + "/denik/logbook");
    await p.getByRole("button", { name: "Odhlásit", exact: true }).waitFor();
    await p.goto(newURL);
    await p.locator("textarea").waitFor();
    await c.setOffline(true);
    await fill(p, "POL45 offline form");
    await p.getByText("Uloženo offline.", { exact: false }).waitFor();
    let queued = await p.evaluate(() =>
      JSON.parse(localStorage.getItem("offline_log_entries")),
    );
    assert.equal(queued.length, 1);
    const offlineID = queued[0].id;
    assert.equal(queued[0].payload.notes, "POL45 offline form");
    await p.screenshot({
      path: path.join(OUT, "entry-offline-390.png"),
      fullPage: true,
    });
    console.log("Offline form queued");
    // Hold the first retry so both rapid online events overlap the same HTTP attempt.
    let posts = 0,
      release,
      started;
    const start = new Promise((r) => (started = r));
    await p.route("**/api/v1/entries/logbook/*", async (r) => {
      if (r.request().method() !== "POST") return r.continue();
      posts++;
      started();
      await new Promise((r) => (release = r));
      await r.abort("failed");
    });
    await c.setOffline(false);
    await p.goto(BASE + "/denik/logbook");
    await p.getByRole("button", { name: "Odhlásit", exact: true }).waitFor();
    await Promise.race([
      start,
      new Promise((_, reject) =>
        setTimeout(
          () =>
            reject(new Error("No sync POST after online logbook hydration")),
          10000,
        ),
      ),
    ]);
    console.log("First sync POST held");
    await p.evaluate(() => {
      window.dispatchEvent(new Event("online"));
      window.dispatchEvent(new Event("online"));
    });
    release();
    await until(async () => {
      const q = await p.evaluate(() =>
        JSON.parse(localStorage.getItem("offline_log_entries")),
      );
      return q.length === 1 && q[0].id === offlineID;
    }, "failed queue retains identity");
    // Wait until the aborted request has settled before intentionally starting retry.
    await p.waitForTimeout(250);
    assert.equal(posts, 1);
    await p.unroute("**/api/v1/entries/logbook/*");
    let retryPosts = 0,
      retryRelease,
      retryStarted;
    const retryStart = new Promise((r) => (retryStarted = r));
    await p.route("**/api/v1/entries/logbook/*", async (r) => {
      if (r.request().method() !== "POST") return r.continue();
      retryPosts++;
      retryStarted();
      await new Promise((r) => (retryRelease = r));
      await r.continue();
    });
    await p.evaluate(() => {
      window.dispatchEvent(new Event("online"));
      window.dispatchEvent(new Event("online"));
    });
    await Promise.race([
      retryStart,
      new Promise((_, reject) =>
        setTimeout(() => reject(new Error("No retry POST")), 10000),
      ),
    ]);
    retryRelease();
    await until(
      () =>
        p.evaluate(
          () =>
            JSON.parse(localStorage.getItem("offline_log_entries")).length ===
            0,
        ),
      "retry drains queue",
    );
    assert.equal(retryPosts, 1);
    const rows = await request(
      "/entries/logbook/" + owner.book,
      "GET",
      undefined,
      owner.token,
    );
    assert.equal(
      rows.filter((x) => x.notes === "POL45 offline form").length,
      1,
    );
    report.scenarios.push(
      "real warm-offline form; two online events; transport failure retains original ID; retry single POST + HTTP readback PASS",
    );
    await c.close();
    // Explicit IDs override stored IDs; denials must neither write nor enter queue.
    for (const [label, query, pattern] of [
      ["missing", "logbook_id=&vessel_id=", /Nebyl vybrán/],
      [
        "invalid",
        `logbook_id=invalid&vessel_id=${owner.vessel}`,
        /Chybí platný/,
      ],
      [
        "unknown",
        `logbook_id=00000000-0000-4000-8000-000000000001&vessel_id=${owner.vessel}`,
        /not found/i,
      ],
      [
        "foreign",
        `logbook_id=${stranger.book}&vessel_id=${stranger.vessel}`,
        /not authorized|access denied|forbidden/i,
      ],
      [
        "mismatch",
        `logbook_id=${owner.book}&vessel_id=${stranger.vessel}`,
        /nepatří/,
      ],
    ]) {
      const c = await context(390),
        p = await c.newPage();
      await p.goto(BASE + "/denik/logbook/new?" + query);
      await fill(p, "POL45 rejected " + label);
      await p.getByText(pattern).waitFor();
      assert.equal(
        await p.evaluate(
          () =>
            JSON.parse(localStorage.getItem("offline_log_entries") || "[]")
              .length,
        ),
        0,
      );
      report.scenarios.push(
        label + " IDs rejected without fallback/queue PASS",
      );
      await c.close();
    }
    const rejected = await request(
      "/entries/logbook/" + owner.book,
      "GET",
      undefined,
      owner.token,
    );
    assert(!rejected.some((x) => x.notes?.startsWith("POL45 rejected")));
    const denied = await context(390),
      dp = await denied.newPage();
    await dp.goto(newURL);
    await dp.route("**/api/v1/entries/logbook/*", (r) =>
      r.fulfill({
        status: 503,
        contentType: "application/json",
        body: JSON.stringify({ detail: "Synthetic HTTP 503" }),
      }),
    );
    await fill(dp, "POL45 rejected HTTP503");
    await dp.getByText("Synthetic HTTP 503", { exact: true }).waitFor();
    assert.equal(
      await dp.evaluate(
        () =>
          JSON.parse(localStorage.getItem("offline_log_entries") || "[]")
            .length,
      ),
      0,
    );
    report.scenarios.push("HTTP503 remains visible without offline queue PASS");
    await denied.close();
    const login = await context(360, false),
      lp = await login.newPage();
    await lp.goto(BASE + "/denik/login");
    await lp.locator("input").nth(0).fill(owner.user);
    await lp.locator("input[type=password]").fill(owner.password);
    await lp.locator("button[type=submit]").click();
    await lp.waitForURL("**/denik");
    await lp.getByRole("button", { name: "Odhlásit", exact: true }).focus();
    await lp.keyboard.press("Enter");
    await lp.waitForURL("**/denik/login");
    assert(
      await lp.evaluate(
        () =>
          !localStorage.getItem("token") &&
          !localStorage.getItem("refresh_token"),
      ),
    );
    report.scenarios.push("360 keyboard logout removes both tokens PASS");
    await login.close();
    assert.deepEqual(report.pageErrors, []);
    report.result = "PASS";
  } catch (e) {
    report.result = "FAIL";
    report.error = e.stack;
    throw e;
  } finally {
    await browser?.close();
    fs.writeFileSync(
      path.join(OUT, "browser-report.json"),
      JSON.stringify(report, null, 2),
    );
    console.log(JSON.stringify(report, null, 2));
  }
})().catch(() => {
  process.exitCode = 1;
});
