import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import {connectionCompatibility, conversionExecution, conversionFields} from '../src/trail/static/conversion-contract.js';
import {compatiblePorts, connect, emptyGraph, graphRequest, importDraft, localValidation, renameTask} from '../src/trail/static/graph-model.js';
import {createTrailApp} from '../src/trail/static/app.js';
import {fixtureRuntime} from './trail-dom-fixture.mjs';

const scalar = (type, dtype, extra = {}) => ({name:'value', type, required:true, cardinality:'one', ...(dtype ? {nestedSchema:{type, 'x-trail':{dtype}}} : {}), ...extra});
const array = (type, dtype, extra = {}) => scalar('array', undefined, {nestedSchema:{type:'array',items:{type,...(dtype ? {'x-trail':{dtype}} : {})}},...extra});
const check = (source, target, edge = {}) => connectionCompatibility(source, target, edge, compatiblePorts);
const makeGraph = (source, target) => connect({...emptyGraph(), tasks:[
  {id:'source',adapter:'test.source',description:'',inputs:[],outputs:[source]},
  {id:'target',adapter:'test.target',description:'',inputs:[target],outputs:[scalar('json',undefined,{name:'result'})]},
]}, {task:'source',output:'value'}, {task:'target',input:'value'});

test('all differing numeric declarations require a conversion or an explicit yellow acknowledgement', () => {
  for (const [source,target] of [
    [scalar('integer'),scalar('number')],
    [scalar('number'),scalar('integer')],
    [scalar('number','float32'),scalar('number','float64')],
    [scalar('number','float64'),scalar('number','float32')],
    [scalar('number'),scalar('number','float64')],
    [array('integer'),array('number','float32')],
    [array('number','float32'),array('number','float64')],
  ]) {
    const pending = check(source,target);
    assert.equal(pending.status,'warning'); assert.equal(pending.compatible,false);
    assert.equal(pending.offer.available,true); assert.equal(pending.offer.numericOnly,true);
    assert.equal(pending.errors[0].code,'numeric_mismatch_ack_required');
    const cast = check(source,target,{conversion:pending.offer.descriptor});
    assert.equal(cast.status,'compatible'); assert.equal(cast.compatible,true);
    assert.equal(Object.hasOwn(cast,'valueStatus'),false);
    const acknowledged = check(source,target,{allowNumericMismatch:true});
    assert.equal(acknowledged.status,'warning'); assert.equal(acknowledged.compatible,true);
  }
  const exact = check(array('number','float32'),array('number','float32'));
  assert.equal(exact.compatible,true); assert.equal(exact.status,'compatible'); assert.equal(exact.offer.available,false);
});

test('conversion offers trust declared string types and never inspect defaults or examples', () => {
  const source = array('string',undefined,{defaultValue:['not a number']});
  source.nestedSchema.examples = [['also not a number']];
  const result = check(source,array('integer'));
  assert.equal(result.status,'incompatible'); assert.equal(result.offer.available,true);
  assert.deepEqual(result.offer.descriptor,{kind:'cast',version:1});
  assert.equal(check(source,array('integer'),{conversion:result.offer.descriptor}).status,'compatible');
  assert.equal(check(source,array('integer'),{allowNumericMismatch:true}).status,'incompatible');
});

test('explicit casts disclose truncation, float precision, and Boolean meanings', () => {
  const truncation = check(array('number','float64'),array('integer')).offer;
  assert.equal(truncation.requiresTruncation,true);
  assert.deepEqual(truncation.descriptor,{kind:'cast',version:1,rounding:'truncate'});
  assert.match(truncation.warnings.map(item=>item.message).join(' '),/truncates decimals toward zero/);
  assert.match(check(array('number','float64'),array('number','float32')).offer.warnings.map(item=>item.message).join(' '),/precision/);
  for (const [from,to] of [['boolean','integer'],['number','boolean'],['boolean','string'],['string','boolean']]) {
    const result = check(scalar(from),scalar(to));
    assert.equal(result.offer.available,true); assert.equal(result.offer.numericOnly,false);
    assert.equal(result.status,'incompatible');
    assert.equal(check(scalar(from),scalar(to),{conversion:result.offer.descriptor}).status,'compatible');
  }
  assert.match(check(scalar('number'),scalar('boolean')).offer.warnings[0].message,/Zero becomes false/);
});

