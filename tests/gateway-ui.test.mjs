import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import {createRunMonitor} from '../src/trail/static/run-monitor.js';
import {createTrailApp} from '../src/trail/static/app.js';
import {requestJson} from '../src/trail/static/ui.js';
import {createPipelineLibrary} from '../src/trail/static/pipeline-library.js';
import {fixtureDocument, fixtureRuntime} from './trail-dom-fixture.mjs';
import './trail-graph-cases.mjs';
import './trail-output-cases.mjs';
import './trail-array-cases.mjs';
import './trail-conversion-cases.mjs';
import './trail-science-preparation-cases.mjs';
import './trail-source-palette.test.mjs';
import './trail-operations-editor-cases.mjs';
import './trail-gateway-signin.test.mjs';
import './trail-stage-held-gateway.test.mjs';
import './trail-staging-saved-fits-rollout.test.mjs';
import './trail-historical-run-revision.test.mjs';
import './trail-exact-saved-result-correlation.test.mjs';
import './trail-projection-file-layout.test.mjs';

const source = readFileSync(new URL('../src/trail/static/index.html', import.meta.url), 'utf8');
const html = source.replaceAll('__BASE__','/launch/trail').replaceAll('__API_PATH__','/api/pipeline-builder').replaceAll('__JOBS_PATH__','/api/pipeline-builder/jobs').replaceAll('__SESSION_PATH__','').replaceAll('__OUTPUT_PATH__','/workspace').replaceAll('__NAVIGATION__','<a href="/tools">All tools</a>');
const port=(name,type='number')=>({name,type,required:true,cardinality:'one'});
const adapters=[{id:'test.source',label:'Source',inputs:[],outputs:[port('value')]},{id:'test.target',label:'Target',inputs:[port('input','string')],outputs:[port('result')]}];
const types={types:[{id:'number',label:'Number',category:'General',baseType:'number',port:{type:'number'}},{id:'string',label:'Text',category:'General',baseType:'string',port:{type:'string'}}],baseTypes:[{id:'number',accepts:['integer','number']},{id:'string',accepts:['string']}]};
const response=data=>({ok:true,status:200,json:async()=>data});

function monitor(jobsPath,request) {
  const doc=fixtureDocument('<html><body><p id="status"></p><button id="refresh"></button><div id="job-list"></div></body></html>');
  const calls=[];
  const instance=createRunMonitor({document:doc,root:doc.getElementById('job-list'),status:doc.getElementById('status'),refresh:doc.getElementById('refresh'),jobsPath,request:request||(async(url,options)=>{calls.push({url,options});return{jobs:[]};}),timer:()=>calls.push({timer:true}),clearTimer(){}});
  return{calls,doc,instance};
}
test('a deployment without a browser gateway makes no private requests or polling timer',async()=>{
  const{calls,doc,instance}=monitor('');await instance.update();assert.deepEqual(calls,[]);assert.equal(doc.getElementById('refresh').hidden,true);assert.match(doc.getElementById('status').textContent,/authenticated browser gateway/);
});
test('configured monitoring reads the owner route without a service credential',async()=>{
  const{calls,doc,instance}=monitor('/private/pipeline/jobs');await instance.update();assert.equal(calls.find(call=>call.url).url,'/private/pipeline/jobs');assert.match(doc.getElementById('status').textContent,/No pipeline runs yet/);
  let capture;await requestJson('/private/pipeline/jobs',{fetcher:async(url,options)=>{capture={url,options};return response({jobs:[]});}});
  assert.equal(capture.options.credentials,'same-origin');assert.equal(capture.options.headers.Authorization,undefined);assert.equal(capture.options.redirect,'error');instance.destroy();
});
test('an account reset discards an old delayed run list',async()=>{
  let resolve;const deferred=new Promise(done=>resolve=done);const{doc,instance}=monitor('/api/pipeline-builder/jobs',()=>deferred);
  const pending=instance.update();instance.reset();resolve({jobs:[{id:'old-owner',name:'private old result',counts:{completed:1},status:'completed'}]});await pending;
  assert.equal(doc.getElementById('job-list').children.length,0);assert.doesNotMatch(doc.getElementById('status').textContent,/private/);instance.destroy();
});

test('the SPA adds tools, retains an invalid visual wire and changes views without changing its URL',async()=>{
  const calls=[];const runtime=fixtureRuntime(html,async(url,options)=>{calls.push({url,options});if(url.endsWith('/adapters'))return response({adapters});if(url.endsWith('/types'))return response(types);if(url.endsWith('/validate-pipeline'))return response({valid:false,runnable:false,connections:[{index:0,compatible:false,errors:[{code:'type_mismatch',message:'Types differ'}]}],errors:[],warnings:[]});return response({jobs:[]});});
  try{
    createTrailApp(runtime.doc,runtime.browser);await runtime.settle();runtime.paint();
    const add=runtime.doc.querySelectorAll('.palette-tool button');assert.equal(add.length,2);add[0].click();add[1].click();runtime.paint();
    assert.equal(runtime.doc.querySelectorAll('.graph-node').length,2);
    const output=runtime.doc.querySelector('[data-direction="output"]');output.dispatch('click',{detail:0});runtime.doc.querySelector('[data-direction="input"]').click();runtime.paint();
    assert.equal(runtime.doc.querySelectorAll('.edge').length,1);assert.equal(runtime.doc.querySelector('.edge').getAttribute('data-compatible'),'false');assert.match(runtime.doc.querySelector('.edge').textContent,/Incompatible types/);
    assert.equal(runtime.doc.getElementById('generate').disabled,true);assert.equal(runtime.doc.getElementById('run-open').disabled,true);
    await runtime.timers();assert.equal(calls.filter(call=>call.options?.method==='POST').length,1);assert.equal(calls.at(-1).url,'/api/pipeline-builder/validate-pipeline');
    const url=runtime.browser.location.href;runtime.doc.getElementById('tab-wrappers').click();assert.equal(runtime.doc.getElementById('view-wrappers').hidden,false);runtime.doc.getElementById('tab-runs').click();await runtime.settle();assert.equal(runtime.browser.location.href,url);assert.equal(calls.filter(call=>call.url.endsWith('/jobs')&&call.options?.method==='POST').length,0);
  }finally{runtime.restore();}
});

test('a graph edit invalidates an in-flight successful generation instead of showing stale code',async()=>{
  let compiled;const pending=new Promise(resolve=>compiled=resolve);
  const runtime=fixtureRuntime(html,async(url)=>{if(url.endsWith('/adapters'))return response({adapters:[adapters[0]]});if(url.endsWith('/types'))return response(types);if(url.endsWith('/validate-pipeline'))return response({valid:true,runnable:true,connections:[],errors:[],warnings:[]});if(url.endsWith('/compile-pipeline'))return pending;return response({jobs:[]});});
  try{
    createTrailApp(runtime.doc,runtime.browser);await runtime.settle();runtime.doc.querySelector('.palette-tool button').click();await runtime.timers();
    assert.equal(runtime.doc.getElementById('generate').disabled,false);runtime.doc.getElementById('generate').click();await runtime.settle();
    const name=runtime.doc.getElementById('pipeline-id');name.value='changed_pipeline';name.dispatch('change');compiled(response({source:'STALE_SOURCE',manifest:{},sha256:'old'}));await runtime.settle();
    assert.equal(runtime.doc.getElementById('generated-result').hidden,true);assert.doesNotMatch(runtime.doc.getElementById('generated-code').textContent,/STALE/);
  }finally{runtime.restore();}
});

