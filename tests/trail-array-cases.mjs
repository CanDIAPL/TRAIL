import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import {clone, compatiblePorts, connect, emptyGraph, graphRequest, importDraft, inputMatches, inputValue, localValidation, renameTask, resolveOutput} from '../src/trail/static/graph-model.js';
import {createPortEditor, typeLabel} from '../src/trail/static/port-editor.js';
import {shapeLabel} from '../src/trail/static/type-shape.js';
import {arrayItemsError, explicitJsonType, validPortSchema} from '../src/trail/static/value-schema.js';
import {icon} from '../src/trail/static/ui.js';
import {fixtureDocument, fixtureRuntime} from './trail-dom-fixture.mjs';
import {createTrailApp} from '../src/trail/static/app.js';

const fixture = name => JSON.parse(readFileSync(new URL('./fixtures/' + name, import.meta.url), 'utf8'));
const parity = fixture('trail-array-parity.json'), types = fixture('trail-array-types.json');
const port = (id, extra = {}) => ({name: 'value', required: true, cardinality: 'one', ...clone(parity.ports[id]), ...extra});
const labelled = (doc, label) => doc.querySelectorAll('[aria-label]').find(node => node.getAttribute('aria-label') === label);
function choose(doc, label, type) {
  const trigger = labelled(doc, label); assert.ok(trigger, label); trigger.click();
  const picker = trigger.closest('.type-picker'), search = picker.querySelector('input'); search.value = type; search.dispatch('input');
  const option = picker.querySelectorAll('[role="option"]').find(node => node.textContent === type); assert.ok(option, type); option.click();
  assert.equal(doc.activeElement, trigger, 'choosing a nested type retains its trigger focus');
}

test('the shared array compatibility corpus matches canonical directional guarantees', async t => {
  for (const item of parity.compatibility) await t.test(item.label, () => assert.equal(compatiblePorts(port(item.source), port(item.target), types.baseTypes).compatible, item.valid));
});
test('the shared declaration corpus rejects every incomplete array before saving a graph', async t => {
  for (const item of parity.metadata) await t.test(item.label, () => assert.equal(validPortSchema(port(item.port)), item.valid));
});
test('the shared array value corpus validates elements without coercion', async t => {
  for (const item of parity.runtime) await t.test(item.label, () => {
    const before = JSON.stringify(item.value); assert.equal(inputMatches(item.value, port(item.port)), item.valid); assert.equal(JSON.stringify(item.value), before);
  });
  assert.equal(inputMatches([9007199254740992], port('integer')), false, 'browser Integer does not claim unsafe precision');
  assert.throws(() => inputValue('[false]', port('integer')), /does not match/);
});

test('recursive searchable item pickers keep count, metadata, focus and advanced JSON synchronized', () => {
  const doc = fixtureDocument('<div id="editor"></div>'), root = doc.getElementById('editor'), changes = [];
  const task = {id: 'sample', adapter: 'test.sample', inputs: [], outputs: [port('bare', {cardinality: 'many', description: 'Keep me', defaultValue: []})]};
  const editor = createPortEditor(root, {document: doc, getTypes: () => types.types, onChange: value => changes.push(clone(value))}); editor.render(task);
  assert.equal(labelled(doc, 'outputs 1 type').textContent, 'Array…');
  assert.equal(labelled(doc, 'outputs 1 type item type').textContent, 'Choose array item type');
  assert.throws(() => editor.validate(), /Choose array item type/);
  choose(doc, 'outputs 1 type item type', 'Array…');
  assert.throws(() => editor.validate(), /Choose array item type/);
  choose(doc, 'outputs 1 type item type item type', 'Float64');
  const output = editor.validate().outputs[0];
  assert.equal(shapeLabel(output), 'Array[Array[Float64]]'); assert.equal(typeLabel(output), 'Many × Array[Array[Float64]]');
  assert.equal(output.cardinality, 'many'); assert.equal(output.description, 'Keep me'); assert.deepEqual(output.defaultValue, []);
  assert.equal(output.nestedSchema.items.items['x-trail'].dtype, 'float64');
  assert.deepEqual(JSON.parse(labelled(doc, 'outputs 1 advanced schema').value), output.nestedSchema);
  assert.ok(root.querySelectorAll('option').some(node => node.textContent === 'Many array values'));
  assert.equal(changes.length, 2);
});

