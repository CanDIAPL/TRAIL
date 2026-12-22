import assert from "node:assert/strict";
import test from "node:test";
import {readFileSync} from "node:fs";
import {createSourceManager} from "../src/trail/static/sources.js";
import {createTrailApp} from "../src/trail/static/app.js";
import {createSourcePalette, catalogSelection, coneSelection, planeRangeSelection, regionSelection, SOURCE_MIME} from "../src/trail/static/source-palette.js";
import {fixtureDocument, fixtureRuntime} from "./trail-dom-fixture.mjs";

const html = readFileSync(new URL("../src/trail/static/index.html", import.meta.url), "utf8").replaceAll("__BASE__", "/launch/trail").replaceAll("__API_PATH__", "/api/pipeline-builder").replaceAll("__JOBS_PATH__", "/api/pipeline-builder/jobs").replaceAll("__SESSION_PATH__", "").replaceAll("__OUTPUT_PATH__", "/workspace").replaceAll("__NAVIGATION__", "");
const response = data => ({ok: true, status: 200, json: async () => data});
const port = (name, type) => ({name, type, cardinality: "one", required: true});
const catalogue = {items: [
  {catalogKey: "table", label: "Gaia", kind: "catalog", scope: "registered catalogue", availability: "selection_required", selection: {kind: "catalog-query", coneSearch: true}, columns: [{name: "ra"}, {name: "dec"}]},
  {catalogKey: "survey", label: "DSS", kind: "image-layer", scope: "saved layer", availability: "selection_required", selection: {kind: "sky-region"}},
  {catalogKey: "cube", label: "Cube", kind: "image-layer", scope: "saved layer", availability: "file", planeRange: {kind: "fits-plane-range-v1"}},
], workspaces: [{id: "saved-id", label: "My saved workspace"}]};

test("source controls reject absent or unbounded selections", () => {
  assert.deepEqual(catalogSelection("ra,dec,ra", 5), {kind: "catalog-query", columns: ["ra", "dec"], limit: 5});
  assert.throws(() => catalogSelection("ra", 5001));
  assert.throws(() => catalogSelection("", 10));
  assert.throws(() => catalogSelection("ra", 1.5));
  assert.equal(coneSelection("", "", ""), undefined);
  assert.throws(() => coneSelection("0", "0", ""));
  assert.throws(() => coneSelection("0", "0", "3601"));
  assert.deepEqual(coneSelection("1", "0", "20"), {ra_deg: 1, dec_deg: 0, radius_arcsec: 20});
  assert.deepEqual(planeRangeSelection("0", "4", "2"), {kind: "fits-plane-range-v1", start: 0, stop: 4, step: 2});
  assert.throws(() => planeRangeSelection("", "4", "2"));
  assert.throws(() => planeRangeSelection("0", "257", "1"));
  assert.throws(() => planeRangeSelection("0", "4", "1.5"));
  assert.throws(() => regionSelection("", "0", "1"));
  assert.throws(() => regionSelection("360", "0", "1"));
  assert.deepEqual(regionSelection("0", "-90", "0.02"), {kind: "sky-region", ra: 0, dec: -90, fov: 0.02});
});

