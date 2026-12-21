import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";
import {createTrailApp} from "../src/trail/static/app.js";
import {fixtureRuntime} from "./trail-dom-fixture.mjs";

const api="/api/pipeline-builder", jobs=api+"/jobs";
const jobId="10000000-0000-4000-8000-000000000001";
const origin={id:"10000000-0000-4000-8000-000000000002",revision:1,contentHash:"a".repeat(64),collection:"private"};
const job={id:jobId,pipeline:"euclid_fixture",name:"Owned saved run",pipelineLibrary:origin,status:"completed",createdAt:1700000000,totalSlices:1,counts:{completed:1}};
const artifact={model:"b".repeat(64),residual:"c".repeat(64)}, id={model:"d".repeat(64),residual:"e".repeat(64)};
const output=role=>({taskId:"Fit",outputName:role,artifactId:artifact[role],kind:"image",available:true,label:role+".fits"});
const page={...job,sliceOffset:0,nextOffset:null,slices:[{id:"slice-00000",status:"completed",steps:{Fit:{status:"completed"}},outputOptions:["model","residual"].map(output)}]};
const path=jobs+"/"+jobId+"?offset=0&limit=100", handoffPath=jobs+"/"+jobId+"/handoffs";
const response=(body,status=200)=>({ok:status<400,status,json:async()=>body});
const handoff=(selection,kind="image")=>response({schemaVersion:1,id:id[selection.outputName],kind,expiresAt:1700000900},201);
const html=readFileSync(new URL("../src/trail/static/index.html",import.meta.url),"utf8")
 .replaceAll("__SESSION_PATH__",api+"/session").replaceAll("__API_PATH__",api).replaceAll("__JOBS_PATH__",jobs)
 .replaceAll("__BASE__","/launch/trail").replaceAll("__OUTPUT_PATH__","/workspace").replaceAll("__NAVIGATION__","");

async function fixture({read=()=>response(page),preview=handoff}={}) {
  const submitted=[],reads=[],popups=[];
  const rt=fixtureRuntime(html,async(url,init={})=>{
    if(url===api+"/session")return response({schemaVersion:1,authenticated:true,sessionEpoch:"a".repeat(64)});
    if(url===api+"/adapters")return response({adapters:[]});
    if(url===api+"/types")return response({types:[],baseTypes:[]});
    if(url===api+"/validate-pipeline")return response({valid:true,runnable:false,errors:[],warnings:[],connections:[]});
    if(url===jobs&&init.method==="GET")return response({jobs:[job]});
    if(url===path&&init.method==="GET"){reads.push(url);return read();}
    if(url===handoffPath&&init.method==="POST"){
      const body=JSON.parse(init.body);submitted.push(body);return preview(body);
    }
    throw new Error("Unexpected or mutating request: "+String(init.method)+" "+url);
  });
  rt.browser.open=()=>{
    const popup={closed:false,navigations:[],close(){popup.closed=true;}};
    popup.location={replace:href=>popup.navigations.push(href)};popups.push(popup);return popup;
  };
  const by=id=>rt.doc.getElementById(id);
  const settle=async()=>{for(let i=0;i<4;i++)await rt.settle();};
  const click=button=>{assert.ok(button);button.click();};
  createTrailApp(rt.doc,rt.browser);await settle();
  click(by("tab-runs"));await settle();
  const card=rt.doc.querySelector(".job");card.open=true;card.dispatch("toggle");await settle();
  const buttons=()=>Array.from(card.querySelectorAll(".output-chip button"));
  const retry=()=>Array.from(card.querySelectorAll("button")).find(button=>button.textContent==="Retry item read");
  return {rt,by,settle,click,card,buttons,retry,submitted,reads,popups};
}