test('an explicit closed tuple stays intact while removing its item schema makes the draft incomplete', () => {
  const doc = fixtureDocument('<div id="editor"></div>'), root = doc.getElementById('editor'); let changes = 0;
  const schema = {type: 'array', prefixItems: [{type: 'integer'}, {type: ['string', 'null']}], items: false, title: 'Exact tuple'};
  const task = {id: 'sample', adapter: 'test.sample', inputs: [], outputs: [port('bare', {nestedSchema: schema, cardinality: 'many'})]};
  const editor = createPortEditor(root, {document: doc, getTypes: () => types.types, onChange: () => changes++}); editor.render(task);
  assert.match(root.textContent, /Advanced item schema/); assert.equal(labelled(doc, 'outputs 1 type item type'), undefined);
  assert.deepEqual(editor.validate().outputs[0].nestedSchema, schema); assert.equal(changes, 0);
  delete task.outputs[0].nestedSchema; editor.render(task); assert.throws(() => editor.validate(), /Choose array item type/); assert.equal(task.outputs[0].cardinality, 'many');
});
test('JSON and Any array items are deliberate concrete selections, never empty-schema fallbacks', () => {
  const doc = fixtureDocument('<div id="editor"></div>'), task = {id: 'sample', adapter: 'test.sample', inputs: [], outputs: [port('bare')]};
  const editor = createPortEditor(doc.getElementById('editor'), {document: doc, getTypes: () => types.types, onChange: () => {}}); editor.render(task);
  choose(doc, 'outputs 1 type item type', 'JSON value');
  assert.equal(shapeLabel(editor.validate().outputs[0]), 'Array[JSON]'); assert.equal(explicitJsonType(task.outputs[0].nestedSchema.items), 'json');
  choose(doc, 'outputs 1 type item type', 'Any');
  assert.equal(shapeLabel(editor.validate().outputs[0]), 'Array[Any]'); assert.equal(explicitJsonType(task.outputs[0].nestedSchema.items), 'any');
  for (const nestedSchema of [{type: 'array', items: {}}, {type: 'array', items: true}, {type: 'array', items: {type: 'array'}}, {type: 'object', properties: {hidden: {type: 'array'}}}]) assert.match(arrayItemsError({type: 'array', nestedSchema}), /Choose array item type/);
});
test('incomplete arrays cannot be connected, imported or exported, but typed incompatible wires stay red', () => {
  const graph = {...emptyGraph(), tasks: [
    {id: 'source', adapter: 'test.source', inputs: [], outputs: [port('bare')]},
    {id: 'sink', adapter: 'test.sink', inputs: [port('integer')], outputs: [{name: 'result', type: 'json', cardinality: 'one', required: true}]},
  ]};
  assert.throws(() => connect(graph, {task: 'source', output: 'value'}, {task: 'sink', input: 'value'}), /Choose array item type/);
  assert.throws(() => graphRequest(graph), /Choose array item type/);
  assert.throws(() => importDraft({schemaVersion: 1, pipeline: graph}), /Choose array item type/);
  assert.equal(localValidation(graph).errors.some(error => error.code === 'array_items_required'), true);
  graph.tasks[0].outputs[0] = port('string'); const wired = connect(graph, {task: 'source', output: 'value'}, {task: 'sink', input: 'value'});
  assert.equal(wired.connections.length, 1); assert.equal(localValidation(wired).connections[0].compatible, false);
});