test('port types are searchable and selecting a new type updates the draft without executing a job',async()=>{
  const calls=[];const runtime=fixtureRuntime(html,async(url,options)=>{calls.push({url,options});if(url.endsWith('/adapters'))return response({adapters:[adapters[0]]});if(url.endsWith('/types'))return response(types);return response({valid:true,runnable:true,connections:[],errors:[],warnings:[]});});
  try{
    createTrailApp(runtime.doc,runtime.browser);await runtime.settle();runtime.doc.querySelector('.palette-tool button').click();runtime.doc.getElementById('tab-wrappers').click();
    runtime.doc.querySelector('.type-picker-toggle').click();const search=runtime.doc.querySelector('.type-menu input');search.value='Text';search.dispatch('input');
    const choices=runtime.doc.querySelectorAll('.type-option');assert.equal(choices.length,1);assert.match(choices[0].textContent,/String/);choices[0].click();runtime.doc.getElementById('apply-definition').click();
    assert.match(runtime.doc.querySelector('.port-type').textContent,/String/);assert.equal(calls.filter(call=>call.url.endsWith('/jobs')).length,0);
  }finally{runtime.restore();}
});

test('unknown and cross-origin configured gateway paths cannot receive browser requests',async()=>{
  for(const value of ['https://other.invalid/api/jobs','//other.invalid/api/jobs','__JOBS_PATH__','/api/jobs/../other']){
    const{calls,instance}=monitor(value);await instance.update();assert.equal(calls.length,0);
  }
  await assert.rejects(requestJson('https://other.invalid/api/jobs',{fetcher:()=>{throw new Error('must not fetch');}}),/gateway/);
});

test('applying a nested schema sends an object and invalid schema edits stay unapplied',async()=>{
  const calls=[];const tool={...adapters[0],outputs:[port('value','object')]};
  const runtime=fixtureRuntime(html,async(url,options)=>{calls.push({url,options});if(url.endsWith('/adapters'))return response({adapters:[tool]});if(url.endsWith('/types'))return response(types);return response({valid:true,runnable:true,connections:[],errors:[],warnings:[]});});
  try{
    createTrailApp(runtime.doc,runtime.browser);await runtime.settle();runtime.doc.querySelector('.palette-tool button').click();runtime.doc.getElementById('tab-wrappers').click();
    const schema=runtime.doc.querySelector('.port-options textarea');schema.value='{"type":"object","properties":{"flux":{"type":"number"}}}';schema.dispatch('input');
    runtime.doc.getElementById('apply-definition').click();await runtime.timers();
    const body=JSON.parse(calls.filter(call=>call.url.endsWith('/validate-pipeline')).at(-1).options.body);
    assert.deepEqual(body.pipeline.tasks[0].outputs[0].nestedSchema,{type:'object',properties:{flux:{type:'number'}}});
    const count=calls.filter(call=>call.url.endsWith('/validate-pipeline')).length;
    for(const invalid of ['[]','null','{"limit":1e999}']){
      const draft=runtime.doc.querySelector('.port-options textarea');draft.value=invalid;draft.dispatch('input');runtime.doc.getElementById('apply-definition').click();await runtime.timers();
      assert.match(runtime.doc.getElementById('definition-status').textContent,/valid JSON object/);
    }
    assert.equal(calls.filter(call=>call.url.endsWith('/validate-pipeline')).length,count);
  }finally{runtime.restore();}
});

test('pointer dragging moves a node and completes an output-to-input wire',async()=>{
  const runtime=fixtureRuntime(html,async(url)=>url.endsWith('/adapters')?response({adapters}):url.endsWith('/types')?response(types):response({valid:false,runnable:false,connections:[],errors:[],warnings:[]}));
  try{
    createTrailApp(runtime.doc,runtime.browser);await runtime.settle();const add=runtime.doc.querySelectorAll('.palette-tool button');add[0].click();add[1].click();runtime.paint();
    const heading=runtime.doc.querySelector('.node-heading'),node=heading.parentElement,before=node.style.transform;
    heading.dispatch('pointerdown',{pointerId:7,clientX:80,clientY:90});runtime.doc.dispatch('pointermove',{pointerId:7,clientX:155,clientY:130});runtime.doc.dispatch('pointerup',{pointerId:7,clientX:155,clientY:130});runtime.paint();
    assert.notEqual(node.style.transform,before);assert.match(node.style.transform,/123px, 105px/);
    const output=runtime.doc.querySelector('[data-direction="output"]'),input=runtime.doc.querySelector('[data-direction="input"]');
    output.dispatch('pointerdown',{pointerId:8,clientX:300,clientY:100});runtime.doc.dispatch('pointermove',{pointerId:8,clientX:450,clientY:100});runtime.doc.pointTarget=input;runtime.doc.dispatch('pointerup',{pointerId:8,clientX:450,clientY:100});runtime.paint();
    assert.equal(runtime.doc.querySelectorAll('.edge').length,1);assert.equal(runtime.doc.querySelector('.edge').getAttribute('data-compatible'),'false');
  }finally{runtime.restore();}
});

