import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";
import {createTrailApp} from "../src/trail/static/app.js";
import {fixtureRuntime} from "./trail-dom-fixture.mjs";

const api = "/api/pipeline-builder";
const sessions = api + "/session";
const jobs = api + "/jobs";
const id = "b9b56e9a-1f35-4535-bdb5-0b94bacc5710";
const pipelineId = "ede7c052-6a69-4bad-90fa-643dc6e28aaf";
const origin = {id:pipelineId,revision:2,contentHash:"a".repeat(64),collection:"private"};
const privateRead = api + "/pipelines/" + pipelineId + "/revisions/2";
const publicRead = api + "/pipelines/public/" + pipelineId + "/revisions/2";
const jobRead = jobs + "/" + id + "?offset=0&limit=1";
const itemRead = jobs + "/" + id + "?offset=0&limit=100";
const original = "orchard_astrophot_exact";
const fitOutput = {name:"value",type:"number",required:true,cardinality:"one"};
const task = {id:"Fit",adapter:"fixture.fit",description:"",inputs:[],outputs:[fitOutput]};
const savedDoc = {schemaVersion:1,pipeline:{id:original,description:"",tasks:[task],connections:[],externalInputs:[]},
  layout:{nodes:{Fit:{x:70,y:50}},outputPaths:[]},configuration:{parameters:{Fit:{sourceId:"source-"+"1".repeat(24)}},inputs:{}},samples:{}};
const privateRecord = {...origin,owned:true,name:"Historical Orchard to AstroPhot",document:savedDoc,inputs:[]};
const savedJob = {id,pipeline:original,pipelineLibrary:origin,name:"Prior fit run",status:"failed",createdAt:1700000000,
  totalSlices:1,counts:{failed:1},sliceOffset:0,nextOffset:null,slices:[{id:"slice-00000",status:"failed"}],
  // This differing, untrusted value must never replace the original saved configuration.
  overrides:{Fit:{sourceId:"source-"+"9".repeat(24)}}};
const html = readFileSync(new URL("../src/trail/static/index.html",import.meta.url),"utf8")
  .replaceAll("__BASE__","/launch/trail").replaceAll("__API_PATH__",api).replaceAll("__JOBS_PATH__",jobs)
  .replaceAll("__SESSION_PATH__",sessions).replaceAll("__OUTPUT_PATH__","/workspace").replaceAll("__NAVIGATION__","");
const response = (body,status=200) => ({ok:status<400,status,json:async()=>body});
const deferred = () => {let resolve;const promise=new Promise(done=>{resolve=done;});return {promise,resolve};};
const ready = epoch => ({schemaVersion:1,authenticated:true,sessionEpoch:epoch.repeat(64)});
const findButton = (doc,value) => [...doc.querySelectorAll("button")].find(node=>node.textContent===value);

async function fixture({row=savedJob,knownJob,revision}={}){
  const calls=[];
  let session=ready("a");
  const rt=fixtureRuntime(html,async (url,init)=>{
    calls.push({url,method:init.method,body:init.body});
    if(url===sessions)return response(session);
    if(url===api+"/types")return response({types:[],baseTypes:[]});
    if(url===api+"/adapters")return response({adapters:[{id:task.adapter,label:"Fixture fit",inputs:[],outputs:[fitOutput]}]});
    if(url===api+"/validate-pipeline")return response({valid:true,runnable:true,issues:[],errors:[],warnings:[]});
    assert.equal(init.method,"GET","review cannot mutate the saved graph, sources, or job");
    if(url===jobs)return response({jobs:[row]});
    if(url===itemRead)return response({...row,sliceOffset:0,nextOffset:null,slices:[{id:"slice-00000",status:"failed"}]});
    if(url===jobRead)return knownJob ? knownJob() : response(savedJob);
    if(url===privateRead || url===publicRead)return revision ? revision() : response({pipeline:privateRecord});
    throw Error("Unexpected request " + url);
  });
  const node = name => rt.doc.getElementById(name);
  const settle = async () => {for(let i=0;i<4;i++)await rt.settle();};
  createTrailApp(rt.doc,rt.browser); await settle();
  node("tab-runs").click(); await settle();
  const run=rt.doc.querySelector(".job");
  run.open=true;run.dispatch("toggle");await settle();
  return {rt,node,calls,settle,dialog:rt.doc.querySelector(".historical-run-revision-dialog"),
    button:value=>findButton(rt.doc,value),links:()=>calls.filter(call=>[jobRead,privateRead,publicRead].includes(call.url)),
    status:()=>node("historical-run-revision-status").textContent,
    rename:value=>{node("pipeline-id").value=value;node("pipeline-id").dispatch("change");},
    review:()=>{const button=findButton(rt.doc,"Review saved revision"); assert.ok(button,"a verified saved run needs its own exact review action");button.click();return button;},
    changeOwner:async()=>{session=ready("b");rt.browser.dispatch("focus");await settle();}
  };
}