test('casts cannot erase structure, units, semantics, optionality, nullability, or file formats', () => {
  for (const [source,target] of [
    [scalar('number','float64',{units:'m'}),scalar('integer',undefined,{units:'s'})],
    [scalar('number','float64',{semanticType:'flux'}),scalar('integer',undefined,{semanticType:'count'})],
    [scalar('number','float64',{mediaType:'application/a'}),scalar('integer',undefined,{mediaType:'application/b'})],
    [scalar('number','float64',{nullable:true}),scalar('integer')],
    [scalar('number','float64',{required:false}),scalar('integer')],
    [scalar('number','float64',{cardinality:'many'}),scalar('integer')],
    [array('number','float64'),scalar('integer')],
    [array('string',undefined,{nestedSchema:{type:'array',items:{type:'string','x-trail':{units:'m'}}}}),array('number',undefined,{nestedSchema:{type:'array',items:{type:'number','x-trail':{units:'s'}}}})],
    [array('string',undefined,{nestedSchema:{type:'array',items:{type:'string','x-trail':{type:'file'}}}}),array('number')],
    [array('number',undefined,{nestedSchema:{type:'array',items:{type:'number',minimum:0}}}),array('integer')],
  ]) {
    const result = check(source,target);
    assert.equal(result.offer.available,false,JSON.stringify([source,target]));
    assert.equal(check(source,target,{conversion:{kind:'cast',version:1,rounding:'truncate'}}).compatible,false);
    assert.equal(check(source,target,{allowNumericMismatch:true}).compatible,false);
  }
});

test('canonical primitive annotations follow casts while semantic representations stay ineligible', () => {
  const annotated = type => array(type, undefined, {nestedSchema:{type:'array',items:{type,'x-trail':{type}}}});
  const result = check(annotated('string'),annotated('integer'));
  assert.equal(result.offer.available,true);
  assert.equal(check(annotated('string'),annotated('integer'),{conversion:result.offer.descriptor}).compatible,true);
  for (const [source,target] of [[annotated('string'),array('integer')],[array('string'),annotated('integer')]]) {
    const offer = check(source,target).offer;
    assert.equal(offer.available,true);
    assert.equal(check(source,target,{conversion:offer.descriptor}).compatible,true);
  }
  const wrapper = array('integer',undefined,{nestedSchema:{type:'array','x-trail':{type:'array'},items:{type:'integer'}}});
  assert.equal(check(array('string'),wrapper).offer.available,true);
  for (const representation of ['file','argv','table']) {
    const source = array('string',undefined,{nestedSchema:{type:'array',items:{type:'string','x-trail':{type:representation}}}});
    assert.equal(check(source,array('integer')).offer.available,false);
  }
  assert.match(check(scalar('string'),scalar('number','float64')).offer.warnings.map(item=>item.message).join(' '),/precision/);
});

test('numeric declarations and supported deep arrays retain conversion choices', () => {
  const integerSchemaNumber = scalar('number',undefined,{nestedSchema:{type:'integer'}});
  assert.equal(check(integerSchemaNumber,scalar('integer')).offer.requiresTruncation,false);
  assert.match(check(integerSchemaNumber,scalar('integer')).offer.sourceLabel,/Number.*Integer values/);
  for (const [source,target] of [[integerSchemaNumber,scalar('integer')],[scalar('integer'),integerSchemaNumber]]) {
    const choice = check(source,target);
    assert.equal(choice.status,'warning'); assert.equal(choice.offer.available,true);
    assert.equal(check(source,target,{conversion:choice.offer.descriptor}).compatible,true);
  }
  for (const representation of ['table','argv']) {
    const source = array('string',undefined,{nestedSchema:{type:'array','x-trail':{type:representation},items:{type:'string'}}});
    assert.equal(check(source,array('integer')).offer.available,false);
  }
  let sourceSchema={type:'string'},targetSchema={type:'integer'};
  for(let level=0;level<140;level++){sourceSchema={type:'array',items:sourceSchema};targetSchema={type:'array',items:targetSchema};}
  const source=scalar('array',undefined,{nestedSchema:sourceSchema}),target=scalar('array',undefined,{nestedSchema:targetSchema});
  const offer=check(source,target).offer;assert.equal(offer.available,true);
  assert.equal(check(source,target,{conversion:offer.descriptor}).compatible,true);
});