test('a premeasured pointer wire keeps its target stationary when guidance appears',async()=>{
  const compatible=[adapters[0],{...adapters[1],inputs:[port('input')]}];
  const runtime=fixtureRuntime(html,async(url,options)=>{
    if(url.endsWith('/adapters'))return response({adapters:compatible});
    if(url.endsWith('/types'))return response(types);
    const connected=JSON.parse(options.body).pipeline.connections.length===1;
    return response({valid:connected,runnable:connected,connections:connected?[{index:0,compatible:true,errors:[]}]:[],errors:[],warnings:[]});
  });
  try{
    createTrailApp(runtime.doc,runtime.browser);await runtime.settle();
    const add=runtime.doc.querySelectorAll('.palette-tool button');add[0].click();add[1].click();runtime.paint();
    const status=runtime.doc.getElementById('app-status'),stage=runtime.doc.getElementById('graph-stage');
    const output=runtime.doc.querySelector('[data-direction="output"]'),input=runtime.doc.querySelector('[data-direction="input"]');
    // Model the actual zero-to-32px status row above the canvas. This is a
    // hit-testing/event regression; real browser geometry is checked separately.
    const css=readFileSync(new URL('../src/trail/static/app.css',import.meta.url),'utf8');
    const statusRule=/\.app-status:not\(:empty\)\{([^}]*)\}/.exec(css)[1];
    const height=Number(/min-height:(\d+)px/.exec(statusRule)[1]);
    for(const element of [stage,output,input]){
      const bounds=element.getBoundingClientRect.bind(element);
      element.getBoundingClientRect=()=>{const rect=bounds(),shift=status.textContent?height:0;return{...rect,y:rect.y+shift,top:rect.top+shift,bottom:rect.bottom+shift};};
    }
    runtime.doc.elementFromPoint=(x,y)=>[output,input].find(element=>{
      const rect=element.getBoundingClientRect();return x>=rect.left&&x<=rect.right&&y>=rect.top&&y<=rect.bottom;
    })||stage;
    const center=element=>{const rect=element.getBoundingClientRect();return{clientX:rect.left+rect.width/2,clientY:rect.top+rect.height/2};};
    const start=center(output),end=center(input);
    output.dispatch('pointerdown',{pointerId:11,...start});
    const afterPress=center(input);
    runtime.doc.dispatch('pointermove',{pointerId:11,...end});
    runtime.doc.dispatch('pointerup',{pointerId:11,...end});
    // The browser may synthesize a click on the shared canvas ancestor after up.
    runtime.doc.getElementById('graph-viewport').dispatch('click',{target:runtime.doc.getElementById('graph-nodes')});
    runtime.paint();
    assert.equal(runtime.doc.querySelectorAll('.edge').length,1);
    assert.deepEqual(afterPress,end);
    assert.equal(runtime.doc.querySelector('.canvas-notice').hidden,true);
    await runtime.timers();assert.equal(runtime.doc.getElementById('generate').disabled,false);assert.equal(runtime.doc.getElementById('run-open').disabled,false);
    status.textContent='Existing API warning';
    runtime.doc.querySelector('[data-direction="output"]').dispatch('click',{detail:0});
    assert.equal(status.textContent,'Existing API warning');assert.equal(runtime.doc.querySelector('.canvas-notice').hidden,false);
    runtime.doc.getElementById('graph-viewport').dispatch('keydown',{key:'Escape'});
    assert.equal(status.textContent,'Existing API warning');assert.equal(runtime.doc.querySelector('.canvas-notice').hidden,true);
  }finally{runtime.restore();}
});

test('expanded run outputs stay visible across polling and late reveal callbacks',async()=>{
  const bulk='12345678-1234-4234-8234-123456789abc',other='22345678-1234-4234-8234-123456789abc';
  const jobs=[{id:bulk,name:'Completed bulk',status:'completed',counts:{completed:3}},{id:other,name:'Other run',status:'completed',counts:{completed:1}}];
  const slices=[0,1,2].map(index=>({id:'slice-'+index,status:'completed',steps:{fit:{status:'completed'}},outputOptions:[0,1].map(output=>({taskId:'fit',outputName:'model',artifactId:String(output).repeat(64),label:'model.fits',kind:'image',available:true}))}));
  const runtime=fixtureRuntime(html,async(url)=>url.endsWith('/adapters')?response({adapters}):url.endsWith('/types')?response(types):url.includes('?offset=')?response({sliceOffset:0,totalSlices:3,slices}):response({jobs}));
  let observer;
  runtime.browser.localStorage.getItem=()=> 'on';runtime.browser.matchMedia=()=>({matches:false,addEventListener(){}});
  runtime.browser.IntersectionObserver=class{
    constructor(callback){this.callback=callback;this.targets=new Set();observer=this;}
    observe(target){this.targets.add(target);}
    unobserve(target){this.targets.delete(target);}
    disconnect(){this.targets.clear();}
  };
  try{
    createTrailApp(runtime.doc,runtime.browser);await runtime.settle();runtime.doc.getElementById('tab-runs').click();await runtime.settle();runtime.paint();
    let details=runtime.doc.querySelector(`[data-job-id="${bulk}"]`);
    assert.equal(details.classList.contains('scroll-reveal'),true);
    observer.callback([{target:details,isIntersecting:false}]);
    details.open=true;details.dispatch('toggle');await runtime.settle();
    assert.equal(details.classList.contains('scroll-reveal'),false);
    assert.equal(details.querySelectorAll('.output-chip button').length,6);
    assert.equal(details.querySelectorAll('.output-chip button').some(button=>button.disabled),false);
    observer.callback([{target:details,isIntersecting:false}]);
    assert.equal(details.classList.contains('scroll-reveal'),false);
    const first=details,poll=[...runtime.intervals.values()].find(item=>item.delay===5000);
    await poll.callback();await runtime.settle();
    details=runtime.doc.querySelector(`[data-job-id="${bulk}"]`);
    assert.equal(details===first,true);assert.equal(details.open,true);
    assert.equal(details.classList.contains('scroll-reveal'),false);
    assert.equal(details.querySelectorAll('.output-chip button').length,6);
    assert.equal(runtime.doc.querySelector(`[data-job-id="${other}"]`).classList.contains('scroll-reveal'),true);
  }finally{runtime.restore();}
});

test('a stale positive validation cannot enable generation after the graph changes',async()=>{
  let finish;const delayed=new Promise(resolve=>finish=resolve);let validations=0;
  const runtime=fixtureRuntime(html,async(url)=>{if(url.endsWith('/adapters'))return response({adapters});if(url.endsWith('/types'))return response(types);if(url.endsWith('/validate-pipeline')){validations++;return delayed;}return response({jobs:[]});});
  try{
    createTrailApp(runtime.doc,runtime.browser);await runtime.settle();const add=runtime.doc.querySelectorAll('.palette-tool button');add[0].click();await runtime.timers();assert.equal(validations,1);
    add[1].click();finish(response({valid:true,runnable:true,connections:[],errors:[],warnings:[]}));await runtime.settle();
    assert.equal(runtime.doc.getElementById('generate').disabled,true);assert.equal(runtime.doc.getElementById('run-open').disabled,true);
  }finally{runtime.restore();}
});

test('changing accounts clears the canvas and ignores an old generated wrapper',async()=>{
  let account='owner-a',finish;const delayed=new Promise(resolve=>finish=resolve);
  const signed=html.replace('data-session-path=""','data-session-path="/api/session"');
  const runtime=fixtureRuntime(signed,async(url)=>{if(url==='/api/session')return response({authenticated:true,user:{subject:account,username:account}});if(url.endsWith('/adapters'))return response({adapters:[adapters[0]]});if(url.endsWith('/types'))return response(types);if(url.endsWith('/validate-pipeline'))return response({valid:true,runnable:true,connections:[],errors:[],warnings:[]});if(url.endsWith('/compile-pipeline'))return delayed;return response({jobs:[]});});
  try{
    createTrailApp(runtime.doc,runtime.browser);await runtime.settle();await runtime.settle();runtime.doc.querySelector('.palette-tool button').click();await runtime.timers();
    runtime.doc.getElementById('generate').click();await runtime.settle();account='owner-b';runtime.browser.dispatch('focus');await runtime.settle();await runtime.settle();
    finish(response({source:'PRIVATE_OLD_SOURCE',manifest:{},sha256:'old'}));await runtime.settle();assert.equal(runtime.doc.querySelectorAll('.graph-node').length,0);assert.equal(runtime.doc.getElementById('generated-result').hidden,true);assert.doesNotMatch(runtime.doc.getElementById('generated-code').textContent,/PRIVATE/);
  }finally{runtime.restore();}
});