test("historical Runs review reads the original saved revision; opening is a separate explicit action",async()=>{
  const f=await fixture();
  try {
    assert.deepEqual(f.links(),[]);
    const action=f.review();
    assert.ok(action.querySelector("svg"));
    await f.settle();
    assert.equal(f.dialog.open,true);
    assert.notEqual(f.node("pipeline-id").value,original,"review cannot replace the canvas by itself");
    assert.deepEqual(f.links(),[{url:jobRead,method:"GET",body:undefined},{url:privateRead,method:"GET",body:undefined}]);
    f.button("Open exact revision").click();await f.settle();
    assert.equal(f.node("pipeline-id").value,original);
    assert.equal(f.node("tab-canvas").getAttribute("aria-selected"),"true");
    assert.equal(f.dialog.open,false);
    assert.match(f.node("app-status").textContent,/Opened saved revision 2.*Prior run overrides were not applied/);
    let draft;
    const create=URL.createObjectURL;
    try {
      URL.createObjectURL=blob=>{draft=blob.text();return "blob:exact-fixture-draft";};
      f.node("export-draft").click();
      assert.equal(JSON.parse(await draft).configuration.parameters.Fit.sourceId,"source-"+"1".repeat(24));
    } finally {URL.createObjectURL=create;}
    assert.ok(!f.calls.some(call=>call.url===api+"/pipelines/"+pipelineId || call.url===jobs&&call.method!=="GET"));
  } finally {f.rt.restore();}
});
test("historical Runs review refuses an invalid original reference without revealing a private path",async()=>{
  for(const pipelineLibrary of [undefined,{...origin,contentHash:undefined},{...origin,id:"unexpected/private"},{...origin,revision:2_147_483_648}]){
    const f=await fixture({row:{...savedJob,pipelineLibrary}});
    try {
      assert.equal(f.button("Review saved revision"),undefined);
      assert.deepEqual(f.links(),[]);
    } finally {f.rt.restore();}
  }
});
test("historical Runs review rejects a wrong job, scope, or revision instead of reading a head",async()=>{
  for(const [options,count,notice] of [
    [{knownJob:()=>response({...savedJob,pipelineLibrary:{...origin,revision:3}})},1,/no longer matches/],
    [{knownJob:()=>response({...savedJob,sliceOffset:9})},1,/no longer matches/],
    [{revision:()=>response({pipeline:{...privateRecord,owned:false}})},2,/did not match/],
    [{revision:()=>response({pipeline:{...privateRecord,contentHash:"b".repeat(64)}})},2,/did not match/],
    [{revision:()=>response({pipeline:{...privateRecord,document:{...savedDoc,pipeline:{...savedDoc.pipeline,id:"different_graph"}}}})},2,/did not match/],
    [{revision:()=>response({error:"not_found"},404)},2,/not accessible/],
  ]){
    const f=await fixture(options);
    try{
      f.review();await f.settle();
      assert.equal(f.links().length,count);
      assert.match(f.status(),notice);
      assert.equal(f.button("Open exact revision").disabled,true);
      assert.notEqual(f.node("pipeline-id").value,original);
      assert.ok(!f.calls.some(call=>call.url===api+"/pipelines/"+pipelineId));
    } finally {f.rt.restore();}
  }
});
test("historical Runs review will not replace more recent canvas work or adopt a retired owner",async()=>{
  const deferredRevision=deferred();
  const f=await fixture();
  try {
    f.review();await f.settle();f.rename("newer_canvas");
    f.button("Open exact revision").click();await f.settle();
    assert.equal(f.node("pipeline-id").value,"newer_canvas");
    assert.match(f.status(),/canvas changed/);
  } finally {f.rt.restore();}
  const other=await fixture({revision:()=>deferredRevision.promise});
  try {
    other.review();await other.settle();
    assert.equal(other.links().length,2);
    await other.changeOwner();
    deferredRevision.resolve(response({pipeline:privateRecord}));await other.settle();
    assert.equal(other.dialog.open,false);
    assert.notEqual(other.node("pipeline-id").value,original);
  } finally {other.rt.restore();}
});
test("historical Runs review reads only the exact public revision for a public saved origin",async()=>{
  const shared={...origin,collection:"community"};
  const row={...savedJob,pipelineLibrary:shared};
  const f=await fixture({row,knownJob:()=>response(row),
    revision:()=>response({pipeline:{...privateRecord,...shared,owned:false}})});
  try{
    f.review();await f.settle();
    assert.deepEqual(f.links().map(call=>call.url),[jobRead,publicRead]);
    f.button("Open exact revision").click();await f.settle();
    assert.equal(f.node("pipeline-id").value,original);
  } finally {f.rt.restore();}
});
