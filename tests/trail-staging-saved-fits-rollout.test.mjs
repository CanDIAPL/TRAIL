import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";
import {createTrailApp} from "../src/trail/static/app.js";
import {localValidation} from "../src/trail/static/graph-model.js";
import {operationPlan} from "../src/trail/static/operations-editor.js";
import {fixtureRuntime} from "./trail-dom-fixture.mjs";
import * as runTransport from "../src/trail/static/ui.js";

const prefix="/api/pipeline-builder";
const html=readFileSync(new URL(import.meta.resolve("../src/trail/static/index.html")),"utf8")
  .replaceAll("__BASE__","/launch/trail").replaceAll("__API_PATH__",prefix).replaceAll("__JOBS_PATH__",prefix+"/jobs")
  .replaceAll("__SESSION_PATH__","").replaceAll("__OUTPUT_PATH__","/workspace").replaceAll("__NAVIGATION__","");
const id="a5daae94-ae83-4207-a18f-63be4ffa209c", job="12345678-1234-4234-8234-123456789abc";
const output={name:"value",type:"number",required:true,cardinality:"one"};
const adapter={id:"fixture.science",label:"Fixture",inputs:[],outputs:[output]};
const document={schemaVersion:1,pipeline:{id:"saved_fixture",description:"",tasks:[{id:"science",adapter:adapter.id,description:"",inputs:[],outputs:[output]}],
  connections:[],externalInputs:[]},layout:{nodes:{science:{x:70,y:50}},outputPaths:[]},configuration:{parameters:{science:{fixed:11,limit:2}},inputs:{}},samples:{}};
const reference={id,revision:4,collection:"private",contentHash:"a".repeat(64)};
const record={...reference,name:"Exact saved fixture",document,owned:true,
  inputs:[{key:"limit",binding:{kind:"configuration",taskId:"science",parameterPath:["limit"]}}]};