test("catalog and survey cards are draggable source nodes and use owned source inspection", async () => {
  const calls = [], sourceId = "source-1234567890ab1234567890ab";
  let finishStale;
  const runtime = fixtureRuntime(html, async (url, options) => {
    calls.push({url, options});
    if (url.endsWith("/adapters")) return response({adapters: [
      {id: "candiapl.source.v1", label: "Source", inputs: [], outputs: [port("value", "file")]},
      {id: "sample.target", label: "Sink", inputs: [port("catalog", "object")], outputs: []},
    ]});
    if (url.endsWith("/types")) return response({types: [], baseTypes: []});
    if (url.includes("/session/identity")) return response({csrf_token: "fixture"});
    if (url.includes("/sources/catalog")) return response(catalogue);
    if (url.endsWith("/sources")) {
      if (JSON.parse(options.body).selection?.cone?.radius_arcsec === 25)
        return new Promise(resolve => { finishStale = () => resolve(response({source: {id: sourceId}})); });
      return response({source: {id: sourceId}});
    }
    if (url.endsWith("/inspect")) {
      const isTable = JSON.parse(calls.findLast(entry => entry.url.endsWith("/sources")).options.body).catalogKey === "table";
      return response({source: {id: sourceId, label: isTable ? "Gaia" : "DSS"}, inspection: {format: isTable ? "table" : "fits"}, suggestedPort: port("value", isTable ? "object" : "file")});
    }
    return response({valid: true, runnable: true, connections: [], errors: [], warnings: []});
  });
  try {
    createTrailApp(runtime.doc, runtime.browser); await runtime.settle();
    const details = runtime.doc.querySelector(".source-palette");
    assert.equal(calls.some(call => call.url.includes("/sources/catalog")), false);
    details.open = true; details.dispatch("toggle"); await runtime.settle();
    const workspace = details.querySelector("select");
    workspace.value = "saved-id"; workspace.dispatch("change"); await runtime.settle();
    assert.ok(calls.some(call => call.url.endsWith("sources/catalog?workspaceSessionId=saved-id")));
    assert.match(details.textContent, /Catalog tables.*Gaia.*Images & cubes.*DSS/);
    const cards = details.querySelectorAll(".palette-source"), viewport = runtime.doc.getElementById("graph-viewport");
    const data = new Map(), transfer = {types: [SOURCE_MIME], setData: (key, value) => data.set(key, value), getData: key => data.get(key)};
    assert.equal(cards[0].draggable, true);
    cards[0].dispatch("dragstart", {dataTransfer: transfer});
    assert.equal(viewport.dispatch("dragover", {dataTransfer: transfer}).defaultPrevented, true);
    viewport.dispatch("drop", {dataTransfer: transfer, clientX: 400, clientY: 150});
    const source = runtime.doc.querySelector(".source-node");
    assert.equal(source.querySelectorAll('[data-direction="input"]').length, 0);
    assert.equal(source.querySelectorAll('[data-direction="output"]').length, 1);
    assert.match(source.style.transform, /285px, 125px/);
    const picker = runtime.doc.querySelector(".source-dialog");
    assert.equal(picker.open, true);
    assert.equal(picker.querySelector(".source-picker-content label input").value, "ra, dec");
    const cone = picker.querySelectorAll(".source-query-cone input");
    cone[0].value = "1"; cone[1].value = "0"; cone[2].value = "20";
    picker.querySelector(".source-picker-content button").click(); await runtime.settle();
    const query = calls.findLast(call => call.url.endsWith("/sources"));
    assert.deepEqual(JSON.parse(query.options.body), {kind: "catalog", catalogKey: "table", workspaceSessionId: "saved-id", selection: {kind: "catalog-query", columns: ["ra", "dec"], limit: 100, cone: {ra_deg: 1, dec_deg: 0, radius_arcsec: 20}}});
    assert.equal(query.options.credentials, "same-origin");
    assert.equal(query.options.headers["X-CSRF-Token"], "fixture");
    const use = picker.querySelectorAll(".form-actions button").find(button => button.textContent === "Use for runs");
    assert.ok(use && !use.disabled);
    cone[2].focus(); cone[2].value = "25"; cone[2].dispatch("input");
    assert.equal(use.disabled, true, "edited cone must disarm the prior inspected snapshot");
    assert.ok(runtime.doc.activeElement === cone[2], "editing keeps control focus");
    picker.querySelector(".source-picker-content button").click(); await runtime.settle();
    const newer = calls.findLast(call => call.url.endsWith("/sources"));
    assert.equal(JSON.parse(newer.options.body).selection.cone.radius_arcsec, 25);
    assert.ok(finishStale);
    cone[2].value = "30"; cone[2].dispatch("input");
    const priorInspections = calls.filter(call => call.url.endsWith("/inspect")).length;
    finishStale(); await runtime.settle();
    assert.equal(use.disabled, true, "late old selection must stay disarmed");
    assert.equal(calls.filter(call => call.url.endsWith("/inspect")).length, priorInspections);
    assert.ok(runtime.doc.activeElement === cone[2]);
    picker.querySelector(".source-picker-content button").click(); await runtime.settle();
    assert.equal(JSON.parse(calls.findLast(call => call.url.endsWith("/sources")).options.body).selection.cone.radius_arcsec, 30);
    assert.equal(use.disabled, false);
    picker.querySelector(".form-actions button").click(); picker.dispatch("close");
    assert.equal(picker.open, false);
    cards.find(card => card.textContent === "DSS").click();
    const fields = picker.querySelectorAll(".source-picker-content input");
    fields[0].value = "1"; fields[1].value = "-1";
    picker.querySelector(".source-picker-content button").click(); await runtime.settle();
    const region = calls.findLast(call => call.url.endsWith("/sources"));
    assert.deepEqual(JSON.parse(region.options.body).selection, {kind: "sky-region", ra: 1, dec: -1, fov: 0.02});
    fields[0].focus(); fields[0].value = "2"; fields[0].dispatch("input");
    assert.equal(use.disabled,true,"edited image region invalidates prior FITS");
    assert.ok(runtime.doc.activeElement === fields[0]);
    picker.querySelector(".source-picker-content button").click(); await runtime.settle();
    assert.equal(JSON.parse(calls.findLast(call => call.url.endsWith("/sources")).options.body).selection.ra,2);
    assert.equal(use.disabled,false);
    picker.querySelector(".form-actions button").click(); picker.dispatch("close");
    assert.equal(runtime.doc.querySelectorAll(".source-node").length, 2);
    cards.find(card => card.textContent === "Cube").click();
    assert.match(picker.textContent, /Use whole FITS file.*Select spectral planes/);
    const planes = picker.querySelectorAll(".source-plane-range input");
    assert.deepEqual(planes.map(field => field.value), ["0", "", "1"]);
    planes[1].value = "5"; planes[2].value = "2";
    picker.querySelector(".source-plane-range button").click(); await runtime.settle();
    const cube = calls.findLast(call => call.url.endsWith("/sources"));
    assert.deepEqual(JSON.parse(cube.options.body), {kind: "catalog", catalogKey: "cube", workspaceSessionId: "saved-id",
      selection: {kind: "fits-plane-range-v1", start: 0, stop: 5, step: 2}});
    planes[1].value = "7"; planes[1].dispatch("input");
    assert.equal(use.disabled,true,"edited spectral range invalidates prior FITS");
    picker.querySelector(".source-plane-range button").click(); await runtime.settle();
    assert.equal(JSON.parse(calls.findLast(call => call.url.endsWith("/sources")).options.body).selection.stop,7);
    assert.equal(use.disabled,false);
    picker.querySelector(".form-actions button").click(); picker.dispatch("close");
    assert.equal(runtime.doc.querySelectorAll(".source-node").length, 3);
    assert.equal(calls.some(call => call.url.endsWith("/jobs") && call.options.method === "POST"), false);
  } finally {runtime.restore();}
});