test('converter choices survive rename and export/import while invalid declarations are rejected', () => {
  let graph = makeGraph(array('number','float64'),array('integer'));
  graph.connections[0].conversion = {kind:'cast',version:1,rounding:'truncate'};
  graph = renameTask(graph,'source','renamed');
  assert.deepEqual(importDraft(graphRequest(graph)).graph,graph);
  assert.equal(localValidation(graph).valid,true);
  graph.connections[0] = {...graph.connections[0],allowNumericMismatch:true};
  assert.throws(()=>importDraft(graphRequest(graph)),/converter or/);
  for (const conversion of [
    {kind:'cast',version:2},
    {kind:'cast',version:1,target:{type:'string'}},
    {kind:'cast',version:1,rounding:'round'},
  ]) assert.throws(()=>conversionFields({conversion}),/supported converter/);
  assert.throws(()=>conversionFields({allowNumericMismatch:'yes'}),/explicit acknowledgement/);
  assert.equal(check(scalar('number'),scalar('integer'),{conversion:{kind:'cast',version:1}}).compatible,false);
  assert.equal(check(scalar('string'),scalar('integer'),{conversion:{kind:'cast',version:1,rounding:'truncate'}}).compatible,false);
});

const sourceHtml = readFileSync(new URL('../src/trail/static/index.html',import.meta.url),'utf8');
const html = sourceHtml.replaceAll('__BASE__','/launch/trail').replaceAll('__API_PATH__','/api/pipeline-builder').replaceAll('__JOBS_PATH__','/api/pipeline-builder/jobs').replaceAll('__SESSION_PATH__','').replaceAll('__OUTPUT_PATH__','').replaceAll('__NAVIGATION__','');
const response = data => ({ok:true,status:200,json:async()=>data});
async function start(source, target) {
  const calls = [];
  const adapters = [
    {id:'test.source',label:'Source',inputs:[],outputs:[source]},
    {id:'test.target',label:'Target',inputs:[target],outputs:[scalar('json',undefined,{name:'result'})]},
  ];
  const runtime = fixtureRuntime(html,async(url,options)=>{
    calls.push({url,options});
    if(url.endsWith('/adapters'))return response({adapters});
    if(url.endsWith('/types'))return response({types:[],baseTypes:[]});
    if(url.endsWith('/validate-pipeline')) {
      const result = localValidation(JSON.parse(options.body).pipeline);
      return response({...result,runnable:result.valid});
    }
    return response({jobs:[]});
  });
  createTrailApp(runtime.doc,runtime.browser); await runtime.settle();
  const add = runtime.doc.querySelectorAll('.palette-tool button'); add[0].click(); add[1].click(); runtime.paint();
  return {...runtime,calls};
}
function wire(runtime, pointer = false) {
  const output = runtime.doc.querySelector('[data-direction="output"]'), input = runtime.doc.querySelector('[data-direction="input"]');
  if(pointer) {
    output.dispatch('pointerdown',{pointerId:71,clientX:290,clientY:140});
    runtime.doc.dispatch('pointermove',{pointerId:71,clientX:430,clientY:145});
    runtime.doc.pointTarget = input;
    runtime.doc.dispatch('pointerup',{pointerId:71,clientX:430,clientY:145});
    // Browser click synthesis on the shared canvas ancestor must not dismiss the new prompt.
    runtime.doc.getElementById('graph-viewport').dispatch('click');
  } else {
    output.dispatch('click',{detail:0}); input.click();
  }
  runtime.paint();
}
const lastPipeline = runtime => JSON.parse(runtime.calls.filter(call=>call.url.endsWith('/validate-pipeline')).at(-1).options.body).pipeline;