const response=(body,status=200)=>({ok:status<400,status,json:async()=>body});
async function fixture({hold=false,saved=record,installed=[adapter],validate=null,tableInspection=null,fileInspection=null,accountCheck=null,postReply=null,jobList=[],useMockPrivateHead=false,sourcePicker=null}={}){
  const posts=[],reads=[],inspections=[],libraryWrites=[];
  let privateHead=saved;
  const rt=fixtureRuntime(html.replace('data-session-path=""','data-session-path="'+prefix+'/session"'),async(url,init={})=>{
    const method=init.method||"GET";
    if(url===prefix+"/session")return response(accountCheck ? accountCheck() : {schemaVersion:1,authenticated:true,sessionEpoch:"a".repeat(64)});
    if(url==="/workspace/session/identity")return response({csrf_token:"synthetic-csrf"});
    if(sourcePicker&&url==="/workspace/api/ide/tree"&&method==="POST"){
      const body=JSON.parse(init.body);
      assert.equal(init.headers["X-CSRF-Token"],"synthetic-csrf");
      assert.equal(body.depth,0);
      return response({path:body.path,children:sourcePicker.files});
    }
    if(sourcePicker?.catalogue&&url==="/workspace/api/trail/sources/catalog"&&method==="GET"){
      return response({items:sourcePicker.catalogue,workspaces:[]});
    }
    if(sourcePicker&&url==="/workspace/api/trail/sources"&&method==="POST"){
      const data=JSON.parse(init.body);
      assert.equal(init.headers["X-CSRF-Token"],"synthetic-csrf");
      if (data.kind==="catalog" && sourcePicker.createCatalogue) return sourcePicker.createCatalogue(data);
      assert.equal(data.kind,"storage");
      const chosen=sourcePicker.files.find(file=>file.path===data.path);
      assert(chosen,"fixture only accepts the explicit normal picker action");
      return response({source:{id:chosen.id}},201);
    }
    const inspection=/^\/workspace\/api\/trail\/sources\/(source-[a-f0-9]{24})\/inspect$/.exec(url);
    const inspectBound=inspection&&(inspection[1]===ownedTable?tableInspection:fileInspection);
    if(inspection&&method==="POST"&&inspectBound){
      assert.equal(init.headers["X-CSRF-Token"],"synthetic-csrf");
      const entry={id:inspection[1],body:JSON.parse(init.body)};
      inspections.push(entry);reads.push("inspection");
      return inspectBound(entry,inspections.length);
    }
    if(url===prefix+"/types")return response({types:[],baseTypes:[]});
    if(url===prefix+"/adapters")return response({adapters:installed});
    if(url===prefix+"/validate-pipeline")return response(validate ? validate(JSON.parse(init.body).pipeline)
      : {valid:true,runnable:true,connections:[],errors:[],warnings:[]});
    if(url.startsWith(prefix+"/pipelines?")){reads.push("library");return response({pipelines:[saved]});}
    if(url===prefix+"/pipelines/"+saved.id&&method==="GET"){reads.push("record");return response({pipeline:privateHead});}
    if(url===prefix+"/pipelines/"+saved.id&&method==="PUT"&&useMockPrivateHead){
      const body=JSON.parse(init.body);libraryWrites.push(body);
      assert.equal(body.expectedRevision,privateHead.revision);
      assert.deepEqual(body.document,privateHead.document);
      // Mirror PipelineLibrary.update's unconditional next revision for the same bytes.
      privateHead={...privateHead,revision:privateHead.revision+1};
      return response({pipeline:privateHead});
    }
    if(url===prefix+"/run-access"){reads.push("access");return response({schemaVersion:1,access:"held",reason:"stage_source_review"});}
    if(url===prefix+"/jobs"&&method==="POST"){
      const body=JSON.parse(init.body),key=init.headers["Idempotency-Key"];posts.push({body,key});
      if(postReply){
        const reply=await postReply({body,key},posts.length);
        if(reply!==undefined)return reply;
      }
      if(hold)return response({error:"staging_run_held"},409);
      return response({id:job,pipeline:body.pipeline.id,pipelineLibrary:body.pipelineLibrary,status:"queued",
        totalSlices:1,sliceOffset:0,nextOffset:null,slices:[{id:"slice-00000"}]},202);
    }
    if(url===prefix+"/jobs"&&method==="GET"){reads.push("runs");return response({jobs:jobList});}
    return response({jobs:[]});
  });
  let nextKey=0;
  rt.browser.crypto.randomUUID=()=> "12345678-1234-4234-8234-"+String(++nextKey).padStart(12,"0");
  const node=id=>rt.doc.getElementById(id);
  const status=node("run-status");
  // The synthetic DOM has insertBefore but not the native after convenience.
  status.after=child=>status.parentElement.insertBefore(child,status.parentElement.children[status.parentElement.children.indexOf(status)+1]||null);
  const button=label=>rt.doc.querySelectorAll("button").find(node=>node.textContent.trim()===label);
  const actions=()=>rt.doc.querySelector(".custom-run-actions");
  const settle=async()=>{for(let i=0;i<4;i++)await rt.settle();};
  const choose=async()=>{const card=rt.doc.querySelector(".pipeline-library-card");assert(card);card.querySelector("button").click();await settle();await rt.timers();};
  createTrailApp(rt.doc,rt.browser);await settle();
  node("pipeline-library").click();await settle();await choose();
  assert.equal(node("pipeline-id").value,saved.document.pipeline.id);
  const open=()=>{node("run-open").click();assert.equal(node("run-dialog").open,true);};
  const settings=()=>node("run-parameters").querySelector("textarea");
  const edit=(value,dispatch=true)=>{settings().value=JSON.stringify(value);if(dispatch)node("run-dialog").dispatch("input",{target:settings()});};
  const submit=()=>node("run-form").dispatch("submit");
  return {rt,node,button,actions,settle,choose,open,edit,settings,submit,posts,reads,inspections,libraryWrites};
}

