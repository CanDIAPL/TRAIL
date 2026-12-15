import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";
import {createTrailApp} from "../src/trail/static/app.js";
import {clone, compatiblePorts, draftConfiguration, emptyGraph, importDraft, localValidation} from "../src/trail/static/graph-model.js";
import {CUTOUT_ADAPTER, PREPARATION_ADAPTER, defaultScienceSettings, insertPreparation, preparationOffer, validateScienceSettings} from "../src/trail/static/science-settings.js";
import {fixtureRuntime} from "./trail-dom-fixture.mjs";

const contractSource = readFileSync(new URL("../src/trail/integrations/silken/preparation_contract.py", import.meta.url), "utf8");
const prepared = JSON.parse(contractSource.split("r'''")[1].split("'''")[0]);
const object = name => ({name, type:"object", cardinality:"one", required:true});
const source = {id:CUTOUT_ADAPTER,label:"Cutout",inputs:[],outputs:[object("cube")]};
const preparation = {id:PREPARATION_ADAPTER,label:"Prepare AstroPhot inputs",inputs:[object("cube")],outputs:[...prepared,object("provenance")]};
const target = {id:"mmp.5334d965-7286-465b-ad58-161bc0a598c1.fc4eee91-4dfc-45b1-bd5c-cdb446e6af69",label:"AstroPhot",inputs:prepared,outputs:[object("results")]};
const adapters = [source,preparation,target];
const graph = () => ({...emptyGraph(),tasks:[{...clone(source),id:"Cutout",adapter:source.id},{...clone(target),id:"AstroPhot",adapter:target.id}],connections:[{from:{task:"Cutout",output:"cube"},to:{task:"AstroPhot",input:"cutouts"}}]});
const html = readFileSync(new URL("../src/trail/static/index.html",import.meta.url),"utf8").replaceAll("__BASE__","/launch/trail").replaceAll("__API_PATH__","/api/pipeline-builder").replaceAll("__JOBS_PATH__","/api/pipeline-builder/jobs").replaceAll("__SESSION_PATH__","").replaceAll("__OUTPUT_PATH__","").replaceAll("__NAVIGATION__","");
const response = data => ({ok:true,status:200,json:async()=>data});

test("raw Cutout objects require the installed preparation adapter and are never array-cast", () => {
  const value = graph(), edge = value.connections[0];
  assert.equal(compatiblePorts(source.outputs[0],target.inputs[0]).compatible,false);
  assert.equal(preparationOffer(value,edge,[source,target]),null);
  assert.ok(preparationOffer(value,edge,adapters));
  const inserted = insertPreparation(value,edge,adapters);
  assert.equal(inserted.graph.tasks.length,3); assert.equal(inserted.graph.connections.length,3);
  assert.equal(inserted.modelsConnected,true);
  assert.equal(localValidation(inserted.graph).valid,true);
  assert.ok(inserted.graph.connections.every(edge => !edge.conversion));
  assert.deepEqual(value,graph(),"The original graph is unchanged until the explicit choice is applied.");
  const external = {...value,externalInputs:[{task:"AstroPhot",input:"models"}]};
  const preserved = insertPreparation(external,edge,adapters);
  assert.equal(preserved.modelsConnected,false); assert.deepEqual(preserved.graph.externalInputs,external.externalInputs);
});

test("preparation defaults do not fabricate calibrated files and estimates require an explicit acknowledgement", () => {
  const task = {id:"prepare",adapter:PREPARATION_ADAPTER};
  const defaults = defaultScienceSettings(task);
  assert.equal(defaults.models[0].type,"point model");
  assert.equal(defaults.models[0].params.sampling_mode,"midpoint");
  assert.throws(()=>validateScienceSettings(task,defaults),/variance and PSF/);
  const estimated = {...defaults,calibration:{mode:"estimated",psf_fwhm_arcsec:2}};
  assert.throws(()=>validateScienceSettings(task,estimated),/Confirm/);
  estimated.calibration.acknowledged = true;
  assert.equal(validateScienceSettings(task,estimated).calibration.acknowledged,true);
});

test("science settings reject server-incompatible image and model bounds before a run", () => {
  const cutout = {id:"Cutout",adapter:CUTOUT_ADAPTER};
  const settings = defaultScienceSettings(cutout);
  Object.assign(settings.target,{id:"target-1",ra:150,dec:2,width_arcsec:.1,height_arcsec:.1});
  settings.cutout.images[0] = {id:"image-1",type:"fits",path:"/arc/home/fixture/science.fits",hdu:"SCI_1"};
  assert.equal(validateScienceSettings(cutout,settings).cutout.images[0].id,"image-1");
  for (const invalid of [
    {...settings,target:{...settings.target,width_arcsec:.01}},
    {...settings,target:{...settings.target,id:"not an identifier"}},
    {...settings,cutout:{...settings.cutout,images:[{...settings.cutout.images[0],hdu:1025}]}},
  ]) assert.throws(()=>validateScienceSettings(cutout,invalid));
  const task = {id:"prepare",adapter:PREPARATION_ADAPTER};
  const model = defaultScienceSettings(task).models[0];
  const estimated = {calibration:{mode:"estimated",acknowledged:true,psf_fwhm_arcsec:2},models:Array.from({length:17},(_,i)=>({...model,name:"source_"+i}))};
  assert.throws(()=>validateScienceSettings(task,estimated),/1–16/);
});

