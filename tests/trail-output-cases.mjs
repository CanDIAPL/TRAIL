import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import {clone, connect, edgeKey, emptyGraph, formatOutputPath, graphRequest, importDraft, inputMatches, inputValue, localValidation, outputChildren, outputKey, outputLabel, outputPath, outputReference, resolveOutput, compatiblePorts, validIdentifier, taskFromTool} from '../src/trail/static/graph-model.js';
import {createTrailApp} from '../src/trail/static/app.js';
import {fixtureRuntime} from './trail-dom-fixture.mjs';

const fixture = name => JSON.parse(readFileSync(new URL('./fixtures/' + name, import.meta.url), 'utf8'));
const fitSchema = fixture('trail-fit-schema.json');
const parity = fixture('trail-output-parity.json');
const ports = Object.fromEntries(Object.entries(parity.ports).map(([id, original]) => {
  const port = clone(original);
  if (port.nestedSchemaFixture) {port.nestedSchema = fixture(port.nestedSchemaFixture); delete port.nestedSchemaFixture;}
  return [id, port];
}));
const port = (name, type = 'number', extra = {}) => ({name, type, required: true, cardinality: 'one', ...extra});
const from = (path, projection) => ({task: 'AstroPhot', output: 'fit', ...(path === undefined ? {} : {path}), ...(projection ? {projection} : {})});

test('the shared literal-selector corpus agrees with frontend schema inference', async t => {
  for (const item of parity.cases) await t.test(item.label, () => {
    const result = resolveOutput(ports[item.port], item.source);
    assert.equal(result.errors.length === 0, item.valid, JSON.stringify(result));
    if (!item.valid) return;
    for (const [key, expected] of Object.entries(item.expected || {})) assert.deepEqual(result.port[key], expected, key);
    for (const key of item.absent || []) assert.equal(Object.hasOwn(result.port, key), false, key);
  });
});

test('literal keys, indexes and whole-root identities survive graph serialization without prototype mutation', () => {
  let graph = {...emptyGraph(), tasks: [
    {id: 'source', adapter: 'test.source', description: '', inputs: [], outputs: [ports.keys]},
    {id: 'consumer', adapter: 'test.consumer', description: '', inputs: Object.keys(ports.keys.nestedSchema.properties).map((_, i) => port('input' + i, 'integer')), outputs: [port('result')]},
  ]};
  const keys = Object.keys(ports.keys.nestedSchema.properties);
  for (const [index, key] of keys.entries()) graph = connect(graph, {task: 'source', output: 'data', path: [key]}, {task: 'consumer', input: 'input' + index});
  const paths = graph.connections.map(edge => edge.from);
  const saved = JSON.parse(JSON.stringify({...graphRequest(graph), layout: {nodes: {source: {x: 80, y: 120}}, outputPaths: paths}}));
  const restored = importDraft(saved);
  assert.deepEqual(restored.graph, graph); assert.deepEqual(restored.outputPaths, paths); assert.equal(localValidation(restored.graph).valid, true);
  assert.equal(Object.hasOwn({}.constructor.prototype, 'polluted'), false);
  assert.notEqual(outputKey({task: 's', output: 'o', path: [0]}), outputKey({task: 's', output: 'o', path: ['0']}));
  assert.equal(outputKey({task: 's', output: 'o'}), outputKey({task: 's', output: 'o', path: []}));
  assert.equal(formatOutputPath(['.', '/', '~', '', '0', '光', 0]), '["."]["/"]["~"][""]["0"]["光"][0]');
  assert.ok(keys.includes('__proto__')); assert.equal(ports.keys.nestedSchema.properties.__proto__.type, 'integer');
  assert.equal(resolveOutput(ports.closed, {path: ['constructor'], projection: {type: 'object'}}).errors[0].code, 'path_missing');
});

test('all 128 supported selector levels remain usable with bounded JSON and data-only schemas', () => {
  assert.equal(validIdentifier('prepare_inputs'), false); assert.equal(validIdentifier('dispatch_bound'), false);
  let schema = {type: 'number'};
  for (let index = 0; index < 128; index++) schema = {type: 'object', properties: {next: schema}};
  const output = port('value', 'object', {nestedSchema: schema}), path = Array(128).fill('next');
  const result = resolveOutput(output, {path}); assert.equal(result.errors.length, 0); assert.equal(result.port.type, 'number');
  assert.deepEqual(outputPath(path), path); assert.throws(() => outputPath([...path, 'next']), /128/);
  assert.throws(() => outputPath(['光'.repeat(5500)]), /long/);
  assert.deepEqual(outputChildren(output, path.slice(0, 127)).children[0].path, path);
  const graph = {...emptyGraph(), tasks: [{id: 'deep', adapter: 'test.source', inputs: [], outputs: [output]}]};
  assert.deepEqual(importDraft(graphRequest(graph)).graph.tasks[0].outputs[0], output);
  assert.equal(resolveOutput(port('value', 'object', {nestedSchema: {type: 'object', properties: {item: {type: 'number', if: {}}}}}), {path: ['item']}).errors[0].code, 'projection_required');
});

test('whole, subtree, primitive, nullable and file paths can fan out independently from one root', () => {
  const inputs = [port('whole', 'object'), port('target', 'object'), port('ra', 'number', {units: 'deg'}), port('metric', 'number', {nullable: true}), port('image', 'file', {semanticType: 'image', mediaType: 'application/fits'}), port('table', 'file', {semanticType: 'catalogue', mediaType: 'text/csv'})];
  let graph = {...emptyGraph(), tasks: [{id: 'AstroPhot', adapter: 'test.fit', inputs: [], outputs: [ports.fit]}, {id: 'Consumer', adapter: 'test.consumer', inputs, outputs: [port('result')]}]};
  const paths = [undefined, ['target'], ['target', 'ra'], ['chi2_ndf'], ['artifacts', 'images', 0, 'path'], ['artifacts', 'tables', 0, 'path']];
  paths.forEach((path, index) => {graph = connect(graph, from(path), {task: 'Consumer', input: inputs[index].name});});
  assert.equal(graph.connections.length, 6); assert.equal(localValidation(graph).valid, true);
  const before = clone(graph);
  const bad = connect(graph, from(['target', 'id']), {task: 'Consumer', input: 'ra'});
  assert.equal(bad.connections.length, 6); assert.equal(localValidation(bad).connections.filter(edge => !edge.compatible).length, 1);
  assert.deepEqual(graph, before); assert.deepEqual(bad.connections.filter(edge => edge.to.input !== 'ra'), graph.connections.filter(edge => edge.to.input !== 'ra'));
  assert.notEqual(edgeKey(graph.connections[0]), edgeKey(graph.connections[1]));
});