const ownedTable="source-"+"5".repeat(24), ownedScience="source-"+"1".repeat(24);
function orchardDraft({table=false,dynamic=false,targetRow,imageSelection={hdu:0},dynamicImage=false}={}){
  const one=(name,type,extras={})=>({name,type,required:true,cardinality:"one",...extras});
  const fits=(name, semanticType)=>one(name,"file",{mediaType:"application/fits",...(semanticType?{semanticType}:{})});
  const fitsRef={type:"object",properties:{path:{type:"string"},hdu:{type:["integer","string"],default:0,units:"1"}},required:["path"]};
  const fit= "mmp.5334d965-7286-465b-ad58-161bc0a598c1.fc4eee91-4dfc-45b1-bd5c-cdb446e6af69";
  const cutouts=one("cutouts","array",{nestedSchema:{type:"array",minItems:1,items:{type:"object",properties:{
    name:{type:"string",minLength:1},image:fitsRef,variance:fitsRef,mask:fitsRef,psf:fitsRef,
  },required:["name","image","variance","mask","psf"]}}});
  const models=one("models","array",{nestedSchema:{type:"array",minItems:1,items:{type:"object",properties:{
    name:{type:"string"},type:{type:"string"},ra:{type:"number",units:"deg"},dec:{type:"number",units:"deg"},params:{type:"object"},
  },required:["name","type","ra","dec"]}}});
  const cube=one("cube","object",{nestedSchema:{type:"object",properties:{files:{type:"array",items:{type:"object",properties:{
    name:{type:"string",minLength:1},path:{type:"string","x-trail":{type:"file",semanticType:"image",mediaType:"application/fits"}},
  }}}}}});
  const srcs=[["Science",null],["Variance","image"],["Mask","mask"],["PSF","psf"]];
  const task=(id,adapter,inputs,outputs)=>({id,adapter,description:"",inputs,outputs});
  const targetTable={type:"object",properties:{
    columns:{type:"array",items:{type:"string"}},rows:{type:"array",items:{type:"object"}},
  },required:["columns","rows"]};
  const tasks=[...srcs.map(([id,sem])=>task(id,id==="Science"&&dynamicImage?"fixture.dynamic-image":"candiapl.source.v1",[],[fits("value",sem)])),
    ...(table?[task("Positions",dynamic?"fixture.dynamic-table":"candiapl.source.v1",[],[one("value","table",{nestedSchema:targetTable})])]:[]),
    task("Orchard","candiapl.cutout.v2",[{...fits("imageFile"),required:false,cardinality:"optional"},
      ...(table?[{name:"targetTable",type:"table",cardinality:"optional",required:false,nestedSchema:targetTable}]:[])],[cube]),
    task("AstroPhot",fit,[cutouts,models],[one("results","object")])];
  const wire=(from,to,conversion)=>({from,to,...(conversion?{conversion}:{})});
  const to=key=>({task:"AstroPhot",input:"cutouts",path:[0,key]});
  const ref=hdu=>operationPlan([[{op:"fits-reference",hdu}]],"inline");
  const orchard=path=>({task:"Orchard",output:"cube",path:["files",0,path]});
  const connections=[
    wire({task:"Science",output:"value"},{task:"Orchard",input:"imageFile"}),
    ...(table?[wire({task:"Positions",output:"value"},{task:"Orchard",input:"targetTable"})]:[]),
    wire(orchard("name"),to("name")),
    wire(orchard("path"),to("image"),ref(0)),
    ...[["Variance","variance","VAR"],["Mask","mask","MASK"],["PSF","psf","PSF"]].map(([source,key,hdu])=>
      wire({task:source,output:"value"},to(key),ref(hdu))),
  ];
  const pipeline={id:"orchard_to_astrophot",description:"",tasks,connections,externalInputs:[{task:"AstroPhot",input:"models"}]};
  const configuration={
    parameters:{...Object.fromEntries(srcs.map(([name],i)=>[name,name==="Science"&&dynamicImage?{}:{sourceId:"source-"+String(i+1).repeat(24)}])),
      ...(table&&!dynamic?{Positions:{sourceId:ownedTable}}:{}),
      Orchard:{target:{id:"one",...(table?{}:{ra:0,dec:-22.5}),width_arcsec:18,height_arcsec:12},cutout:{},imageSelection,
        ...(table?{targetColumns:{ra:"ra",dec:"dec"}}:{}),...(targetRow!==undefined?{targetRow}:{})}},
    inputs:{AstroPhot:{models:[{name:"target",type:"point model",ra:0,dec:-22.5,params:{sampling_mode:"midpoint"}}]}},
  };
  const saved={...record,document:{schemaVersion:1,pipeline,configuration,layout:{outputPaths:[],nodes:{}},samples:{}},
    inputs:[...srcs.map(([name])=>({key:name,binding:{kind:"source",taskId:name}})),
      ...(table&&!dynamic?[{key:"Positions",binding:{kind:"source",taskId:"Positions"}}]:[]),
      ...(table?[{key:"targetColumns",binding:{kind:"configuration",taskId:"Orchard",parameterPath:["targetColumns"]}},
        {key:"targetRow",binding:{kind:"configuration",taskId:"Orchard",parameterPath:["targetRow"]}}]:[]),
      {key:"target",binding:{kind:"configuration",taskId:"Orchard",parameterPath:["target"]}},
      {key:"imageSelection",binding:{kind:"configuration",taskId:"Orchard",parameterPath:["imageSelection"]}},
      {key:"models",binding:{kind:"external",taskId:"AstroPhot",input:"models"}}]};
  assert.equal(localValidation(pipeline).runnable,true,JSON.stringify(localValidation(pipeline).errors));
  return {saved,configuration,connections,installed:tasks.map(({adapter,id,inputs,outputs})=>({id:adapter,label:id,inputs,outputs})),validate:localValidation};
}