test('pointer release immediately offers a converter, accepting draws a green converter dot, and removal is reversible',async()=>{
  const runtime = await start(array('number','float64'),array('integer'));
  try {
    wire(runtime,true);
    const prompt = runtime.doc.querySelector('.conversion-prompt');
    assert.ok(prompt); assert.equal(prompt.getAttribute('role'),'dialog');
    assert.match(prompt.textContent,/Array\[Float64\]/); assert.match(prompt.textContent,/Array\[Integer\]/);
    assert.match(prompt.textContent,/truncates decimals/);
    assert.equal(runtime.doc.activeElement.dataset.conversionAction,'add');
    assert.equal(runtime.doc.querySelector('.edge').getAttribute('data-status'),'warning');
    runtime.doc.querySelector('[data-conversion-action="add"]').click(); runtime.paint();
    assert.equal(runtime.doc.querySelector('.conversion-prompt'),null);
    assert.ok(runtime.doc.querySelector('.conversion-node'));
    const dot = runtime.doc.querySelector('.conversion-dot'), hit = runtime.doc.querySelector('.conversion-hit');
    assert.equal(runtime.doc.querySelector('.conversion-node rect'),null);
    assert.equal(runtime.doc.querySelector('.conversion-node text'),null);
    const dotWidth = 2 * Number(dot.getAttribute('r'));
    assert.ok(Number(hit.getAttribute('r')) >= 17, 'The compact dot retains a usable hit target.');
    assert.ok(runtime.doc.querySelector('.conversion-ring'));
    const sourceDot = runtime.doc.querySelector('[data-direction="output"]').getBoundingClientRect(), targetDot = runtime.doc.querySelector('[data-direction="input"]').getBoundingClientRect();
    assert.ok(dotWidth <= targetDot.left - sourceDot.right, 'The converter dot must fit the default wire gap.');
    assert.equal(runtime.doc.querySelector('.edge').getAttribute('data-status'),'compatible');
    assert.match(runtime.doc.querySelector('.edge').getAttribute('aria-label'),/Converter added/);
    assert.equal(runtime.doc.activeElement.dataset.direction,'input');
    await runtime.timers();
    assert.deepEqual(lastPipeline(runtime).connections[0].conversion,{kind:'cast',version:1,rounding:'truncate'});
    assert.equal(runtime.doc.getElementById('generate').disabled,false);
    runtime.doc.querySelector('.edge').click();
    assert.equal(runtime.doc.querySelector('#inspector .connection-converter'), null);
    runtime.doc.querySelector('.conversion-prompt [data-conversion-action="remove"]').click();runtime.paint();
    assert.equal(runtime.doc.querySelector('.conversion-node'),null);
    assert.equal(runtime.doc.querySelector('.edge').getAttribute('data-status'),'warning');
    runtime.doc.getElementById('undo').click();runtime.paint();
    assert.ok(runtime.doc.querySelector('.conversion-node'));
  } finally {runtime.restore();}
});