test('selected nullability stays separate from required presence and root optionality', () => {
  const selected = resolveOutput(ports.fit, from(['chi2_ndf'])).port;
  assert.equal(selected.required, true); assert.equal(selected.nullable, true);
  assert.equal(compatiblePorts(selected, port('value')).compatible, false);
  assert.equal(compatiblePorts(selected, port('value', 'number', {nullable: true})).compatible, true);
  assert.equal(compatiblePorts(selected, port('value', 'json'), [{id: 'json', accepts: ['number']}]).compatible, true);
  assert.equal(inputValue('0', port('value')), 0); assert.equal(inputValue('false', port('value', 'boolean')), false);
  assert.equal(inputValue('null', port('value', 'number', {nullable: true})), null);
  assert.equal(inputMatches([0, null], port('value', 'number', {cardinality: 'many', nullable: true})), true);
  assert.equal(resolveOutput(ports.fit, from(['target', 'ra'])).port.nullable, false);
});

const source = readFileSync(new URL('../src/trail/static/index.html', import.meta.url), 'utf8');
const html = source.replaceAll('__BASE__', '/launch/trail').replaceAll('__API_PATH__', '/api/pipeline-builder').replaceAll('__JOBS_PATH__', '/api/pipeline-builder/jobs').replaceAll('__SESSION_PATH__', '').replaceAll('__OUTPUT_PATH__', '/workspace').replaceAll('__NAVIGATION__', '');
const types = {
  types: [
    ...['object', 'array', 'number', 'integer', 'string', 'boolean', 'json', 'any'].map(type => ({id: type, label: type[0].toUpperCase() + type.slice(1), category: 'General', port: {type}})),
    {id: 'fits-image', label: 'FITS image', category: 'Astronomy', port: {type: 'file', semanticType: 'image', mediaType: 'application/fits'}},
    {id: 'csv-catalogue', label: 'CSV catalogue', category: 'Astronomy', port: {type: 'file', semanticType: 'catalogue', mediaType: 'text/csv'}},
  ],
  baseTypes: ['object', 'array', 'number', 'integer', 'string', 'boolean', 'file', 'json', 'any'].map(id => ({id, accepts: id === 'number' ? ['number', 'integer'] : ['json', 'any'].includes(id) ? ['object', 'array', 'number', 'integer', 'string', 'boolean', 'file', 'json'] : [id]})),
};
const tools = [
  {id: 'test.fit', label: 'AstroPhot', inputs: [], outputs: [{...ports.fit, nestedSchema: fitSchema}]},
  {id: 'test.consumer', label: 'Consumer', inputs: [port('whole', 'object', {required: false}), port('target', 'object', {required: false}), port('ra', 'number', {required: false, units: 'deg'}), port('metric', 'number', {required: false, nullable: true}), port('image', 'file', {required: false, semanticType: 'image', mediaType: 'application/fits'}), port('catalogue', 'file', {required: false, semanticType: 'catalogue', mediaType: 'text/csv'}), port('value', 'number', {required: false})], outputs: [port('result')]},
];
const response = data => ({ok: true, status: 200, json: async () => data});
async function boot(adapters = tools, publishedTools = null) {
  const calls = [];
  const runtime = fixtureRuntime(html, async (url, options) => {
    const body = options?.body ? JSON.parse(options.body) : undefined; calls.push({url, body, method: options?.method});
    if (url.endsWith('/adapters')) return response({adapters, ...(publishedTools ? {tools: publishedTools} : {})});
    if (url.endsWith('/types')) return response(types);
    if (url.endsWith('/validate-pipeline')) {const result = localValidation(body.pipeline, types.baseTypes); return response({...result, runnable: result.valid});}
    if (url.endsWith('/compile-pipeline')) return response({pipelineYaml: 'description: UI round-trip fixture\n', source: '# Selected outputs\n' + JSON.stringify(body.pipeline.connections.map(edge => edge.from)), manifest: body, sha256: 'fixture-compile'});
    return response({jobs: []});
  });
  const app = createTrailApp(runtime.doc, runtime.browser); await runtime.settle(); runtime.paint();
  return {...runtime, app, calls};
}
const labelled = (runtime, label) => runtime.doc.querySelectorAll('[aria-label]').find(node => node.getAttribute('aria-label') === label);
const dot = (runtime, path = [], task = 'AstroPhot', output = 'fit') => runtime.doc.querySelectorAll('[data-direction="output"]').find(node => node.dataset.task === task && node.dataset.port === output && node.dataset.path === JSON.stringify(path));
const input = (runtime, name) => runtime.doc.querySelectorAll('[data-direction="input"]').find(node => node.dataset.task === 'Consumer' && node.dataset.port === name);
const lastGraph = runtime => runtime.calls.filter(call => call.url.endsWith('/validate-pipeline')).at(-1)?.body.pipeline;
function addTools(runtime) {for (const button of runtime.doc.querySelectorAll('.palette-tool button')) button.click(); runtime.paint();}
function openRoot(runtime) {const toggle = labelled(runtime, 'Explore fields of AstroPhot.fit'); if (toggle?.getAttribute('aria-expanded') !== 'true') toggle.click(); runtime.paint();}
function expand(runtime, path) {
  openRoot(runtime);
  for (let length = 1; length <= path.length; length++) {
    const key = outputKey(from(path.slice(0, length))), toggle = runtime.doc.querySelectorAll('[data-output-branch]').find(node => node.dataset.outputBranch === key);
    if (toggle && !toggle.disabled && toggle.closest('.output-tree-row').getAttribute('aria-expanded') !== 'true') toggle.click();
  }
  runtime.paint();
}
function chooseProjectionType(runtime, id) {
  const preset = types.types.find(type => type.id === id); assert.ok(preset);
  labelled(runtime, 'Projected data type').click();
  const search = runtime.doc.querySelector('.output-path-editor .type-menu input'); search.value = preset.label; search.dispatch('input');
  const choice = runtime.doc.querySelectorAll('.output-path-editor .type-option').find(node => node.textContent === preset.label); assert.ok(choice); choice.click();
}
function addPath(runtime, path, preset) {
  openRoot(runtime); runtime.doc.querySelector('.output-add-path').click();
  const editor = labelled(runtime, 'Output path tokens'); editor.value = JSON.stringify(path); editor.dispatch('input');
  if (preset) chooseProjectionType(runtime, preset);
  runtime.doc.querySelector('.apply-output-path').click(); runtime.paint();
}
function wire(runtime, path, inputName, pointer = false) {
  const output = dot(runtime, path), target = input(runtime, inputName); assert.ok(output, 'selected output dot'); assert.ok(target, 'target input dot');
  if (pointer) {
    const center = node => {const rect = node.getBoundingClientRect(); return {clientX: rect.left + rect.width / 2, clientY: rect.top + rect.height / 2};};
    const start = center(output), end = center(target);
    runtime.doc.elementFromPoint = (x, y) => [output, target].find(node => {const rect = node.getBoundingClientRect(); return x >= rect.left && x <= rect.right && y >= rect.top && y <= rect.bottom;}) || null;
    output.dispatch('pointerdown', {pointerId: 51, ...start});
    assert.deepEqual(center(target), end, 'guidance cannot move the measured input');
    runtime.doc.dispatch('pointermove', {pointerId: 51, ...end}); runtime.doc.dispatch('pointerup', {pointerId: 51, ...end});
  } else {output.dispatch('click', {detail: 0}); target.dispatch('click', {detail: 0});}
  runtime.paint();
}
async function exportDraft(runtime) {
  const original = URL.createObjectURL; let blob;
  URL.createObjectURL = value => {blob = value; return 'blob:fixture-export';};
  try {runtime.doc.getElementById('export-draft').click(); return JSON.parse(await blob.text());} finally {URL.createObjectURL = original;}
}
async function importFile(runtime, value) {
  const control = runtime.doc.getElementById('draft-file'), text = JSON.stringify(value);
  control.files = [{size: text.length, text: async () => text}]; control.dispatch('change'); await runtime.settle(); runtime.paint();
}