test("the data library separates identical Gaia labels by provider and retains exact drag identity", async () => {
  const doc = fixtureDocument("<html><body><div id='mount'></div></body></html>");
  const payload = {items: [
    {catalogKey: "configured:gaia", label: "Gaia DR3", kind: "catalog", scope: "SILKEN catalogues"},
    {catalogKey: "registered:gaia", label: "Gaia DR3", kind: "catalog", scope: "registered SILKEN catalogues"},
    {catalogKey: "des", label: "DES DR2", kind: "catalog", scope: "SILKEN catalogues"},
    {catalogKey: "image", label: "DSS", kind: "image-layer", scope: "Saved images"},
  ]};
  const added = [];
  const mount = doc.getElementById("mount");
  createSourcePalette({document: doc, root: mount, load: async () => payload, onAdd: item => added.push(item.catalogKey)});
  const details = mount.querySelector("details"); details.open = true; details.dispatch("toggle"); await Promise.resolve();
  let cards = mount.querySelectorAll(".palette-source");
  assert.equal(cards.length, 4);
  assert.match(cards[0].textContent, /DES DR2/);
  const [gaiaA, gaiaB] = cards.filter(card => card.textContent.includes("Gaia DR3"));
  assert.notEqual(gaiaA.getAttribute("aria-label"), gaiaB.getAttribute("aria-label"));
  assert.match(gaiaA.textContent + gaiaB.textContent, /registered SILKEN catalogues/);
  mount.querySelectorAll(".source-kind")[1].click();
  assert.equal(mount.querySelectorAll(".palette-source").length, 3);
  const provider = mount.querySelectorAll("select").find(node => node.getAttribute("aria-label") === "Source scope");
  provider.value = "registered SILKEN catalogues"; provider.dispatch("change");
  cards = mount.querySelectorAll(".palette-source");
  assert.equal(cards.length, 1);
  let drag;
  cards[0].dispatch("dragstart", {dataTransfer: {setData: (type, key) => {drag = [type, key];}}});
  assert.deepEqual(drag, [SOURCE_MIME, "registered:gaia"]);
  cards[0].click(); assert.deepEqual(added, ["registered:gaia"]);
  provider.value = ""; provider.dispatch("change");
  const sort = mount.querySelectorAll("select").find(node => node.getAttribute("aria-label") === "Sort data sources");
  sort.value = "za"; sort.dispatch("change");
  assert.match(mount.querySelector(".palette-source").textContent, /Gaia/);
  mount.querySelectorAll(".source-kind")[2].click();
  const find = mount.querySelector('input');
  find.value = "saved images"; find.dispatch("input");
  assert.deepEqual(mount.querySelectorAll(".palette-source").map(card => card.textContent), ["DSS"]);
});