test('typed whole arrays and numeric leaf projections survive rename and graph roundtrips while invalid wires remain', () => {
  let graph = {...emptyGraph(), tasks: [
    {id: 'source', adapter: 'test.source', description: '', inputs: [], outputs: [port('float32')]},
    {id: 'sink', adapter: 'test.sink', description: '', inputs: [port('float64', {name: 'whole'}), {name: 'leaf', type: 'number', required: true, cardinality: 'one', nestedSchema: {type: 'number', 'x-trail': {dtype: 'float64'}}}], outputs: [{name: 'result', type: 'json', cardinality: 'one', required: true}]},
  ]};
  graph = connect(graph, {task: 'source', output: 'value'}, {task: 'sink', input: 'whole'});
  graph = connect(graph, {task: 'source', output: 'value', path: [0]}, {task: 'sink', input: 'leaf'});
  assert.equal(localValidation(graph, types.baseTypes).valid, false);
  assert.ok(localValidation(graph, types.baseTypes).connections.every(edge => edge.status === 'warning'));
  graph.connections = graph.connections.map(edge => ({...edge, allowNumericMismatch:true}));
  assert.equal(localValidation(graph, types.baseTypes).valid, true);
  const selected = resolveOutput(graph.tasks[0].outputs[0], graph.connections[1].from); assert.equal(selected.port.nestedSchema['x-trail'].dtype, 'float32'); assert.equal(Object.hasOwn(selected.port, 'dtype'), false);
  graph = renameTask(graph, 'source', 'renamed'); const restored = importDraft(JSON.parse(JSON.stringify(graphRequest(graph)))).graph; assert.deepEqual(restored, graph);
  restored.tasks[0].outputs[0] = port('string'); const invalid = localValidation(restored, types.baseTypes); assert.equal(invalid.valid, false); assert.equal(restored.connections.length, 2); assert.ok(invalid.connections.every(edge => !edge.compatible));
});

test('unknown projected array declarations use the same recursive picker and reach compilation unchanged', async () => {
  const source = readFileSync(new URL('../src/trail/static/index.html', import.meta.url), 'utf8');
  const html = source.replaceAll('__BASE__', '/launch/trail').replaceAll('__API_PATH__', '/api/pipeline-builder').replaceAll('__JOBS_PATH__', '/api/pipeline-builder/jobs').replaceAll('__SESSION_PATH__', '').replaceAll('__OUTPUT_PATH__', '/workspace').replaceAll('__NAVIGATION__', '');
  const calls = [], adapters = [{id: 'test.source', label: 'Source', inputs: [], outputs: [{name: 'data', type: 'object', required: true, cardinality: 'one'}]}];
  const runtime = fixtureRuntime(html, async (url, options) => {
    const body = options?.body ? JSON.parse(options.body) : undefined; calls.push({url, body});
    const data = url.endsWith('/adapters') ? {adapters} : url.endsWith('/types') ? types : url.endsWith('/validate-pipeline') ? {...localValidation(body.pipeline, types.baseTypes), runnable: true} : {jobs: []};
    return {ok: true, status: 200, json: async () => data};
  });
  try {
    createTrailApp(runtime.doc, runtime.browser); await runtime.settle(); runtime.doc.querySelector('.palette-tool button').click();
    labelled(runtime.doc, 'Explore fields of Source.data').click(); runtime.doc.querySelector('.output-add-path').click();
    const tokens = labelled(runtime.doc, 'Output path tokens'); tokens.value = '["",0,"~./"]'; tokens.dispatch('input');
    choose(runtime.doc, 'Projected data type', 'Array…');
    assert.equal(runtime.doc.querySelector('.apply-output-path').disabled, true);
    assert.match(runtime.doc.querySelector('.path-editor-status').textContent, /Choose array item type/);
    choose(runtime.doc, 'Projected data type item type', 'String');
    assert.equal(runtime.doc.querySelector('.apply-output-path').disabled, false);
    runtime.doc.querySelector('.apply-output-path').click(); runtime.paint();
    const output = runtime.doc.querySelectorAll('[data-direction="output"]').find(node => node.dataset.path === '["",0,"~./"]'); assert.ok(output); assert.match(output.title, /Array\[String\]/);
    output.dispatch('click', {detail: 0});
    const original = URL.createObjectURL; let blob;
    URL.createObjectURL = value => {blob = value; return 'blob:fixture';};
    try {runtime.doc.getElementById('export-draft').click(); const draft = JSON.parse(await blob.text()); assert.deepEqual(draft.layout.outputPaths[0].projection.nestedSchema, {type: 'array', items: {type: 'string'}}); assert.deepEqual(draft.layout.outputPaths[0].path, ['', 0, '~./']);} finally {URL.createObjectURL = original;}
    assert.equal(calls.some(call => call.url.endsWith('/jobs') && call.body), false);
  } finally {runtime.restore();}
});