test('new published palette tools use matching installed schemas without replacing explicit edits or old saved graphs', async () => {
  const published = clone(tools[0]); published.adapter = published.id; published.id = 'published-fit'; delete published.outputs[0].nestedSchema;
  const installed = tools[0];
  assert.deepEqual(taskFromTool(emptyGraph(), published, [installed]).outputs[0].nestedSchema, fitSchema);
  assert.equal(Object.hasOwn(published.outputs[0], 'nestedSchema'), false);
  for (const schema of [{}, {type: 'object', properties: {mine: {type: 'number'}}}, null]) {
    const edited = {...published, outputs: [{...published.outputs[0], nestedSchema: schema}]};
    assert.deepEqual(taskFromTool(emptyGraph(), edited, [installed]).outputs[0].nestedSchema, schema);
  }
  const changed = {...published, outputs: [{...published.outputs[0], nullable: true}]};
  assert.equal(Object.hasOwn(taskFromTool(emptyGraph(), changed, [installed]).outputs[0], 'nestedSchema'), false);
  const old = {...emptyGraph(), tasks: [{id: 'old', adapter: installed.id, inputs: [], outputs: clone(published.outputs)}]};
  assert.equal(Object.hasOwn(importDraft(graphRequest(old)).graph.tasks[0].outputs[0], 'nestedSchema'), false);
  const runtime = await boot(tools, [published, tools[1]]);
  try {addTools(runtime); openRoot(runtime); assert.ok(dot(runtime, ['artifacts'])); expand(runtime, ['target']); assert.ok(dot(runtime, ['target', 'ra']));} finally {runtime.restore();}
});

test('real fit schema exposes whole and nested dots with keyboard and premeasured pointer fan-out', async () => {
  const runtime = await boot();
  try {
    addTools(runtime); openRoot(runtime);
    assert.ok(dot(runtime)); assert.ok(dot(runtime, ['target'])); assert.equal(dot(runtime, ['target', 'ra']), undefined);
    expand(runtime, ['target']); assert.ok(dot(runtime, ['target', 'ra']));
    assert.match(dot(runtime, ['target', 'ra']).getAttribute('aria-label'), /Number/);
    assert.doesNotMatch(dot(runtime, ['target', 'ra']).getAttribute('aria-label'), /fit result/);
    wire(runtime, [], 'whole'); wire(runtime, ['target'], 'target'); wire(runtime, ['target', 'ra'], 'ra', true);
    wire(runtime, ['chi2_ndf'], 'metric');
    addPath(runtime, ['artifacts', 'images', 0, 'path']); wire(runtime, ['artifacts', 'images', 0, 'path'], 'image', true);
    addPath(runtime, ['artifacts', 'tables', 0, 'path']); wire(runtime, ['artifacts', 'tables', 0, 'path'], 'catalogue');
    await runtime.timers();
    assert.equal(lastGraph(runtime).connections.length, 6); assert.equal(runtime.doc.querySelectorAll('.edge.invalid').length, 0);
    assert.equal(runtime.doc.getElementById('generate').disabled, false); assert.equal(runtime.doc.getElementById('run-open').disabled, false);
    assert.equal(runtime.calls.filter(call => call.url.endsWith('/jobs') && call.method === 'POST').length, 0);
    assert.deepEqual(lastGraph(runtime).connections.find(edge => edge.to.input === 'image').from.path, ['artifacts', 'images', 0, 'path']);
    assert.match(runtime.doc.querySelector('.connection-details').textContent, /fit\.artifacts\.tables\[0\]\.path/);
  } finally {runtime.restore();}
});

test('unknown fields require a declaration and preserve literal path tokens through keyboard wiring', async () => {
  const runtime = await boot();
  try {
    addTools(runtime); openRoot(runtime); runtime.doc.querySelector('.output-add-path').click();
    const tokens = ['provenance', '', '.', '/', '~', '0', '光', '__proto__'];
    const field = labelled(runtime, 'Output path tokens'); field.value = JSON.stringify(tokens); field.dispatch('input');
    assert.equal(labelled(runtime, 'Declare projected type').checked, true);
    runtime.doc.querySelector('.apply-output-path').click(); assert.match(runtime.doc.querySelector('.path-editor-status').textContent, /Choose the projected/);
    chooseProjectionType(runtime, 'number'); runtime.doc.querySelector('.apply-output-path').click(); runtime.paint();
    assert.ok(dot(runtime, tokens)); assert.match(dot(runtime, tokens).title, /Number.*declared type/);
    assert.match(dot(runtime, tokens).parentElement.querySelector('.nested-output-type').title, /Declared type: Number/);
    wire(runtime, tokens, 'value'); await runtime.timers();
    const source = lastGraph(runtime).connections[0].from;
    assert.deepEqual(source.path, tokens); assert.deepEqual(source.projection, {type: 'number', cardinality: 'one', required: true, nullable: false});
    assert.equal(runtime.doc.getElementById('generate').disabled, false);
    addPath(runtime, ['provenance', 'rows', 2, 'payload'], 'json');
    const saved = await exportDraft(runtime), jsonPath = saved.layout.outputPaths.find(source => source.projection?.type === 'json');
    assert.deepEqual(jsonPath.path, ['provenance', 'rows', 2, 'payload']);
    await importFile(runtime, saved); assert.deepEqual((await exportDraft(runtime)).layout.outputPaths, saved.layout.outputPaths);
    assert.equal(Object.hasOwn(Object.prototype, 'polluted'), false);
    assert.equal(runtime.calls.some(call => call.url.endsWith('/jobs') && call.method === 'POST'), false);
  } finally {runtime.restore();}
});