test("saved configuration rejects execution identity and foreign tasks while old graph files remain compatible", () => {
  const value = graph(), config={parameters:{Cutout:{target:{id:"sky",ra:1,dec:2}}},inputs:{}};
  assert.deepEqual(importDraft({schemaVersion:1,pipeline:value,configuration:config}).configuration,config);
  assert.equal(Object.hasOwn(importDraft({schemaVersion:1,pipeline:value}),"configuration"),false);
  assert.throws(()=>draftConfiguration(value,{parameters:{foreign:{}}}),/unknown tool/);
  assert.throws(()=>draftConfiguration(value,{parameters:{Cutout:{identity:{subject:"forged"}}}}),/Execution identity/);
});

test("the controller adds inline calibration, saves, and submits a two-tool graph", async () => {
  const calls=[], runtime=fixtureRuntime(html,async(url,options={})=>{
    calls.push({url,options});
    if(url.endsWith("/adapters"))return response({adapters,tools:adapters.map(item=>({...item,adapter:item.id,runnable:true}))});
    if(url.endsWith("/types"))return response({types:[],baseTypes:[]});
    if(url.endsWith("/validate-pipeline")) {const result=localValidation(JSON.parse(options.body).pipeline);return response({...result,runnable:result.valid});}
    if(url.endsWith("/jobs")&&options.method==="POST")return response({id:"12345678-1234-4234-8234-123456789abc"});
    return response({jobs:[]});
  });
  let savedBlob; const create=URL.createObjectURL,revoke=URL.revokeObjectURL;
  URL.createObjectURL=blob=>{savedBlob=blob;return "blob:fixture";}; URL.revokeObjectURL=()=>{};
  const find = label => runtime.doc.querySelectorAll("[aria-label]").find(node => node.getAttribute("aria-label") === label);
  const save = () => runtime.doc.querySelectorAll("#inspector button").find(button=>button.textContent==="Save tool settings").click();
  try {
    createTrailApp(runtime.doc,runtime.browser); await runtime.settle();
    assert.equal(runtime.doc.querySelectorAll(".graph-node").length,0);
    find("Add Cutout").click(); runtime.paint();
    find("Cutout Right ascension (degrees)").value="150";
    find("Cutout Declination (degrees)").value="2";
    find("Cutout Science FITS").value="/arc/home/fixture/science.fits";
    save(); await runtime.timers();
    find("Add AstroPhot").click(); runtime.paint();
    const output=runtime.doc.querySelector('[data-direction="output"][data-task="Cutout"][data-port="cube"]');
    const input=runtime.doc.querySelector('[data-direction="input"][data-task="AstroPhot"][data-port="cutouts"]');
    output.dispatch("click",{detail:0}); input.click(); runtime.paint();
    assert.equal(runtime.doc.querySelector(".edge").getAttribute("data-status"),"incompatible");
    const dialog=runtime.doc.querySelector(".preparation-prompt");
    assert.ok(dialog);
    const controls=dialog.querySelectorAll("input");
    assert.equal(controls.length,3);
    controls[0].value="4";
    controls[2].checked=true;
    dialog.querySelector('[data-conversion-action="add"]').click(); runtime.paint();
    assert.equal(runtime.doc.querySelectorAll(".graph-node").length,2);
    assert.equal(runtime.doc.querySelectorAll(".edge").length,1);
    assert.equal(runtime.doc.querySelector(".edge").getAttribute("data-conversion"),"astrophot-calibration");
    await runtime.timers();
    assert.equal(runtime.doc.getElementById("run-open").disabled,false);
    runtime.doc.getElementById("export-draft").click(); assert.ok(savedBlob);
    const saved=JSON.parse(await savedBlob.text());
    assert.deepEqual(saved.pipeline.externalInputs,[{task:"AstroPhot",input:"models"}]);
    assert.equal(saved.pipeline.connections[0].conversion.settings.psf_fwhm_arcsec,4);
    assert.equal(saved.configuration.parameters.Cutout.cutout.images[0].path,"/arc/home/fixture/science.fits");
    runtime.doc.getElementById("new-draft").click(); runtime.paint();
    const file=runtime.doc.getElementById("draft-file"); file.files=[{size:JSON.stringify(saved).length,text:async()=>JSON.stringify(saved)}]; file.dispatch("change");
    await runtime.settle(); await runtime.timers();
    assert.equal(runtime.doc.querySelectorAll(".graph-node").length,2);
    runtime.doc.getElementById("run-open").click();
    const modelInput=runtime.doc.querySelector('#run-inputs [data-port="models"]')
      || runtime.doc.querySelectorAll("#run-inputs [data-port]").find(el=>el.dataset.port==="models");
    assert.ok(modelInput);
    modelInput.value=JSON.stringify([{name:"source",type:"point model",ra:150,dec:2,params:{sampling_mode:"midpoint"}}]);
    runtime.doc.getElementById("run-form").dispatch("submit");
    await runtime.settle();
    const submitted=calls.filter(call=>call.url.endsWith("/jobs")&&call.options.method==="POST");
    assert.equal(submitted.length,1);
    const body=JSON.parse(submitted[0].options.body);
    assert.deepEqual(body.pipeline,saved.pipeline);
    assert.deepEqual(body.slices[0].parameters,saved.configuration.parameters);
    assert.equal(body.pipeline.tasks.some(task=>task.adapter===PREPARATION_ADAPTER),false);
    assert.equal(body.pipeline.connections[0].conversion.kind,"astrophot-calibration");
    assert.equal(body.slices[0].inputs.AstroPhot.models[0].type,"point model");
  } finally {URL.createObjectURL=create;URL.revokeObjectURL=revoke;runtime.restore();}
});