test("exact saved result correlation keeps both completed FITS selectors with the same run and distinct artifacts",async()=>{
  const f=await fixture();
  try {
    assert.equal(f.buttons().length,2);
    for(const control of f.buttons()){assert.equal(control.disabled,false);f.click(control);await f.settle();}
    assert.deepEqual(f.submitted,["model","residual"].map(role=>({schemaVersion:1,sliceId:"slice-00000",taskId:"Fit",outputName:role,artifactId:artifact[role]})));
    assert.deepEqual(f.popups.map(p=>p.navigations),["model","residual"].map(role=>["/workspace/app/index.html?trail_import="+id[role]]));
    assert.deepEqual(f.reads,[path]);
  } finally {f.rt.restore();}
});
test("owner run shows the recorded AstroPhot exit and fitted quantities without inferring convergence",async()=>{
  const outcomes = ["success", "success by immobility. Could not find step to improve Chi^2. Convergence not guaranteed",
    "fail. Maximum iterations", null];
  for (const fitMessage of outcomes) {
    const fit = {taskId:"Fit", fitMessage, chi2Ndf:1.01, iterations:8, tangentOriginDeg:[39.97,-58.6],
      models:[{name:"center",modelType:"point model",positionDeg:[39.972,-58.601],
        shared:{center:{value:[0,-0.5],uncertainty:[0.02,0.01],units:"arcsec"}},
        perImage:[{name:"image_1",parameters:{flux:{value:5.2,uncertainty:null,units:"flux"}}}]}]};
    const withFit = {...page,slices:[{...page.slices[0],fitSummaries:[fit]}]};
    const f = await fixture({read:()=>response(withFit)});
    try {
      const result=f.card.textContent, verdict=f.card.querySelector(".run-optimizer");
      if (fitMessage) assert.ok(result.includes("Optimizer reported: " + fitMessage));
      else assert.match(verdict.textContent,/Fit convergence was not reported/);
      assert.doesNotMatch(result,/Fit converged \(reported by tool\)/);
      if (fitMessage?.includes("immobility")) {
        assert.match(verdict.textContent,/Stopped by immobility. Convergence is not guaranteed/);
        assert.doesNotMatch(verdict.textContent,/success/);
      }
      assert.match(f.card.querySelector(".run-fit-metrics").textContent,/Reduced χ²1\.01Iterations8/);
      const details=f.card.querySelector(".run-fit-details");
      assert.equal(details.open,false);
      assert.doesNotMatch(verdict.textContent,/Tangent point|Fitted parameters/);
      assert.deepEqual(details.querySelectorAll("dt").map(node=>node.textContent),
        ["Tangent point (RA, Dec)","Fitted RA, Dec","center","image_1 · flux"]);
      assert.deepEqual(details.querySelectorAll("dd").map(node=>node.textContent),
        ["39.97°, -58.6°","39.972°, -58.601°","[0, -0.5] ± [0.02, 0.01] arcsec","5.2 flux"]);
      assert.equal(f.buttons().length,2);
      assert.equal(f.submitted.length,0);
    } finally {f.rt.restore();}
  }
});

test("explicit convergence is independent of optimizer text and immobility still cautions",async()=>{
  for (const [fitMessage, converged, expected] of [
    ["success", false, /Fit did not converge/],
    ["success", true, /Fit converged/],
    ["success by immobility. Could not find step to improve Chi^2. Convergence not guaranteed", true, /Stopped by immobility/],
  ]) {
    const fit = {taskId:"Fit", fitMessage, converged, chi2Ndf:1.01, iterations:8};
    const withFit = {...page,slices:[{...page.slices[0],fitSummaries:[fit]}]};
    const f = await fixture({read:()=>response(withFit)});
    try {
      assert.match(f.card.querySelector(".run-optimizer").textContent, expected);
      assert.ok(f.card.querySelector(".run-fit-details").textContent.includes("Optimizer reported: " + fitMessage));
      assert.match(f.card.querySelector(".run-fit-metrics").textContent,/Reduced χ²1\.01Iterations8/);
      assert.equal(f.submitted.length,0);
    } finally {f.rt.restore();}
  }
});