test('editing one connection keeps other depth branches and marks incompatible or missing-known paths red', async () => {
  const runtime = await boot();
  try {
    addTools(runtime); expand(runtime, ['target']); wire(runtime, [], 'whole'); wire(runtime, ['target'], 'target'); wire(runtime, ['target', 'ra'], 'ra'); await runtime.timers();
    const before = clone(lastGraph(runtime).connections);
    const editor = labelled(runtime, 'Output path tokens'); editor.value = '["target","id"]'; editor.dispatch('input'); runtime.doc.querySelector('.apply-output-path').click(); await runtime.timers();
    const after = lastGraph(runtime).connections;
    assert.deepEqual(after.slice(0, 2), before.slice(0, 2)); assert.deepEqual(after[2].from.path, ['target', 'id']);
    assert.equal(runtime.doc.querySelectorAll('.edge.invalid').length, 1); assert.equal(runtime.doc.getElementById('generate').disabled, true); assert.equal(runtime.doc.getElementById('run-open').disabled, true);
    runtime.doc.getElementById('undo').click(); await runtime.timers(); assert.deepEqual(lastGraph(runtime).connections, before);
    runtime.doc.getElementById('redo').click(); await runtime.timers(); assert.deepEqual(lastGraph(runtime).connections, after);
    const saved = await exportDraft(runtime); saved.pipeline.tasks[0].outputs[0].nestedSchema.properties.target.additionalProperties = false;
    saved.pipeline.connections[2].from.path = ['target', 'absent']; saved.pipeline.connections[2].from.projection = {type: 'number'};
    await importFile(runtime, saved); await runtime.timers();
    assert.equal(lastGraph(runtime).connections.length, 3); assert.equal(runtime.doc.querySelectorAll('.edge.invalid').length, 1);
    assert.match(runtime.doc.querySelector('.edge.invalid').textContent, /absent/); assert.deepEqual(lastGraph(runtime).connections[2].from.path, ['target', 'absent']);
  } finally {runtime.restore();}
});

test('explored paths and multiple depth bindings round-trip through draft export, import, Undo, Redo and wrapper preview', async () => {
  const runtime = await boot();
  try {
    addTools(runtime); expand(runtime, ['target']); wire(runtime, [], 'whole'); wire(runtime, ['target', 'ra'], 'ra');
    addPath(runtime, ['provenance', 'parameters', 0, 'flux'], 'number'); wire(runtime, ['provenance', 'parameters', 0, 'flux'], 'value');
    addPath(runtime, ['artifacts', 'tables', 2, 'path']); // An explored field need not be connected.
    const saved = await exportDraft(runtime);
    assert.equal(saved.pipeline.connections.length, 3); assert.equal(saved.layout.outputPaths.length, 2);
    runtime.doc.getElementById('new-draft').click(); assert.equal(runtime.doc.querySelectorAll('.graph-node').length, 0);
    runtime.doc.getElementById('undo').click(); assert.deepEqual(await exportDraft(runtime), saved);
    runtime.doc.getElementById('redo').click(); assert.equal(runtime.doc.querySelectorAll('.graph-node').length, 0);
    await importFile(runtime, saved); assert.deepEqual(await exportDraft(runtime), saved); await runtime.timers();
    runtime.doc.getElementById('generate').click(); await runtime.settle();
    const compile = runtime.calls.find(call => call.url.endsWith('/compile-pipeline'));
    assert.deepEqual(compile.body, graphRequest(saved.pipeline)); assert.equal(compile.body.layout, undefined);
    assert.equal(runtime.doc.getElementById('generated-file').children.length, 3);
    runtime.doc.getElementById('generated-file').value = '1'; runtime.doc.getElementById('generated-file').dispatch('change');
    assert.match(runtime.doc.getElementById('generated-code').textContent, /parameters/);
    runtime.doc.getElementById('generated-file').value = '2'; runtime.doc.getElementById('generated-file').dispatch('change');
    assert.deepEqual(JSON.parse(runtime.doc.getElementById('generated-code').textContent).pipeline.connections, saved.pipeline.connections);
    assert.equal(runtime.calls.some(call => call.url.endsWith('/jobs') && call.method === 'POST'), false);
  } finally {runtime.restore();}
});

test('collapsed or filtered output branches retain wires, and field search does not parse labels into selectors', async () => {
  const runtime = await boot();
  try {
    addTools(runtime); addPath(runtime, ['artifacts', 'images', 0, 'path']); wire(runtime, ['artifacts', 'images', 0, 'path'], 'image'); await runtime.timers();
    const before = clone(lastGraph(runtime).connections);
    const toggle = labelled(runtime, 'Explore fields of AstroPhot.fit'); toggle.click(); runtime.paint();
    assert.equal(dot(runtime, ['artifacts', 'images', 0, 'path']), undefined); assert.equal(runtime.doc.querySelectorAll('.edge').length, 1);
    assert.match(runtime.doc.querySelector('.edge').getAttribute('aria-label'), /images\[0\]\.path/);
    openRoot(runtime); const search = runtime.doc.querySelector('.output-field-search'); search.value = 'chi2'; search.dispatch('input'); runtime.paint();
    assert.equal(dot(runtime, ['artifacts', 'images', 0, 'path']), undefined); assert.ok(dot(runtime, ['chi2_ndf'])); assert.equal(runtime.doc.querySelectorAll('.edge').length, 1);
    search.value = 'images[0].path'; search.dispatch('input'); runtime.paint(); assert.ok(dot(runtime, ['artifacts', 'images', 0, 'path']));
    const labels = runtime.doc.querySelectorAll('.nested-output-label'); labels[0].focus(); labels[0].dispatch('keydown', {key: 'End'}); assert.equal(runtime.doc.activeElement, labels.at(-1));
    assert.deepEqual((await exportDraft(runtime)).pipeline.connections, before);
  } finally {runtime.restore();}
});