test('run submission retries retain one idempotency key and duplicate clicks do not post twice',async()=>{
  const posts=[];let attempts=0;
  const runtime=fixtureRuntime(html,async(url,options)=>{if(url.endsWith('/adapters'))return response({adapters:[adapters[0]]});if(url.endsWith('/types'))return response(types);if(url.endsWith('/validate-pipeline'))return response({valid:true,runnable:true,connections:[],errors:[],warnings:[]});if(url.endsWith('/jobs')&&options.method==='POST'){posts.push(options);if(++attempts===1)throw new Error('Connection interrupted');return response({id:'12345678-1234-4234-8234-123456789abc'});}return response({jobs:[]});});
  try{
    createTrailApp(runtime.doc,runtime.browser);await runtime.settle();runtime.doc.querySelector('.palette-tool button').click();await runtime.timers();runtime.doc.getElementById('run-open').click();
    assert.equal(runtime.doc.getElementById('run-summary').textContent,'1 tool · 0 connections');
    runtime.doc.getElementById('run-parameters').querySelector('textarea').value='{}';const form=runtime.doc.getElementById('run-form');form.dispatch('submit');form.dispatch('submit');await runtime.settle();
    assert.equal(posts.length,1);assert.match(runtime.doc.getElementById('run-status').textContent,/same submission key/);form.dispatch('submit');await runtime.settle();
    assert.equal(posts.length,2);assert.equal(posts[0].headers['Idempotency-Key'],posts[1].headers['Idempotency-Key']);assert.equal(posts[0].body,posts[1].body);assert.equal(JSON.parse(posts[0].body).layout,undefined);assert.equal(runtime.doc.getElementById('run-dialog').open,false);assert.equal(runtime.doc.getElementById('view-runs').hidden,false);
  }finally{runtime.restore();}
});

test('a completed artifact opens only the fixed SILKEN receiver with an opaque handoff',async()=>{
  const job='12345678-1234-4234-8234-123456789abc',id='a'.repeat(64),artifact='b'.repeat(64),posts=[],destinations=[];
  const runtime=fixtureRuntime(html,async(url,options)=>{
    if(url.endsWith('/adapters'))return response({adapters});if(url.endsWith('/types'))return response(types);
    if(url.endsWith('/handoffs')){posts.push({url,body:JSON.parse(options.body)});return response({schemaVersion:1,id,kind:'image'});}
    if(url.includes('?offset='))return response({sliceOffset:0,totalSlices:1,slices:[{id:'slice-00000',status:'completed',steps:{fit:{status:'completed'}},outputOptions:[{taskId:'fit',outputName:'model',artifactId:artifact,label:'model.fits',kind:'image',available:true}]}]});
    return response({jobs:[{id:job,name:'Existing science',status:'completed',counts:{completed:1}}]});
  });
  runtime.browser.open=()=>({opener:{},location:{replace:value=>destinations.push(value)},close(){}});
  try{
    createTrailApp(runtime.doc,runtime.browser);await runtime.settle();runtime.doc.getElementById('tab-runs').click();await runtime.settle();const details=runtime.doc.querySelector('.job');details.open=true;details.dispatch('toggle');await runtime.settle();
    runtime.doc.querySelector('.output-chip button').click();await runtime.settle();
    assert.equal(posts.length,1);assert.deepEqual(posts[0].body,{schemaVersion:1,sliceId:'slice-00000',taskId:'fit',outputName:'model',artifactId:artifact});
    assert.equal(posts[0].url,`/api/pipeline-builder/jobs/${job}/handoffs`);assert.deepEqual(destinations,[`/workspace/app/index.html?trail_import=${id}`]);
    assert.equal(Object.hasOwn(posts[0].body,'path'),false);
  }finally{runtime.restore();}
});

test('new pipeline is reversible and does not remove owner runs',async()=>{
  const runtime=fixtureRuntime(html,async(url)=>url.endsWith('/adapters')?response({adapters:[adapters[0]]}):url.endsWith('/types')?response(types):response({jobs:[]}));
  try{
    createTrailApp(runtime.doc,runtime.browser);await runtime.settle();runtime.doc.querySelector('.palette-tool button').click();assert.equal(runtime.doc.querySelectorAll('.graph-node').length,1);
    runtime.doc.getElementById('new-draft').click();assert.equal(runtime.doc.querySelectorAll('.graph-node').length,0);runtime.doc.getElementById('undo').click();assert.equal(runtime.doc.querySelectorAll('.graph-node').length,1);
  }finally{runtime.restore();}
});

test('focus refresh joins a delayed foreground generation preflight without cancelling the click',async()=>{
  let sessionReads=0,compiles=0,holdSession=false,finishSession;
  const waiting=new Promise(resolve=>{finishSession=resolve;});
  const session=()=>response({authenticated:true,user:{subject:'owner-a'}});
  const signed=html.replace('data-session-path=""','data-session-path="/api/session"');
  const runtime=fixtureRuntime(signed,async(url,options={})=>{
    if(url==='/api/session'){
      sessionReads++;
      if(!holdSession)return session();
      return new Promise((resolve,reject)=>{
        options.signal?.addEventListener('abort',()=>reject(new DOMException('Aborted','AbortError')),{once:true});
        waiting.then(resolve,reject);
      });
    }
    if(url.endsWith('/adapters'))return response({adapters:[adapters[0]]});
    if(url.endsWith('/types'))return response(types);
    if(url.endsWith('/validate-pipeline'))return response({valid:true,runnable:true,connections:[],errors:[],warnings:[]});
    if(url.endsWith('/compile-pipeline')){compiles++;return response({source:'GENERATED_WITH_ONE_CLICK',manifest:{},sha256:'test'});}
    return response({jobs:[]});
  });
  try{
    createTrailApp(runtime.doc,runtime.browser);await runtime.settle();await runtime.settle();
    runtime.doc.querySelector('.palette-tool button').click();await runtime.timers();
    const generate=runtime.doc.getElementById('generate');assert.equal(generate.disabled,false);
    holdSession=true;const initialReads=sessionReads;
    generate.click();await runtime.settle();
    runtime.browser.dispatch('focus');await runtime.settle();
    const timer=[...runtime.intervals.values()].find(item=>item.delay===15000).callback();
    finishSession(session());await timer;await runtime.settle();await runtime.settle();
    assert.equal(sessionReads-initialReads,1,'the foreground click and background refresh must share the probe');
    assert.equal(compiles,1,'the user must not have to click Generate twice');
    assert.match(runtime.doc.getElementById('generated-code').textContent,/GENERATED_WITH_ONE_CLICK/);
  }finally{finishSession(session());runtime.restore();}
});

