import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {test} from "node:test";
import {fixtureRuntime} from "./trail-dom-fixture.mjs";
import {createTrailApp} from "../src/trail/static/app.js";
import {requestJson} from "../src/trail/static/ui.js";
import {createStageRunHold} from "../src/trail/static/stage-run-hold.js";

const api="/api/pipeline-builder", s=api+"/session";
const hold={schemaVersion:1,access:"held",reason:"stage_source_review"};
const fake=(data,status=200)=>({ok:status>=200&&status<300,status,json:async()=>data});
const template=readFileSync(new URL("../src/trail/static/index.html",import.meta.url),"utf8");
const stage=template.replaceAll("__BASE__","/launch/trail").replaceAll("__NAVIGATION__","")
  .replace("__SESSION_PATH__",s).replace("__API_PATH__",api).replace("__JOBS_PATH__",api+"/jobs").replace("__OUTPUT_PATH__","");

test("mounted stage Run distinguishes a known hold, read-only check and one explicit same-key retry",async()=>{
  const calls=[];
  const types={types:[{id:"number",label:"Number",category:"General",baseType:"number",port:{type:"number"}}],baseTypes:[{id:"number",accepts:["number","integer"]}]};
  const adapters=[{id:"fixture.source",label:"Owned fixture",inputs:[],outputs:[{name:"value",type:"number",required:true,cardinality:"one"}]}];
  const runtime=fixtureRuntime(stage,async(url, options)=>{
    calls.push({url,method:options.method,body:options.body,key:options.headers["Idempotency-Key"]});
    if(url===s) return fake({schemaVersion:1,authenticated:true,sessionEpoch:"a".repeat(64)});
    if(url===api+"/adapters") return fake({adapters});
    if(url===api+"/types") return fake(types);
    if(url===api+"/validate-pipeline") return fake({valid:true,runnable:true,errors:[],warnings:[],connections:[]});
    if(url===api+"/jobs" && options.method==="POST") return fake({error:"staging_run_held"},409);
    if(url===api+"/run-access") return fake(hold);
    throw Error("unexpected request in stage hold fixture: "+url);
  });
  const byId=id=>runtime.doc.getElementById(id);
  const posts=()=>calls.filter(x=>x.url===api+"/jobs"&&x.method==="POST");
  try {
    createTrailApp(runtime.doc,runtime.browser); await runtime.settle();
    runtime.doc.querySelector(".palette-tool button").click(); await runtime.timers();
    assert.equal(byId("run-open").disabled,false);
    byId("run-open").click(); assert.equal(byId("run-dialog").open,true);
    byId("run-item-id").value="target-1"; byId("run-name").value="private-fixture";
    byId("run-form").dispatch("submit"); await runtime.settle();
    assert.equal(posts().length,1);
    assert.equal(byId("run-dialog").open,true);
    assert.equal(byId("run-submit").disabled,true);
    assert.match(byId("run-status").textContent,/didn't start a job/);
    const actions=runtime.doc.querySelector(".stage-run-hold-actions");
    actions.children[0].click(); await runtime.settle();
    assert.deepEqual(calls.filter(x=>x.url===api+"/run-access"),[{url:api+"/run-access",method:"GET",body:undefined,key:undefined}]);
    assert.match(byId("run-status").textContent,/checking did not grant access/);
    assert.equal(byId("run-submit").disabled,true);
    byId("run-form").dispatch("submit"); await runtime.settle(); assert.equal(posts().length,1);
    actions.children[1].click(); assert.equal(byId("run-submit").disabled,false);
    assert.equal(byId("run-name").value,"private-fixture");assert.equal(byId("run-item-id").value,"target-1");
    assert.equal(posts().length,1);
    byId("run-form").dispatch("submit");await runtime.settle();
    assert.equal(posts().length,2);assert.deepEqual(posts()[1],posts()[0]);
  } finally { runtime.restore(); }
});

test("a late read or alleged positive permission never restores another turn",async()=>{
  let ctx={owner:1,turn:1};let finish;let checks=0;const statuses=[];const actions=[];
  const controller=createStageRunHold({available:true,active:v=>v===ctx,
    request:()=>{checks++;return new Promise(r=>finish=r);},status:v=>statuses.push(v),
    connect:v=>actions.push(v),inProgress:()=>{}});
  const held={status:409,code:"staging_run_held"};
  assert.equal(controller.show(held,ctx),true);
  const read=controller.check();await controller.check();assert.equal(checks,1);
  ctx={owner:2,turn:1};controller.clear();
  finish(hold);await read;
  assert.doesNotMatch(statuses.at(-1),/Still on hold/);assert.equal(controller.isHeld(),false);
  assert.equal(actions.at(-1),false);
  assert.equal(controller.show(held,ctx),true);
  const stated=controller.check();
  finish({...hold,access:"allowed"});await stated;
  assert.match(statuses.at(-1),/wasn't confirmed/);assert.equal(controller.isHeld(),true);
});

test("only the exact gateway 409 body is classified as a hold",async()=>{
  for(const [status,body,known] of [[409,{error:"staging_run_held"},true],
    [409,{detail:"staging_run_held"},false],[409,{error:"staging_run_held",anything:true},false],[404,{error:"staging_run_held"},false]]){
    await assert.rejects(requestJson(api+"/jobs",{fetcher:async()=>fake(body,status)}),e=>
      (e.code==="staging_run_held")===known);
  }
});