test('Escape does not acknowledge a numeric mismatch; keeping it explicitly stays yellow and survives undo/redo',async()=>{
  const runtime = await start(scalar('number','float32'),scalar('number','float64'));
  try {
    wire(runtime);
    runtime.doc.querySelector('.conversion-prompt').dispatch('keydown',{key:'Escape'});runtime.paint();
    assert.equal(runtime.doc.querySelector('.conversion-prompt'),null);
    await runtime.timers();
    assert.equal(lastPipeline(runtime).connections[0].allowNumericMismatch,undefined);
    assert.equal(runtime.doc.getElementById('generate').disabled,true);
    runtime.doc.querySelector('.edge').click();
    runtime.doc.querySelector('[data-conversion-action="keep"]').click();runtime.paint();
    assert.equal(runtime.doc.querySelector('.edge').getAttribute('data-status'),'warning');
    assert.match(runtime.doc.querySelector('.edge').getAttribute('aria-label'),/passed unchanged/);
    await runtime.timers();
    assert.equal(lastPipeline(runtime).connections[0].allowNumericMismatch,true);
    assert.equal(runtime.doc.getElementById('generate').disabled,false);
    runtime.doc.getElementById('undo').click();await runtime.timers();
    assert.equal(lastPipeline(runtime).connections[0].allowNumericMismatch,undefined);
    runtime.doc.getElementById('redo').click();await runtime.timers();
    assert.equal(lastPipeline(runtime).connections[0].allowNumericMismatch,true);
  } finally {runtime.restore();}
});

test('declining a string converter remains red; a later explicit conversion turns it green',async()=>{
  const runtime = await start(array('string',undefined,{defaultValue:['bad developer example']}),array('integer'));
  try {
    wire(runtime);
    assert.match(runtime.doc.querySelector('.conversion-prompt').textContent,/incompatible red/);
    runtime.doc.querySelector('[data-conversion-action="keep"]').click();runtime.paint();
    assert.equal(runtime.doc.querySelector('.edge').getAttribute('data-status'),'incompatible');
    await runtime.timers();
    assert.equal(lastPipeline(runtime).connections[0].allowNumericMismatch,undefined);
    runtime.doc.querySelector('.edge').click();
    runtime.doc.querySelector('[data-conversion-action="add"]').click();runtime.paint();
    assert.equal(runtime.doc.querySelector('.edge').getAttribute('data-status'),'compatible');
    assert.doesNotMatch(runtime.doc.querySelector('#inspector').textContent,/checked at run|pending/i);
  } finally {runtime.restore();}
});

test('unsupported declared shapes stay red without a popup, and unrelated edits dismiss stale prompts',async()=>{
  const unsupported = await start(scalar('object'),scalar('number'));
  try {wire(unsupported);assert.equal(unsupported.doc.querySelector('.conversion-prompt'),null);assert.equal(unsupported.doc.querySelector('.edge').getAttribute('data-status'),'incompatible');}
  finally {unsupported.restore();}
  const runtime = await start(scalar('integer'),scalar('number'));
  try {
    wire(runtime); assert.ok(runtime.doc.querySelector('.conversion-prompt'));
    runtime.doc.getElementById('new-draft').click();
    assert.equal(runtime.doc.querySelector('.conversion-prompt'),null);
    runtime.doc.getElementById('undo').click(); await runtime.timers();
    assert.equal(lastPipeline(runtime).connections[0].conversion,undefined);
    assert.equal(lastPipeline(runtime).connections[0].allowNumericMismatch,undefined);
  } finally {runtime.restore();}
});


const file = (mediaType, extra = {}) => scalar('file', undefined, {mediaType, semanticType:'cube', ...extra});

test('FITS and HDF5 offers use declared formats and default to separate per-slice steps', () => {
  for (const fits of ['application/fits','image/fits']) for (const hdf5 of ['application/x-hdf5','application/hdf5']) {
    for (const [from,to] of [[fits,hdf5],[hdf5,fits]]) for (const cardinality of ['one','optional','many']) {
      const source=file(from,{cardinality,defaultValue:'no-real-file-needed'}),target=file(to,{cardinality});
      const result=check(source,target);
      assert.equal(result.offer.available,true);
      assert.equal(result.offer.numericOnly,false);
      assert.deepEqual(result.offer.descriptor,{kind:'file-format',version:1,execution:'per-slice'});
      assert.equal(result.offer.sourceLabel,from===fits?'FITS':'HDF5');
      assert.equal(result.offer.targetLabel,to===fits?'FITS':'HDF5');
      for (const execution of [undefined,'inline','per-slice']) {
        const conversion={kind:'file-format',version:1,...(execution?{execution}:{})};
        assert.equal(check(source,target,{conversion}).compatible,true);
        assert.equal(conversionExecution(conversion),execution||'per-slice');
      }
      assert.equal(check(source,target,{allowNumericMismatch:true}).compatible,false);
    }
  }
  assert.equal(conversionExecution({kind:'cast',version:1}),'inline');
  const cast=check(scalar('string'),scalar('integer'),{conversion:{kind:'cast',version:1,execution:'per-slice'}});
  assert.equal(cast.compatible,true);
});