test("data source refresh shows actionable identity errors and only retries when clicked", async () => {
  const calls = [];
  const failures = [
    [async () => ({ok: true, status: 200, json: async () => {throw new SyntaxError("Unexpected end of JSON input");}}), "temporarily unavailable"],
    [async () => ({ok: true, status: 200, json: async () => null}), "temporarily unavailable"],
    [async () => ({ok: true, status: 200, json: async () => ({csrf_token: " ", message: "untrusted upstream body"})}), "temporarily unavailable"],
    [async () => ({ok: false, status: 401, json: async () => {throw new Error("untrusted upstream body");}}), "Launch or open a SILKEN workspace"],
    [async () => ({ok: false, status: 403, json: async () => {throw new Error("untrusted upstream body");}}), "Launch or open a SILKEN workspace"],
    [async () => ({ok: false, status: 503, json: async () => ({message: "untrusted upstream body"})}), "temporarily unavailable"],
    [async () => {throw new TypeError("internal upstream host unavailable");}, "temporarily unavailable"],
  ];
  let identity = failures[0][0];
  const runtime = fixtureRuntime(html, async (url, options) => {
    calls.push({url, options});
    if (url.endsWith("/adapters")) return response({adapters: []});
    if (url.endsWith("/types")) return response({types: []});
    if (url.endsWith("/session/identity")) return identity();
    if (url.includes("/sources/catalog")) return response(catalogue);
    return response({});
  });
  try {
    createTrailApp(runtime.doc, runtime.browser); await runtime.settle();
    const details = runtime.doc.querySelector(".source-palette"), status = details.querySelector('[role="status"]');
    const refresh = details.querySelectorAll("button").find(item => item.getAttribute("aria-label") === "Refresh data sources");
    for (const [idx, [reply, expected]] of failures.entries()) {
      identity = reply;
      if (!idx) {details.open = true; details.dispatch("toggle");} else refresh.click();
      await runtime.settle(); await runtime.settle();
      const link = status.querySelector(".source-open-workspace");
      if (idx === 3 || idx === 4) {
        assert.match(status.textContent, /Launch or open a SILKEN workspace. Sign in if asked/);
        assert.equal(status.querySelectorAll(".source-open-workspace").length, 1);
        assert.equal(link.getAttribute("href"), "/workspace");
        assert.equal(link.getAttribute("target"), "_blank");
        assert.equal(link.getAttribute("rel"), "noopener noreferrer");
        assert.equal(link.textContent, "Open SILKEN");
        assert.ok(link.querySelector("svg"));
        const pipelineName = runtime.doc.querySelector("#pipeline-id");
        pipelineName.value = "unsaved_source_example";
        pipelineName.dispatch("change");
        const prior = calls.length, event = link.dispatch("click");
        assert.equal(event.defaultPrevented, false);
        assert.equal(calls.length, prior, "The link must not auto-retry or launch a workspace.");
        assert.equal(pipelineName.value, "unsaved_source_example");
      } else {
        assert.match(status.textContent, new RegExp(expected));
        assert.match(status.textContent, /retry loading data sources/);
        assert.equal(link, null);
      }
      assert.doesNotMatch(status.textContent, /Unexpected end|untrusted|internal upstream/i);
      assert.equal(refresh.disabled, false);
      assert.equal(calls.filter(call => call.url.endsWith("/session/identity")).length, idx + 1);
    }
    assert.equal(calls.some(call => call.url.includes("/sources/catalog")), false);
    identity = async () => response({csrf_token: "healthy"});
    refresh.click(); await runtime.settle(); await runtime.settle();
    assert.equal(calls.filter(call => call.url.includes("/sources/catalog")).length, 1);
    assert.match(details.textContent, /Gaia.*DSS/);
  } finally {runtime.restore();}
});

