import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";
import {createTrailApp} from "../src/trail/static/app.js";
import {localValidation} from "../src/trail/static/graph-model.js";
import {fixtureRuntime} from "./trail-dom-fixture.mjs";

const api="/api/pipeline-builder", drafts=api+"/pipelines";
const id="a5daae94-ae83-4207-a18f-63be4ffa209c";
const response=body=>({ok:true,status:200,json:async()=>body});
const html=readFileSync(new URL("../src/trail/static/index.html",import.meta.url),"utf8")
  .replaceAll("__BASE__","/launch/trail").replaceAll("__API_PATH__",api).replaceAll("__JOBS_PATH__",api+"/jobs")
  .replaceAll("__SESSION_PATH__","").replaceAll("__OUTPUT_PATH__","/workspace").replaceAll("__NAVIGATION__","");
const fits={schemaVersion:1,format:"fits",hdus:[{
  selector:{name:"SCI",extver:2},kind:"image",required:false,
  data:{dtype:"float32",shape:[16,null,{minimum:1,maximum:9}],units:"Jy"},
  header:{type:"object",properties:{BUNIT:{type:"string",const:"Jy"}},required:["BUNIT"]},
}]};
const file={type:"file",mediaType:"application/fits"};
const referenceSchema={type:"string","x-trail":{...file,fileSchema:fits},description:"Documented science reference."};
const before={task:"extract",output:"catalog",path:["old.science"],projection:{...file,fileSchema:fits,nestedSchema:referenceSchema}};
const produced={name:"catalog",type:"object",cardinality:"one",required:true,
  nestedSchema:{type:"object",properties:{same_layout:referenceSchema},additionalProperties:true}};
const input={name:"image",...file,cardinality:"one",required:true,fileSchema:fits};
const out={name:"result",type:"number",units:"1",cardinality:"one",required:true};
const tasks=[
  {id:"extract",adapter:"fixture.orchard",description:"",inputs:[],outputs:[produced]},
  {id:"fit",adapter:"fixture.astrophot",description:"",inputs:[input],outputs:[out]},
];
const document={
  schemaVersion:1,
  pipeline:{id:"review_fits_layout",description:"Synthetic stage path fixture",tasks,
    connections:[{from:before,to:{task:"fit",input:"image"}}],externalInputs:[]},
  layout:{nodes:{extract:{x:70,y:60},fit:{x:520,y:110}},outputPaths:[]},
  configuration:{parameters:{extract:{},fit:{}},inputs:{}},samples:{},
};
const draft=(document, revision)=>({id,revision,document,name:"Owned review",description:"",owned:true,
  collection:"private",contentHash:String(revision).repeat(64),inputs:[]});
const presets=[
  {id:"hdf5",label:"HDF5 file",category:"Science",baseType:"file",port:{type:"file",mediaType:"application/x-hdf5"}},
  {id:"text",label:"Text",category:"General",baseType:"string",port:{type:"string"}},
];

async function mounted() {
  const writes=[];
  let own=draft(document,1);
  const page=fixtureRuntime(html,async (url,options={})=>{
    const method=options.method||"GET";
    assert.ok(!url.endsWith("/jobs")||method==="GET","Review may not submit a job");
    if(url===api+"/types")return response({types:presets,baseTypes:[]});
    if(url===api+"/adapters")return response({adapters:tasks.map(row=>({id:row.adapter,label:row.id,inputs:row.inputs,outputs:row.outputs}))});
    if(url===api+"/validate-pipeline")return response(localValidation(JSON.parse(options.body).pipeline,[]));
    if(url.startsWith(drafts+"?"))return response({pipelines:[own]});
    if(url===drafts+"/"+id && method==="GET")return response({pipeline:own});
    if(url===drafts+"/"+id && method==="PUT"){
      const data=JSON.parse(options.body);
      assert.equal(data.expectedRevision,own.revision);
      writes.push(data);
      own=draft(data.document,own.revision+1);
      return response({pipeline:own});
    }
    if(url===api+"/jobs")return response({jobs:[]});
    throw Error("Unexpected fixture gateway call "+method+" "+url);
  });
  const get=id=>page.doc.getElementById(id);
  const settle=async()=>{for(let i=0;i<4;i++)await page.settle();page.paint();await page.settle();};
  const local=()=>get("inspector").querySelector(".output-path-editor");
  const open=async()=>{
    get("pipeline-library").click(); await settle();
    const card=page.doc.querySelector(".pipeline-library-card");
    const button=[...card.querySelectorAll("button")].find(node=>node.textContent==="Open");
    assert.ok(button,"expected normal owner library Open");
    button.click(); await settle();
    const edge=page.doc.querySelector(".edge[data-connection-index]");
    assert.ok(edge,"expected a rendered saved connection");
    edge.click();
    assert.ok(local(),"expected the real nested output path editor");
  };
  const path=tokens=>{const control=local().querySelector(".output-path-tokens");control.value=JSON.stringify(tokens);control.dispatch("input");};
  const apply=()=>local().querySelector(".apply-output-path").click();
  const save=async()=>{get("save-pipeline").click();await settle();};
  createTrailApp(page.doc,page.browser); await settle();
  return {page,local,open,path,apply,save,writes,receipt:()=>own};
}