test('wrapper Array construction cannot apply or generate until nested item choices are complete', async () => {
  const source = readFileSync(new URL('../src/trail/static/index.html', import.meta.url), 'utf8');
  const html = source.replaceAll('__BASE__', '/launch/trail').replaceAll('__API_PATH__', '/api/pipeline-builder').replaceAll('__JOBS_PATH__', '/api/pipeline-builder/jobs').replaceAll('__SESSION_PATH__', '').replaceAll('__OUTPUT_PATH__', '').replaceAll('__NAVIGATION__', '');
  const calls = [], adapters = [{id: 'test.source', label: 'Source', inputs: [], outputs: [{name: 'data', type: 'object', required: true, cardinality: 'one'}]}];
  const runtime = fixtureRuntime(html, async (url, options) => {
    const body = options?.body ? JSON.parse(options.body) : undefined; calls.push({url, body});
    const data = url.endsWith('/adapters') ? {adapters} : url.endsWith('/types') ? types : url.endsWith('/validate-pipeline') ? {...localValidation(body.pipeline, types.baseTypes), runnable: true} : {jobs: []};
    return {ok: true, status: 200, json: async () => data};
  });
  try {
    createTrailApp(runtime.doc, runtime.browser); await runtime.settle(); runtime.doc.querySelector('.palette-tool button').click(); runtime.doc.getElementById('tab-wrappers').click();
    choose(runtime.doc, 'outputs 1 type', 'Array…');
    assert.equal(runtime.doc.getElementById('apply-definition').disabled, true); assert.equal(runtime.doc.getElementById('generate-task').disabled, true);
    assert.match(runtime.doc.getElementById('definition-status').textContent, /Choose array item type/);
    runtime.doc.getElementById('definition-form').dispatch('submit'); await runtime.settle();
    assert.equal(calls.some(call => call.url.endsWith('/compile')), false);
    choose(runtime.doc, 'outputs 1 type item type', 'Array…'); assert.equal(runtime.doc.getElementById('apply-definition').disabled, true);
    choose(runtime.doc, 'outputs 1 type item type item type', 'Integer');
    assert.equal(runtime.doc.getElementById('apply-definition').disabled, false); runtime.doc.getElementById('apply-definition').click();
    await runtime.timers();
    const validated = calls.filter(call => call.url.endsWith('/validate-pipeline')).at(-1).body;
    assert.deepEqual(validated.pipeline.tasks[0].outputs[0].nestedSchema, {type: 'array', items: {type: 'array', items: {type: 'integer'}}});
  } finally {runtime.restore();}
});

test('input and output heading arrows both point right with bars on their respective sides', () => {
  const doc = fixtureDocument('<div></div>');
  assert.deepEqual(icon('input', doc).querySelectorAll('path').map(node => node.getAttribute('d')), ['M21 4v16', 'M3 12h13', 'm10 6 6 6-6 6']);
  assert.deepEqual(icon('output', doc).querySelectorAll('path').map(node => node.getAttribute('d')), ['M3 4v16', 'M8 12h13', 'm15 6 6 6-6 6']);
});