test('many-field and deep trees are lazy, searchable and can navigate the full supported depth', async () => {
  const properties = Object.fromEntries(Array.from({length: 80}, (_, i) => ['field_' + i, {type: 'number'}]));
  let deep = {type: 'number'}; for (let i = 0; i < 128; i++) deep = {type: 'object', properties: {next: deep}};
  const runtime = await boot([{...tools[0], outputs: [{...ports.fit, nestedSchema: {type: 'object', properties}}]}, tools[1]]);
  try {
    addTools(runtime); openRoot(runtime); assert.equal(runtime.doc.querySelectorAll('.output-tree-row').length, 40);
    runtime.doc.querySelector('.field-more').click(); assert.equal(runtime.doc.querySelectorAll('.output-tree-row').length, 80);
    const search = runtime.doc.querySelector('.output-field-search'); search.value = 'field_79'; search.dispatch('input'); assert.equal(runtime.doc.querySelectorAll('.output-tree-row').length, 1); assert.ok(dot(runtime, ['field_79']));
    const draft = await exportDraft(runtime); draft.pipeline.tasks[0].outputs[0].nestedSchema = deep; draft.pipeline.connections = [{from: from(Array(128).fill('next')), to: {task: 'Consumer', input: 'value'}}];
    await importFile(runtime, draft); const rootSearch = runtime.doc.querySelector('.output-field-search'); rootSearch.value = ''; rootSearch.dispatch('input');
    while (runtime.doc.querySelector('.field-more')) runtime.doc.querySelector('.field-more').click(); runtime.paint();
    assert.ok(dot(runtime, Array(128).fill('next'))); assert.equal(runtime.doc.querySelector('[aria-level="128"]').getAttribute('aria-expanded'), null);
    assert.equal(runtime.doc.querySelectorAll('[aria-level="129"]').length, 0); await runtime.timers(); assert.equal(runtime.doc.getElementById('generate').disabled, false);
  } finally {runtime.restore();}
});

test('Arrange uses expanded node height and wrapper rename preserves selected output paths', async () => {
  const runtime = await boot();
  try {
    addTools(runtime); expand(runtime, ['target']); addPath(runtime, ['artifacts', 'images', 0, 'path']); wire(runtime, ['artifacts', 'images', 0, 'path'], 'image');
    // Add another source in the same graph column; its position must clear the expanded tree.
    runtime.doc.querySelector('.palette-tool button').click(); runtime.paint();
    const expanded = runtime.doc.querySelectorAll('.graph-node').find(node => node.dataset.taskId === 'AstroPhot'), height = expanded.getBoundingClientRect().height;
    runtime.doc.getElementById('arrange').click(); const arranged = await exportDraft(runtime);
    assert.ok(arranged.layout.nodes.AstroPhot_2.y >= arranged.layout.nodes.AstroPhot.y + height + 50);
    labelled(runtime, 'Move or select AstroPhot. Use arrow keys to move.').dispatch('keydown', {key: 'Enter'});
    runtime.doc.getElementById('tab-wrappers').click(); runtime.doc.getElementById('definition-name').value = 'Renamed'; runtime.doc.getElementById('definition-name').dispatch('input'); runtime.doc.getElementById('apply-definition').click();
    const renamed = await exportDraft(runtime); assert.equal(renamed.pipeline.connections[0].from.task, 'Renamed'); assert.deepEqual(renamed.pipeline.connections[0].from.path, ['artifacts', 'images', 0, 'path']); assert.equal(renamed.layout.outputPaths[0].task, 'Renamed');
    runtime.doc.getElementById('undo').click(); assert.equal((await exportDraft(runtime)).pipeline.connections[0].from.task, 'AstroPhot');
  } finally {runtime.restore();}
});

test('nullable port edits are canonical booleans and selected field compatibility changes without losing the edge', async () => {
  const runtime = await boot();
  try {
    addTools(runtime); openRoot(runtime); wire(runtime, ['chi2_ndf'], 'metric'); await runtime.timers(); assert.equal(runtime.doc.getElementById('generate').disabled, false);
    labelled(runtime, 'Move or select Consumer. Use arrow keys to move.').dispatch('keydown', {key: 'Enter'}); runtime.doc.getElementById('tab-wrappers').click();
    const nullable = labelled(runtime, 'inputs 4 allow null'); nullable.checked = false; nullable.dispatch('change'); runtime.doc.getElementById('apply-definition').click(); await runtime.timers();
    assert.equal(lastGraph(runtime).tasks[1].inputs[3].nullable, false); assert.equal(lastGraph(runtime).connections.length, 1); assert.equal(runtime.doc.querySelectorAll('.edge.invalid').length, 1); assert.equal(runtime.doc.getElementById('generate').disabled, true);
    runtime.doc.getElementById('undo').click(); await runtime.timers(); assert.equal(runtime.doc.getElementById('generate').disabled, false);
  } finally {runtime.restore();}
});

test('a deferred validation updates diagnostics without erasing uncommitted path/type fields or focus', async () => {
  for (const selection of ['edge', 'field']) {
    let complete;
    const pending = new Promise(resolve => {complete = resolve;});
    const runtime = fixtureRuntime(html, async url => url.endsWith('/adapters') ? response({adapters: tools}) : url.endsWith('/types') ? response(types) : pending);
    try {
      createTrailApp(runtime.doc, runtime.browser); await runtime.settle(); addTools(runtime); openRoot(runtime);
      if (selection === 'edge') wire(runtime, [], 'whole');
      await runtime.timers();
      if (selection === 'field') runtime.doc.querySelector('.output-add-path').click();
      const path = labelled(runtime, 'Output path tokens'), type = labelled(runtime, 'Projected data type'), count = labelled(runtime, 'Projected count'), nullable = labelled(runtime, 'Allow null');
      path.value = '["provenance","rows",0,"payload"]'; path.dispatch('input'); chooseProjectionType(runtime, 'json'); count.value = 'many'; nullable.checked = true; path.focus();
      complete(response({valid: false, runnable: false, connections: selection === 'edge' ? [{index: 0, compatible: false, errors: [{code: 'type_mismatch', message: 'Provider validation changed'}]}] : [], errors: [], warnings: []}));
      await runtime.settle(); runtime.paint();
      assert.equal(labelled(runtime, 'Output path tokens'), path); assert.equal(path.value, '["provenance","rows",0,"payload"]');
      assert.equal(labelled(runtime, 'Projected data type'), type); assert.match(type.textContent, /JSON/); assert.equal(count.value, 'many'); assert.equal(nullable.checked, true); assert.equal(runtime.doc.activeElement, path);
      if (selection === 'edge') assert.match(runtime.doc.querySelector('.connection-feedback').textContent, /Incompatible types/);
      runtime.doc.querySelector('.apply-output-path').click(); const saved = await exportDraft(runtime);
      assert.deepEqual(saved.layout.outputPaths[0].path, ['provenance', 'rows', 0, 'payload']); assert.equal(saved.layout.outputPaths[0].projection.nullable, true); assert.equal(saved.layout.outputPaths[0].projection.type, 'json');
    } finally {runtime.restore();}
  }
});