test('file converters preserve declarations beyond the format and never invent missing structure', () => {
  const from=file('application/fits'),to=file('application/x-hdf5');
  for(const [source,target] of [
    [{...from,semanticType:'catalogue'},{...to,semanticType:'catalogue'}],
    [{...from,semanticType:'moc'},{...to,semanticType:'moc'}],
    [{...from,semanticType:'image'},to],
    [{...from,units:'Jy'},{...to,units:'K'}],
    [{...from,nullable:true},to],
    [{...from,required:false},to],
    [{...from,cardinality:'many'},to],
    [{...from,cardinality:'unknown'},to],
    [{...from,type:'string'},to],
    [{...from,mediaType:'application/octet-stream'},to],
    [{...from,mediaType:'constructor'},to],
    [{...from,mediaType:'__proto__'},to],
    [from,{...to,nestedSchema:{type:'string'}}],
    [from,{...to,nestedSchema:{type:'object',properties:{uri:{type:'string'}},required:['uri']}}],
  ]) assert.equal(check(source,target).offer.available,false,JSON.stringify([source,target]));
  const source={...from,nestedSchema:{type:'string',mediaType:from.mediaType,'x-trail':{type:'file',mediaType:from.mediaType,semanticType:'cube'}}};
  const target={...to,nestedSchema:{type:'string',mediaType:to.mediaType,'x-trail':{type:'file',mediaType:to.mediaType,semanticType:'cube'}}};
  assert.equal(check(source,target).offer.available,true);
  assert.equal(source.nestedSchema.mediaType,'application/fits','Offering a converter cannot mutate the developer contract.');
  assert.equal(source.nestedSchema['x-trail'].mediaType,'application/fits');
});

test('dataset selection is accepted only on HDF5 to FITS and cannot change the executable or target contract', () => {
  const reverse={kind:'file-format',version:1,hdf5Dataset:'/science/cube',execution:'inline'};
  assert.equal(check(file('application/hdf5'),file('application/fits'),{conversion:reverse}).compatible,true);
  assert.equal(check(file('application/fits'),file('application/hdf5'),{conversion:reverse}).compatible,false);
  for(const hdf5Dataset of ['', '/', 'science/cube', '/a//b', '/a/../b', '/a/./b', '/a/', '/a\\b', '/a\n']) {
    assert.throws(()=>conversionFields({conversion:{kind:'file-format',version:1,hdf5Dataset}}),/HDF5 dataset path/);
  }
  for(const conversion of [
    {kind:'file-format',version:1,rounding:'truncate'},
    {kind:'file-format',version:1,execution:'before-slices'},
    {kind:'file-format',version:1,adapter:'arbitrary'},
    {kind:'cast',version:1,hdf5Dataset:'/cube'},
  ]) assert.throws(()=>conversionFields({conversion}),/supported converter/);
  const unicodePath='/'+'\u{1F30C}'.repeat(1023);
  assert.equal(conversionFields({conversion:{...reverse,hdf5Dataset:unicodePath}}).conversion.hdf5Dataset,unicodePath);
  assert.throws(()=>conversionFields({conversion:{...reverse,hdf5Dataset:unicodePath+'x'}}),/HDF5 dataset path/);
  assert.throws(()=>conversionFields({conversion:{...reverse,hdf5Dataset:'/cube\\u007f'}}),/HDF5 dataset path/);
  const path='/science/cube with spaces ';
  assert.equal(conversionFields({conversion:{...reverse,hdf5Dataset:path}}).conversion.hdf5Dataset,path);
});

