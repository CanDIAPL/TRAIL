import test from "node:test";
import assert from "node:assert/strict";
import {createOperationsEditor, keepOperationsInViewport, parseOperationPath, printOperationPath, operationPlan} from "../src/trail/static/operations-editor.js";
import {fixtureDocument} from "./trail-dom-fixture.mjs";
const lookup=(node,text)=>node.querySelectorAll("button").find(b=>b.textContent===text);
const field=(node,label)=>node.querySelectorAll("[aria-label]").find(e=>e.getAttribute("aria-label")===label);
test("operation selectors preserve named fields and literal odd keys or indexes",()=>{
  assert.deepEqual(parseOperationPath("image.data"),["image","data"]);
  const awkward=["","q.r",0,"0"];
  assert.deepEqual(parseOperationPath(printOperationPath(awkward)),awkward);
  assert.throws(()=>parseOperationPath("a..b"),/path/);
  assert.throws(()=>parseOperationPath("[null]"),/field/);
});
test("editor stacks stages, parallel fields, and explicit run placement",()=>{
  const doc=fixtureDocument("<html><body></body></html>");
  let applied;
  const {panel}=createOperationsEditor({document:doc,edge:{},labels:{source:"Numbers",target:"Calibrated values"},onSave:x=>{applied=x;},onRemove(){},onClose(){}});
  lookup(panel,"Add stage").click();
  field(panel,"Stage 1, operation 1 field path").value="left";field(panel,"Stage 1, operation 1 field path").dispatch("input");
  const float=field(panel,"Stage 1, operation 1 target type");float.value="float64";float.dispatch("change");
  lookup(panel,"Parallel operation").click();
  const parallel=field(panel,"Stage 1, operation 2 field path");parallel.value="right";parallel.dispatch("input");
  const kind=field(panel,"Stage 1, operation 2 type");kind.value="trim";kind.dispatch("change");
  lookup(panel,"Add stage").click();
  const next=field(panel,"Stage 2, operation 1 field path");next.value="right";next.dispatch("input");
  const target=field(panel,"Stage 2, operation 1 target type");target.value="integer";target.dispatch("change");
  const placement=field(panel,"Where operations run");placement.value="per-slice";
  lookup(panel,"Apply").click();
  assert.deepEqual(applied,operationPlan([[{op:"cast",to:"number",dtype:"float64",path:["left"]},{op:"trim",path:["right"]}],[{op:"cast",to:"integer",path:["right"]}]],"per-slice"));
  field(panel,"Move stage 2 up").click();
  lookup(panel,"Apply").click();
  assert.equal(applied.stages[0][0].to,"integer");
});
test("does not apply an empty stack",()=>{
  const doc=fixtureDocument("<html><body></body></html>");
  let called=false;
  const {panel}=createOperationsEditor({document:doc,edge:{},labels:{source:"X",target:"Y"},onSave(){called=true;},onRemove(){},onClose(){}});
  lookup(panel,"Apply").click();
  assert.equal(called,false);
  assert.match(panel.querySelector('[role="alert"]').textContent,/at least one/);
});
test("FITS reference keeps the selected HDU explicit and refuses a second operation",()=>{
  const doc=fixtureDocument("<html><body></body></html>");
  let applied;
  const {panel}=createOperationsEditor({document:doc,edge:{},labels:{source:"FITS file",target:"Image reference"},onSave:x=>{applied=x;},onRemove(){},onClose(){}});
  lookup(panel,"Add stage").click();
  const kind=field(panel,"Stage 1, operation 1 type");kind.value="fits-reference";kind.dispatch("change");
  const hdu=field(panel,"Stage 1, operation 1 FITS HDU"); hdu.value="SCI";hdu.dispatch("input");
  lookup(panel,"Apply").click();
  assert.deepEqual(applied,operationPlan([[{op:"fits-reference",hdu:"SCI"}]],"inline"));
  applied=undefined;
  lookup(panel,"Add stage").click();
  lookup(panel,"Apply").click();
  assert.equal(applied,undefined);
  assert.match(panel.querySelector('[role="alert"]').textContent,/by itself/);
});