test('array item selection has a bounded numeric index and preserves its parent path and inferred file type', async () => {
  const runtime = await boot();
  try {
    addTools(runtime); expand(runtime, ['artifacts', 'images']);
    labelled(runtime, 'Add a nested path under AstroPhot.fit.artifacts.images').click();
    const index = labelled(runtime, 'Item index'); assert.ok(index); assert.equal(index.value, '0');
    assert.equal(runtime.doc.querySelector('.item-index-parent').textContent, 'AstroPhot.fit.artifacts.images');
    assert.equal(runtime.doc.querySelector('.path-tokens-details').open, false);
    for (const invalid of ['-1', '0.5', '9007199254740992', '']) {
      index.value = invalid; index.dispatch('input'); runtime.doc.querySelector('.apply-output-path').click();
      assert.match(runtime.doc.querySelector('.path-editor-status').textContent, /integer|index/);
      assert.equal((await exportDraft(runtime)).layout.outputPaths.length, 0);
    }
    index.value = '2'; index.dispatch('input'); assert.deepEqual(JSON.parse(labelled(runtime, 'Output path tokens').value), ['artifacts', 'images', 2]);
    assert.match(runtime.doc.querySelector('.path-schema-hint').textContent, /FITS image/); assert.equal(labelled(runtime, 'Declare projected type').checked, false);
    // The advanced exact path can deliberately change the parent. Subsequent
    // index edits must retain that new parent rather than silently reverting.
    const exact = labelled(runtime, 'Output path tokens'); exact.value = '["artifacts","tables",1]'; exact.dispatch('input');
    assert.equal(index.value, '1'); assert.match(runtime.doc.querySelector('.item-index-parent').textContent, /\.tables$/);
    index.value = '3'; index.dispatch('input'); runtime.doc.querySelector('.apply-output-path').click(); runtime.paint();
    assert.ok(dot(runtime, ['artifacts', 'tables', 3])); assert.match(dot(runtime, ['artifacts', 'tables', 3]).title, /CSV catalogue/);
    wire(runtime, ['artifacts', 'tables', 3], 'catalogue'); await runtime.timers();
    assert.deepEqual(lastGraph(runtime).connections[0].from.path, ['artifacts', 'tables', 3]); assert.equal(runtime.doc.getElementById('generate').disabled, false);
  } finally {runtime.restore();}
});

test('keyboard branch expansion retains a navigable field focus after rebuilding the tree', async () => {
  const runtime = await boot();
  try {
    addTools(runtime); openRoot(runtime);
    assert.equal(runtime.doc.activeElement, runtime.doc.querySelector('.output-expand'));
    const target = labelled(runtime, 'Inspect AstroPhot.fit.target'); target.focus(); target.dispatch('keydown', {key: 'ArrowRight'});
    const expanded = labelled(runtime, 'Inspect AstroPhot.fit.target'); assert.notEqual(expanded, target); assert.equal(runtime.doc.activeElement, expanded);
    expanded.dispatch('keydown', {key: 'ArrowDown'}); assert.equal(runtime.doc.activeElement, labelled(runtime, 'Inspect AstroPhot.fit.target.id'));
    runtime.doc.activeElement.dispatch('keydown', {key: 'ArrowUp'}); assert.equal(runtime.doc.activeElement, expanded);
    expanded.dispatch('keydown', {key: 'ArrowLeft'});
    assert.equal(runtime.doc.activeElement, labelled(runtime, 'Inspect AstroPhot.fit.target')); assert.equal(labelled(runtime, 'Inspect AstroPhot.fit.target.id'), undefined);
    const toggle = runtime.doc.querySelectorAll('[data-output-branch]').find(node => node.dataset.outputBranch === outputKey(from(['target'])));
    toggle.focus(); toggle.dispatch('keydown', {key: 'ArrowRight'}); assert.equal(runtime.doc.activeElement, labelled(runtime, 'Inspect AstroPhot.fit.target'));
  } finally {runtime.restore();}
});


test('port labels expand input and output structure inside the node, one level at a time', async () => {
  const nested = {type: 'object', properties: {
    observation: {type: 'object', properties: {
      rows: {type: 'array', prefixItems: [{type: 'string'}], items: {type: 'object', properties: {flux: {type: 'number', units: 'Jy'}}}},
    }},
    count: {type: 'integer'},
  }};
  const runtime = await boot([tools[0], {...tools[1], inputs: [...tools[1].inputs, port('config', 'object', {nestedSchema: nested})], outputs: [port('config', 'object', {nestedSchema: nested})]}]);
  try {
    addTools(runtime);
    const node = runtime.doc.querySelectorAll('.graph-node').find(node => node.dataset.taskId === 'Consumer');
    assert.equal(node.querySelector('.node-field-explorer'), null);
    labelled(runtime, 'Explore fields of input Consumer.config').querySelector('.port-name').parentElement.parentElement.click();
    const current = () => runtime.doc.querySelectorAll('.graph-node').find(node => node.dataset.taskId === 'Consumer');
    const inputPanel = () => current().querySelector('.input-tree');
    assert.equal(inputPanel().parentElement.querySelector('.port-name').textContent, 'config');
    assert.equal(inputPanel().parentElement.parentElement, current().querySelector('.port-column.inputs'));
    assert.equal(current().querySelector('.node-field-explorer'), null);
    const names = () => inputPanel().querySelectorAll('.nested-output-label').map(el => el.textContent);
    assert.deepEqual(names(), ['observation', 'count']);
    labelled(runtime, 'Inspect input Consumer.config.observation').click();
    assert.deepEqual(names(), ['observation', 'rows', 'count']);
    labelled(runtime, 'Inspect input Consumer.config.observation.rows').click();
    assert.deepEqual(names(), ['observation', 'rows', '[0]', 'Array item', 'count']);
    labelled(runtime, 'Inspect input Consumer.config.observation.rows[item]').click();
    assert.deepEqual(names(), ['observation', 'rows', '[0]', 'Array item', 'flux', 'count']);
    assert.match(labelled(runtime, 'Inspect input Consumer.config.observation.rows[item].flux').closest('.output-tree-row').textContent, /Jy/);
    assert.ok(inputPanel().querySelectorAll('.port-dot').length > 0, 'declared input fields are connectable');
    labelled(runtime, 'Explore fields of Consumer.config').click();
    assert.equal(current().querySelector('.output-tree').parentElement.parentElement, current().querySelector('.port-column.outputs'));
    assert.equal(current().querySelector('.output-tree').parentElement.querySelector('.port-name').textContent, 'config');
    assert.deepEqual(current().querySelector('.output-tree').querySelectorAll('.nested-output-label').map(el => el.textContent), ['observation', 'count']);
    assert.ok(current().querySelector('.node-ports .input-expand'));
    labelled(runtime, 'Explore fields of input Consumer.config').click();
    assert.equal(current().querySelector('.input-tree'), null);
    assert.ok(current().querySelector('.output-tree'));
    assert.equal((await exportDraft(runtime)).pipeline.connections.length, 0);
  } finally {runtime.restore();}
});

