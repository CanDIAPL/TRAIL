import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";
import {fixtureRuntime} from "./trail-dom-fixture.mjs";
import {createTrailApp} from "../src/trail/static/app.js";

const template = readFileSync(new URL("../src/trail/static/index.html", import.meta.url), "utf-8");
const fixedSession = "/api/pipeline-builder/session", api = "/api/pipeline-builder";
const link = '<a id="gateway-sign-in" class="secondary gateway-sign-in" href="/api/auth/cadc/login?returnTo=%2Flaunch%2Ftrail%2F" hidden><span data-icon="lock"></span>Sign in</a>';
const page = (session = fixedSession, nav = link) => template.replace("__VERSION__", "fixture").replaceAll("__BASE__", "/launch/trail")
  .replace("__NAVIGATION__", nav).replace("__JOBS_PATH__", api + "/jobs").replace("__API_PATH__", api)
  .replace("__SESSION_PATH__",session).replace("__OUTPUT_PATH__", "");
const anonymous = {schemaVersion:1, authenticated:false, signInAvailable:true};
const signedIn = {schemaVersion:1, authenticated:true, sessionEpoch:"a".repeat(64)};
const response = (value, status = 200) => ({ok: status < 400, status, json: async () => value});

test("confirmed signed out exposes one safe CADC action, then the verified return opens the installed Orchard catalogue", async () => {
  const requests=[], finish={};
  let session = new Promise(resolve => finish.first=resolve);
  const ui=fixtureRuntime(page(),async (url,init)=>{
    requests.push({url,method:init.method});
    if(url===fixedSession)return await session;
    if(url===api+"/adapters")return response({adapters:[{id:"candiapl.cutout.v2",label:"Orchard",inputs:[],outputs:[]}]});
    if(url===api+"/types")return response({types:[],baseTypes:[]});
    throw Error("Unexpected fixture "+url);
  });
  const $=id=>ui.doc.getElementById(id);
  try {
    createTrailApp(ui.doc,ui.browser);
    const button=$("gateway-sign-in"); assert.equal(button.hidden,true);
    ui.browser.dispatch("focus"); ui.browser.dispatch("pageshow"); await ui.settle();
    assert.deepEqual(requests,[{url:fixedSession,method:"GET"}]);
    finish.first(response(anonymous)); await ui.settle();
    assert.equal(button.hidden,false); assert.equal(button.querySelector("svg").getAttribute("aria-hidden"),"true");
    assert.equal(button.textContent,"Sign in");
    assert.equal(new URL(button.getAttribute("href"),"https://stage-preflight.invalid").searchParams.get("returnTo"),"/launch/trail/");
    assert.match($("app-status").textContent,/Sign in/);
    session=Promise.resolve(response(signedIn));
    ui.browser.dispatch("pageshow"); await ui.settle(); await ui.timers();
    assert.equal(button.hidden,true);
    assert.ok($("tool-list").textContent.includes("Orchard"));
    assert.deepEqual(requests.map(x=>x.url),[fixedSession,fixedSession,api+"/adapters",api+"/types"]);
    assert.ok(requests.every(x=>x.method==="GET"));
  } finally {ui.restore();}
});

test("an unavailable, malformed, or unconfigured session never starts a CADC login or reads private tools", async () => {
  const requests=[];
  let session=()=>response({error:"session_store_unavailable"},503);
  const ui=fixtureRuntime(page(),async (url,init)=>{
    requests.push({url,method:init.method});
    assert.equal(url,fixedSession); return session();
  });
  try {
    createTrailApp(ui.doc,ui.browser); await ui.settle();
    const button=ui.doc.getElementById("gateway-sign-in"), status=ui.doc.getElementById("app-status");
    assert.equal(button.hidden,true); assert.match(status.textContent,/confirm/);
    session=()=>response({schemaVersion:1,authenticated:true,user:{subject:"must-not-be-used-as-stage-epoch"}});
    ui.browser.dispatch("focus"); await ui.settle();
    assert.equal(button.hidden,true); assert.match(status.textContent,/confirm/);
    session=()=>response({...anonymous,signInAvailable:false});
    ui.browser.dispatch("focus"); await ui.settle();
    assert.equal(button.hidden,true); assert.match(status.textContent,/isn't available/);
    assert.equal(requests.length,3);
  } finally {ui.restore();}
});

test("a new verified browser session clears stale Orchid work and never restores it in the new epoch", async () => {
  const requests=[];
  let session=signedIn;
  const ui=fixtureRuntime(page(),async(url,init)=>{
    requests.push({url,method:init.method});
    if(url===fixedSession)return response(session);
    if(url===api+"/adapters")return response({adapters:[{id:"candiapl.cutout.v2",label:"Orchard",inputs:[],outputs:[]}]});
    if(url===api+"/types")return response({types:[],baseTypes:[]});
    if(url===api+"/validate-pipeline")return response({issues:[],runnable:false});
    throw Error("Unexpected fixture "+url);
  });
  try {
    createTrailApp(ui.doc,ui.browser); await ui.settle();
    const name=ui.doc.getElementById("pipeline-id");
    name.value="old_orchard_selection"; name.dispatch("change"); await ui.settle();
    assert.equal(name.value,"old_orchard_selection");
    ui.browser.dispatch("focus"); await ui.settle();
    assert.equal(name.value,"old_orchard_selection");
    session={...signedIn,sessionEpoch:"b".repeat(64)};
    ui.browser.dispatch("focus"); await ui.settle(); await ui.timers();
    assert.equal(name.value,"my_pipeline"); assert.equal(ui.doc.getElementById("gateway-sign-in").hidden,true);
    assert.equal(requests.filter(x=>x.url===api+"/adapters").length,2);
    assert.equal(requests.some(x=>x.url===api+"/jobs" || x.url.startsWith(api+"/jobs/")),false);
  } finally {ui.restore();}
});

test("ordinary standalone and legacy gateway modes retain their original session behavior", async () => {
  const calls=[];
  const legacy=fixtureRuntime(page("/api/session",""),async(url,init)=>{
    calls.push([url,init.method]);
    if(url==="/api/session")return response({authenticated:true,user:{subject:"legacy-fixture"}});
    if(url===api+"/adapters")return response({adapters:[]});
    if(url===api+"/types")return response({types:[],baseTypes:[]});
    throw Error("Unexpected fixture "+url);
  });
  try {
    createTrailApp(legacy.doc,legacy.browser); await legacy.settle();
    assert.deepEqual(calls,[["/api/session","GET"],[api+"/adapters","GET"],[api+"/types","GET"]]);
    assert.equal(legacy.doc.getElementById("gateway-sign-in"),null);
  } finally {legacy.restore();}
});