test('session recovery clears its own warning without clearing a newer action error',async()=>{
  let sessionFailure=false,finishSession;
  const signed=html.replace('data-session-path=""','data-session-path="/api/session"');
  const goodSession=()=>response({authenticated:true,user:{subject:'owner-a',username:'owner-a'}});
  const runtime=fixtureRuntime(signed,async(url)=>{
    if(url==='/api/session')return finishSession?new Promise(resolve=>{finishSession=resolve;}):sessionFailure?{ok:false,status:502,json:async()=>({})}:goodSession();
    if(url.endsWith('/adapters'))return response({adapters});if(url.endsWith('/types'))return response(types);
    return response({jobs:[{id:'first',name:'Current run',status:'completed',counts:{completed:1}}]});
  });
  try{
    createTrailApp(runtime.doc,runtime.browser);await runtime.settle();await runtime.settle();
    const sessionPoll=[...runtime.intervals.values()].find(item=>item.delay===15000),status=runtime.doc.getElementById('app-status');
    sessionFailure=true;await sessionPoll.callback();await runtime.settle();assert.match(status.textContent,/Unable to complete/);
    runtime.doc.getElementById('tab-runs').click();await runtime.settle();assert.match(runtime.doc.getElementById('status').textContent,/1 runs/);
    sessionFailure=false;await sessionPoll.callback();await runtime.settle();assert.equal(status.textContent,'');assert.equal(status.classList.contains('error'),false);
    sessionFailure=true;await sessionPoll.callback();await runtime.settle();assert.match(status.textContent,/Unable to complete/);
    sessionFailure=false;finishSession=true;const pending=sessionPoll.callback();await runtime.settle();
    const file=runtime.doc.getElementById('draft-file');file.files=[{size:1_048_577}];file.dispatch('change');await runtime.settle();assert.match(status.textContent,/smaller than 1 MiB/);
    finishSession(goodSession());await pending;await runtime.settle();assert.match(status.textContent,/smaller than 1 MiB/);assert.equal(status.classList.contains('error'),true);
  }finally{runtime.restore();}
});

for (const [delay, phaseLabel] of [[0,'catalogue completion'],[2,'obsolete session continuation']]) {
test('overlapping session warnings survive '+phaseLabel,async()=>{
  const job='12345678-1234-4234-8234-123456789abc';let phase='initial',sessionReads=0,finishTools,finishProbe;
  const tools=new Promise(resolve=>{finishTools=resolve;}),probe=new Promise(resolve=>{finishProbe=resolve;});
  const signed=html.replace('data-session-path=""','data-session-path="/api/session"');
  const runtime=fixtureRuntime(signed,async url=>{
    if(url==='/api/session'){
      if(phase==='initial')return response({authenticated:true,user:{subject:'owner-a'}});
      if(++sessionReads===1)return response({authenticated:true,user:{subject:'owner-b'}});
      return probe;
    }
    if(url.endsWith('/adapters'))return phase==='initial'?response({adapters:[]}):tools;
    if(url.endsWith('/types'))return response(types);
    if(url.includes('?offset='))return response({sliceOffset:0,totalSlices:1,slices:[{id:'slice',status:'completed',steps:{},outputOptions:[{taskId:'fit',outputName:'image',artifactId:'b'.repeat(64),label:'model.fits',kind:'image',available:true}]}]});
    return response({jobs:[{id:job,name:'Existing output',status:'completed',counts:{completed:1}}]});
  });
  try{
    createTrailApp(runtime.doc,runtime.browser);await runtime.settle();await runtime.settle();runtime.doc.getElementById('tab-runs').click();await runtime.settle();
    const card=runtime.doc.querySelector('.job');card.open=true;card.dispatch('toggle');await runtime.settle();phase='changed';card.querySelector('.output-chip button').click();await runtime.settle();await runtime.settle();
    runtime.browser.dispatch('focus');await runtime.settle();
    // Exercise both sides of catalogue completion before the obsolete
    // ensureSession continuation; no wall-clock delays or service calls.
    finishTools(response({adapters:[]}));for(let index=0;index<delay;index++)await Promise.resolve();
    finishProbe({ok:false,status:502,json:async()=>({})});await runtime.settle();await runtime.settle();
    assert.equal(sessionReads,2);assert.match(runtime.doc.getElementById('app-status').textContent,/Unable to complete/);
  }finally{runtime.restore();}
});
}

test('a delayed catalogue success retains a newer explicit-action error',async()=>{
  let reloading=false,finishTools;const delayed=new Promise(resolve=>{finishTools=resolve;});
  const runtime=fixtureRuntime(html,async url=>url.endsWith('/adapters')?reloading?delayed:response({adapters}):url.endsWith('/types')?response(types):response({jobs:[]}));
  try{
    const app=createTrailApp(runtime.doc,runtime.browser);await runtime.settle();reloading=true;const pending=app.refresh();await runtime.settle();
    assert.match(runtime.doc.getElementById('app-status').textContent,/Loading tools/);
    const file=runtime.doc.getElementById('draft-file');file.files=[{size:1_048_577}];file.dispatch('change');await runtime.settle();assert.match(runtime.doc.getElementById('app-status').textContent,/smaller than 1 MiB/);
    finishTools(response({adapters:[{...adapters[0],label:'Refreshed source'}]}));await pending;await runtime.settle();
    assert.match(runtime.doc.querySelector('.palette-tool').textContent,/Refreshed source/);assert.match(runtime.doc.getElementById('app-status').textContent,/smaller than 1 MiB/);assert.equal(runtime.doc.getElementById('app-status').classList.contains('error'),true);
  }finally{runtime.restore();}
});

test('an old-owner 401 cannot reset a new account but a current 401 still signs it out',async()=>{
  let account='owner-a',finishOld,jobReads=0,currentUnauthorized=false;
  const delayed=new Promise(resolve=>{finishOld=resolve;});
  const signed=html.replace('data-session-path=""','data-session-path="/api/session"');
  const unauthorized=()=>({ok:false,status:401,json:async()=>({error:'authentication_required'})});
  const runtime=fixtureRuntime(signed,async(url)=>{
    if(url==='/api/session')return response({authenticated:!!account,user:{subject:account,username:account}});
    if(url.endsWith('/adapters'))return response({adapters:[{...adapters[0],label:account}]});if(url.endsWith('/types'))return response(types);
    if(url.endsWith('/jobs')){if(++jobReads===1)return delayed;return currentUnauthorized?unauthorized():response({jobs:[]});}
    return response({valid:true,runnable:true,connections:[],errors:[],warnings:[]});
  });
  try{
    createTrailApp(runtime.doc,runtime.browser);await runtime.settle();await runtime.settle();runtime.doc.getElementById('tab-runs').click();await runtime.settle();
    account='owner-b';runtime.browser.dispatch('focus');await runtime.settle();await runtime.settle();
    assert.match(runtime.doc.querySelector('.palette-tool').textContent,/owner-b/);runtime.doc.querySelector('.palette-tool button').click();assert.equal(runtime.doc.querySelectorAll('.graph-node').length,1);
    finishOld(unauthorized());await runtime.settle();await runtime.settle();
    assert.equal(runtime.doc.querySelectorAll('.graph-node').length,1);assert.match(runtime.doc.querySelector('.palette-tool').textContent,/owner-b/);
    currentUnauthorized=true;const poll=[...runtime.intervals.values()].find(item=>item.delay===5000);await poll.callback();await runtime.settle();
    assert.equal(runtime.doc.querySelectorAll('.graph-node').length,0);assert.equal(runtime.doc.querySelectorAll('.palette-tool').length,0);assert.equal(runtime.doc.getElementById('run-open').disabled,true);
    account='';await [...runtime.intervals.values()].find(item=>item.delay===15000).callback();await runtime.settle();assert.match(runtime.doc.getElementById('app-status').textContent,/Sign in through CanDIAPL/);
  }finally{runtime.restore();}
});