test("bound input picker merges the two closed-session responses into one accessible, safe link", async () => {
  const id = "source-1234567890ab1234567890ab", calls = [], replies = [];
  const state = {ownerEpoch:1, revision:7, configuration:{parameters:{Science:{sourceId:id}}}};
  const snapshot = JSON.stringify(state);
  let ready = false, denyFile = false, binds = 0;
  const runtime = fixtureRuntime(html, async (url, options) => {
    calls.push({url,options});
    if (url.endsWith("/session/identity")) {
      if (ready) return response({csrf_token:"current-identity"});
      return new Promise(done => replies.push(done));
    }
    assert.equal(url,"/workspace/api/ide/tree");
    if (denyFile) return {ok:false,status:403,json:async()=>({message:"This folder is not readable."})};
    return response({path:"/arc",children:[]});
  });
  const denied = status => ({ok:false,status,json:async()=>{throw new Error("raw upstream response must not be read");}});
  try {
    const manager = createSourceManager({document:runtime.doc,basePath:"/workspace",getState:()=>state,onBind:()=>{binds++;}});
    manager.open({id:"Science",outputs:[port("value","file")]});
    await runtime.settle();
    assert.equal(replies.length,2,"Default ARC browse and restore read only the current identity.");
    const dialog=runtime.doc.querySelector(".source-dialog");
    replies[1](denied(403));
    await runtime.settle(); await runtime.settle();
    const link = dialog.querySelector(".source-open-workspace");
    replies[0](denied(401));
    await runtime.settle(); await runtime.settle();
    assert.equal(dialog.querySelectorAll(".source-open-workspace").length,1);
    assert.equal(dialog.querySelector(".source-open-workspace"),link,"The second response must not replace the focusable link.");
    assert.equal(dialog.querySelectorAll('[role="status"]').filter(node => /Launch or open a SILKEN workspace/.test(node.textContent)).length,1);
    assert.equal(dialog.querySelector("[data-saved-source-status]").hidden,true);
    assert.equal(link.getAttribute("href"),"/workspace");
    assert.equal(link.getAttribute("target"),"_blank");
    assert.equal(link.getAttribute("rel"),"noopener noreferrer");
    assert.ok(link.querySelector("svg"));
    link.click(); await runtime.settle();
    assert.equal(calls.length,2,"Only the user may explicitly retry; the link does not run source operations.");
    assert.equal(dialog.open,true);
    assert.equal(JSON.stringify(state),snapshot);
    assert.equal(binds,0);
    ready=true; denyFile=true;
    const browse = dialog.querySelectorAll("button").find(button => button.textContent==="Browse");
    browse.click(); await runtime.settle(); await runtime.settle();
    assert.equal(dialog.querySelector(".source-open-workspace"),null);
    assert.match(dialog.textContent,/This folder is not readable/,"A data ACL remains a file error, not a connection prompt.");
    assert.equal(calls.filter(x=>x.url.endsWith("/api/ide/tree")).length,1);
    assert.equal(binds,0);
  } finally {runtime.restore();}
});

test("source connection guidance refuses any unapproved workspace href", async () => {
  for (const workspacePath of ["//elsewhere.invalid/workspace","/workspace/archive",""]) {
    const doc = fixtureDocument('<html><body><div id="palette"></div></body></html>');
    const root = doc.getElementById("palette");
    createSourcePalette({document:doc,root,workspacePath,onAdd(){throw Error("Do not add a source");},
      load:async()=>{throw Object.assign(new Error("closed"),{code:"silken-workspace-required"});}});
    const details = root.querySelector("details");
    details.open=true; details.dispatch("toggle"); await Promise.resolve();
    assert.match(details.querySelector('[role="status"]').textContent,/Launch or open a SILKEN workspace/);
    assert.equal(details.querySelector("a"),null);
  }
});

test("identity failure cannot submit or replay data requests or use a stale account token", async () => {
  const calls = [], sourceId = "source-1234567890ab1234567890ab";
  let resolveOldJSON, ownerEpoch = 1, reply = () => ({ok: true, status: 200, json: () => new Promise(resolve => {resolveOldJSON = resolve;})});
  const runtime = fixtureRuntime(html, async (url, options) => {
    calls.push({url, options});
    return url.endsWith("/session/identity") ? reply() : response({observed: true});
  });
  try {
    const manager = createSourceManager({document: runtime.doc, basePath: "/workspace", getState: () => ({ownerEpoch})});
    const oldRequest = assert.rejects(manager.inspect(sourceId), {name: "AbortError"});
    await runtime.settle();
    ownerEpoch++;
    reply = () => ({ok: false, status: 503});
    await assert.rejects(manager.inspect(sourceId), /temporarily unavailable/);
    resolveOldJSON({csrf_token: "old-owner-token"});
    await oldRequest;
    assert.deepEqual(calls.map(call => call.url), ["/workspace/session/identity", "/workspace/session/identity"]);
    reply = () => response({csrf_token: "current-owner-token"});
    await manager.inspect(sourceId);
    const posts = calls.filter(call => call.options.method === "POST");
    assert.equal(posts.length, 1);
    assert.equal(posts[0].options.headers["X-CSRF-Token"], "current-owner-token");
    ownerEpoch++;
    reply = () => ({ok: false, status: 401});
    await assert.rejects(manager.inspect(sourceId), /Launch or open a SILKEN workspace/);
    assert.equal(calls.filter(call => call.options.method === "POST").length, 1);
  } finally {runtime.restore();}
});