test('file selection and execution mode survive rename, save, and import', () => {
  for(const execution of ['inline','per-slice']) {
    let graph=makeGraph(file('application/hdf5'),file('application/fits'));
    const conversion={kind:'file-format',version:1,execution,hdf5Dataset:'/science/cube'};
    graph.connections[0].conversion=conversion;
    graph=renameTask(graph,'target','renamed');
    const restored=importDraft(graphRequest(graph)).graph;
    assert.deepEqual(restored.connections[0].conversion,conversion);
    assert.equal(localValidation(restored).valid,true);
  }
});

test('clicking the converter dot opens compact details; execution changes persist through undo and redo', async () => {
  const runtime=await start(array('string'),array('integer'));
  try {
    wire(runtime);
    runtime.doc.querySelector('[data-conversion-action="add"]').click(); runtime.paint();
    runtime.doc.querySelector('.conversion-node').click(); runtime.paint();
    const panel=runtime.doc.querySelector('.conversion-prompt'),mode=panel.querySelector('[data-conversion-execution]');
    assert.ok(panel); assert.equal(mode.value,'inline'); assert.equal(runtime.doc.activeElement,mode);
    assert.match(panel.textContent,/Array\[String\]/); assert.match(panel.textContent,/Array\[Integer\]/);
    mode.value='per-slice'; mode.dispatch('change');
    assert.match(panel.querySelector('.conversion-mode-help').textContent,/separate pipeline step for each slice/i);
    panel.querySelector('[data-conversion-action="add"]').click(); await runtime.timers();
    assert.deepEqual(lastPipeline(runtime).connections[0].conversion,{kind:'cast',version:1,execution:'per-slice'});
    runtime.doc.getElementById('undo').click();await runtime.timers();
    assert.deepEqual(lastPipeline(runtime).connections[0].conversion,{kind:'cast',version:1});
    runtime.doc.getElementById('redo').click();await runtime.timers();
    assert.equal(lastPipeline(runtime).connections[0].conversion.execution,'per-slice');
    runtime.doc.querySelector('.edge').dispatch('keydown',{key:'Enter'});runtime.paint();
    assert.equal(runtime.doc.querySelector('[data-conversion-execution]').value,'per-slice');
    runtime.doc.querySelector('.conversion-prompt').dispatch('keydown',{key:'Escape'});runtime.paint();
    assert.equal(runtime.doc.querySelector('.conversion-prompt'),null);
    assert.ok(runtime.doc.activeElement.classList.contains('edge'),'Escape returns focus to the converter connection.');
    runtime.doc.querySelector('.edge').dispatch('keydown',{key:' '});runtime.paint();
    runtime.doc.querySelector('.conversion-prompt [data-conversion-action="remove"]').click();runtime.paint();
    assert.equal(runtime.doc.querySelector('.conversion-node'),null);
    assert.equal(runtime.doc.querySelector('.edge').getAttribute('data-status'),'incompatible');
  } finally {runtime.restore();}
});

