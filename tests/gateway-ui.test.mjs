import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";
import vm from "node:vm";

const source = readFileSync(new URL("../src/trail/static/app.js", import.meta.url), "utf8");

function monitor(jobsPath) {
  const calls = [];
  const elements = Object.fromEntries(["status", "refresh", "job-list"].map(id => [id, {
    textContent: "", hidden: false, addEventListener() {}, replaceChildren() {},
  }]));
  const context = {
    document: {
      body: {dataset: {jobsPath}}, hidden: false,
      getElementById: id => elements[id], addEventListener() {},
    },
    fetch: async (url, options) => {
      calls.push({url, options});
      return {ok: true, json: async () => ({jobs: []})};
    },
    setInterval: () => calls.push({timer: true}),
    Date, Set, Map, Promise,
  };
  vm.runInNewContext(source, context, {timeout: 1000});
  return {calls, elements};
}

test("a deployment without a browser gateway makes no requests or polling timer", () => {
  const {calls, elements} = monitor("");
  assert.deepEqual(calls, []);
  assert.equal(elements.refresh.hidden, true);
  assert.match(elements.status.textContent, /authenticated browser gateway/);
});

test("configured monitoring uses the same-origin route with session credentials only", async () => {
  const {calls, elements} = monitor("/private/pipeline/jobs");
  await new Promise(resolve => setImmediate(resolve));
  const request = calls.find(item => item.url);
  assert.equal(request.url, "/private/pipeline/jobs");
  assert.equal(request.options.credentials, "same-origin");
  assert.equal(request.options.method, "GET");
  assert.equal(request.options.headers.Authorization, undefined);
  assert.match(elements.status.textContent, /No pipeline runs yet/);
});