test("a failed or invalid catalog reinspection clears stale preview without rebinding saved data", async () => {
  const sourceId = "source-1234567890ab1234567890ab";
  let selectionRequests = 0, binds = 0;
  const runtime = fixtureRuntime(html, async url => {
    if (url.includes("/session/identity")) return response({csrf_token: "fixture"});
    if (url.endsWith("/sources")) {
      selectionRequests++;
      if (selectionRequests === 2) return {ok:false,status:503,json:async()=>({message:"The connected workspace could not read this source."})};
      return response({source:{id:sourceId}});
    }
    if (url.endsWith("/inspect")) return response({source:{id:sourceId,label:"Observed sample"},inspection:{format:"table"},suggestedPort:port("value","object")});
    throw new Error("Unexpected request " + url);
  });
  try {
    const manager = createSourceManager({document:runtime.doc,basePath:"/workspace",getState:()=>({ownerEpoch:0}),onBind:()=>{binds++;}});
    manager.openCatalogueItem({id:"gaia",outputs:[port("value","file")]},catalogue.items[0],"saved-id");
    const dialog = runtime.doc.querySelector(".source-dialog");
    const cols=dialog.querySelector(".source-picker-content label input");
    const inspect=dialog.querySelector(".source-picker-content button");
    const use=dialog.querySelector(".form-actions button");
    assert.ok(cols && inspect && use);
    cols.value="ra, dec";
    inspect.click(); await new Promise(resolve=>setImmediate(resolve));
    assert.match(dialog.textContent,/Observed sample/); assert.equal(use.disabled,false);
    inspect.click(); await new Promise(resolve=>setImmediate(resolve));
    assert.match(dialog.textContent,/workspace could not read/); assert.doesNotMatch(dialog.textContent,/Observed sample/); assert.equal(use.disabled,true);
    inspect.click(); await new Promise(resolve=>setImmediate(resolve));
    assert.match(dialog.textContent,/Observed sample/); assert.equal(use.disabled,false);
    cols.value="";
    inspect.click(); await new Promise(resolve=>setImmediate(resolve));
    assert.doesNotMatch(dialog.textContent,/Observed sample/); assert.equal(use.disabled,true);
    assert.equal(selectionRequests,3); assert.equal(binds,0);
  } finally {runtime.restore();}
});


test("source search accepts unordered terms across label, scope and format without refetching", async () => {
  const doc=fixtureDocument('<html><body><section id="mount"></section></body></html>');
  const data=[
    {catalogKey:"a",label:"Northern nebula mosaic",kind:"image-layer",scope:"Current saved workspace",formatHint:"FITs"},
    {catalogKey:"b",label:"Northern nebula catalogue",kind:"catalog-table",scope:"SILKEN catalogues",formatHint:"JSON"},
    {catalogKey:"c",label:"Southern nebula cube",kind:"image-layer",scope:"Current saved workspace",formatHint:"FITS"},
  ];
  const mount=doc.getElementById("mount");let loads=0;
  createSourcePalette({document:doc,root:mount,load:async()=>{loads++;return {items:data};},onAdd(){}});
  const details=mount.querySelector("details");
  details.open=true;details.dispatch("toggle");await Promise.resolve();
  const field=mount.querySelector("input");
  const query=text=>{field.value=text;field.dispatch("input");return mount.querySelectorAll(".palette-source").map(button=>button.textContent)};
  assert.deepEqual(query("  FITS   north  workspace  "),["Northern nebula mosaic"]);
  assert.deepEqual(query("north workspace fits"),["Northern nebula mosaic"]);
  assert.deepEqual(query("north fits json"),[]);
  assert.deepEqual(query("north"),["Northern nebula catalogue","Northern nebula mosaic"]);
  const scope=mount.querySelectorAll("select").find(node => node.getAttribute("aria-label") === "Source scope");
  assert.equal(scope.getAttribute("aria-label"),"Source scope");
  assert.equal(scope.children[0].textContent,"All scopes");
  const classes=mount.querySelectorAll(".source-kind");
  classes[1].click();
  assert.deepEqual(query("workspace fits"),[]);
  classes[2].click();
  assert.deepEqual(query("workspace fits"),["Northern nebula mosaic","Southern nebula cube"]);
  assert.equal(loads,1);
});