test('generic array item schema is not wired as a real output index', async () => {
  const nestedSchema = {type: 'array', items: {type: 'object', properties: {flux: {type: 'number'}}}};
  const runtime = await boot([{...tools[0], outputs: [{...ports.fit, type: 'array', nestedSchema}]}, tools[1]]);
  try {
    addTools(runtime); openRoot(runtime);
    assert.equal(dot(runtime, [0]), undefined);
    labelled(runtime, 'Inspect AstroPhot.fit[item]').click();
    assert.ok(labelled(runtime, 'Inspect AstroPhot.fit[item].flux'));
    assert.equal(dot(runtime, [0, 'flux']), undefined);
    assert.ok(runtime.doc.querySelector('.field-add'));
    addPath(runtime, [0, 'flux']);
    assert.ok(dot(runtime, [0, 'flux']));
    wire(runtime, [0, 'flux'], 'value');
    assert.deepEqual((await exportDraft(runtime)).pipeline.connections[0].from.path, [0, 'flux']);
  } finally {runtime.restore();}
});



test('partially wired inputs keep compatible editable wires and block Run only for provably missing fields', () => {
  const {schema, cases} = fixture('trail-destination-assembly.json');
  for (const entry of cases) {
    const producer = {id: 'producer', adapter: 'test.producer.v1', inputs: [], outputs: [
      {name: 'count', type: 'integer'}, {name: 'rows', type: 'array', nestedSchema: schema.properties.rows},
      {name: 'record', type: 'object', nestedSchema: schema},
    ]};
    const settings = {name: 'settings', type: 'object', nestedSchema: schema};
    if (Object.hasOwn(entry, 'defaultValue')) settings.defaultValue = entry.defaultValue;
    const consumer = {id: 'consumer', adapter: 'test.consumer.v1', inputs: [settings], outputs: [{name: 'summary', type: 'object'}]};
    let graph = {...emptyGraph(), tasks: [producer, consumer]};
    for (const path of entry.paths) {
      const output = path.length > 1 || path[0] === 'gain' ? 'count' : path.length ? 'rows' : 'record';
      graph = connect(graph, {task: 'producer', output}, {task: 'consumer', input: 'settings', path});
    }
    const result = localValidation(graph, []);
    assert.equal(result.valid, true, entry.name);
    assert.ok(result.connections.every(edge => edge.compatible), entry.name);
    assert.equal(result.runnable, !entry.issue, entry.name);
    assert.deepEqual(result.errors.map(item => [item.code, item.path]), entry.issue ? [entry.issue] : [], entry.name);
    assert.deepEqual(importDraft(graphRequest(graph)).graph.connections, graph.connections, entry.name);
  }
});

test('a nested input can start a drag to an incompatible nested output and the saved draft retains both exact endpoints', async () => {
  const config = port('config', 'object', {nestedSchema: {type: 'object', properties: {coords: {type: 'object', properties: {active: {type: 'boolean'}}, required: ['active']}}, required: ['coords']}});
  const runtime = await boot([tools[0], {...tools[1], inputs: [config]}]);
  try {
    addTools(runtime); openRoot(runtime);
    labelled(runtime, 'Inspect AstroPhot.fit.target').click();
    labelled(runtime, 'Explore fields of input Consumer.config').click();
    labelled(runtime, 'Inspect input Consumer.config.coords').click();
    const input = runtime.doc.querySelectorAll('.port-dot.input').find(el => el.dataset.path === '["coords","active"]');
    const out = dot(runtime, ['target','ra']);
    assert.ok(input && out);
    input.dispatch('pointerdown', {clientX: 620, clientY: 140});
    runtime.doc.dispatch('pointermove', {clientX: 260, clientY: 180});
    runtime.doc.pointTarget = out;
    runtime.doc.dispatch('pointerup', {clientX: 260, clientY: 180});
    await runtime.settle(); runtime.paint();
    const saved = (await exportDraft(runtime)).pipeline;
    assert.deepEqual(saved.connections, [{from: from(['target','ra']), to: {task: 'Consumer', input: 'config', path: ['coords','active']}}]);
    assert.equal(localValidation(saved, types.baseTypes).valid, false);
    assert.ok(runtime.doc.querySelector('.edge.invalid .connection-add'), 'draft conversion control remains available');
  } finally {runtime.restore();}
});

test('canvas background drag and focused keyboard pan without capturing touch or node movement', async () => {
  const runtime = await boot();
  try {
    addTools(runtime);
    const viewport = runtime.doc.querySelector('#graph-viewport');
    viewport.scrollLeft = 100; viewport.scrollTop = 80;
    const start = (target, pointerType) => viewport.dispatch('pointerdown', {target, pointerType, pointerId: 3, clientX: 80, clientY: 80});
    const move = () => runtime.doc.dispatch('pointermove', {pointerId: 3, clientX: 48, clientY: 62});
    start(viewport, 'touch'); assert.equal(move().defaultPrevented, false);
    const heading = runtime.doc.querySelector('.node-heading');
    start(heading, 'mouse'); assert.equal(move().defaultPrevented, false);
    start(viewport, 'mouse');
    assert.equal(runtime.doc.dispatch('pointermove', {pointerId: 3, clientX: 81, clientY: 81}).defaultPrevented, false);
    assert.equal(move().defaultPrevented, true);
    assert.ok(viewport.classList.contains('panning'));
    assert.deepEqual([viewport.scrollLeft, viewport.scrollTop], [132, 98]);
    runtime.doc.dispatch('pointerup', {pointerId: 3});
    assert.ok(!viewport.classList.contains('panning'));
    assert.equal(viewport.dispatch('keydown', {target: heading, key: 'ArrowLeft'}).defaultPrevented, false);
    assert.equal(viewport.dispatch('keydown', {key: 'ArrowLeft'}).defaultPrevented, true);
    assert.equal(viewport.scrollLeft, 94);
  } finally {runtime.restore();}
});

test('known output descriptions appear as plain text and clear on field change', async () => {
  const runtime=await boot();
  try {
    addTools(runtime);
    const saved=await exportDraft(runtime);
    const description='Chi squared per degree of freedom across all images. <b>Plain text.</b>';
    saved.pipeline.tasks[0].outputs[0].nestedSchema.properties.chi2_ndf.description=description;
    await importFile(runtime,saved);openRoot(runtime);
    labelled(runtime,'Inspect AstroPhot.fit.chi2_ndf').click();
    const note=runtime.doc.querySelector('.path-field-description');
    assert.equal(note.hidden,false);
    assert.equal(note.textContent,description);
    assert.equal(note.querySelector('b'),null);
    const tokens=labelled(runtime,'Output path tokens');
    tokens.value='["target"]'; tokens.dispatch('input');
    assert.equal(note.hidden,true);
    assert.equal(note.textContent,'');
    tokens.value='[invalid]';tokens.dispatch('input');
    assert.equal(note.hidden,true);
    assert.equal(runtime.calls.some(call=>call.url.endsWith('/jobs')&&call.method==='POST'),false);
  } finally {runtime.restore();}
});