test("growing and resizing an edge operation panel keeps it on screen and cleans up listeners",()=>{
  let height=257, notify, listen, disconnected=false;
  const panel={style:{},getBoundingClientRect(){return {height:Math.min(height,parseFloat(this.style.maxHeight))}}};
  const browser={innerWidth:1346,innerHeight:919,ResizeObserver:class {
    constructor(cb){notify=cb} observe(target){assert.equal(target,panel)} disconnect(){disconnected=true}
  },addEventListener(type,cb){assert.equal(type,"resize");listen=cb},removeEventListener(type,cb){assert.equal(type,"resize");assert.equal(cb,listen);listen=null}};
  const dispose=keepOperationsInViewport(panel,browser,{clientX:540,clientY:538});
  assert.equal(panel.style.top,"550px");
  height=472;notify();
  assert.equal(panel.style.top,"435px");
  browser.innerWidth=420;browser.innerHeight=360;listen();
  assert.deepEqual(panel.style,{width:"396px",maxHeight:"336px",left:"12px",top:"12px"});
  dispose();assert.equal(disconnected,true);assert.equal(listen,null);
});

test("keyboard focus remains in the graph operation editor after row rebuild and insertion",()=>{
  const doc=fixtureDocument("<html><body></body></html>");
  const {panel}=createOperationsEditor({document:doc,edge:{},labels:{source:"Source",target:"Target"},onSave(){},onRemove(){},onClose(){}});
  doc.body.append(panel);
  lookup(panel,"Add stage").click();
  let kind=field(panel,"Stage 1, operation 1 type");
  assert.equal(doc.activeElement,kind);
  kind.value="trim";kind.dispatch("change");
  const next=field(panel,"Stage 1, operation 1 type");
  assert.notEqual(kind,next);
  assert.equal(doc.activeElement,next);
  next.value="cast";next.dispatch("change");
  const numeric=field(panel,"Stage 1, operation 1 target type");
  numeric.value="integer";numeric.dispatch("change");
  assert.notEqual(numeric,field(panel,"Stage 1, operation 1 target type"));
  assert.equal(doc.activeElement,field(panel,"Stage 1, operation 1 target type"));
  lookup(panel,"Parallel operation").click();
  assert.equal(doc.activeElement,field(panel,"Stage 1, operation 2 type"));
  lookup(panel,"Add stage").click();
  assert.equal(doc.activeElement,field(panel,"Stage 2, operation 1 type"));
  field(panel,"Move stage 2 up").click();
  assert.equal(doc.activeElement,field(panel,"Stage 1, operation 1 type"));
  field(panel,"Remove stage 1").click();
  assert.equal(doc.activeElement,field(panel,"Stage 1, operation 1 type"));
  field(panel,"Remove stage 1, operation 2").click();
  assert.equal(doc.activeElement,field(panel,"Stage 1, operation 1 type"));
  field(panel,"Remove stage 1").click();
  assert.equal(doc.activeElement,lookup(panel,"Add stage"));
});

test("reopening an unknown operation refuses Apply until its stage is corrected", () => {
  const doc=fixtureDocument("<html><body></body></html>");
  let saves=0;
  const edge={conversion:{kind:"operations",version:1,execution:"per-slice",stages:[[{op:"trim",path:["label"]}],[{op:"unknown"}]]}};
  const {panel}=createOperationsEditor({document:doc,edge,labels:{source:"Fit.results.metrics",target:"Target.stats"},onSave(){saves++;},onRemove(){},onClose(){}});
  lookup(panel,"Apply").click();
  assert.equal(saves,0);
  assert.match(panel.querySelector('[role="alert"]').textContent,/supported operation in stage 2/);
  const kind=field(panel,"Stage 2, operation 1 type");
  kind.value="trim";kind.dispatch("change");lookup(panel,"Apply").click();
  assert.equal(saves,1);
});