test('unchanged run cards keep identity and a revealed job cannot be hidden by polling',async()=>{
  const visible='visible',below='below',newId='new';let jobs=[{id:visible,name:'Visible run',status:'completed',counts:{completed:1}},{id:below,name:'Below viewport',status:'completed',counts:{completed:1}}];
  const positions=new Map([[visible,80],[below,1200],[newId,20]]);let observer;
  const runtime=fixtureRuntime(html,async(url)=>url.endsWith('/adapters')?response({adapters}):url.endsWith('/types')?response(types):response({jobs:JSON.parse(JSON.stringify(jobs))}));
  const create=runtime.doc.createElement;
  runtime.doc.createElement=tag=>{const node=create(tag);if(tag==='details')node.getBoundingClientRect=()=>{const top=positions.get(node.dataset.jobId)||0;return{top,bottom:top+80,left:0,right:600,width:600,height:80};};return node;};
  runtime.browser.localStorage.getItem=()=> 'on';runtime.browser.matchMedia=()=>({matches:false,addEventListener(){}});
  runtime.browser.IntersectionObserver=class{constructor(callback){this.callback=callback;this.targets=new Set();observer=this;}observe(node){this.targets.add(node);}unobserve(node){this.targets.delete(node);}disconnect(){this.targets.clear();}};
  try{
    createTrailApp(runtime.doc,runtime.browser);await runtime.settle();runtime.doc.getElementById('tab-runs').click();await runtime.settle();
    const first=runtime.doc.querySelector(`[data-job-id="${visible}"]`),offscreen=runtime.doc.querySelector(`[data-job-id="${below}"]`),root=runtime.doc.getElementById('job-list');
    assert.equal(first.classList.contains('scroll-visible'),true);assert.equal(offscreen.classList.contains('scroll-reveal'),true);assert.equal(offscreen.classList.contains('scroll-visible'),false);
    observer.callback([{target:first,isIntersecting:false}]);assert.equal(first.classList.contains('scroll-visible'),true);
    let replacements=0;const replace=root.replaceChildren.bind(root);root.replaceChildren=(...nodes)=>{replacements++;return replace(...nodes);};
    const poll=[...runtime.intervals.values()].find(item=>item.delay===5000);for(let index=0;index<3;index++){await poll.callback();await runtime.settle();}
    assert.equal(runtime.doc.querySelector(`[data-job-id="${visible}"]`)===first,true);assert.equal(runtime.doc.querySelector(`[data-job-id="${below}"]`)===offscreen,true);assert.equal(replacements,0);
    positions.set(below,180);observer.callback([{target:offscreen,isIntersecting:true}]);assert.equal(offscreen.classList.contains('scroll-visible'),true);assert.equal(observer.targets.has(offscreen),false);
    observer.callback([{target:offscreen,isIntersecting:false}]);assert.equal(offscreen.classList.contains('scroll-visible'),true);
    jobs=[{id:newId,name:'New run',status:'completed',counts:{completed:1}},...jobs];await poll.callback();await runtime.settle();
    assert.equal(root.children[1]===first,true);assert.equal(root.children[2]===offscreen,true);assert.equal(replacements,0);assert.equal(root.children[0].classList.contains('scroll-reveal'),true);
  }finally{runtime.restore();}
});

test('unchanged output details preserve focused in-flight controls while updated job status stays current',async()=>{
  const id='12345678-1234-4234-8234-123456789abc',handoffId='a'.repeat(64);let job={id,name:'Existing output',status:'running',counts:{completed:1,running:1}},finishHandoff,detailReads=0;
  const handoff=new Promise(resolve=>{finishHandoff=resolve;}),page={sliceOffset:0,totalSlices:1,slices:[{id:'slice-00000',status:'completed',steps:{fit:{status:'completed'}},outputOptions:[{taskId:'fit',outputName:'model',artifactId:'b'.repeat(64),label:'model.fits',kind:'image',available:true}]}]};
  const savedNow=Date.now;let now=savedNow();Date.now=()=>now;
  const runtime=fixtureRuntime(html,async(url)=>{if(url.endsWith('/adapters'))return response({adapters});if(url.endsWith('/types'))return response(types);if(url.endsWith('/handoffs'))return handoff;if(url.includes('?offset=')){detailReads++;return response(JSON.parse(JSON.stringify(page)));}return response({jobs:[{...job,counts:{...job.counts}}]});});
  try{
    createTrailApp(runtime.doc,runtime.browser);await runtime.settle();runtime.doc.getElementById('tab-runs').click();await runtime.settle();
    const card=runtime.doc.querySelector('.job');card.open=true;card.dispatch('toggle');await runtime.settle();const view=card.querySelector('.output-chip button');view.focus();view.click();await runtime.settle();assert.equal(view.disabled,true);
    const poll=[...runtime.intervals.values()].find(item=>item.delay===5000);now+=5000;await poll.callback();await runtime.settle();
    assert.equal(detailReads,2);assert.equal(runtime.doc.querySelector('.job')===card,true);assert.equal(card.querySelector('.output-chip button')===view,true);assert.equal(view.disabled,true);assert.equal(runtime.doc.getElementById('job-list').contains(runtime.doc.activeElement),true);
    finishHandoff(response({schemaVersion:1,id:handoffId,kind:'image'}));await runtime.settle();await runtime.settle();assert.equal(view.disabled,false);
    job={...job,status:'completed',counts:{completed:2}};now+=5000;await poll.callback();await runtime.settle();
    assert.equal(runtime.doc.querySelector('.job')===card,true);assert.match(card.querySelector('summary').textContent,/2\/2 items complete/);assert.equal(card.querySelectorAll('button').some(button=>/Cancel remaining|Retry remote/.test(button.textContent)),false);
  }finally{Date.now=savedNow;runtime.restore();}
});