test("SILKEN picker lists returned saved workspaces and binds only their scoped row", async () => {
  const requests=[], sid="source-1234567890ab1234567890ab", ws="euclid-disposable";
  const runtime=fixtureRuntime(html,async (url,options)=>{
    requests.push({url,options});
    if(url.includes("/session/identity"))return response({csrf_token:"fixture"});
    if(url.endsWith("/sources/catalog"))return response({items:[],workspaces:[{id:ws,label:"Euclid disposable"}]});
    if(url.endsWith("/sources/catalog?workspaceSessionId="+ws))return response({items:[{catalogKey:"workspace-table:mer",kind:"catalog-table",label:"Euclid public MER row",availability:"table"}],workspaces:[{id:ws,label:"Euclid disposable"}]});
    if(url.endsWith("/sources"))return response({source:{id:sid}});
    if(url.endsWith("/inspect"))return response({source:{id:sid,label:"Euclid MER selected"},inspection:{format:"table"},compatibility:{status:"compatible"}});
    throw new Error("Unexpected request "+url);
  });
  try {
    const state={ownerEpoch:0,samples:{},configuration:{parameters:{}}};
    const manager=createSourceManager({document:runtime.doc,basePath:"/workspace",getState:()=>state,onBind:()=>{throw new Error("Unexpected bind");}});
    manager.open({id:"rows",outputs:[port("value","table")]});
    const dialog=runtime.doc.querySelector(".source-dialog");
    const tick=()=>new Promise(resolve=>setImmediate(resolve));
    [...dialog.querySelectorAll(".source-tabs button")].find(b=>b.dataset.tab==="silken").click();
    await tick();
    const select=dialog.querySelector("select");
    assert.deepEqual([...select.children].map(option=>option.value),["",ws]);
    assert.equal(select.parentElement.hidden,false);
    assert.equal(select.value,"");
    assert.doesNotMatch(dialog.textContent,/Euclid public MER row/);
    assert.equal(requests.filter(r=>r.options?.method==="POST" && r.url.includes("/api/trail/sources")).length,0);
    select.value=ws; select.dispatch("change"); await tick();
    assert.equal(dialog.querySelector("select").value,ws);
    assert.equal(requests.filter(r=>r.options?.method==="POST" && r.url.includes("/api/trail/sources")).length,0);
    dialog.querySelector(".source-catalogue-item button").click(); await tick();
    assert.deepEqual(JSON.parse(requests.find(r=>r.url.endsWith("/sources")).options.body),{kind:"catalog",catalogKey:"workspace-table:mer",workspaceSessionId:ws});
    assert.match(dialog.textContent,/Euclid MER selected/);
  } finally {runtime.restore();}
});


test("fixed schema run binding waits for a compatible inspection or explicit schema choice", async ()=>{
  const sid="source-1234567890ab1234567890ab"; let binds=0, compatibility="unverified";
  const rt=fixtureRuntime(html,async url=>{
    if(url.includes("/session/identity"))return response({csrf_token:"csrf"});
    if(url.endsWith("/sources")) return response({source:{id:sid}});
    if(url.endsWith("/inspect"))return response({source:{id:sid,label:"MER row"},inspection:{format:"table"},compatibility:{status:compatibility,issues:compatibility==="compatible"?[]:[{message:"Coordinate units not verified"}]},suggestedPort:port("value","table")});
    throw new Error("Unexpected route "+url);
  });
  try{
    const manager=createSourceManager({document:rt.doc,basePath:"/workspace",getState:()=>({ownerEpoch:0}),onBind:()=>binds++});
    const tool={id:"rows",outputs:[{...port("value","table"),units:"deg"}]};
    manager.openCatalogueItem(tool,{catalogKey:"mer",label:"MER",availability:"table",kind:"catalog-table"},"fresh");
    const d=rt.doc.querySelector(".source-dialog"), tick=()=>new Promise(r=>setImmediate(r));
    await tick();
    const use=d.querySelector(".form-actions button"), observed=d.querySelector(".form-actions input");
    assert.match(d.textContent,/does not yet match/);assert.equal(use.disabled,true);
    use.click();assert.equal(binds,0);
    observed.checked=true;observed.dispatch("change");assert.equal(use.disabled,false);
    observed.checked=false;observed.dispatch("change");assert.equal(use.disabled,true);
    compatibility="incompatible";
    manager.openCatalogueItem(tool,{catalogKey:"mer",label:"MER",availability:"table",kind:"catalog-table"},"fresh");
    await tick(); assert.equal(use.disabled,true);
    [...d.querySelectorAll(".source-modes button")].find(button=>button.dataset.mode==="sample").click();
    assert.equal(use.disabled,false); assert.match(use.textContent,/Keep test sample/);
    compatibility="compatible";
    manager.openCatalogueItem(tool,{catalogKey:"mer",label:"MER",availability:"table",kind:"catalog-table"},"fresh");
    await tick(); assert.equal(use.disabled,false);
  }finally{rt.restore();}
});

