// Run with node tests/offline-entries.cjs after npm ci; no browser or network.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const { randomUUID } = require("node:crypto");
const ts = require("typescript");
const code = ts.transpileModule(
  fs.readFileSync("src/lib/offline-entries.ts", "utf8"),
  {
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2022,
    },
  },
).outputText;
const KEY = "offline_log_entries";
const entry = (n) => ({
  logbookId: "synthetic-book",
  payload: { notes: n },
  token: "synthetic-token",
});
function setup(create) {
  const store = new Map();
  const localStorage = {
    getItem: (k) => store.get(k) ?? null,
    setItem: (k, v) => store.set(k, v),
  };
  const exports = {};
  const navigator = { onLine: true };
  vm.runInNewContext(code, {
    exports,
    require: () => ({ entriesApi: { create } }),
    crypto: { randomUUID },
    localStorage,
    navigator,
  });
  return {
    ...exports,
    localStorage,
    navigator,
    rows: () => JSON.parse(store.get(KEY) || "[]"),
  };
}
(async () => {
  let resolve,
    calls = 0;
  const q = setup(() => {
    calls++;
    return new Promise((r) => (resolve = r));
  });
  const id = q.enqueueOfflineEntry(entry("first"));
  const first = q.syncOfflineEntries(),
    second = q.syncOfflineEntries();
  assert.equal(first, second);
  await Promise.resolve();
  assert.equal(calls, 1);
  const later = q.enqueueOfflineEntry(entry("added during HTTP"));
  resolve();
  assert.equal(await first, 1);
  assert.deepEqual(
    q.rows().map((x) => x.id),
    [later],
  );
  assert.notEqual(id, later);
  const retry = q.syncOfflineEntries();
  await Promise.resolve();
  resolve();
  await retry;
  assert.equal(q.rows().length, 0);

  let fail = true,
    attempts = 0;
  const r = setup(async () => {
    attempts++;
    if (fail) throw new TypeError("transport interrupted");
  });
  const original = r.enqueueOfflineEntry(entry("retry identity"));
  await r.syncOfflineEntries();
  assert.equal(r.rows()[0].id, original);
  fail = false;
  await r.syncOfflineEntries();
  assert.equal(r.rows().length, 0);
  assert.equal(attempts, 2);

  let duplicates = 0;
  const d = setup(async () => {
    duplicates++;
  });
  d.localStorage.setItem(
    KEY,
    JSON.stringify([
      { ...entry("same identity"), id: "same" },
      { ...entry("same identity"), id: "same" },
    ]),
  );
  await d.syncOfflineEntries();
  assert.equal(duplicates, 1);
  assert.equal(d.rows().length, 0);

  const legacy = setup(async () => {
    throw new Error("denied");
  });
  legacy.localStorage.setItem(KEY, JSON.stringify([entry("legacy")]));
  await legacy.syncOfflineEntries();
  const legacyID = legacy.rows()[0].id;
  await legacy.syncOfflineEntries();
  assert.equal(legacy.rows()[0].id, legacyID);
  assert.equal(legacy.rows()[0].payload.notes, "legacy");
  legacy.navigator.onLine = false;
  assert.equal(await legacy.syncOfflineEntries(), 0);

  const damaged = setup(async () => assert.fail("must not send"));
  for (const raw of ["{damaged", "{}", "[null]"]) {
    damaged.localStorage.setItem(KEY, raw);
    await assert.rejects(damaged.syncOfflineEntries());
    assert.equal(damaged.localStorage.getItem(KEY), raw);
  }
  console.log(
    "PASS: shared flight, concurrent enqueue, stable retry/legacy IDs, duplicate IDs, offline, damaged storage preservation",
  );
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