test("Euclid-style card keeps the exact fit previews prominent and repeated inputs in a labelled disclosure",async()=>{
  const roles=["model","residual"];
  const knownFit=roles.map(role=>({...output(role),outputName:"images",label:"image_1_"+role+".fits"}));
  const repeated=["SCI","VAR","Mask","PSF"].map((taskId,index)=>({
    taskId,outputName:"data",label:"data.fits",artifactId:String(index+1).repeat(64),kind:"image",available:true,
  }));
  const metadata={taskId:"Fit",outputName:"results",label:"results",kind:null,available:false};
  const lookalike={taskId:"Other",outputName:"model",label:"image_1_model.fits",artifactId:"9".repeat(64),kind:"image",available:true};
  const differentStem={...output("residual"),artifactId:"8".repeat(64),label:"image_2_model.fits"};
  const steps={...Object.fromEntries(repeated.map(item=>[item.taskId,{label:item.taskId+" source",status:"completed"}])),
    Fit:{label:"AstroPhot",status:"completed"},Other:{label:"Ordinary tool",status:"completed"}};
  const fit={taskId:"Fit",fitMessage:"success",chi2Ndf:8.935490866896638,iterations:2};
  const scope={...page,slices:[{...page.slices[0],target:{id:"target-1"},steps,fitSummaries:[fit],
    outputOptions:[...repeated,metadata,knownFit[1],differentStem,lookalike,knownFit[0]]}]};
  const f=await fixture({read:()=>response(scope),preview:selection=>{
    const role=roles.find(role=>artifact[role]===selection.artifactId);
    assert.ok(role,"only the exact primary artifacts were opened");
    return handoff({...selection,outputName:role});
  }});
  try {
    const headers=f.card.children.slice(0,3);
    assert.deepEqual(headers.map(node=>node.className),["run-job-summary","job-review-actions","slices"]);
    assert.match(headers[1].textContent,/Review saved revision/);
    assert.equal(headers[0].querySelector("button"),null);
    const primary=f.card.querySelector(".run-fit-output-actions");
    assert.deepEqual(primary.querySelectorAll("button").map(control=>control.textContent),["Open model","Open residual"]);
    assert.match(f.card.querySelector(".run-fit-metrics").textContent,/Reduced χ²8\.935491Iterations2/);
    assert.match(f.card.querySelector(".run-optimizer").textContent,/Optimizer reported: success/);

    const secondary=f.card.querySelector(".run-secondary-files");
    assert.equal(secondary.open,false);
    assert.match(secondary.children[0].textContent,/Files & metadata/);
    const other=secondary.querySelectorAll(".run-output-item");
    assert.deepEqual(other.slice(0,4).map(row=>row.querySelector(".run-output-source").textContent),
      ["SCI source","VAR source","Mask source","PSF source"]);
    assert.ok(other.slice(0,4).every(row=>row.querySelector(".run-output-label").textContent.includes("data.fits")));
    assert.match(other[4].textContent,/results.*Preview unavailable/);
    assert.equal(other[4].querySelector("button"),null);
    assert.ok(other.some(row=>row.textContent.includes("Ordinary tool")));
    assert.ok(other.some(row=>row.textContent.includes("image_2_model.fits")));
    assert.equal(f.submitted.length,0);
    assert.deepEqual(f.reads,[path]);

    for (const control of primary.querySelectorAll("button")) {f.click(control);await f.settle();}
    assert.deepEqual(f.submitted,roles.map(role=>({
      schemaVersion:1,sliceId:"slice-00000",taskId:"Fit",outputName:"images",artifactId:artifact[role],
    })));
    assert.deepEqual(f.popups.map(p=>p.navigations),roles.map(role=>["/workspace/app/index.html?trail_import="+id[role]]));
  } finally {f.rt.restore();}
});

test("exact saved result correlation rejects unrelated job, revision, or slice page before an output can be opened",async()=>{
  for(const stale of [{...page,id:origin.id},{...page,pipelineLibrary:{...origin,revision:2}},
    {...page,pipelineLibrary:{...origin,contentHash:"f".repeat(64)}},{...page,sliceOffset:1},
    {...page,slices:[{...page.slices[0],id:"slice-00001"}]}]){
    let current=stale;
    const f=await fixture({read:()=>response(current)});
    try{
      assert.equal(f.buttons().length,0);
      assert.match(f.card.textContent,/did not match the saved run/);
      assert.equal(f.submitted.length,0);
      current=page;f.click(f.retry());await f.settle();
      assert.equal(f.buttons().length,2);assert.deepEqual(f.reads,[path,path]);
    } finally {f.rt.restore();}
  }
});

