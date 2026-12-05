import assert from 'node:assert/strict';
import test from 'node:test';
import {connect, emptyGraph, externalInput, graphRequest, importDraft, inputValue, latestRequest, localValidation, removeTask, renameTask, validateSlices, compatiblePorts} from '../src/trail/static/graph-model.js';
import {applyTypePreset} from '../src/trail/static/port-editor.js';

const port = (name, type = 'number', extra = {}) => ({name,type,required:true,cardinality:'one',...extra});
const graph = () => ({...emptyGraph(), tasks:[
  {id:'source',adapter:'test.source',inputs:[],outputs:[port('value')]},
  {id:'target',adapter:'test.target',inputs:[port('input')],outputs:[port('result')]},
]});
const from = {task:'source',output:'value'}, to = {task:'target',input:'input'};

test('drawing an incompatible edge retains it, marks it invalid and does not mutate the source graph', () => {
  const original = graph(); original.tasks[1].inputs[0].type = 'string';
  const connected = connect(original, from, to), result = localValidation(connected);
  assert.equal(original.connections.length, 0); assert.deepEqual(connected.connections, [{from,to}]);
  assert.equal(result.connections[0].compatible, false); assert.equal(result.connections[0].errors[0].code, 'type_mismatch'); assert.equal(result.valid,false);
});
test('a compatible edge satisfies the required input and replaces only its previous binding', () => {
  let value = externalInput(graph(),'target','input',true);
  value = connect(value,from,to); value = connect(value,from,to);
  assert.equal(value.connections.length,1); assert.equal(value.externalInputs.length,0); assert.equal(localValidation(value).valid,true);
});
test('primitive widening is directional and consumes server-provided acceptance lists', () => {
  const baseTypes=[{id:'json',accepts:['string','integer','number','object']},{id:'array',accepts:['array','argv']}];
  assert.equal(compatiblePorts(port('a','integer'),port('b','number')).compatible,true);
  assert.equal(compatiblePorts(port('a','number'),port('b','integer')).compatible,false);
  assert.equal(compatiblePorts(port('a','object'),port('b','json'),baseTypes).compatible,true);
  assert.equal(compatiblePorts(port('a','argv'),port('b','array',{nestedSchema:{type:'array',items:{type:'string'}}}),baseTypes).compatible,true);
  assert.equal(compatiblePorts(port('a','argv'),port('b','array'),baseTypes).compatible,false);
  assert.equal(compatiblePorts(port('a','any'),port('b','json'),baseTypes).compatible,false);
});
test('narrow astronomy constraints require a guarantee, including media, units and nested schema', () => {
  for (const field of ['semanticType','mediaType','units']) {
    assert.equal(compatiblePorts(port('a','file'),port('b','file',{[field]:'specified'})).compatible,false,field);
    assert.equal(compatiblePorts(port('a','file',{[field]:'specified'}),port('b','file',{[field]:'specified'})).compatible,true,field);
    assert.equal(compatiblePorts(port('a','file',{[field]:'specified'}),port('b','file')).compatible,true,field);
  }
});
test('nested schemas compare structurally like the server and an empty schema adds no constraint', () => {
  const source=port('a','object',{nestedSchema:{type:'object',properties:{x:{type:'number'},y:{type:'string'}}}});
  const target=port('b','object',{nestedSchema:{properties:{y:{type:'string'},x:{type:'number'}},type:'object'}});
  assert.equal(compatiblePorts(source,target).compatible,true);
  assert.equal(compatiblePorts(port('a','object'),target).compatible,false);
  assert.equal(compatiblePorts(port('a','object'),port('b','object',{nestedSchema:{}})).compatible,true);
  target.nestedSchema.properties.x.type='integer';assert.equal(compatiblePorts(source,target).compatible,false);
});
test('optional and unknown outputs do not masquerade as required values', () => {
  assert.equal(compatiblePorts(port('a','number',{required:false}),port('b')).compatible,false);
  assert.equal(compatiblePorts(port('a','number',{cardinality:'optional'}),port('b')).compatible,false);
  assert.equal(compatiblePorts(port('a'),port('b','number',{cardinality:'optional'})).compatible,true);
  assert.equal(compatiblePorts(port('a','number',{cardinality:'unknown'}),port('b','number',{cardinality:'unknown'})).compatible,false);
});
test('all edges in a cycle stay represented and invalid', () => {
  let value = graph(); value.tasks[0].inputs=[port('back')];
  value=connect(connect(value,from,to),{task:'target',output:'result'},{task:'source',input:'back'});
  const result=localValidation(value); assert.equal(result.connections.length,2); assert.ok(result.connections.every(edge=>edge.errors.some(error=>error.code==='cycle')));
});
test('rename preserves both wire ends and explicit run inputs; removal removes only attached edges', () => {
  let value=connect(graph(),from,to); value=renameTask(value,'source','new_source');
  assert.equal(value.connections[0].from.task,'new_source');
  value=externalInput(value,'target','input',true); value=renameTask(value,'target','new_target');
  assert.deepEqual(value.externalInputs,[{task:'new_target',input:'input'}]);
  assert.equal(removeTask(value,'new_target').tasks.length,1); assert.equal(removeTask(value,'new_target').externalInputs.length,0);
});
test('draft export/import preserves invalid connections and view coordinates but requests omit coordinates', () => {
  const value=connect(graph(),from,to); value.tasks[1].inputs[0].type='string';
  const imported=importDraft({...graphRequest(value),layout:{nodes:{source:{x:71,y:90}}}});
  assert.equal(imported.graph.connections.length,1); assert.deepEqual(imported.positions.source,{x:71,y:90});
  assert.equal(localValidation(imported.graph).valid,false); assert.equal(graphRequest(imported.graph).layout,undefined);
});
test('draft import rejects duplicate names, executable extra fields and nonfinite JSON loss', () => {
  const value=graph(); value.tasks[1].id='source'; assert.throws(()=>importDraft(graphRequest(value)),/unique/);
  const clean=graph(); clean.tasks[0].source='do not execute';
  assert.equal(importDraft(graphRequest(clean)).graph.tasks[0].source,undefined);
  clean.tasks[0].outputs[0].defaultValue=Infinity;
  assert.throws(()=>importDraft({schemaVersion:1,pipeline:clean}),/finite/);
});
test('changing a semantic preset removes old constraints instead of leaving a hidden FITS restriction', () => {
  const previous=port('file','file',{semanticType:'image',mediaType:'application/fits',units:'adu'});
  const next=applyTypePreset(previous,{port:{type:'number'}});
  assert.equal(next.type,'number'); assert.equal(next.semanticType,undefined); assert.equal(next.mediaType,undefined); assert.equal(next.units,'adu'); assert.equal(previous.type,'file');
});
test('run values preserve booleans, zero, null optionals and exact integers', () => {
  assert.equal(inputValue('false',port('value','boolean')),false); assert.equal(inputValue('0',port('value','integer')),0);
  assert.equal(inputValue('',port('value','file',{required:false})),undefined);
  assert.throws(()=>inputValue('9007199254740993',port('value','integer')),/declared|type/);
  assert.deepEqual(inputValue('["--value","3"]',port('args','argv')),['--value','3']);
  assert.throws(()=>inputValue('[1]',port('args','argv')),/type/);
  assert.throws(()=>inputValue('{"amount":1e999}',port('data','json')),/finite/);
});
test('run payloads reject server identity fields, undeclared inputs and duplicate item IDs', () => {
  const value=externalInput(graph(),'target','input',true);
  const item={id:'one',parameters:{source:{}},inputs:{target:{input:3}}};
  assert.deepEqual(validateSlices(value,[item]),[item]);
  assert.throws(()=>validateSlices(value,[item,item]),/unique/);
  assert.throws(()=>validateSlices(value,[{...item,parameters:{source:{identity:{subject:'other'}}}}]),/identity/);
  assert.throws(()=>validateSlices(value,[{...item,inputs:{source:{missing:3}}}]),/declared/);
  assert.throws(()=>validateSlices(value,[{...item,parameters:{source:{value:Infinity}}}]),/finite/);
});
test('newer graph validation owns the result, and explicit invalidation cancels pending work', () => {
  const request=latestRequest(), first=request.begin(), second=request.begin();
  assert.equal(first.signal.aborted,true); assert.equal(first.current(),false); assert.equal(second.current(),true);
  request.invalidate(); assert.equal(second.current(),false); assert.equal(second.signal.aborted,true);
});