test('the reopened inline converter identifies exact nested endpoints and only schema-declared units', async () => {
  const settings = port('settings', 'object', {nestedSchema: {type: 'object', properties: {
    pointing: {type: 'object', properties: {ra: {type: 'number', units: 'deg'}}},
    metrics: {type: 'object', properties: {chi2: {type: ['number', 'null']}}},
  }}});
  const adapters = [tools[0], {...tools[1], inputs: [settings]}];
  const inputHandle = (runtime, path) => runtime.doc.querySelectorAll('.port-dot.input')
    .find(node => node.dataset.port === 'settings' && node.dataset.path === JSON.stringify(path));
  const connectNested = (runtime, sourcePath, targetPath) => {
    const source = dot(runtime, sourcePath), target = inputHandle(runtime, targetPath);
    assert.ok(source && target, 'both genuine nested handles are mounted');
    source.dispatch('click', {detail: 0});
    target.dispatch('click', {detail: 0});
    runtime.paint();
  };
  const open = (runtime, index) => {
    runtime.doc.querySelector('[data-connection-index="' + index + '"]').click();
    const panel = runtime.doc.querySelector('.operations-prompt');
    assert.ok(panel, 'the existing inline operations editor opens from the wire');
    return panel;
  };
  const labels = panel => panel.querySelector('.conversion-types').querySelectorAll('span').map(node => node.textContent);
  const expected = ['AstroPhot.fit.target.ra · Number · deg', 'Consumer.settings.pointing.ra · Number · deg'];
  const findButton = (panel, name) => panel.querySelectorAll('button').find(node => node.textContent === name);

  let saved;
  const runtime = await boot(adapters);
  try {
    addTools(runtime);
    expand(runtime, ['target']);
    labelled(runtime, 'Explore fields of input Consumer.settings').click();
    labelled(runtime, 'Inspect input Consumer.settings.pointing').click();
    assert.match(dot(runtime, ['target', 'ra']).closest('.output-tree-row').textContent, /Number · deg/);
    assert.match(inputHandle(runtime, ['pointing', 'ra']).closest('.output-tree-row').textContent, /Number · deg/);
    connectNested(runtime, ['target', 'ra'], ['pointing', 'ra']);
    labelled(runtime, 'Inspect input Consumer.settings.metrics').click();
    connectNested(runtime, ['chi2_ndf'], ['metrics', 'chi2']);
    await runtime.timers();

    const panel = open(runtime, 0);
    assert.deepEqual(labels(panel), expected);
    findButton(panel, 'Add stage').click();
    const kind = labelled(runtime, 'Stage 1, operation 1 type');
    kind.value = 'offset'; kind.dispatch('change');
    const amount = labelled(runtime, 'Stage 1, operation 1 amount');
    amount.value = '0.5'; amount.dispatch('input');
    findButton(panel, 'Apply').click();
    saved = await exportDraft(runtime);
    assert.deepEqual(saved.pipeline.connections, [
      {from: from(['target', 'ra']), to: {task: 'Consumer', input: 'settings', path: ['pointing', 'ra']},
        conversion: {kind: 'operations', version: 1, execution: 'inline', stages: [[{op: 'offset', path: [], value: 0.5}]]}},
      {from: from(['chi2_ndf']), to: {task: 'Consumer', input: 'settings', path: ['metrics', 'chi2']}},
    ]);
    assert.deepEqual(saved.pipeline.tasks[0].outputs[0].nestedSchema, fitSchema);
    assert.deepEqual(saved.pipeline.tasks[1].inputs[0].nestedSchema, settings.nestedSchema);
  } finally {runtime.restore();}

  const reopened = await boot(adapters);
  try {
    await importFile(reopened, saved);
    await reopened.timers();
    assert.deepEqual((await exportDraft(reopened)).pipeline.connections, saved.pipeline.connections,
      reopened.doc.getElementById('app-status').textContent);
    assert.ok(dot(reopened, ['target', 'ra']), 'a fresh builder restores the nested output handle');
    assert.ok(inputHandle(reopened, ['pointing', 'ra']), 'a fresh builder restores the nested input handle');
    const converted = open(reopened, 0);
    assert.deepEqual(labels(converted), expected);
    const flow = converted.querySelector('.conversion-types');
    assert.equal(flow.getAttribute('role'), 'group');
    assert.equal(flow.getAttribute('aria-label'), expected.join(' to '));
    assert.equal(labelled(reopened, 'Stage 1, operation 1 amount').value, '0.5');
    labelled(reopened, 'Close operations').click();
    assert.deepEqual(labels(open(reopened, 1)), ['AstroPhot.fit.chi2_ndf · Number', 'Consumer.settings.metrics.chi2 · Number'],
      'the legacy metric has its name, but no fabricated unit');
    labelled(reopened, 'Close operations').click();
    assert.deepEqual(await exportDraft(reopened), saved, 'inspection never rewrites the draft or its conversion');

    const ambiguous = clone(saved);
    ambiguous.pipeline.tasks[0].outputs[0].nestedSchema.properties.target.properties.ra = {
      anyOf: [{type: 'number', units: 'deg'}, {type: 'number', units: 'rad'}],
    };
    await importFile(reopened, ambiguous);
    await reopened.timers();
    assert.deepEqual(labels(open(reopened, 0)), ['AstroPhot.fit.target.ra', 'Consumer.settings.pointing.ra · Number · deg'],
      'an unresolved source keeps its field identity, not either candidate unit');
    assert.deepEqual((await exportDraft(reopened)).pipeline.connections, saved.pipeline.connections);
    labelled(reopened, 'Close operations').click();

    const long = clone(saved), longKey = 'private_model_' + 'nested_region_'.repeat(8) + 'right_ascension';
    const properties = long.pipeline.tasks[0].outputs[0].nestedSchema.properties.target.properties;
    properties[longKey] = clone(properties.ra);
    long.pipeline.connections[0].from.path = ['target', longKey];
    await importFile(reopened, long);
    await reopened.timers();
    const longFlow = open(reopened, 0).querySelector('.conversion-types');
    const fullSource = outputLabel(long.pipeline.connections[0].from) + ' · Number · deg';
    assert.match(longFlow.children[0].textContent, /….*right_ascension · Number · deg$/);
    assert.ok(longFlow.children[0].textContent.length < fullSource.length);
    assert.equal(longFlow.children[0].title, fullSource);
    assert.equal(longFlow.getAttribute('aria-label'), fullSource + ' to ' + expected[1]);
    assert.ok(reopened.calls.every(call => !call.url.endsWith('/jobs') || call.method !== 'POST'));
  } finally {reopened.restore();}
});