const replacementFiles=["science","variance","mask","psf"].map((role,i)=>({
  kind:"file",name:role+".fits",path:"/arc/fixture-owned/"+role+".fits",id:"source-"+String(i+6).repeat(24),
  semantic:["","image","mask","psf"][i],
}));
function replacementInspection({id,body}){
  const found=replacementFiles.find(file=>file.id===id);
  if(!found)return response({error:"source_changed",message:"The saved source no longer matches. Select it again."},409);
  const expected=body.expectedPort;
  assert.equal(expected.type,"file");
  assert.equal(expected.mediaType,"application/fits");
  const match=(expected.semanticType || "")===found.semantic;
  return response({source:{id,label:found.name,location:found.path},inspection:{format:"fits"},
    compatibility:{status:match?"compatible":"incompatible",issues:match?[]:[{message:"This file is not compatible with that input."}]},
    suggestedPort:{name:"value",type:"object",required:true,cardinality:"one"},scienceJobsCreated:0});
}
async function openSavedFile(f,task) {
  const section=f.rt.doc.querySelector(".saved-run-file-inputs");
  assert(section,"exact saved file inputs get a direct run-only section");
  const button=section.querySelector('[data-run-file="'+task+'"]');
  assert(button?.querySelector("svg"),"file review is an icon and a label");
  button.click();await f.settle();
  const dialog=f.rt.doc.querySelector(".source-dialog");
  assert.equal(dialog.open,true);
  assert.match(dialog.querySelector("h2").textContent,new RegExp(task));
  return dialog;
}
async function chooseFixtureFile(f,dialog,name) {
  const file=dialog.querySelectorAll(".source-file").find(row=>row.textContent===name);
  assert(file,"the normal owner-only picker lists the selected fixture file");
  file.click();await f.settle();
  return dialog.querySelector(".form-actions button");
}
async function exactDraftExport(f) {
  const create=URL.createObjectURL;
  let result;
  try {
    URL.createObjectURL=blob=>{result=blob.text();return "blob:synthetic-draft";};
    f.node("export-draft").click();
    assert(result,"capture the normal canvas export in memory with no disk or network");
    return await result;
  }finally{URL.createObjectURL=create;}
}

const stageDrainReply = (body = {error:"staging_rollout_draining"}, retryAfter = "30", status = 503) => ({
  ...response(body,status), headers: new Headers(retryAfter == null ? {} : {"Retry-After":retryAfter}),
});

test("an exact staging drain does not start a job and the explicit unchanged retry keeps its key",async()=>{
  const f=await fixture({postReply:(_,n)=>n===1?stageDrainReply():undefined});
  try {
    f.open(); f.submit(); await f.settle();
    assert.match(f.node("run-status").textContent,/No job started.*30 seconds/);
    assert.equal(f.button("View Runs"),undefined);
    assert.equal(f.node("run-dialog").open,true);
    await f.rt.timers(); await f.settle();
    assert.equal(f.posts.length,1,"waiting never submits");
    f.submit(); await f.settle();
    assert.equal(f.posts.length,2);
    assert.deepEqual(f.posts[1],f.posts[0],"exact body and intent survive the two explicit sends");
    assert.equal(f.node("run-dialog").open,false);
  } finally {f.rt.restore();}
});

test("a staging drain cannot erase an earlier acknowledgement that is still unknown",async()=>{
  const f=await fixture({postReply:(_,n)=>n===1?response({error:"pipeline_service_unavailable"},503):stageDrainReply()});
  try {
    f.open(); f.submit(); await f.settle();
    assert.match(f.node("run-status").textContent,/Submission not confirmed/);
    f.submit(); await f.settle();
    assert.match(f.node("run-status").textContent,/did not start another job.*earlier unconfirmed/);
    assert.equal(f.button("View Runs").hidden,false);
    assert.deepEqual(f.posts[1],f.posts[0]);
  } finally {f.rt.restore();}
});

test("drain readback is trusted only for the documented staging POST and exact response",async()=>{
  const accept = {error:"staging_rollout_draining"};
  for (const [path,method,result] of [
    [prefix+"/jobs","POST",stageDrainReply(accept,null)],
    [prefix+"/jobs","POST",stageDrainReply(accept,"30, 30")],
    [prefix+"/jobs","POST",stageDrainReply({...accept,extra:true})],
    [prefix+"/jobs","POST",stageDrainReply(accept,"30",502)],
    [prefix+"/jobs","GET",stageDrainReply()],
    [prefix+"/pipelines","POST",stageDrainReply()],
  ]) {
    await assert.rejects(runTransport.requestJson(path,{method,fetcher:async()=>result}),error=>{
      assert.equal(runTransport.stagingRolloutDraining?.(error) ?? false,false);
      assert.equal(error.status,result.status);
      return true;
    });
  }
});