test('FITS conversion prompts default per slice, and reverse conversion offers an optional exact dataset path',async()=>{
  for(const [from,to] of [['application/fits','application/hdf5'],['application/hdf5','application/fits']]) {
    const runtime=await start(file(from),file(to));
    try {
      runtime.browser.innerWidth=320;runtime.browser.innerHeight=620;
      wire(runtime);
      const panel=runtime.doc.querySelector('.conversion-prompt'),mode=panel.querySelector('[data-conversion-execution]');
      assert.ok(panel);assert.equal(mode.value,'per-slice');
      assert.ok(Number.parseFloat(panel.style.width)+Number.parseFloat(panel.style.left)<=runtime.browser.innerWidth-12);
      assert.equal(panel.querySelectorAll('select').length,1);
      const dataset=panel.querySelector('[data-conversion-dataset]');
      if(from==='application/hdf5') {
        assert.ok(dataset);assert.equal(dataset.value,'');
        dataset.value='/science/../cube';panel.querySelector('[data-conversion-action="add"]').click();
        assert.ok(runtime.doc.querySelector('.conversion-prompt'));
        assert.equal(panel.querySelector('.conversion-form-error').hidden,false);
        assert.equal(runtime.doc.querySelector('.conversion-node'),null);
        dataset.value='/science/cube with spaces ';
      } else assert.equal(dataset,null);
      panel.querySelector('[data-conversion-action="add"]').click();await runtime.timers();
      const conversion=lastPipeline(runtime).connections[0].conversion;
      assert.equal(conversion.kind,'file-format');assert.equal(conversion.execution,'per-slice');
      assert.equal(conversion.hdf5Dataset,from==='application/hdf5'?'/science/cube with spaces ':undefined);
      assert.equal(runtime.doc.querySelector('.edge').getAttribute('data-status'),'compatible');
      runtime.doc.querySelector('.conversion-node').click();runtime.paint();
      if(from==='application/hdf5')assert.equal(runtime.doc.querySelector('[data-conversion-dataset]').value,'/science/cube with spaces ');
      runtime.doc.querySelector('[data-conversion-execution]').value='inline';
      runtime.doc.querySelector('.conversion-prompt [data-conversion-action="add"]').click();await runtime.timers();
      assert.equal(lastPipeline(runtime).connections[0].conversion.execution,'inline');
    }finally{runtime.restore();}
  }
});

test('an existing unconverted edge opens its converter directly by pointer and keyboard', async () => {
  const runtime = await start(scalar('number'), scalar('integer'));
  try {
    wire(runtime);
    runtime.doc.querySelector('.conversion-prompt').dispatch('keydown', {key:'Escape'});
    assert.equal(runtime.doc.querySelector('.conversion-prompt'), null);
    runtime.doc.querySelector('.edge').click();
    assert.ok(runtime.doc.querySelector('.conversion-prompt [data-conversion-action="add"]'));
    assert.equal(runtime.doc.querySelector('#inspector .connection-converter'), null);
    runtime.doc.querySelector('.conversion-prompt').dispatch('keydown', {key:'Escape'});
    runtime.doc.querySelector('.edge').dispatch('keydown', {key:'Enter'});
    runtime.doc.querySelector('.conversion-prompt [data-conversion-action="add"]').click();
    runtime.paint();
    assert.ok(runtime.doc.querySelector('.conversion-node'));
    runtime.doc.querySelector('.edge').dispatch('keydown', {key:' '});
    assert.ok(runtime.doc.querySelector('.conversion-prompt [data-conversion-action="remove"]'));
  } finally {runtime.restore();}
});

test('bounded nested Orchard names accept sequenced primitive operations like the server', () => {
  const source = scalar('string', undefined, {nestedSchema: {type:'string', minLength:1}});
  const target = scalar('string', undefined, {nestedSchema: {type:'string', minLength:1, description:'Required cutout label'}});
  const conversion = {kind:'operations', version:1, execution:'per-slice', stages:[[{op:'trim'}],[{op:'cast',to:'string'}]]};
  assert.equal(check(source,target,{conversion}).compatible,true);
  assert.equal(check({...source, nestedSchema:{type:'string', minLength:1, pattern:'^a'}},target,{conversion}).compatible,false);
  const limited = {name:'value', type:'object', required:true, cardinality:'one',
    nestedSchema:{type:'object', properties:{name:{type:'string', minLength:1}, note:{type:'string', maxLength:8}}, required:['name','note']}};
  const separate = {kind:'operations', version:1, stages:[[{op:'trim',path:['name']},{op:'trim',path:['note']}]]};
  assert.equal(check(limited,limited,{conversion:separate}).compatible,true);
  assert.equal(check(limited,limited,{conversion:{...separate,stages:[[{op:'trim',path:['name']},{op:'trim',path:['name']}]]}}).compatible,false);
});