test("source groups switch between kind and scope without losing sort, search or drag identity", async () => {
  const doc = fixtureDocument('<html><body><div id="mount"></div></body></html>');
  const root = doc.getElementById("mount");
  let loads = 0;
  const items = [
    {catalogKey: "a-table", label: "Field 10", scope: "Scope A", kind: "catalog", formatHint: "CSV"},
    {catalogKey: "b-table", label: "Field 2", scope: "Scope B", kind: "catalog", formatHint: "FITS"},
    {catalogKey: "a-image", label: "Image 2", scope: "Scope A", kind: "image-layer", formatHint: "FITS"},
    {catalogKey: "b-image", label: "Image 10", scope: "Scope B", kind: "image-layer", formatHint: "FITS"},
  ];
  const palette = createSourcePalette({document: doc, root, load: async () => {loads++; return {items};}, onAdd() {}});
  const details = root.querySelector(".source-palette");
  const refresh = async () => {details.open = true; details.dispatch("toggle"); await Promise.resolve();};
  await refresh();
  const control = (tag, label) => root.querySelectorAll(tag).find(node => node.getAttribute("aria-label") === label);
  const groups = () => root.querySelectorAll(".source-group-heading").map(node => node.textContent);
  const cards = () => root.querySelectorAll(".palette-source");
  const names = () => cards().map(node => node.textContent);
  const select = (node, value) => {node.value = value; node.dispatch("change");};
  const grouping = control("select", "Group data sources"), sort = control("select", "Sort data sources");
  const search = control("input", "Find tables or layers");
  assert.equal(grouping.value, "kind");
  assert.deepEqual(groups(), ["Catalog tables2", "Images & cubes2"]);
  assert.deepEqual(names(), ["Field 2", "Field 10", "Image 2", "Image 10"]);
  select(grouping, "scope");
  assert.deepEqual(groups(), ["Scope A2", "Scope B2"]);
  assert.deepEqual(names(), ["Field 10", "Image 2", "Field 2", "Image 10"]);
  select(sort, "za");
  assert.deepEqual(names(), ["Image 2", "Field 10", "Image 10", "Field 2"]);
  search.value = "fits scope b"; search.dispatch("input");
  assert.deepEqual(groups(), ["Scope B2"]);
  assert.deepEqual(names(), ["Image 10", "Field 2"]);
  const drag = new Map();
  cards()[0].dispatch("dragstart", {dataTransfer: {setData: (key, value) => drag.set(key, value)}});
  assert.equal(drag.get(SOURCE_MIME), "b-image");
  assert.equal(loads, 1);
  search.value = ""; search.dispatch("input");
  select(control("select", "Source scope"), "Scope A");
  assert.deepEqual(groups(), ["Scope A2"]);
  palette.reset();
  assert.equal(grouping.value, "kind");
  await refresh();
  assert.deepEqual(groups(), ["Catalog tables2", "Images & cubes2"]);
});

test("reopening a saved catalogue shows exact bounded query facts without running it again", async () => {
  const id = "source-1234567890ab1234567890ab";
  const task = {id: "rows", outputs:[port("value","table")]};
  const state = {ownerEpoch: 1, revision: 7, configuration: {parameters: {rows: {sourceId: id}}}};
  const before = JSON.stringify(state), calls = [];
  const cone = {ra_deg: 0, dec_deg: -15.25, radius_arcsec: 0.5};
  const source = {id, label: "Saved catalogue", rowCount: 2, sourceSelection: {kind: "catalog-query", limit: 20, cone}};
  const runtime = fixtureRuntime(html, async (url, options) => {
    calls.push({url, options});
    if (url.endsWith("/session/identity")) return response({csrf_token: "fixture"});
    if (url.endsWith("/api/ide/tree")) return response({path:"/arc",children:[]});
    assert.ok(url.endsWith("/sources/" + id + "/inspect"), url);
    return response({source:{...source}, inspection:{format: "table"}});
  });
  try {
    const manager = createSourceManager({document: runtime.doc, basePath:"/workspace", getState:()=>state,
      onBind:()=>{throw new Error("Reopening must not change the stored binding");}});
    manager.open(task);
    await runtime.settle();
    const dialog = runtime.doc.querySelector(".source-dialog");
    assert.match(dialog.textContent, /2 saved rows · requested limit 20/);
    assert.match(dialog.textContent, /Sky cone: RA 0°, Dec -15.25° · radius 0.5 arcsec/);
    assert.doesNotMatch(dialog.textContent, /Euclid Q1|truncated/);

    source.catalogProvider = {provider:"NASA/IPAC IRSA",release:"Euclid Q1",table:"euclid_q1_mer_catalogue",truncated:true};
    manager.open(task);
    await runtime.settle();
    assert.match(dialog.textContent, /Euclid Q1 MER · NASA\/IPAC IRSA/);
    assert.match(dialog.textContent, /saved query was truncated/);

    source.catalogProvider = {...source.catalogProvider, release:"DR1", truncated:true};
    source.sourceSelection = {...source.sourceSelection, cone:{...cone, ra_deg: 360}};
    manager.open(task);
    await runtime.settle();
    assert.doesNotMatch(dialog.textContent, /Euclid Q1|truncated|Sky cone/);
    assert.equal(JSON.stringify(state), before);
    assert.equal(calls.filter(x=>x.url.endsWith("/inspect")).length, 3);
    assert.ok(calls.every(x=>/\/inspect$|\/api\/ide\/tree$|\/session\/identity$/.test(x.url)));
  } finally {runtime.restore();}
});