test("changed fixed bindings cannot run by repeating Submit; explicit custom choice sends one unreferenced job",async()=>{
  const f=await fixture();
  try {
    f.open();f.edit({fixed:22,limit:2});f.submit();f.submit();await f.settle();
    assert.equal(f.posts.length,0);assert.equal(f.actions().hidden,false);
    assert.match(f.node("run-status").textContent,/no longer matches saved revision 4/);
    const alternative=f.button("Open saved pipeline"),custom=f.button("Run custom job");
    assert(alternative.querySelector("svg"));assert(custom.querySelector("svg"));
    assert.equal(f.rt.doc.activeElement,alternative);
    const fields=f.node("run-form").children;
    assert(fields.indexOf(f.node("run-status"))<fields.indexOf(f.actions()));
    assert(fields.indexOf(f.actions())<fields.indexOf(f.node("run-summary").parentElement));
    custom.click();custom.click();await f.settle();
    assert.equal(f.posts.length,1);assert.equal(Object.hasOwn(f.posts[0].body,"pipelineLibrary"),false);
    assert.deepEqual(f.posts[0].body.slices[0].parameters.science,{fixed:22,limit:2});
    assert.match(f.node("app-status").textContent,/Custom build submitted/);
  }finally{f.rt.restore();}
});


test("a saved run reuses only the exact independently selected owned catalogue handle",async()=>{
  const exact="source-"+"6".repeat(24);
  const different="source-"+"e".repeat(24);
  const selected={catalogKey:"owned-source:"+exact,label:"Previously selected science FITS",kind:"image-layer",
    availability:"file",scope:"private selected data",formatHint:"fits"};
  for(const failure of ["create","inspect",null]){
    let creates=0;
    const f=await fixture({...orchardDraft(),sourcePicker:{files:replacementFiles,catalogue:[selected],
      createCatalogue(body){
        assert.deepEqual(body,{kind:"catalog",catalogKey:selected.catalogKey});
        creates++;
        return response({source:{id:failure==="create"?different:exact}},201);
      }},fileInspection({id}){
        if(id===ownedScience)return response({error:"source_changed",message:"The saved source no longer matches."},409);
        return response({source:{id:failure==="inspect"?different:id,label:selected.label},inspection:{format:"fits"},
          compatibility:{status:"compatible",issues:[],fullValueCheck:false},scienceJobsCreated:0});
      }});
    try{
      f.open();
      const dialog=await openSavedFile(f,"Science");
      dialog.querySelector('[data-tab="silken"]').click();await f.settle();
      const use=await chooseFixtureFile(f,dialog,selected.label);
      assert.equal(creates,1);
      assert.deepEqual(f.inspections.map(x=>x.id),failure==="create"?[ownedScience]:[ownedScience,exact]);
      assert.equal(use.disabled,Boolean(failure));
      if (failure) {
        assert.match(dialog.textContent,/different data binding/);
        assert.doesNotMatch(dialog.textContent,/source-[a-f0-9]{24}|\/arc\//);
        assert.equal(dialog.open,true);
      } else {
        use.click();await f.settle();
        assert.equal(dialog.open,false);
        assert.match(f.rt.doc.querySelector(".saved-run-file-inputs").textContent,/Selected for this run/);
      }
      assert.equal(f.posts.length,0);
      assert.equal(f.libraryWrites.length,0);
    }finally{f.rt.restore();}
  }
});

test("a saved Orchard and AstroPhot run can replace Science, Variance, Mask, and PSF without editing its revision",async()=>{
  const {configuration,connections,...draft}=orchardDraft();
  const originalGraph=structuredClone(draft.saved.document.pipeline);
  const f=await fixture({hold:true,...draft,fileInspection:replacementInspection,
    sourcePicker:{files:replacementFiles}});
  try {
    const canvasBefore=await exactDraftExport(f);
    f.open();
    assert.equal(f.inspections.length,0,"no access request before the user chooses a slot");
    const panel=f.rt.doc.querySelector(".saved-run-file-inputs");
    assert.deepEqual(panel.querySelectorAll("[data-run-file]").map(node=>node.dataset.runFile),["Science","Variance","Mask","PSF"]);
    const wrong=await openSavedFile(f,"Science");
    assert.match(wrong.querySelector("[data-saved-source-status]").textContent,/no longer matches/);
    const badUse=await chooseFixtureFile(f,wrong,"mask.fits");
    assert.equal(badUse.textContent,"Use for this run");
    assert.equal(badUse.disabled,true,"an observed alternate contract cannot make the wrong file selectable");
    assert.equal(wrong.querySelector(".form-actions .check-label").hidden,true);
    badUse.click();
    assert.equal(wrong.open,true);
    for(const [i,name] of ["Science","Variance","Mask","PSF"].entries()) {
      const dialog=i===0?wrong:await openSavedFile(f,name);
      const use=await chooseFixtureFile(f,dialog,replacementFiles[i].name);
      assert.equal(use.disabled,false);
      assert.equal(dialog.querySelector(".form-actions .check-label").hidden,true);
      use.click();await f.settle();
      assert.equal(dialog.open,false);
      assert.equal(f.node("run-dialog").open,true);
      assert.equal(f.posts.length,0);
      assert.equal(f.libraryWrites.length,0);
    }
    assert.equal(panel.textContent.includes("/arc/"),false);
    assert.equal(panel.textContent.includes("source-"),false);
    f.submit();await f.settle();
    assert.equal(f.posts.length,1,"the existing staging gate is reached only via explicit Submit");
    const body=f.posts[0].body;
    assert.deepEqual(body.pipelineLibrary,reference);
    assert.deepEqual(body.pipeline,originalGraph);
    assert.deepEqual(body.pipeline.connections,connections);
    assert.deepEqual(body.slices[0].parameters.Orchard,configuration.parameters.Orchard);
    assert.deepEqual(body.slices[0].inputs,configuration.inputs);
    assert.deepEqual(["Science","Variance","Mask","PSF"].map(name=>body.slices[0].parameters[name].sourceId),
      replacementFiles.map(file=>file.id));
    assert.equal(f.actions(),null);
    assert.match(f.node("run-status").textContent,/Run access is on hold/);
    f.node("run-close").click();
    assert.equal(await exactDraftExport(f),canvasBefore,"the entire draft export stays byte-identical after the run gate");
    assert.equal(f.libraryWrites.length,0,"no automatic library save or revision change");
    f.open();
    await openSavedFile(f,"Science");
    assert.equal(f.inspections.at(-1).id,configuration.parameters.Science.sourceId,"a fresh run still starts with its original saved source");
    assert.equal(f.posts.length,1);
  }finally{f.rt.restore();}
});

test("check four exact saved FITS files without a job; an identified stale slot is repaired only for this run",async()=>{
  const {configuration,...draft}=orchardDraft();
  const ids=["Science","Variance","Mask","PSF"].map(task=>configuration.parameters[task].sourceId);
  const success=id=>response({source:{id},inspection:{format:"fits",formatVerified:true,schemaVersion:1},
    compatibility:{status:"compatible",fullValueCheck:false},scienceJobsCreated:0});
  let checkCount=0;
  const f=await fixture({...draft,hold:true,sourcePicker:{files:replacementFiles},
    fileInspection:({id,body})=>{
      assert.equal(body.expectedPort.mediaType,"application/fits");
      if(ids.includes(id)){
        checkCount++;
        if(id===ids[1])return response({error:"source_changed",message:"Secret path /arc/private/do-not-print.fits"},409);
        if(id===ids[2])return success("source-"+"9".repeat(24));
        return success(id);
      }
      return replacementInspection({id,body});
    }});
  try{
    const original=await exactDraftExport(f);
    f.open();
    assert.equal(f.inspections.length,0);
    const check=f.button("Check saved FITS");assert.ok(check?.querySelector("svg"));
    check.click();await f.settle();await f.settle();
    assert.equal(checkCount,4);
    const panel=f.rt.doc.querySelector(".saved-run-file-inputs");
    assert.match(panel.textContent,/File changed\. Select it again/);
    assert.match(panel.textContent,/Could not confirm metadata/,"a response for a different opaque source is not verified");
    assert.doesNotMatch(panel.textContent,/do-not-print|\/arc\/private/);
    assert.equal(f.posts.length,0);
    f.submit();await f.settle();
    assert.equal(f.posts.length,0,"the same known-stale file must not dispatch");
    assert.match(f.node("run-status").textContent,/Review Variance/);
    const picker=await openSavedFile(f,"Variance");
    const use=await chooseFixtureFile(f,picker,"variance.fits");use.click();await f.settle();
    f.node("run-item-id").value="target-1";
    f.submit();await f.settle();
    assert.equal(f.posts.length,1);
    const {body}=f.posts[0];
    assert.deepEqual(body.pipelineLibrary,reference);
    assert.equal(body.slices[0].id,"target-1");
    assert.equal(body.slices[0].parameters.Variance.sourceId,replacementFiles[1].id);
    assert.deepEqual(body.slices[0].inputs,configuration.inputs);
    assert.deepEqual(body.pipeline,draft.saved.document.pipeline);
    assert.equal(await exactDraftExport(f),original);
    assert.equal(f.libraryWrites.length,0);
  }finally{f.rt.restore();}
});

test("the saved FITS check doesn't paint an old graph/owner or try to launch a workspace",async()=>{
  let resolveOld;
  const f=await fixture({...orchardDraft(),fileInspection:(_,n)=>n===1?
    new Promise(resolve=>{resolveOld=resolve;}):response({error:"source_not_found"},404)});
  try{
    f.open();f.button("Check saved FITS").click();await f.settle();
    assert.ok(resolveOld);
    f.node("run-close").click();
    f.open();
    resolveOld(response({error:"source_changed"},409));await f.settle();
    const fresh=f.rt.doc.querySelector(".saved-run-file-inputs");
    assert.doesNotMatch(fresh.textContent,/File changed|not found|Review the marked/);
    assert.equal(f.posts.length,0);
    assert.equal(f.libraryWrites.length,0);
  }finally{f.rt.restore();}
});

test("only declared files receive the run-only picker and a changed canvas cannot confirm or submit an old selection",async()=>{
  const {...draft}=orchardDraft();
  draft.saved={...draft.saved,inputs:draft.saved.inputs.filter(entry=>entry.binding.taskId!=="PSF")};
  const f=await fixture({hold:true,...draft,fileInspection:replacementInspection,sourcePicker:{files:replacementFiles}});
  try {
    f.open();
    assert.deepEqual(f.rt.doc.querySelectorAll("[data-run-file]").map(node=>node.dataset.runFile),["Science","Variance","Mask"]);
    assert(f.rt.doc.querySelector('[data-run-source="PSF"]'),"undeclared fixed source keeps the ordinary draft-edit control");
    const science=await openSavedFile(f,"Science");
    const first=await chooseFixtureFile(f,science,"science.fits"); first.click();await f.settle();
    const variance=await openSavedFile(f,"Variance");
    const ready=await chooseFixtureFile(f,variance,"variance.fits");
    assert.equal(ready.disabled,false);
    f.node("pipeline-id").value="changed_saved_canvas";
    f.node("pipeline-id").dispatch("change"); await f.rt.timers(); await f.settle();
    ready.click();
    assert.equal(variance.open,true);
    assert.match(variance.textContent,/pipeline changed/i);
    variance.querySelector(".dialog-heading button").click();await f.settle();
    f.submit();await f.settle();
    assert.match(f.node("run-status").textContent,/saved pipeline changed/i);
    assert.equal(f.posts.length,0);
    assert.equal(f.libraryWrites.length,0);
  }finally{f.rt.restore();}
});

test("a lost reply is unconfirmed, and changing an allowed saved input creates a distinct request",async()=>{
  const f=await fixture({postReply:(_,n)=>{if(n===1)throw new TypeError("mock transport lost");}});
  try{
    f.open();f.submit();await f.settle();
    assert.equal(f.posts.length,1); assert.match(f.node("run-status").textContent,/may already be in Runs/);
    assert(f.button("View Runs"));
    f.edit({fixed:11,limit:9});f.submit();await f.settle();
    assert.equal(f.posts.length,2);assert.notEqual(f.posts[0].key,f.posts[1].key);
    assert.deepEqual(f.posts[1].body.pipelineLibrary,reference);
    assert.equal(f.posts[1].body.slices[0].parameters.science.limit,9);
  }finally{f.rt.restore();}
});

test("a held retry does not resolve the older unknown submission or enable Submit on return from Runs",async()=>{
  const f=await fixture({postReply:({body},n)=>n===1?wrongSavedReceipt(body):response({error:"staging_run_held"},409)});
  try{
    f.open();f.submit();await f.settle();
    f.submit();await f.settle();
    assert.equal(f.posts.length,2);assert.equal(f.posts[0].key,f.posts[1].key);
    assert.match(f.node("run-status").textContent,/Run access is on hold.*earlier submission is still unconfirmed/);
    assert.equal(f.node("run-submit").disabled,true);
    f.button("View Runs").click();await f.settle();
    f.button("Back to run settings").click();await f.settle();
    assert.equal(f.node("run-dialog").open,true);assert.equal(f.node("run-submit").disabled,true);
    f.submit();await f.settle();assert.equal(f.posts.length,2);
  }finally{f.rt.restore();}
});


const imageHdu=(index,name,shape)=>({index,name,kind:"image",data:{shape,dtype:"float32",units:"Jy"}});
const headerHdu=(index,name)=>({index,name,kind:"header"});
function observedCube({hdus=[imageHdu(0,"PRIMARY",[3,12,18])],id=ownedScience,range=false,snapshot=true,
    verified=true,changeInode=false,remount=false,returnsValue=false,content=true,complete=false}={}){
  const fingerprint={bytes:10240,mtimeNs:42,device:7,inode:9};
  const source={id,kind:range?"cube-range":snapshot?"upload":"storage",snapshot,fingerprint,
    ...(snapshot&&content?{contentSHA256:"b".repeat(64)}:{}),
    ...(range?{sourceSelection:{kind:"fits-plane-range-v1",start:4,stop:10,step:2}}:{})};
  const inspection={schemaVersion:1,format:"fits",formatVerified:verified,hdus,
    fingerprint:{...fingerprint,device:remount?11:7,inode:changeInode?12:9}};
  return response({source,inspection,compatibility:{status:"not_checked",fullValueCheck:complete},scienceJobsCreated:0,
    ...(returnsValue?{value:{path:"unused-fixture-only"}}:{})});
}
function orchardPlane(f){return f.node("run-parameters").querySelectorAll("input").find(node=>
  node.getAttribute("aria-label")==="Orchard Plane in connected FITS (optional, 0-based)");}


const verifiedSkyColumns=[{name:"ra",type:"number",units:"deg",unitStatus:"declared"},
  {name:"dec",type:"number",units:"deg",unitStatus:"declared"}];
function observedTable(count,{id=ownedTable,partial=false,sourceCount=count,changed=false,verified=true,columns=verifiedSkyColumns}={}){
  const fingerprint={bytes:256,mtimeNs:42,device:7,inode:9};
  const source={id,kind:"table",snapshot:true,contentSHA256:"b".repeat(64),fingerprint,rowCount:sourceCount,partial,
    ...(partial?{totalRows:40}:{}),label:"Synthetic sky targets"};
  const inspection={schemaVersion:1,format:"table",formatVerified:verified,rowCount:count,columns,
    fingerprint:changed?{...fingerprint,inode:10}:{...fingerprint}};
  return response({source,inspection,compatibility:{status:"compatible",fullValueCheck:false},scienceJobsCreated:0});
}
function orchardRow(f){
  return f.node("run-parameters").querySelectorAll("input").find(input=>
    /Orchard Table row/.test(input.getAttribute("aria-label")||""));
}
function setOrchardRow(f,value){
  const row=orchardRow(f);row.value=value;f.node("run-dialog").dispatch("input",{target:row});
}



test("hosted Orchard rejects a 2D explicit plane before any saved job is submitted",async()=>{
  const f=await fixture({...orchardDraft({imageSelection:{hdu:0,plane:0}}),
    fileInspection:()=>observedCube({hdus:[imageHdu(0,"PRIMARY",[12,18])]})});
  try {
    f.open();f.submit();await f.settle();
    assert.equal(f.posts.length,0);
    assert.deepEqual(f.inspections,[{id:ownedScience,body:{}}]);
    assert.match(f.node("run-status").textContent,/plane requires a 3D FITS cube/i);
  } finally {f.rt.restore();}
});

test("hosted Orchard preserves a valid exact target-row index but refuses a row outside the loaded table",async()=>{
  const f=await fixture({...orchardDraft({table:true}),tableInspection:()=>observedTable(2,{partial:true})});
  try {
    f.open();setOrchardRow(f,"3");f.submit();await f.settle();
    assert.equal(f.posts.length,0);
    assert.match(f.node("run-status").textContent,/row number 1 to 2 in the loaded preview/i);
    setOrchardRow(f,"2");f.submit();await f.settle();
    assert.equal(f.posts.length,1);
    assert.deepEqual(f.posts[0].body.pipelineLibrary,reference);
    assert.equal(f.posts[0].body.slices[0].parameters.Orchard.targetRow,1);
    assert.deepEqual(f.inspections,[{id:ownedTable,body:{}}]);
  } finally {f.rt.restore();}
});