test("owned nested FITS path Apply and save/reopen preserve the exact authored layout; unrelated fields do not inherit it",async()=>{
  const f=await mounted();
  try{
    await f.open();
    f.apply();
    assert.equal(f.writes.length,0,"Apply may not save the private draft by itself");
    await f.save();
    assert.deepEqual(f.receipt().document.pipeline.connections[0].from.projection.fileSchema, fits,
      "an unchanged Apply must not erase the authored FITS fileSchema");
    assert.deepEqual(f.receipt().document.pipeline.connections[0].from,before);
    assert.equal(f.writes.length,1,"the explicit Save still follows hosted private-save behavior");
    assert.equal(f.receipt().revision,2);
    assert.deepEqual(f.receipt().document.layout.outputPaths,[]);

    // Retargeting to a known field with that same explicit contract may retain it.
    f.path(["same_layout"]); f.apply(); await f.save();
    assert.equal(f.writes.length,2);
    const matching=f.receipt().document.pipeline.connections[0].from;
    assert.deepEqual(matching.path,["same_layout"]);
    assert.deepEqual(matching.projection.fileSchema,fits);
    assert.deepEqual(matching.projection.nestedSchema,referenceSchema);

    // On a genuine reopen and explicit retarget to an unknown field, neither
    // representation of the *old* layout travels to the unrelated path.
    await f.open();
    f.path(["unreviewed_science"]);
    assert.match(f.local().textContent,/will not carry over the saved FITS file structure/);
    f.apply(); await f.save();
    assert.equal(f.writes.length,3);
    const unrelated=f.receipt().document.pipeline.connections[0].from;
    assert.deepEqual(unrelated.path,["unreviewed_science"]);
    assert.equal(Object.hasOwn(unrelated.projection,"fileSchema"),false);
    assert.equal(Object.hasOwn(unrelated.projection.nestedSchema["x-trail"],"fileSchema"),false);
    assert.equal(unrelated.projection.nestedSchema.description,referenceSchema.description);
    assert.deepEqual(f.receipt().document.pipeline.tasks,tasks,"selector edits are not tool contract changes");
  }finally{f.page.restore();}
});

test("changing an inherited FITS declaration to HDF5 does not retain its FITS layout",async()=>{
  const f=await mounted();
  try{
    await f.open();
    f.local().querySelector(".type-picker-toggle").click();
    const type=[...f.local().querySelectorAll('[role="option"]')].find(node=>node.textContent==="HDF5 file");
    assert.ok(type);type.click();
    assert.match(f.local().textContent,/will not carry over the saved FITS file structure/);
    f.apply(); await f.save();
    assert.equal(f.writes.length,1);
    const selected=f.receipt().document.pipeline.connections[0].from;
    assert.deepEqual(selected.path,before.path);
    assert.equal(selected.projection.mediaType,"application/x-hdf5");
    assert.equal(Object.hasOwn(selected.projection,"fileSchema"),false);
    assert.equal(Object.hasOwn(selected.projection.nestedSchema["x-trail"],"fileSchema"),false);
    assert.equal(Object.hasOwn(selected.projection.nestedSchema["x-trail"], "mediaType"), false);
    assert.equal(selected.projection.nestedSchema.description,referenceSchema.description);
  }finally{f.page.restore();}
});