test('removed run detail responses cannot overwrite a later card with the same id',async()=>{
  const id='reappearing';let jobs=[{id,name:'First appearance',status:'completed',counts:{completed:1}}],finishOld,reads=0;
  const delayed=new Promise(resolve=>{finishOld=resolve;});
  const page=label=>({sliceOffset:0,totalSlices:1,slices:[{id:'slice',target:{id:label},status:'completed',steps:{}}]});
  const {doc,instance}=monitor('/api/pipeline-builder/jobs',async url=>url.includes('?offset=')?++reads===1?delayed:page('Current item'):{jobs});
  await instance.update();let card=doc.querySelector('.job');card.open=true;card.dispatch('toggle');await Promise.resolve();
  jobs=[];await instance.update();jobs=[{id,name:'New appearance',status:'completed',counts:{completed:1}}];await instance.update();
  card=doc.querySelector('.job');card.open=true;card.dispatch('toggle');for(let index=0;index<8;index++)await Promise.resolve();assert.match(card.textContent,/Current item/);
  finishOld(page('Obsolete item'));for(let index=0;index<8;index++)await Promise.resolve();assert.match(card.textContent,/Current item/);assert.doesNotMatch(card.textContent,/Obsolete/);instance.destroy();
});

test('conversion step progress uses the supplied readable label while ordinary tool names stay intact',async()=>{
  const id='trailConvert0123456789abcdef0123';
  const {doc,instance}=monitor('/api/pipeline-builder/jobs',async url=>url.endsWith('/jobs')
    ? {jobs:[{id:'run',name:'Cube pipeline',status:'completed',counts:{completed:1}}]}
    : {slices:[{id:'cube',status:'completed',steps:{source:{status:'completed'},[id]:{label:'FITS → HDF5',status:'completed'},target:{status:'completed'}}}],sliceOffset:0,totalSlices:1});
  try{
    await instance.update();
    const card=doc.querySelector('.job');card.open=true;card.dispatch('toggle');
    for(let index=0;index<8;index++)await Promise.resolve();
    const steps=doc.querySelector('.stages');
    assert.match(steps.textContent,/FITS → HDF5/);
    assert.doesNotMatch(steps.textContent,/trailConvert/);
    assert.match(steps.textContent,/source/);assert.match(steps.textContent,/target/);
  }finally{instance.destroy();}
});

test('new tools omit legacy AstroPhot and preparation while imported tasks remain editable',async()=>{
  const legacy={id:'astrophot.joint.v1',label:'astrophot.joint.v1',inputs:[],outputs:[port('result','object')]};
  const preparation={id:'candiapl.astrophot.prepare.v1',label:'Prepare AstroPhot inputs',inputs:[],outputs:[port('result','object')]};
  const approved={id:'mmp.12345678-1234-4234-8234-123456789abc.87654321-4321-4321-8321-cba987654321',label:'AstroPhot',inputs:[],outputs:[port('result','object')]};
  const sourceAdapter={id:'candiapl.source.v1',label:'Source',inputs:[],outputs:[port('value','file')]};
  const runtime=fixtureRuntime(html,async url=>url.endsWith('/adapters')?response({adapters:[sourceAdapter,legacy,approved,preparation],tools:[{...preparation,adapter:preparation.id},{...approved,adapter:approved.id}]}):url.endsWith('/types')?response(types):response({valid:true,runnable:true,connections:[],errors:[],warnings:[]}));
  const open=async adapter=>{
    const value={schemaVersion:1,pipeline:{id:'example',tasks:[{id:'data',adapter,inputs:[],outputs:[port('value','file')]}],connections:[],externalInputs:[]}};
    const file=runtime.doc.getElementById('draft-file');file.files=[{size:500,text:async()=>JSON.stringify(value)}];file.dispatch('change');await runtime.settle();
    runtime.doc.getElementById('tab-wrappers').click();const selected=runtime.doc.getElementById('wrapper-tool');selected.value='data';selected.dispatch('change');
    return runtime.doc.getElementById('definition-adapter');
  };
  try{
    createTrailApp(runtime.doc,runtime.browser);await runtime.settle();
    assert.equal(runtime.doc.querySelectorAll('.palette-tool').length,1);
    assert.match(runtime.doc.querySelector('.palette-tool').textContent,/AstroPhot/);
    assert.doesNotMatch(runtime.doc.querySelector('.palette-tool').textContent,/Prepare/);
    const fresh=await open('candiapl.source.v1');
    assert(!fresh.children.some(option=>option.value===legacy.id||option.value===preparation.id));
    assert.equal(fresh.children.filter(option=>option.textContent==='AstroPhot').length,1);
    const historical=await open(legacy.id);
    assert(historical.children.some(option=>option.value===legacy.id));
    assert.equal(historical.value,legacy.id);
    const savedPreparation=await open(preparation.id);
    assert(savedPreparation.children.some(option=>option.value===preparation.id));
    assert.equal(savedPreparation.value,preparation.id);
  }finally{runtime.restore();}
});

test('a test-only Source asks for run data and cannot submit its sample as a run input',async()=>{
  const calls=[],sourceAdapter={id:'candiapl.source.v1',label:'Source',inputs:[],outputs:[port('value','file')]};
  const runtime=fixtureRuntime(html,async(url,options)=>{
    calls.push({url,options});if(url.endsWith('/adapters'))return response({adapters:[sourceAdapter],tools:[]});
    if(url.endsWith('/types'))return response(types);if(url.endsWith('/validate-pipeline'))return response({valid:true,runnable:true,connections:[],errors:[],warnings:[]});
    return response({jobs:[]});
  });
  const value={schemaVersion:1,pipeline:{id:'sample_only',tasks:[{id:'data',adapter:sourceAdapter.id,inputs:[],outputs:[port('value','file')]}],connections:[],externalInputs:[]},configuration:{parameters:{},inputs:{}},samples:{data:{sourceId:'source-'+'a'.repeat(24),label:'Private test sample'}}};
  const open=async()=>{
    const file=runtime.doc.getElementById('draft-file');file.files=[{size:800,text:async()=>JSON.stringify(value)}];file.dispatch('change');await runtime.settle();await runtime.timers();
  };
  try{
    createTrailApp(runtime.doc,runtime.browser);await runtime.settle();await open();
    assert.equal(runtime.doc.getElementById('graph-status').textContent,'Choose run data');
    assert.equal(runtime.doc.getElementById('run-open').disabled,false);
    runtime.doc.getElementById('run-open').click();assert.equal(runtime.doc.getElementById('run-dialog').open,true);
    runtime.doc.getElementById('run-form').dispatch('submit');await runtime.settle();
    assert.match(runtime.doc.getElementById('run-status').textContent,/choose data for this run/);
    assert.equal(calls.filter(call=>call.url.endsWith('/jobs')&&call.options?.method==='POST').length,0);
    runtime.doc.getElementById('run-dialog').close();
    value.configuration.parameters.data={sourceId:'source-'+'b'.repeat(24)};await open();
    assert.equal(runtime.doc.getElementById('graph-status').textContent,'Ready to run');
    assert.equal(calls.filter(call=>call.url.endsWith('/jobs')&&call.options?.method==='POST').length,0);
  }finally{runtime.restore();}
});

