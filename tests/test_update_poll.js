"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

(async () => {
  const pending = [];
  let calls = 0, reloads = 0;
  const elements = { "update-status": { textContent: "Queued" }, "update-detail": { textContent: "" } };
  const context = {
    document: { querySelector: () => ({ dataset: { updateState: "queued" } }), getElementById: id => elements[id] },
    location: { reload: () => reloads++ },
    setTimeout: callback => pending.push(callback),
    fetch: async (url, options) => {
      assert.equal(url, "/rickfiles/update");
      assert.equal(options.credentials, "same-origin");
      calls++;
      if (calls === 1) throw new Error("Temporary restart");
      return { ok: true, text: async () => calls === 2 ? "running" : "success" };
    },
    DOMParser: class {
      parseFromString(state) {
        return { querySelector: () => ({ dataset: { updateState: state } }), getElementById: () => ({ textContent: "Updating" }) };
      }
    }
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../rickfiles-update-poll.js"), "utf8"), context);
  await pending.shift()();
  assert.equal(reloads, 0, "Transient errors must not navigate");
  assert.equal(pending.length, 1, "Transient errors must retry");
  await pending.shift()();
  assert.equal(reloads, 0, "Running jobs must keep the status page visible");
  assert.equal(elements["update-status"].textContent, "Updating");
  await pending.shift()();
  assert.equal(reloads, 1, "Completed jobs refresh after a successful response");
  assert.equal(pending.length, 0);
  console.log("PASS: status polling survives restart errors and refreshes only after completion.");
})().catch(error => { console.error(error); process.exitCode = 1; });