test("exact saved result correlation requires the actual artifact and matching handoff kind",async()=>{
  const malformed={...page,slices:[{...page.slices[0],outputOptions:[{...output("model"),artifactId:undefined},output("residual")]}]};
  let calls=0;
  const f=await fixture({read:()=>response(malformed),preview:selection=>
    handoff(selection,++calls===1?"table":"image")});
  try{
    const [residual]=f.buttons();
    assert.equal(f.buttons().length,1);
    assert.equal(residual.title,"residual.fits");
    const unbound=f.card.querySelectorAll(".output-chip").find(item=>item.textContent.includes("model.fits"));
    assert.match(unbound.textContent,/Preview unavailable/);
    assert.equal(unbound.querySelector("button"),null);
    f.click(residual);await f.settle();
    assert.equal(f.popups[0].closed,true);assert.deepEqual(f.popups[0].navigations,[]);
    assert.match(f.card.textContent,/Retry this same preview/);
    f.click(residual);await f.settle();
    assert.deepEqual(f.submitted[0],f.submitted[1]);
    assert.deepEqual(f.popups[1].navigations,["/workspace/app/index.html?trail_import="+id.residual]);
  } finally {f.rt.restore();}
});
test("exact saved result correlation retires a pending handoff when the run is no longer on screen",async()=>{
  let resolve;
  const f=await fixture({preview:()=>new Promise(done=>{resolve=done;})});
  try {
    f.click(f.buttons()[0]);await f.settle();
    assert.equal(f.submitted.length,1);assert.ok(resolve);
    f.click(f.by("tab-canvas"));
    resolve(handoff(f.submitted[0]));await f.settle();
    assert.equal(f.popups[0].closed,true);assert.deepEqual(f.popups[0].navigations,[]);
  } finally {f.rt.restore();}
});
test("exact saved result correlation withdraws the displayed artifacts when the handoff is no longer authorized",async()=>{
  const f=await fixture({preview:()=>response({error:"forbidden"},403)});
  try{
    f.click(f.buttons()[0]);await f.settle();
    assert.equal(f.buttons().length,0);
    assert.match(f.card.textContent,/no longer confirmed/);
    assert.equal(f.popups[0].closed,true);
    const prev=f.submitted.length;
    f.click(f.retry());await f.settle();
    assert.equal(f.buttons().length,2);
    assert.equal(f.submitted.length,prev);
  } finally {f.rt.restore();}
});

test("verified optimizer exit reason stays separate from the convergence flag",async()=>{
  for(const [fitExitReason,fitMessage,label] of [
    ["optimizer_success","success",/Optimizer reported success\. Convergence was not separately reported\./],
    ["immobility","success by immobility. Convergence not guaranteed",/Convergence is not guaranteed/],
    ["iteration_limit","fail. Maximum iterations",/stopped at the iteration limit/],
    ["no_parameters","No parameters to optimize. Exiting fit",/No parameters to optimize/],
    ["unreviewed",null,/Fit convergence was not reported/],
  ]) {
    const fit={taskId:"Fit",fitExitReason,fitMessage,chi2Ndf:8.935490866896638,iterations:2};
    const f=await fixture({read:()=>response({...page,slices:[{...page.slices[0],fitSummaries:[fit]}]})});
    try {
      assert.match(f.card.querySelector(".run-optimizer").textContent,label);
      assert.doesNotMatch(f.card.querySelector(".run-optimizer").textContent,/Fit converged/);
      if(fitMessage) assert.ok(f.card.querySelector(".run-fit-details").textContent.includes("Optimizer reported: "+fitMessage));
      assert.equal(f.submitted.length,0);
    } finally {f.rt.restore();}
  }
});