async function openSyntheticPublicFork({rejectFirst=false,loseFirst=false}={}){
  const doc=fixtureDocument('<html><body></body></html>'), calls=[], statuses=[];
  const base='/api/pipeline-builder', sourceId='fixture_public_revision', privateId='fixture_private_copy';
  const original={pipeline:{id:'canary_graph',description:'Published source'}};
  const draft={pipeline:{id:'canary_graph',description:'Private changes'}};
  const current={id:sourceId,name:'Curated fixture',revision:4,collection:'candiapl',document:original,inputs:[]};
  let opened, revision=1; const storedForks = new Map();
  const forkPath=base+'/pipelines/public/'+sourceId+'/revisions/4/fork';
  const library=createPipelineLibrary({document:doc,apiPath:base,getDocument:()=>draft,
    onOpen:value=>{opened=value;},onStatus:message=>statuses.push(message),request:async (url,options)=>{
      if(url.startsWith(base+'/pipelines?collection=mine'))return {pipelines:[]};
      if(url.startsWith(base+'/pipelines?collection=candiapl'))return {pipelines:[current]};
      if(url===base+'/pipelines/public/'+sourceId+'/revisions/4')return {pipeline:current};
      calls.push({url,options});
      if(rejectFirst){rejectFirst=false;const error=Error('Draft refused');error.status=400;throw error;}
      if(url===forkPath){
        const key=options.body.saveAttemptId;
        if(!storedForks.has(key))storedForks.set(key,{...current,id:privateId,collection:'private',revision,document:options.body.document||original});
        if(loseFirst){loseFirst=false;throw Error('Save committed but response lost');}
        return {pipeline:storedForks.get(key)};
      }
      if(url===base+'/pipelines/'+privateId)return {pipeline:{...current,id:privateId,collection:'private',revision:++revision,document:options.body.document}};
      throw Error('Unexpected request in isolated fixture');
    }});
  await library.open();
  doc.querySelector('[data-collection="candiapl"]').click();
  await new Promise(setImmediate);
  doc.querySelector('.library-card-actions button').click();
  await new Promise(setImmediate);
  assert.equal(opened,original);
  return {library,calls,statuses,draft,forkPath,storedForks};
}

test('saving edits from a public template makes one private request at revision one',async()=>{
  const flow=await openSyntheticPublicFork();
  const saved=await flow.library.save();
  assert.equal(flow.calls.length,1);
  const {saveAttemptId} = flow.calls[0].options.body;
  assert.match(saveAttemptId,/^[0-9a-f-]{36}$/);
  assert.deepEqual(flow.calls[0],{url:flow.forkPath,options:{method:'POST',body:{document:flow.draft,saveAttemptId}}});
  assert.equal(saved.revision,1);
  assert.deepEqual(saved.document,flow.draft);
  assert.equal(flow.library.active().openedPublic,false);
  assert.equal(flow.statuses.at(-1),'Saved privately · revision 1');
  const next=await flow.library.save();
  assert.equal(next.revision,2);
  assert.equal(flow.calls[1].options.method,'PUT');
});

test('an edited fork retry recovers the first saved copy after response loss',async()=>{
  const flow=await openSyntheticPublicFork({loseFirst:true});
  await assert.rejects(flow.library.save(),/response lost/);
  assert.equal(flow.storedForks.size,1);
  assert.equal(flow.library.active().openedPublic,true);
  assert.equal((await flow.library.save()).revision,1);
  assert.deepEqual(flow.calls[0],flow.calls[1]);
  assert.equal(flow.storedForks.size,1);
  assert.equal(flow.library.active().openedPublic,false);
});

test('when first fork save is refused the UI retains the public source for retry',async()=>{
  const flow=await openSyntheticPublicFork({rejectFirst:true});
  await assert.rejects(flow.library.save(),/Draft refused/);
  assert.equal(flow.library.active().openedPublic,true);
  assert.equal((await flow.library.save()).revision,1);
  assert.equal(flow.calls.length,2);
  assert(flow.calls.every(call=>call.url===flow.forkPath&&call.options.method==='POST'));
});

function communityUnpublishFixture(action, refresh) {
  const doc=fixtureDocument('<html><body></body></html>'), requests=[], statuses=[];
  const row={id:'fixture_unpublish_01',revision:2,visibility:'private',name:'Community fixture',publication:{revision:2},inputs:[]};
  const unpublished={...row,revision:3,publication:null};
  let lists=0;
  const library=createPipelineLibrary({document:doc,apiPath:'/api',getDocument:()=>({}),onOpen:()=>{},onStatus:text=>statuses.push(text),
    request:async(url,options)=>{
      if(url.startsWith('/api/pipelines?')) {
        lists++;
        return refresh?.(lists) || {pipelines:[lists===1?row:unpublished]};
      }
      assert.equal(url,'/api/pipelines/fixture_unpublish_01/unpublish');
      requests.push(options);
      return action(requests.length, unpublished);
    }});
  const button=()=>[...doc.querySelectorAll('button')].find(value=>value.textContent==='Unpublish');
  const message=()=>doc.querySelector('.inline-status')?.textContent;
  return {library,requests,statuses,button,message,unpublished};
}

test('Community Unpublish submits once during a pending response',async()=>{
  let resolve;
  const pending=new Promise(done=>{resolve=done;});
  const x=communityUnpublishFixture(()=>pending);
  await x.library.open();
  const button=x.button();
  button.click(); button.click();
  assert.equal(button.getAttribute('aria-busy'),'true');
  assert.deepEqual(x.requests,[{method:'POST',body:{expectedRevision:2}}]);
  resolve({pipeline:x.unpublished});
  await new Promise(setImmediate);
  assert.equal(x.button(),undefined);
  assert.deepEqual(x.statuses,['Removed from the public pipeline list. Existing runs retain their revision.']);
});

test('Community Unpublish restores retry on a refusal',async()=>{
  const x=communityUnpublishFixture((count,unpublished)=> {
    if(count===1) throw Error('Try again');
    return {pipeline:unpublished};
  });
  await x.library.open();
  const button=x.button();
  button.click();
  await new Promise(setImmediate);
  assert.equal(button.disabled,false);
  assert.equal(button.hasAttribute('aria-busy'),false);
  assert.equal(x.message(),'Try again');
  button.click();
  await new Promise(setImmediate);
  assert.equal(x.requests.length,2);
  assert.equal(x.button(),undefined);
});

test('Community Unpublish does not accept a malformed saved revision',async()=>{
  for(const pipeline of [{id:'fixture_unpublish_01',revision:0},{id:'fixture_unpublish_01',revision:2},{id:'fixture_other_row',revision:3}]) {
    const x=communityUnpublishFixture(()=>({pipeline}));
    await x.library.open();
    x.button().click();
    await new Promise(setImmediate);
    assert.match(x.message(),/invalid revision/);
    assert.deepEqual(x.statuses,[]);
  }
});

test('Community Unpublish ignores stale completion after the editor resets',async()=>{
  let resolve;
  const pending=new Promise(done=>{resolve=done;});
  const x=communityUnpublishFixture((_count,unpublished)=>({pipeline:unpublished}), count=>count===2?pending:undefined);
  await x.library.open();
  x.button().click();
  await new Promise(setImmediate);
  x.library.reset();
  resolve({pipelines:[x.unpublished]});
  await new Promise(setImmediate);
  assert.deepEqual(x.statuses,[]);
});
