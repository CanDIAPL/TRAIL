import {clone, draftConfiguration, draftSamples, connect, edgeKey, inputLabel, outputKey, outputLabel, outputPath as validateOutputPath, outputReference, resolveOutput, resolveInput, emptyGraph, externalInput, graphArrayError, graphRequest, importDraft, inputValue, latestRequest, localValidation, removeTask, renameTask, taskFromTool, validateSlices} from "./graph-model.js";
import {createCanvas, shortError} from "./graph-canvas.js";
import {createPortEditor, typeLabel} from "./port-editor.js";
import {createRunMonitor} from "./run-monitor.js";
import {button, download, element, fixedPath, icon, pipelineSizeLabel, requestJson, runSubmissionError, stagingRolloutDraining} from "./ui.js";
import {createMotion} from "./motion.js";
import {arrayItemsError, sameJson} from "./value-schema.js";
import {nodeFileSchema, recognizedFileFormat} from "./scientific-contracts.js";
import {conversionExecution, conversionFields} from "./conversion-contract.js";
import {createScienceSettings, defaultScienceSettings, PREPARATION_ADAPTER, scienceAdapter, validateScienceSettings, validateOrchardCompanionWires} from "./science-settings.js";
import {ASTRO_CALIBRATION} from "./astro-calibration-edge.js";
import {createSourceManager, directOrchardTargetTables, directOrchardPlaneSources} from "./sources.js";
import {createSourcePalette, sourceKind, showWorkspaceConnection, SILKEN_WORKSPACE_REQUIRED} from "./source-palette.js";
import {createPipelineLibrary} from "./pipeline-library.js";
import {createOperationsEditor, keepOperationsInViewport} from "./operations-editor.js";
import {createStageRunHold} from "./stage-run-hold.js";

const JOB_ID = /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i;
const sameRunOrigin = (actual, expected) => actual && expected
  && ["id", "revision", "contentHash", "collection"].every(field => actual[field] === expected[field]);

export function acceptedSavedRunReceipt(result, request) {
  if (typeof result?.id !== "string" || !JOB_ID.test(result.id)) return false;
  const origin = request.pipelineLibrary;
  // Older custom builds did not have library provenance. A saved run must
  // match the exact server-authoritative revision and its first slice page.
  if (!origin) return true;
  const received = result.pipelineLibrary, count = request.slices.length;
  if (!sameRunOrigin(received, origin)
      || result.pipeline !== request.pipeline.id
      || !["queued", "running", "completed", "partial", "failed", "cancelled"].includes(result.status)
      || result.totalSlices !== count || result.sliceOffset !== 0
      || !Array.isArray(result.slices) || !result.slices.length || result.slices.length > count
      || !result.slices.every((slice, i) => slice?.id === "slice-" + String(i).padStart(5, "0"))) return false;
  return result.slices.length === count ? result.nextOffset === null : result.nextOffset === result.slices.length;
}

export function createTrailApp(doc = document, browser = window) {
  const $ = id => doc.getElementById(id);
  const el = (tag, className, text) => element(tag, className, text, doc);
  const btn = (label, symbol, className) => button(label, symbol, className, doc);
  const jobsPath = fixedPath(doc.body.dataset.jobsPath);
  const apiPath = fixedPath(doc.body.dataset.apiPath) || (jobsPath.endsWith("/jobs") ? jobsPath.slice(0, -5) : "");
  const sessionPath = fixedPath(doc.body.dataset.sessionPath);
  const stagingSession = sessionPath === "/api/pipeline-builder/session";
  const gateSignIn = $("gateway-sign-in");
  const outputPath = fixedPath(doc.body.dataset.outputPath);
  const state = {
    graph: emptyGraph(), positions: {}, outputPaths: [], configuration: {parameters: {}, inputs: {}}, samples: {}, samplePreview: null, selected: null, tools: [], adapters: [], types: [], baseTypes: [], view: "canvas",
    revision: 0, ownerEpoch: 0, account: "", authenticated: !sessionPath, validation: null, local: null, validating: false,
    compiling: false, definition: null, definitionId: "", definitionDirty: false, files: [], runAttempt: null, submitting: false,
  };
  const history = [], future = [], drafts = new Map(), scienceRunEditors = new Map();
  const validationRequest = latestRequest(), compilationRequest = latestRequest(), catalogueRequest = latestRequest();
  let sessionProbe = null, draftImportRequest = 0;
  let validationTimer, sessionBusy = false, moveSnapshot = null, statusOwner = null, conversionPrompt = null;
  const status = (message = "", error = false, owner = null) => {statusOwner = owner; $("app-status").textContent = message; $("app-status").className = "app-status" + (error ? " error" : "");};
  const inline = (id, message = "", error = false) => {$(id).textContent = message; $(id).className = "inline-status" + (error ? " error" : "");};
  for (const placeholder of doc.querySelectorAll("[data-icon]")) placeholder.replaceWith(icon(placeholder.dataset.icon, doc));
  const motion = createMotion(doc, browser);
  const draftUtilities = $("draft-utilities");
  if (draftUtilities) {
    const opener = draftUtilities.querySelector("summary");
    draftUtilities.addEventListener("click", event => {
      const command = event.target.closest?.("button");
      if (!command || command.disabled) return;
      draftUtilities.open = false;
      if (draftUtilities.contains(doc.activeElement)) opener.focus();
    });
    draftUtilities.addEventListener("keydown", event => {
      if (event.key !== "Escape" || !draftUtilities.open) return;
      draftUtilities.open = false; opener.focus(); event.preventDefault();
    });
    doc.addEventListener("click", event => {
      if (draftUtilities.open && !draftUtilities.contains(event.target)) draftUtilities.open = false;
    });
  }

  async function request(url, options) {
    const epoch = state.ownerEpoch;
    try {
      const response = await requestJson(url, options);
      if (epoch !== state.ownerEpoch) throw new DOMException("The account changed.", "AbortError");
      return response;
    } catch (error) {
      if (error.status === 401 && epoch === state.ownerEpoch && state.authenticated) resetAccount("");
      throw error;
    }
  }
  const displayType = port => typeLabel(port, state.types);
  const canvasNotice = el("p", "canvas-notice");
  canvasNotice.setAttribute("role", "status"); canvasNotice.setAttribute("aria-live", "polite");
  canvasNotice.hidden = true; $("graph-viewport").append(canvasNotice);
  const canvas = createCanvas({
    document: doc, viewport: $("graph-viewport"), stage: $("graph-stage"), nodes: $("graph-nodes"), edges: $("graph-edges"), empty: $("canvas-empty"),
    onSelect: select, onMove: move, onConnect: createConnection, onConversion: openConversionPrompt,
    onAdd: addTool, onAddSource: (key, position) => sourcePalette.add(key, position), onAddPath: (reference, adding) => select({...reference, addingPath: adding}), onDisconnect: key => commit({...state.graph, connections: state.graph.connections.filter(edge => edgeKey(edge) !== key)}),
    onNotice: message => {canvasNotice.textContent = message; canvasNotice.hidden = !message;}, typeLabel: displayType,
  });
  const portEditor = createPortEditor($("port-editors"), {document: doc, getTypes: () => state.types, onChange: definitionChanged});
  const monitor = createRunMonitor({document: doc, root: $("job-list"), status: $("status"), refresh: $("refresh"), jobsPath,
    request, isActive: () => state.view === "runs" && state.authenticated,
    onRender: motion.view,
    ...(stagingSession && apiPath === "/api/pipeline-builder" && jobsPath === apiPath + "/jobs"
      ? {onReviewSaved: (job, origin, base, current) => library.reviewJobRevision(job, origin, base, current)} : {}),
    ...(outputPath ? {onOutput: viewOutput} : {}),
  });
  const sources = createSourceManager({document: doc, basePath: outputPath, getState: () => state, onStatus: status,
    onBind: (id, binding, mode, suggestedPort) => {
      const graph = clone(state.graph), task = graph.tasks.find(item => item.id === id); if (!task || task.adapter !== "candiapl.source.v1") return;
      const samples = clone(state.samples), configuration = clone(state.configuration);
      if (mode === "sample") {if (binding) samples[id] = binding; else delete samples[id];}
      else {if (binding) configuration.parameters[id] = {sourceId: binding.sourceId}; else delete configuration.parameters[id];}
      if (suggestedPort) task.outputs[0] = {...clone(suggestedPort), name: "value", dataset: task.outputs[0].dataset || `${id}_value`, required: true, cardinality: "one"};
      commit(graph, {configuration, samples});
      for (const control of $("run-parameters").querySelectorAll("[data-run-source]")) control.textContent = configuration.parameters[control.dataset.runSource]?.sourceId ? "Data selected · change" : "Choose data";
    }, onPreview: preview => {state.samplePreview = preview; canvas.preview(preview); renderInspector();},
  });
  const sourcePalette = createSourcePalette({document: doc, root: $("source-palette"), load: sources.catalogue,
    workspacePath: outputPath === "/workspace" ? outputPath : "",
    onAdd: (item, workspaceId, position) => addSource(item, workspaceId, position)});
  function documentValue() {return {...graphRequest(state.graph), layout: {nodes: clone(state.positions), outputPaths: clone(state.outputPaths)}, configuration: clone(state.configuration), samples: clone(state.samples)};}
  function openDocument(value) {const imported = importDraft(value); drafts.clear(); commit(imported.graph, {positions: imported.positions, outputPaths: imported.outputPaths, configuration: imported.configuration || {parameters: {}, inputs: {}}, samples: imported.samples || {}}); switchView("canvas");}
  const library = createPipelineLibrary({document: doc, apiPath, request, getDocument: documentValue, onOpen: openDocument,
    onStatus: status, isAuthenticated: () => state.authenticated,
    onActiveChange: () => {if (!currentFileReview(savedFileReview)) clearRunFileNames();}});

  function snapshot() {return {graph: clone(state.graph), positions: clone(state.positions), outputPaths: clone(state.outputPaths), configuration: clone(state.configuration), samples: clone(state.samples)};}
  function remember(value = snapshot()) {history.push(value); if (history.length > 40) history.shift(); future.length = 0;}
  function clearGenerated() {
    state.files = [];
    $("generated-result").hidden = true; $("generated-empty").hidden = false;
    $("generated-code").textContent = ""; $("generated-hash").textContent = "";
  }
  function commit(next, {positions = state.positions, outputPaths = state.outputPaths, configuration = state.configuration, samples = state.samples, record = true} = {}) {
    const incomplete = graphArrayError(next); if (incomplete) throw new Error(incomplete);
    closeConversionPrompt(false);
    if (record) remember();
    const taskIds = new Set(next.tasks.map(task => task.id));
    const retained = Object.fromEntries(["parameters", "inputs"].map(kind => [kind, Object.fromEntries(Object.entries(configuration?.[kind] || {}).filter(([id]) => taskIds.has(id)).map(([id, value]) => [id, kind === "inputs" ? Object.fromEntries(Object.entries(value).filter(([name]) => next.tasks.find(task => task.id === id).inputs.some(port => port.name === name))) : value]))]));
    for (const task of next.tasks) if (!scienceAdapter(task) && !Object.hasOwn(retained.parameters, task.id)) retained.parameters[task.id] = {};
    state.configuration = draftConfiguration(next, retained);
    state.samples = draftSamples(next, Object.fromEntries(Object.entries(samples || {}).filter(([id]) => next.tasks.some(task => task.id === id && task.adapter === "candiapl.source.v1")))); state.samplePreview = null; canvas.preview(null);
    state.graph = next; state.positions = positions; state.outputPaths = outputPaths.filter(from => next.tasks.some(task => task.id === from.task && task.outputs.some(port => port.name === from.output))); state.revision++;
    clearRunFileNames();
    state.validation = null; state.compiling = false;
    validationRequest.invalidate(); compilationRequest.invalidate(); clearGenerated();
    state.runAttempt = null;
    for (const task of state.graph.tasks) if (!Object.hasOwn(state.positions, task.id)) state.positions[task.id] = {x: 48 + (state.graph.tasks.indexOf(task) % 3) * 310, y: 65 + Math.floor(state.graph.tasks.indexOf(task) / 3) * 220};
    if (state.selected?.task && !state.graph.tasks.some(task => task.id === state.selected.task)) state.selected = null;
    if (state.selected?.edge && !state.graph.connections.some(edge => edgeKey(edge) === state.selected.edge)) state.selected = null;
    state.local = localValidation(state.graph, state.baseTypes);
    $("pipeline-id").value = state.graph.id;
    canvas.render(state.graph, state.positions, state.local, state.outputPaths); canvas.select(state.selected);
    renderInspector(); renderWrapperOptions(); updateControls(); scheduleValidation();
  }
  function move(id, point, record) {
    if (!moveSnapshot) moveSnapshot = snapshot();
    const location = {x: Math.min(12000, point.x), y: Math.min(12000, point.y)};
    state.positions[id] = location; canvas.move(id, location);
    if (record) {remember(moveSnapshot); moveSnapshot = null; updateControls();}
  }
  function addTool(id, position) {
    const tool = state.tools.find(tool => tool.id === id);
    if (!tool) return;
    try {
      const task = taskFromTool(state.graph, {...tool, adapter: tool.adapter || (tool.runnable === false ? "unbound" : tool.id)}, state.adapters);
      const index = state.graph.tasks.length;
      const locations = {...state.positions, [task.id]: position || {x: 48 + (index % 3) * 310, y: 65 + Math.floor(index / 3) * 230}};
      commit({...state.graph, tasks: [...state.graph.tasks, task]}, {positions: locations}); select({task: task.id});
      status("");
    } catch (error) {status(error.message, true);}
  }
  function addSource(item = null, workspaceId = "", position) {
    try {
      const adapter = state.adapters.find(entry => entry.id === "candiapl.source.v1");
      if (!adapter) throw new Error("The data source service is not installed in this deployment.");
      const label = String(item?.label || "Source").slice(0, 120);
      const catalogTable = item && sourceKind(item) === "Catalog tables";
      const task = taskFromTool(state.graph, {...adapter, id: "source", name: label, label: undefined,
        adapter: adapter.id, runnable: true, inputs: [], description: item ? label : adapter.description,
        outputs: adapter.outputs.map(port => catalogTable ? {...port, type: "object", description: "Rows and columns from the selected table."} : port)}, state.adapters);
      const positions = position ? {...state.positions, [task.id]: position} : state.positions;
      commit({...state.graph, tasks: [...state.graph.tasks, task]}, {positions}); select({task: task.id});
      if (item) sources.openCatalogueItem(task, item, workspaceId);
      else sources.open(task);
    }
    catch (error) {status(error.message, true);}
  }
  function select(value) {if (conversionPrompt && value?.edge !== conversionPrompt.key) closeConversionPrompt(false); state.selected = value; canvas.select(value); renderInspector();}
  function edgeDiagnostics(index) {
    const local = state.local?.connections?.find(item => item.index === index);
    const result = currentValidation().connections?.find(item => item.index === index) || local;
    return result ? {...result, offer: result.offer || local?.offer} : null;
  }
  function createConnection(from, to, point) {
    try {
      const key = edgeKey({from, to});
      commit(connect(state.graph, from, to)); select({edge: key}); status("");
      const offer = edgeDiagnostics(state.graph.connections.findIndex(item => edgeKey(item) === key))?.offer;
      if (offer?.available && ["cast", "file-format"].includes(offer.descriptor?.kind)) openConversionPrompt(key, point);
    } catch (error) {status(error.message, true);}
  }
  function closeConversionPrompt(restoreFocus = true) {
    if (!conversionPrompt) return;
    const previous = conversionPrompt; conversionPrompt = null;
    previous.dispose?.();
    previous.element.remove();
    if (restoreFocus) previous.converter ? canvas.focusConnection(previous.key) : canvas.focusInput(previous.to);
  }
  function chooseConversion(key, converting, execution, hdf5Dataset = "") {
    const index = state.graph.connections.findIndex(edge => edgeKey(edge) === key), edge = state.graph.connections[index];
    if (!edge) {closeConversionPrompt(false); return;}
    const offer = edgeDiagnostics(index)?.offer;
    if (converting && !offer?.available) {closeConversionPrompt(); status("This connection no longer supports the offered conversion.", true); return;}
    const next = {...edge}; delete next.conversion; delete next.allowNumericMismatch;
    if (converting) {
      next.conversion = clone(offer.descriptor);
      if (execution && (execution !== conversionExecution(offer.descriptor) || edge.conversion?.execution || offer.descriptor.execution)) next.conversion.execution = execution;
      if (hdf5Dataset) next.conversion.hdf5Dataset = hdf5Dataset;
      conversionFields(next);
    } else if (offer?.numericOnly && !edge.to.path?.length) next.allowNumericMismatch = true;
    closeConversionPrompt(false);
    if (JSON.stringify(next) !== JSON.stringify(edge)) commit({...state.graph, connections: state.graph.connections.map((item, position) => position === index ? next : item)});
    select({edge: key});
    edge.conversion && converting ? canvas.focusConnection(key) : canvas.focusInput(edge.to);
    status(converting ? edge.conversion ? "Conversion updated." : "Converter added." : offer?.numericOnly && !edge.to.path?.length ? "Connection kept. Numeric values pass unchanged at your own risk." : "Connection kept without conversion; the declared types are incompatible.");
  }
  function removeConversion(key) {
    const edge = state.graph.connections.find(item => edgeKey(item) === key);
    if (!edge) {closeConversionPrompt(false); return;}
    const next = {...edge}; delete next.conversion; delete next.allowNumericMismatch;
    closeConversionPrompt(false);
    commit({...state.graph, connections: state.graph.connections.map(item => edgeKey(item) === key ? next : item)});
    canvas.focusInput(edge.to); status("Converter removed. Review the connection types.");
  }
  function conversionEndpointLabels(edge, offer, fallback) {
    const label = (endpoint, output, offered, otherwise) => {
      if (!endpoint.path?.length) return {text: offered || otherwise};
      const fullName = output ? outputLabel(endpoint) : inputLabel(endpoint), chars = [...fullName];
      const name = chars.length > 76 ? chars.slice(0, 27).join("") + "…" + chars.slice(-44).join("") : fullName;
      const task = state.graph.tasks.find(item => item.id === endpoint.task);
      const selected = output
        ? resolveOutput(task?.outputs.find(port => port.name === endpoint.output), endpoint)
        : resolveInput(task?.inputs.find(port => port.name === endpoint.input), endpoint);
      // An unresolved endpoint retains its path, never a parent or guessed unit.
      const port = selected.known ? selected.port : null;
      const type = port && (offered || displayType(port)), units = port?.units;
      const suffix = type ? " · " + type + (units && !type.split(" · ").includes(units) ? " · " + units : "") : "";
      return {text: name + suffix, full: fullName + suffix};
    };
    return {source: label(edge.from, true, offer?.sourceLabel, fallback.source),
      target: label(edge.to, false, offer?.targetLabel, fallback.target)};
  }
  function describeConversionEndpoints(flow, {source, target}) {
    if (!source.full && !target.full) return;
    if (source.full) flow.children[0].title = source.full;
    if (target.full) flow.children[2].title = target.full;
    flow.setAttribute("role", "group");
    flow.setAttribute("aria-label", (source.full || source.text) + " to " + (target.full || target.text));
  }
  function openConversionPrompt(key, point) {
    closeConversionPrompt(false);
    const index = state.graph.connections.findIndex(edge => edgeKey(edge) === key), edge = state.graph.connections[index], result = edgeDiagnostics(index), offer = result?.offer;
    if (!edge) return;
    if (edge.conversion?.kind === ASTRO_CALIBRATION) {
      openCalibrationPrompt(key, edge, point, offer?.available === true); return;
    }
    // A validated primitive suggestion is a quick path, not a separate tool or a restriction on the wire.
    const quickKind = edge.conversion?.kind || offer?.descriptor?.kind;
    if (!["cast", "file-format"].includes(quickKind)) {
      openOperationsPrompt(key, edge, offer, point); return;
    }
    const editing = !!edge.conversion, panel = el("section", "conversion-prompt");
    panel.setAttribute("role", "dialog"); panel.setAttribute("aria-modal", "false"); panel.setAttribute("aria-labelledby", "conversion-prompt-title"); panel.setAttribute("aria-describedby", "conversion-prompt-description");
    const heading = el("div", "conversion-prompt-heading"), title = el("h2", "", editing ? "Conversion" : "Add converter?"); title.id = "conversion-prompt-title";
    const close = btn("", "close", "icon-button ghost"); close.setAttribute("aria-label", "Dismiss conversion choice"); close.addEventListener("click", () => closeConversionPrompt());
    heading.append(title, close);
    const labels = conversionEndpointLabels(edge, offer, {source: "Output", target: "Input"});
    const types = el("div", "conversion-types"); types.append(el("span", "", labels.source.text), icon("arrow-right", doc), el("span", "", labels.target.text));
    describeConversionEndpoints(types, labels);
    const modeLabel = el("label", "conversion-execution", "Run"), mode = el("select");
    mode.setAttribute("aria-label", "Conversion execution"); mode.dataset.conversionExecution = "";
    for (const [value, label] of [["inline", "In wrapper"], ["per-slice", "Separate step per slice"]]) {const option = el("option", "", label); option.value = value; mode.append(option);}
    mode.value = conversionExecution(edge.conversion || offer?.descriptor); mode.disabled = !offer?.available; modeLabel.append(mode);
    const description = el("p", "conversion-mode-help"); description.id = "conversion-prompt-description";
    const describe = () => {description.textContent = mode.value === "per-slice" ? "A separate pipeline step for each slice, with its own progress and errors." : "Inside the receiving tool's wrapper, each time it runs.";};
    describe(); mode.addEventListener("change", describe);
    let datasetLabel = null, dataset = null;
    if (offer?.sourceFormat === "hdf5" && offer?.targetFormat === "fits") {
      datasetLabel = el("label", "conversion-dataset", "Dataset"); dataset = el("input");
      dataset.type = "text"; dataset.maxLength = 2048; dataset.spellcheck = false; dataset.placeholder = "Auto, or /path/to/data";
      dataset.setAttribute("aria-label", "HDF5 dataset (optional)"); dataset.title = "Leave blank for TRAIL's saved image layout, or a file with one numeric dataset.";
      dataset.value = edge.conversion?.hdf5Dataset || ""; dataset.dataset.conversionDataset = ""; datasetLabel.append(dataset);
    }
    const warnings = el("div", "conversion-prompt-warnings");
    for (const warning of offer?.warnings || []) warnings.append(el("p", "conversion-caution", warning.message));
    if (!offer?.available) warnings.append(el("p", "connection-error", "The connected types changed. Remove this converter and reconnect."));
    if (!editing) warnings.append(el("p", "conversion-alternative", offer?.numericOnly ? "Keep unchanged: yellow warning; original numeric values pass through." : "Keep unchanged: incompatible red connection."));
    const actions = el("div", "conversion-prompt-actions");
    const add = btn(editing ? "Apply" : "Add converter", editing ? null : "plus", "primary"); add.dataset.conversionAction = "add"; add.disabled = !offer?.available;
    const formError = el("p", "connection-error conversion-form-error"); formError.hidden = true; formError.setAttribute("role", "alert");
    add.addEventListener("click", () => {
      try {chooseConversion(key, true, mode.value, dataset?.value || "");}
      catch (error) {formError.textContent = error.message; formError.hidden = false; dataset?.focus({preventScroll: true});}
    }); actions.append(add);
    if (editing) {
      const remove = btn("Remove", "trash", "ghost"); remove.dataset.conversionAction = "remove";
      remove.addEventListener("click", () => removeConversion(key)); actions.append(remove);
    } else {
      const keep = btn("Keep unchanged", null, "ghost"); keep.dataset.conversionAction = "keep";
      keep.addEventListener("click", () => chooseConversion(key, false)); actions.append(keep);
    }
    panel.append(heading, types);
    if (datasetLabel) panel.append(datasetLabel);
    const stack = btn("Operation stack", "sliders", "ghost");
    stack.addEventListener("click", () => {closeConversionPrompt(false); openOperationsPrompt(key, edge, offer, point);});
    actions.append(stack);
    panel.append(modeLabel, description, warnings, formError, actions);
    panel.addEventListener("keydown", event => {if (event.key === "Escape") {event.preventDefault(); event.stopPropagation(); closeConversionPrompt();}});
    const anchor = point || canvas.connectionAnchor(edge.to) || {clientX: 220, clientY: 180};
    const width = Math.max(0, Math.min(312, browser.innerWidth - 24));
    panel.style.width = width + "px";
    panel.style.left = Math.max(12, Math.min(browser.innerWidth - width - 12, Number.isFinite(anchor.clientX) ? anchor.clientX + 12 : 220)) + "px";
    panel.style.top = Math.max(12, Math.min(browser.innerHeight - 280, Number.isFinite(anchor.clientY) ? anchor.clientY + 12 : 180)) + "px";
    panel.style.maxHeight = Math.max(80, browser.innerHeight - 24) + "px";
    conversionPrompt = {element: panel, key, to: edge.to, converter: editing};
    doc.body.append(panel);
    const height = panel.getBoundingClientRect().height;
    panel.style.top = Math.max(12, Math.min(browser.innerHeight - height - 12, Number.parseFloat(panel.style.top))) + "px";
    (editing ? mode.disabled ? close : mode : add).focus({preventScroll: true});
  }
  function openOperationsPrompt(key, edge, offer, point) {
    const labels = conversionEndpointLabels(edge, offer, {source: outputLabel(edge.from), target: inputLabel(edge.to)});
    const {panel, focus} = createOperationsEditor({document: doc, edge,
      labels: {source: labels.source.text, target: labels.target.text},
      onClose: () => closeConversionPrompt(),
      onRemove: () => removeConversion(key),
      onSave: conversion => {
        const current = state.graph.connections.find(item => edgeKey(item) === key);
        if (!current) throw Error("This connection was removed.");
        const next = {...current, conversion}; delete next.allowNumericMismatch;
        conversionFields(next);
        closeConversionPrompt(false);
        commit({...state.graph, connections: state.graph.connections.map(item => edgeKey(item) === key ? next : item)});
        select({edge: key}); canvas.focusConnection(key);
        status("Operations saved. TRAIL checks the resulting type before running.");
      },
    });
    describeConversionEndpoints(panel.querySelector(".conversion-types"), labels);
    const anchor = point || canvas.connectionAnchor(edge.to) || {clientX: 220, clientY: 180};
    doc.body.append(panel);
    const dispose = keepOperationsInViewport(panel, browser, anchor);
    conversionPrompt = {element: panel, key, to: edge.to, converter: true, dispose};
    focus();
  }
  function openCalibrationPrompt(key, edge, point, available) {
    const editing = edge.conversion?.kind === ASTRO_CALIBRATION, settings = edge.conversion?.settings || {};
    const panel = el("section", "conversion-prompt preparation-prompt");
    panel.setAttribute("role", "dialog"); panel.setAttribute("aria-modal", "false");
    panel.setAttribute("aria-labelledby", "preparation-prompt-title");
    const heading = el("div", "conversion-prompt-heading"), title = el("h2", "", "Legacy preparation"); title.id = "preparation-prompt-title";
    const close = btn("", "close", "icon-button ghost");
    close.setAttribute("aria-label", "Close legacy preparation"); close.addEventListener("click", () => closeConversionPrompt());
    heading.append(title, close);
    const number = (label, value, min, max) => {
      const wrap = el("label", "conversion-dataset", label), control = el("input");
      control.type = "number"; control.step = "any"; control.min = String(min); if (max) control.max = String(max);
      control.value = value === undefined ? "" : String(value); control.disabled = !available;
      wrap.append(control); return {wrap, control};
    };
    const psf = number("PSF FWHM (arcsec)", settings.psf_fwhm_arcsec, .01, 600);
    const noise = number("Noise sigma (optional)", settings.noise_sigma, 0);
    noise.control.placeholder = "Estimate from image";
    const confirm = el("label", "conversion-dataset"), acknowledgement = el("input");
    acknowledgement.type = "checkbox"; acknowledgement.style.flex = "none"; acknowledgement.style.width = "16px"; acknowledgement.style.height = "16px"; acknowledgement.checked = settings.acknowledged === true;
    acknowledgement.disabled = !available; confirm.append(acknowledgement, el("span", "", "Use estimated noise and a Gaussian PSF"));
    const error = el("p", "connection-error conversion-form-error"); error.hidden = available; error.setAttribute("role", "alert");
    if (!available) error.textContent = "This wire no longer matches the installed Cutout and AstroPhot ports.";
    const actions = el("div", "conversion-prompt-actions");
    const add = btn(editing ? "Apply" : "Add converter", editing ? null : "plus", "primary");
    add.dataset.conversionAction = "add"; add.disabled = !available;
    add.addEventListener("click", () => {
      try {
        const data = {mode: "estimated", acknowledged: acknowledgement.checked, psf_fwhm_arcsec: Number(psf.control.value)};
        if (noise.control.value.trim()) data.noise_sigma = Number(noise.control.value);
        const next = {...edge, conversion: {kind: ASTRO_CALIBRATION, version: 1, execution: "per-slice", settings: data}};
        conversionFields(next);
        let graph = {...state.graph, connections: state.graph.connections.map(item => edgeKey(item) === key ? next : item)};
        const modelBound = graph.connections.some(item => item.to.task === edge.to.task && item.to.input === "models")
          || graph.externalInputs.some(item => item.task === edge.to.task && item.input === "models");
        if (!modelBound) graph = externalInput(graph, edge.to.task, "models", true);
        closeConversionPrompt(false); commit(graph); select({edge: key}); canvas.focusConnection(key);
        status(modelBound ? "Calibration is on the wire. The current models input was preserved."
          : "Calibration is on the wire. Supply the models separately in Run inputs or connect their source.");
      } catch (err) {error.textContent = err.message; error.hidden = false;}
    });
    actions.append(add);
    if (editing) {
      const remove = btn("Remove", "trash", "ghost"); remove.dataset.conversionAction = "remove";
      remove.addEventListener("click", () => removeConversion(key)); actions.append(remove);
    }
    panel.append(heading, el("p", "", "Prepare science images, variance, mask, and PSF for each slice. Models are a separate input."),
      psf.wrap, noise.wrap, confirm, error, actions);
    panel.addEventListener("keydown", event => {if (event.key === "Escape") {event.preventDefault(); event.stopPropagation(); closeConversionPrompt();}});
    const anchor = point || canvas.connectionAnchor(edge.to) || {clientX: 220, clientY: 180}, width = Math.max(0, Math.min(340, browser.innerWidth - 24));
    panel.style.width = width + "px"; panel.style.left = Math.max(12, Math.min(browser.innerWidth - width - 12, anchor.clientX + 12)) + "px";
    panel.style.top = Math.max(12, Math.min(browser.innerHeight - 370, anchor.clientY + 12)) + "px";
    panel.style.maxHeight = Math.max(80, browser.innerHeight - 24) + "px";
    conversionPrompt = {element: panel, key, to: edge.to, converter: editing}; doc.body.append(panel);
    (available ? psf.control : close).focus({preventScroll: true});
  }
  function scienceConnectionOptions(task) {
    const inbound = state.graph.connections.filter(edge => edge.to.task === task.id);
    const table = inbound.find(edge => edge.to.input === "targetTable");
    const upstream = state.graph.tasks.find(source => source.id === table?.from.task);
    const declared = upstream?.outputs.find(port => port.name === table?.from.output);
    const projected = declared && table ? resolveOutput(declared, table.from)?.port : undefined;
    const columns = projected?.nestedSchema?.properties?.rows?.items?.properties;
    const tableColumns = columns && typeof columns === "object" && !Array.isArray(columns) ? Object.keys(columns) : [];
    return {connected: new Set(inbound.map(edge => edge.to.input)), tableColumns,
      wholeTableColumns: tableColumns.length && !table.from.path?.length ? columns : undefined};
  }
  function validateGraphScienceSettings(task, value) {
    const {connected, wholeTableColumns} = scienceConnectionOptions(task);
    return validateScienceSettings(task, value, connected, wholeTableColumns);
  }
  function scienceImageIds(task) {
    const upstream = state.graph.connections.find(edge => edge.to.task === task.id && edge.to.input === "cube" && !edge.to.path?.length);
    const source = state.graph.tasks.find(item => item.id === upstream?.from.task);
    const images = state.configuration.parameters[source?.id]?.cutout?.images;
    return images?.map(image => image.id).filter(Boolean) || Object.keys(state.configuration.parameters[task.id]?.calibration?.per_image || {});
  }
  function renameConfiguration(previous, next) {
    const configuration = clone(state.configuration);
    for (const kind of ["parameters", "inputs"]) if (Object.hasOwn(configuration[kind], previous)) {configuration[kind][next] = configuration[kind][previous]; if (next !== previous) delete configuration[kind][previous];}
    return configuration;
  }
  doc.addEventListener("pointerdown", event => {if (conversionPrompt && !conversionPrompt.element.contains(event.target)) closeConversionPrompt(false);});
  function currentValidation() {return state.validation || state.local || localValidation(state.graph, state.baseTypes);}
  function scienceConfigurationError() {
    for (const task of state.graph.tasks.filter(scienceAdapter)) {
      try {
        const settings = validateGraphScienceSettings(task, state.configuration.parameters[task.id] || {});
        if (task.adapter === "candiapl.astrophot.prepare.v1" && settings.calibration.mode === "provided") {
          const expected = scienceImageIds(task), present = Object.keys(settings.calibration.per_image);
          if (expected.length && (expected.length !== present.length || expected.some(id => !present.includes(id)))) throw new Error("Provide calibration for each currently connected science image.");
        }
      } catch (error) {return task.id + ": " + error.message;}
    }
    return "";
  }
  function updateControls() {
    const validation = currentValidation(), settingsError = scienceConfigurationError();
    const needsRunData = state.graph.tasks.some(task => task.adapter === "candiapl.source.v1" && !/^source-[a-f0-9]{24}$/.test(state.configuration.parameters[task.id]?.sourceId || ""));
    const badEdges = validation.connections?.filter(edge => edge.status === "incompatible" || !edge.status && !edge.compatible).length || 0;
    const decisions = validation.connections?.filter(edge => edge.status === "warning" && !edge.compatible).length || 0;
    const warnings = validation.connections?.filter(edge => edge.status === "warning" && edge.compatible).length || 0;
    const assemblyProblem = [...(state.local?.errors || []), ...(validation.errors || [])]
      .find(error => ["missing_required_field", "missing_array_index"].includes(error.code));
    const label = $("graph-status");
    label.className = "graph-status";
    if (!state.graph.tasks.length) label.textContent = "Empty canvas";
    else if (badEdges) {label.textContent = `${badEdges} incompatible ${badEdges === 1 ? "link" : "links"}`; label.classList.add("invalid");}
    else if (decisions) {label.textContent = `${decisions} numeric ${decisions === 1 ? "decision" : "decisions"} needed`; label.classList.add("warning");}
    else if (assemblyProblem) {label.textContent = assemblyProblem.message; label.classList.add("invalid");}
    else if (state.validating) label.textContent = "Checking graph…";
    else if (state.validation?.valid && state.validation?.runnable && settingsError) {label.textContent = "Needs tool settings"; label.classList.add("warning");}
    else if (state.validation?.valid && state.validation?.runnable && needsRunData) {label.textContent = "Choose run data"; label.classList.add("warning");}
    else if (state.validation?.valid && state.validation?.runnable) {label.textContent = warnings ? `Ready · ${warnings} numeric ${warnings === 1 ? "warning" : "warnings"}` : "Ready to run"; label.classList.add(warnings ? "warning" : "valid");}
    else if (state.validation?.valid) {label.textContent = warnings ? `Valid draft · ${warnings} numeric ${warnings === 1 ? "warning" : "warnings"}` : "Valid draft · runtime unavailable"; label.classList.add(warnings ? "warning" : "valid");}
    else label.textContent = validation.errors?.[0]?.message || "Graph needs attention";
    label.title = [...(validation.errors || []), ...(validation.warnings || [])].map(error => error.message).concat(settingsError).filter(Boolean).join("\n");
    label.dataset.valid = String(!!state.validation?.valid); label.dataset.runnable = String(!!state.validation?.runnable && !assemblyProblem);
    const canGenerate = !!apiPath && state.authenticated && !!state.validation?.valid && !graphArrayError(state.graph) && !state.validating && !state.compiling;
    for (const id of ["generate", "generate-from-wrappers"]) $(id).disabled = !canGenerate;
    $("run-open").disabled = !canGenerate || !state.validation?.runnable || state.submitting || !!settingsError || !!assemblyProblem;
    $("undo").disabled = !history.length; $("redo").disabled = !future.length; $("arrange").disabled = !state.graph.tasks.length;
    $("generate-task").disabled = !state.definition || !!definitionError() || !apiPath || !state.authenticated || state.compiling;
    $("export-draft").disabled = !!graphArrayError(state.graph);
  }
  function scheduleValidation() {
    clearTimeout(validationTimer);
    state.validating = false;
    if (!apiPath || !state.authenticated || !state.graph.tasks.length) {updateControls(); return;}
    state.validating = true; updateControls();
    validationTimer = setTimeout(validate, 180);
  }
  async function validate() {
    const operation = validationRequest.begin(), revision = state.revision, owner = state.ownerEpoch;
    state.validating = true;
    try {
      const result = await request(apiPath + "/validate-pipeline", {method: "POST", body: graphRequest(state.graph), signal: operation.signal});
      if (!operation.current() || revision !== state.revision || owner !== state.ownerEpoch) return;
      if (typeof result.valid !== "boolean" || !Array.isArray(result.connections)) throw new Error("TRAIL returned an incomplete graph check.");
      state.validation = result; canvas.validate(result); refreshInspectorValidation();
    } catch (error) {
      if (operation.current() && error.name !== "AbortError") {state.validation = null; status(error.message, true);}
    } finally {if (operation.current() && owner === state.ownerEpoch) {state.validating = false; updateControls();}}
  }

  function renderPalette() {
    const term = $("tool-search").value.trim().toLowerCase();
    const hidden = new Set(["candiapl.source.v1", PREPARATION_ADAPTER]);
    const tools = state.tools.filter(tool => !hidden.has(tool.id) && !hidden.has(tool.adapter));
    const matches = tools.filter(tool => [tool.label, tool.name, tool.id, tool.description].join(" ").toLowerCase().includes(term));
    $("tool-count").textContent = String(tools.length);
    const cards = matches.map(tool => {
      const card = el("div", "palette-tool"); card.draggable = true; card.dataset.toolId = tool.id; card.title = tool.description || tool.label || tool.id;
      const mark = el("span", "tool-icon"); mark.append(icon("box", doc));
      const info = el("div"); info.append(el("div", "tool-label", tool.label || tool.name || tool.id), el("div", "tool-ports", `${tool.inputs?.length || 0} in · ${tool.outputs?.length || 0} out${tool.runnable === false ? " · draft" : ""}`));
      const add = btn("", "plus", "icon-button"); add.setAttribute("aria-label", `Add ${tool.label || tool.name || tool.id}`); add.title = "Add to canvas"; add.addEventListener("click", () => addTool(tool.id));
      card.append(mark, info, add);
      card.addEventListener("dragstart", event => {event.dataTransfer.setData("application/x-trail-tool", tool.id); event.dataTransfer.effectAllowed = "copy"; card.classList.add("dragging");});
      card.addEventListener("dragend", () => card.classList.remove("dragging"));
      return card;
    });
    $("tool-list").replaceChildren(...cards);
    if (!cards.length) $("tool-list").append(el("p", "empty-inline", term ? "No matching tools." : "No tools are available from this gateway."));
  }
  const selectGraphItem = value => select(value);
  function bindingSelect(task, port) {
    const selectConnection = value => selectGraphItem(value);
    const label = el("label", "inspector-input");
    const heading = el("span", "binding-label"); heading.append(el("span", "inspector-port-name", port.name), el("small", "", displayType(port))); label.append(heading);
    const partial = state.graph.connections.filter(edge => edge.to.task === task.id && edge.to.input === port.name && edge.to.path?.length);
    if (partial.length) {
      const section = el("div", "partial-input-summary");
      section.append(heading, el("p", "muted", "Connected fields"));
      const actions = el("div", "inspector-field-links");
      for (const edge of partial) {
        const control = btn(inputLabel(edge.to), "link", "ghost");
        control.title = outputLabel(edge.from) + " → " + inputLabel(edge.to);
        control.addEventListener("click", () => selectConnection({edge: edgeKey(edge)})); actions.append(control);
      }
      section.append(actions);
      return section;
    }
    const select = el("select", "binding-select"); select.setAttribute("aria-label", `${task.id}.${port.name} source`);
    const options = [["", "Unconnected"], ["external", "Supply at run time"]], choices = new Map();
    for (const source of state.graph.tasks) for (const output of source.outputs) {const from = {task: source.id, output: output.name}; choices.set(outputKey(from), from);}
    for (const from of [...state.outputPaths, ...state.graph.connections.map(edge => edge.from)]) choices.set(outputKey(from), from);
    for (const [value, from] of choices) options.push([value, outputLabel(from)]);
    for (const [value, text] of options) {const option = el("option", "", text); option.value = value; select.append(option);}
    const binding = state.graph.connections.find(edge => edge.to.task === task.id && edge.to.input === port.name);
    select.value = binding ? outputKey(binding.from) : state.graph.externalInputs.some(input => input.task === task.id && input.input === port.name) ? "external" : "";
    select.addEventListener("change", () => {
      if (select.value === "external") commit(externalInput(state.graph, task.id, port.name, true));
      else if (select.value) {const from = choices.get(select.value); if (from) createConnection(from, {task: task.id, input: port.name});}
      else commit({...externalInput(state.graph, task.id, port.name, false), connections: state.graph.connections.filter(edge => edge.to.task !== task.id || edge.to.input !== port.name)});
    });
    label.append(select); return label;
  }
  function pathEditor(reference, {adding = false, edgeIndex = null} = {}) {
    const root = el("div", "output-path-editor"), source = state.graph.tasks.find(task => task.id === reference.task)?.outputs.find(port => port.name === reference.output);
    const selected = resolveOutput(source, reference), initial = outputReference(reference);
    const field = (text, input) => {const label = el("label", "", text); label.append(input); return label;};
    const path = el("textarea", "output-path-tokens"); path.rows = 2; path.spellcheck = false; path.maxLength = 65536; path.value = JSON.stringify(reference.path || []); path.setAttribute("aria-label", "Output path tokens");
    let indexInput, indexParent, parentPath, apply, status;
    if (reference.path?.length && typeof reference.path.at(-1) === "number") {
      parentPath = reference.path.slice(0, -1); indexParent = el("p", "item-index-parent", outputLabel({...reference, path: parentPath}));
      indexInput = el("input", "output-item-index"); indexInput.type = "number"; indexInput.min = "0"; indexInput.max = String(Number.MAX_SAFE_INTEGER); indexInput.step = "1"; indexInput.value = String(reference.path.at(-1)); indexInput.setAttribute("aria-label", "Item index");
      const exact = el("details", "path-tokens-details"); exact.append(el("summary", "", "Exact path (JSON)"), field("Field path", path));
      root.append(indexParent, field("Item index · first item is 0", indexInput), exact);
      indexInput.addEventListener("input", () => {const value = indexInput.value.trim() ? Number(indexInput.value) : null; path.value = JSON.stringify([...parentPath, value]); updateHint(true, false);});
    } else root.append(field("Field path", path));
    const guide = el("details", "path-syntax"), guideTitle = el("summary");
    guideTitle.append(icon("code", doc), el("span", "", "Path syntax"));
    guide.append(guideTitle, el("p", "path-help", 'Text selects an object key; numbers select array items, starting at 0. Example: ["items", 0, "flux"]. [] selects the whole output. The selected path must exist; Allow null accepts a present null value.'));
    root.append(guide);
    const hint = el("p", "path-schema-hint");
    const description = el("p", "muted path-field-description"); description.hidden = true;
    const declare = el("input"); declare.type = "checkbox"; declare.checked = !!reference.projection || !selected.known; declare.setAttribute("aria-label", "Declare projected type");
    const check = el("label", "check-label"); check.append(declare, el("span", "", "Declare type for an unknown path")); root.append(hint, description, check);
    const declaration = el("div", "path-declaration"), controls = {};
    const current = reference.projection || selected.port || {};
    const saved = initial.projection;
    const savedLayout = saved?.fileSchema ?? nodeFileSchema(saved?.nestedSchema);
    const samePath = tokens => sameJson(tokens, initial.path || []);
    let declarationType = Object.fromEntries(["type", "semanticType", "mediaType", "nestedSchema"].filter(key => current[key] !== undefined).map(key => [key, clone(current[key])]));
    const type = portEditor.createTypePicker(declarationType, next => {declarationType = next; schema.value = next.nestedSchema ? JSON.stringify(next.nestedSchema) : ""; for (const key of ["semanticType", "mediaType"]) controls[key].value = next[key] || ""; updateHint();}, "Projected data type");
    declaration.append(field("Data type", type));
    const options = el("details", "path-options"); options.append(el("summary", "", "Field options"));
    const count = el("select"); count.setAttribute("aria-label", "Projected count");
    for (const [value, label] of [["one", "One"], ["optional", "Optional"], ["many", "Many"], ["unknown", "Unspecified"]]) {const option = el("option", "", label); option.value = value; count.append(option);}
    count.value = current.cardinality || "one"; options.append(field("Count", count));
    for (const [key, label, initialValue] of [["required", "Required value", current.required !== false], ["nullable", "Allow null", current.nullable === true]]) {
      const input = el("input"); input.type = "checkbox"; input.checked = initialValue; input.setAttribute("aria-label", label); const wrapper = el("label", "check-label"); wrapper.append(input, el("span", "", label)); options.append(wrapper); controls[key] = input;
    }
    for (const [key, label] of [["units", "Units"], ["semanticType", "Data kind"], ["mediaType", "File format (MIME)"]]) {
      const input = el("input"); input.value = current[key] || ""; input.maxLength = key === "units" ? 64 : 128; input.setAttribute("aria-label", "Projected " + label); options.append(field(label, input)); controls[key] = input;
    }
    const schema = el("textarea"); schema.rows = 2; schema.spellcheck = false; schema.maxLength = 65536; schema.value = current.nestedSchema ? JSON.stringify(current.nestedSchema) : ""; schema.setAttribute("aria-label", "Projected nested schema"); options.append(field("Nested schema (JSON, optional)", schema));
    schema.addEventListener("input", () => {if (schema.value) declarationType.nestedSchema = schema.value; else delete declarationType.nestedSchema; type.refresh(declarationType); updateHint();});
    declaration.append(options); root.append(declaration);
    const layoutNote = el("p", "muted path-help"); layoutNote.hidden = true; root.append(layoutNote);
    const layoutKind = savedLayout?.format === "fits" ? "FITS" : "HDF5";
    function canKeepLayout(tokens) {
      if (!savedLayout || !declare.checked || declarationType.type !== "file") return false;
      for (const key of ["mediaType", "semanticType"]) {
        const value = controls[key].value;
        if (value !== (saved[key] ?? "") &&
            recognizedFileFormat({type:"file", [key]:value}) !== savedLayout.format) return false;
      }
      if (samePath(tokens)) return true;
      // Moving to another field never inherits an unverified file layout.
      // A known field can retain it only if that same layout is declared there.
      const next = resolveOutput(source, {task: reference.task, output: reference.output, path: tokens});
      return next.known && next.port?.type === "file" && sameJson(next.port.fileSchema, savedLayout);
    }
    function formProjection() {
      const next = {...clone(declarationType), cardinality: count.value, required: controls.required.checked, nullable: controls.nullable.checked};
      for (const key of ["units", "semanticType", "mediaType"]) {if (controls[key].value) next[key] = controls[key].value; else delete next[key];}
      if (schema.value.trim()) next.nestedSchema = JSON.parse(schema.value);
      else delete next.nestedSchema;
      return next;
    }
    const initialForm = saved && formProjection();
    function updateHint(pathChanged = false, synchronizeIndex = true) {
      try {
        const tokens = validateOutputPath(JSON.parse(path.value)), result = resolveOutput(source, {task: reference.task, output: reference.output, path: tokens});
        if (indexInput && synchronizeIndex) {
          const isIndex = typeof tokens.at(-1) === "number"; indexInput.disabled = !isIndex;
          if (isIndex) {parentPath = tokens.slice(0, -1); indexInput.value = String(tokens.at(-1));}
          indexParent.textContent = outputLabel({...reference, path: isIndex ? parentPath : tokens});
        }
        if (pathChanged && !reference.projection) declare.checked = !result.known;
        layoutNote.hidden = !savedLayout;
        if (savedLayout) layoutNote.textContent = canKeepLayout(tokens) ? "Keeps the saved " + layoutKind + " file structure."
          : "Applying this change will not carry over the saved " + layoutKind + " file structure.";
        const note = result.known && typeof result.schema?.description === "string" ? result.schema.description.trim() : "";
        description.textContent = note; description.hidden = !note;
        hint.textContent = result.known && result.port ? "Schema type: " + displayType(result.port) + (result.port.nullable ? " · nullable" : "") : result.errors[0]?.code === "projection_required" ? "This path needs an explicit type declaration." : result.errors[0]?.message || "This path needs an explicit type declaration.";
      }
      catch {
        hint.textContent = "Use a JSON array of exact keys and indexes.";
        description.textContent = ""; description.hidden = true; layoutNote.hidden = true;
      }
      declaration.hidden = !declare.checked;
      const incomplete = declare.checked ? arrayItemsError({...declarationType, nestedSchema: schema.value || undefined}) : "";
      if (apply) apply.disabled = !!incomplete;
      if (status) {status.textContent = incomplete; status.className = "inline-status path-editor-status" + (incomplete ? " error" : "");}
    }
    declare.addEventListener("change", () => updateHint()); path.addEventListener("input", () => updateHint(true));
    for (const key of ["mediaType", "semanticType"]) controls[key].addEventListener("input", () => updateHint());
    updateHint();
    status = el("p", "inline-status path-editor-status"); status.setAttribute("role", "status");
    apply = btn(adding ? "Add path" : "Apply path", "check", "apply-output-path"); updateHint();
    apply.addEventListener("click", () => {
      try {
        const next = {task: reference.task, output: reference.output, path: validateOutputPath(JSON.parse(path.value))};
        if (adding && !next.path.length) throw new Error("The whole output already has its own dot. Add at least one key or index.");
        if (declare.checked) {
          if (!declarationType.type) throw new Error("Choose the projected data type.");
          next.projection = formProjection();
          if (saved && samePath(next.path) && sameJson(next.projection, initialForm)) next.projection = clone(saved);
          else if (savedLayout) {
            const nested = next.projection.nestedSchema;
            if (canKeepLayout(next.path)) {
              // A deliberate advanced-schema edit can supply its own layout.
              const specified = nodeFileSchema(nested);
              if (saved.fileSchema && (specified === undefined || sameJson(specified, savedLayout)))
                next.projection.fileSchema = clone(saved.fileSchema);
            } else if (nested) {
              // Imported projections can repeat the saved layout in JSON.
              // Drop only copies of that stale layout, not new author input.
              if (sameJson(nested.fileSchema, savedLayout)) delete nested.fileSchema;
              const annotation = nested["x-trail"];
              if (annotation && sameJson(annotation.fileSchema, savedLayout)) delete annotation.fileSchema;
              // A format edit must not leave the old, inherited MIME or
              // semantic annotation contradicting the new declaration.
              const savedNested = saved.nestedSchema;
              for (const key of ["mediaType", "semanticType"]) {
                if (next.projection[key] === saved[key]) continue;
                if (typeof savedNested?.[key] === "string" && nested[key] === savedNested[key]) delete nested[key];
                const previous = savedNested?.["x-trail"]?.[key];
                if (annotation && typeof previous === "string" && annotation[key] === previous) delete annotation[key];
              }
              if (annotation && !Object.keys(annotation).length) delete nested["x-trail"];
            }
          }
        }
        const normalized = outputReference(next), key = outputKey(normalized), previousKey = outputKey(initial);
        if (!adding && sameJson(normalized, initial)) {
          status.textContent = "Field unchanged.";
          canvas.revealOutput(normalized);
          return;
        }
        const outputPaths = state.outputPaths.filter(from => outputKey(from) !== key && (adding || outputKey(from) !== previousKey));
        if (normalized.path?.length) outputPaths.push(normalized);
        if (outputPaths.length > 256) throw new Error("A draft supports up to 256 explored output paths.");
        const connections = state.graph.connections.map((edge, index) => edgeIndex !== null ? index === edgeIndex ? {...edge, from: normalized} : edge : !adding && outputKey(edge.from) === previousKey ? {...edge, from: normalized} : edge);
        state.selected = edgeIndex !== null ? {edge: edgeKey(connections[edgeIndex])} : {...normalized};
        commit({...state.graph, connections}, {outputPaths}); canvas.revealOutput(normalized);
      } catch (error) {status.textContent = error instanceof SyntaxError ? "Enter a JSON array of exact path keys or indexes, and valid JSON schema." : error.message; status.className = "inline-status error path-editor-status";}
    }); root.append(status, apply); return root;
  }

  function connectionFeedback(result) {
    const panel = el("div", "connection-feedback");
    panel.setAttribute("role", "status");
    const item = (className, symbol, message) => {
      const row = el("p", className);
      row.append(icon(symbol, doc), el("span", "", message)); panel.append(row);
    };
    if (result?.status === "warning") item("connection-warning", "activity", result.compatible ? "Numeric types differ · passed unchanged" : "Choose how to handle different numeric types.");
    else if (result?.compatible) item("connection-valid", "check", "Declared types compatible");
    for (const error of result?.errors || []) if (error.code !== "numeric_mismatch_ack_required") item("connection-error", "close", shortError(error));
    for (const warning of result?.warnings || []) if (warning.code !== "numeric_mismatch") item("connection-warning", "activity", warning.message);
    if (result?.status === "warning" && result.compatible) item("connection-warning", "activity", "Values pass unchanged at your own risk.");
    return panel;
  }
  function refreshInspectorValidation() {
    const inspector = $("inspector");
    // Only the diagnostics changed. Keep the user's uncommitted path/type
    // controls mounted, including focus, while this graph revision is checked.
    if (inspector.querySelector(".output-path-editor")) {
      if (state.selected?.edge) {
        const index = state.graph.connections.findIndex(edge => edgeKey(edge) === state.selected.edge);
        const result = edgeDiagnostics(index), edge = state.graph.connections[index];
        inspector.querySelector(".connection-feedback")?.replaceWith(connectionFeedback(result));
        if (edge) inspector.dataset.connectionKey = edgeKey(edge);
      }
      return;
    }
    renderInspector();
  }
  function inspectorHeading(symbol, title, description, action) {
    const heading = el("div", "panel-heading selection-heading"), mark = el("span", "selection-symbol"), labels = el("div", "selection-labels");
    mark.append(icon(symbol, doc)); labels.append(el("h2", "", title));
    if (description) labels.append(el("p", "", description));
    heading.append(mark, labels);
    if (action) heading.append(action);
    return heading;
  }
  function inspectorPorts(symbol, title, count) {
    const section = el("section", "inspector-port-section"), heading = el("h3", "port-heading");
    heading.append(icon(symbol, doc), el("span", "", title), el("span", "inspector-port-count", count));
    const rows = el("div", "inspector-port-list"); section.append(heading, rows);
    return {section, rows};
  }
  function renderInspector() {
    const root = $("inspector"); root.replaceChildren();
    if (state.selected?.edge) {
      const index = state.graph.connections.findIndex(edge => edgeKey(edge) === state.selected.edge), edge = state.graph.connections[index];
      if (!edge) return;
      root.append(inspectorHeading("link", "Connection", "Linked fields"));
      const details = el("dl", "connection-details");
      for (const [direction, symbol, label] of [["From", "output", outputLabel(edge.from)], ["To", "input", inputLabel(edge.to)]]) {
        const row = el("div", "connection-endpoint"), role = el("dt");
        role.append(icon(symbol, doc), el("span", "", direction)); row.append(role, el("dd", "", label)); details.append(row);
      }
      root.append(details);
      const result = edgeDiagnostics(index);
      root.append(connectionFeedback(result));
      if (edge.conversion || result?.offer?.available) root.append(el("p", "connection-guidance", "Select the wire or converter dot to edit its operations."));
      root.append(pathEditor(edge.from, {edgeIndex: index}));
      const actions = el("div", "inspector-actions"), disconnect = btn("Disconnect", "trash", "danger");
      disconnect.addEventListener("click", () => commit({...state.graph, connections: state.graph.connections.filter((edge, position) => position !== index)}));
      actions.append(disconnect); root.append(actions);
      return;
    }
    const task = state.graph.tasks.find(task => task.id === state.selected?.task);
    if (!task) {
      const empty = el("div", "inspector-empty");
      empty.append(icon("sliders", doc), el("h2", "", "Inspector"), el("p", "", "Select a tool or connection.")); root.append(empty); return;
    }
    if (state.selected.output) {
      root.append(inspectorHeading("output", state.selected.addingPath ? "Add output path" : "Output field", "Selected projection"));
      const reference = {task: task.id, output: state.selected.output, path: state.selected.path || []};
      if (state.selected.projection) reference.projection = state.selected.projection;
      root.append(el("p", "output-path-title", outputLabel(reference)), pathEditor(reference, {adding: !!state.selected.addingPath}));
      const back = btn("Tool details", "box", "ghost"); back.addEventListener("click", () => select({task: task.id})); root.append(back); return;
    }
    const remove = btn("", "trash", "icon-button ghost"); remove.setAttribute("aria-label", `Remove ${task.id}`); remove.title = "Remove tool";
    remove.addEventListener("click", () => {drafts.delete(task.id); commit(removeTask(state.graph, task.id));});
    root.append(inspectorHeading("box", task.id, "Selected tool", remove));
    const nameLabel = el("label", "inspector-name", "Tool name"), name = el("input"); name.value = task.id; name.maxLength = 64; name.spellcheck = false;
    name.addEventListener("change", () => {
      try {
        const next = renameTask(state.graph, task.id, name.value.trim()), positions = {...state.positions, [name.value.trim()]: state.positions[task.id]};
        delete positions[task.id]; state.selected = {task: name.value.trim()}; drafts.delete(task.id); const outputPaths = state.outputPaths.map(from => from.task === task.id ? {...from, task: name.value.trim()} : from); const samples = Object.fromEntries(Object.entries(state.samples).map(([id, sample]) => [id === task.id ? name.value.trim() : id, sample])); commit(next, {positions, outputPaths, samples, configuration: renameConfiguration(task.id, name.value.trim())}); status("");
      } catch (error) {name.value = task.id; status(error.message, true);}
    });
    nameLabel.append(name); root.append(nameLabel);
    if (task.adapter === "unbound") root.append(el("p", "inspector-adapter inspector-adapter-missing", "Runtime adapter not installed"));
    const about = el("details", "inspector-about"), aboutTitle = el("summary");
    aboutTitle.append(icon("code", doc), el("span", "", "Tool details")); about.append(aboutTitle);
    if (task.description) about.append(el("p", "inspector-description", task.description));
    if (task.adapter !== "unbound") about.append(el("p", "inspector-adapter", task.adapter));
    if (task.description || task.adapter !== "unbound") root.append(about);
    if (task.adapter === "candiapl.source.v1") {
      root.append(sources.inspector(task));
      if (state.samplePreview?.taskId === task.id) {
        const summary = el("div", "sample-summary"); summary.append(el("h3", "", "Sample path"), el("p", "muted", "Solid: inspected data. Dashed: declared downstream contracts. No tools were run."));
        if (state.samplePreview.issues.length) {const issues = el("ul", "source-issues"); for (const issue of state.samplePreview.issues) issues.append(el("li", "", issue.message || issue.code)); summary.append(issues);} root.append(summary);
      }
    }
    if (scienceAdapter(task)) {
      const editor = createScienceSettings({document: doc, task, value: state.configuration.parameters[task.id], imageIds: scienceImageIds(task), ...scienceConnectionOptions(task), onSave: value => {const configuration = clone(state.configuration); configuration.parameters[task.id] = value; commit(state.graph, {configuration}); status("Tool settings saved with this pipeline draft.");}});
      root.append(editor.element);
    }
    if (task.inputs.length) {
      const {section, rows} = inspectorPorts("input", "Inputs", task.inputs.length);
      for (const port of task.inputs) rows.append(bindingSelect(task, port));
      root.append(section);
    }
    if (task.outputs.length) {
      const {section, rows} = inspectorPorts("output", "Outputs", task.outputs.length);
      for (const port of task.outputs) {
        const row = el("div", "inspector-output"), info = el("div", "inspector-port-info");
        info.append(el("span", "inspector-port-name", port.name), el("small", "", displayType(port)));
        const explore = btn("Fields", "chevron", "ghost");
        explore.setAttribute("aria-label", `Explore fields of ${task.id}.${port.name}`);
        explore.addEventListener("click", () => canvas.revealOutput({task: task.id, output: port.name}));
        row.append(info, explore); rows.append(row);
      }
      root.append(section);
    }
    const issues = (currentValidation().errors || []).filter(issue => issue.task === task.id);
    if (issues.length) {const list = el("ul", "issue-list"); for (const issue of issues) list.append(el("li", "", issue.message)); root.append(list);}
    const actions = el("div", "inspector-actions"), wrap = btn("Edit wrapper", "code");
    wrap.addEventListener("click", () => openWrapper(task.id)); actions.append(wrap); root.append(actions);
  }

  function switchView(view) {
    if (!["canvas", "wrappers", "runs"].includes(view)) return;
    state.view = view;
    for (const name of ["canvas", "wrappers", "runs"]) {
      $("view-" + name).hidden = name !== view;
      $("tab-" + name).setAttribute("aria-selected", String(name === view)); $("tab-" + name).tabIndex = name === view ? 0 : -1;
    }
    if (view === "runs") monitor.update();
    if (view === "canvas") canvas.validate(currentValidation());
    if (view === "wrappers" && !state.definition && state.graph.tasks.length) loadDefinition(state.selected?.task || state.graph.tasks[0].id);
    motion.view($("view-" + view));
    // TRAIL features switch in place: no route, fragment or browser-history mutation.
  }
  function renderWrapperOptions() {
    const chosen = state.definitionId;
    $("wrapper-tool").replaceChildren(el("option", "", "Choose a canvas tool")); $("wrapper-tool").firstChild.value = "";
    for (const task of state.graph.tasks) {const option = el("option", "", task.id); option.value = task.id; $("wrapper-tool").append(option);}
    $("wrapper-tool").value = state.graph.tasks.some(task => task.id === chosen) ? chosen : "";
    if (!$("wrapper-tool").value) {state.definition = null; state.definitionId = ""; $("definition-form").hidden = true; $("definition-empty").hidden = false; $("apply-definition").disabled = true;}
  }
  function loadDefinition(id) {
    const task = state.graph.tasks.find(task => task.id === id);
    if (!task) return;
    state.definition = drafts.get(id) || clone(task); drafts.set(id, state.definition); state.definitionId = id;
    state.definitionDirty = JSON.stringify(task) !== JSON.stringify(state.definition);
    $("wrapper-tool").value = id; $("definition-form").hidden = false; $("definition-empty").hidden = true; $("apply-definition").disabled = false;
    $("definition-name").value = state.definition.id; $("definition-description").value = state.definition.description || "";
    $("definition-adapter").replaceChildren();
    for (const adapter of state.adapters.filter(adapter => !["astrophot.joint.v1", PREPARATION_ADAPTER].includes(adapter.id) || task.adapter === adapter.id)) {const option = el("option", "", adapter.label || adapter.id); option.value = adapter.id; $("definition-adapter").append(option);}
    if (!state.adapters.some(adapter => adapter.id === state.definition.adapter)) {const option = el("option", "", "No installed runtime binding"); option.value = state.definition.adapter; $("definition-adapter").append(option);}
    $("definition-adapter").value = state.definition.adapter;
    portEditor.render(state.definition); const error = definitionError(); $("apply-definition").disabled = !!error; inline("definition-status", error || (state.definitionDirty ? "Unapplied changes" : ""), !!error); updateControls();
  }
  function definitionError() {if (!state.definition) return ""; try {portEditor.validate(); return "";} catch (error) {return error.message;}}
  function definitionChanged() {state.definitionDirty = true; const error = definitionError(); $("apply-definition").disabled = !!error; inline("definition-status", error || "Unapplied changes", !!error); updateControls();}
  function openWrapper(id) {switchView("wrappers"); loadDefinition(id); $("definition-name").focus({preventScroll: true});}
  function applyDefinition() {
    if (!state.definition) return false;
    try {
      const task = clone(portEditor.validate()), previous = state.definitionId;
      const renamed = renameTask(state.graph, previous, task.id);
      const next = {...renamed, tasks: renamed.tasks.map(value => value.id === task.id ? task : value)};
      const positions = {...state.positions}; if (previous !== task.id) {positions[task.id] = positions[previous]; delete positions[previous];}
      drafts.delete(previous); drafts.delete(task.id); state.definitionId = task.id; state.selected = {task: task.id};
      const outputPaths = state.outputPaths.map(from => from.task === previous ? {...from, task: task.id} : from);
      commit(next, {positions, outputPaths, configuration: renameConfiguration(previous, task.id)}); loadDefinition(task.id); inline("definition-status", "Applied to canvas."); return true;
    } catch (error) {inline("definition-status", error.message, true); return false;}
  }
  function setGenerated(result) {
    state.files = [];
    if (typeof result.pipelineYaml === "string") state.files.push({name: "pipeline.yaml", content: result.pipelineYaml, type: "application/yaml"});
    state.files.push({name: "generated_tasks.py", content: result.source, type: "text/x-python"}, {name: "manifest.json", content: JSON.stringify(result.manifest, null, 2) + "\n", type: "application/json"});
    $("generated-file").replaceChildren(...state.files.map((file, index) => {const option = el("option", "", file.name); option.value = String(index); return option;}));
    $("generated-result").hidden = false; $("generated-empty").hidden = true; $("generated-hash").textContent = result.sha256 || "";
    showGeneratedFile(); switchView("wrappers");
  }
  function showGeneratedFile() {$("generated-code").textContent = state.files[Number($("generated-file").value) || 0]?.content || "";}
  async function generate(single = false) {
    if (state.compiling || !apiPath || !state.authenticated) return;
    const incomplete = graphArrayError(state.graph); if (incomplete) {status(incomplete, true); return;}
    if (single && !applyDefinition()) return;
    if (!single && (!state.validation?.valid || state.validating)) return;
    const operation = compilationRequest.begin(), revision = state.revision, owner = state.ownerEpoch;
    const body = single ? {schemaVersion: 1, task: clone(state.graph.tasks.find(task => task.id === state.definitionId))} : graphRequest(state.graph);
    state.compiling = true; updateControls();
    if (!await ensureSession() || !operation.current() || revision !== state.revision || owner !== state.ownerEpoch) {if (operation.current() && owner === state.ownerEpoch) {state.compiling = false; updateControls();} return;}
    status(single ? "Generating wrapper…" : "Generating pipeline…");
    try {
      const result = await request(apiPath + (single ? "/compile" : "/compile-pipeline"), {method: "POST", body, signal: operation.signal});
      if (!operation.current() || state.revision !== revision || owner !== state.ownerEpoch) return;
      if (typeof result.source !== "string" || !result.manifest) throw new Error("TRAIL did not return generated files.");
      setGenerated(result); status("");
    } catch (error) {if (operation.current() && error.name !== "AbortError") status(error.message, true);}
    finally {if (operation.current() && owner === state.ownerEpoch) {state.compiling = false; updateControls();}}
  }

  function runField(binding, port) {
    const label = el("label", "", `${binding.task}.${binding.input}`);
    label.append(el("small", "", displayType(port) + (port.units ? " · " + port.units : "")));
    let control;
    if (port.type === "boolean" && port.cardinality !== "many") {
      control = el("select");
      for (const [value, text] of [["", port.required === false || port.cardinality === "optional" ? "Not supplied" : "Choose a value"], ["true", "True"], ["false", "False"]]) {const option = el("option", "", text); option.value = value; control.append(option);}
    } else if (port.cardinality === "many" || ["object", "array", "table", "any", "json", "argv"].includes(port.type)) {control = el("textarea"); control.rows = 3; control.placeholder = port.type === "array" || port.type === "argv" || port.cardinality === "many" ? "[]" : "{}";}
    else {control = el("input"); control.type = ["integer", "number"].includes(port.type) ? "number" : "text"; control.step = port.type === "integer" ? "1" : "any";}
    control.dataset.task = binding.task; control.dataset.port = binding.input; control.maxLength = 65536; control.setAttribute("aria-label", `${binding.task}.${binding.input}`);
    const saved = state.configuration.inputs[binding.task]?.[binding.input] ?? port.defaultValue;
    if (saved !== undefined) control.value = typeof saved === "string" ? saved : JSON.stringify(saved);
    label.append(control); return label;
  }
  let runDialogTurn = 0, runDialogVersion = 0, runInputVersion = 0, runModelVersion = 0;
  let customRunChoice = null, customRunActions = null, savedFileReview = null;
  let unconfirmedSavedRun = null, suspendedRunDialog = null, runRecoveryActions = null, returnRunAction = null;
  let currentStageHold = null;
  function acceptStageHold(error, owner, turn) {
    if (!stageRunHold.show(error, {owner, turn})) return false;
    currentStageHold = error; // retain the verified response, never a new permission
    if (currentUnconfirmedRun()) showRunRecovery();
    return true;
  }
  let runAccessActions, checkRunAccess;
  function mountRunAccessActions() {
    if (runAccessActions) return;
    runAccessActions = el("div", "stage-run-hold-actions");
    checkRunAccess = btn("Check run access", "refresh", "secondary");
    const reviewInputs = btn("Review inputs", "sliders", "secondary");
    checkRunAccess.addEventListener("click", () => stageRunHold.check());
    reviewInputs.addEventListener("click", () => {
      if (stageRunHold.review()) {
        currentStageHold = null;
        $("run-submit").disabled = false;
        $("run-name").focus();
      }
    });
    runAccessActions.append(checkRunAccess, reviewInputs);
    $("run-status").parentElement.insertBefore(runAccessActions, $("run-summary").parentElement);
  }
  const stageRunHold = createStageRunHold({
    available: stagingSession && apiPath === "/api/pipeline-builder",
    active: context => context.owner === state.ownerEpoch && context.turn === runDialogTurn
      && state.authenticated && $("run-dialog").open,
    request: () => request(apiPath + "/run-access", {method: "GET"}),
    status: (text, error) => inline("run-status", currentUnconfirmedRun()
      ? text.replace("No job started, and checking did not grant access.", "This check did not grant access.") + " The earlier submission is still unconfirmed."
      : text, error),
    connect: visible => {
      if (visible) mountRunAccessActions();
      if (runAccessActions) {
        runAccessActions.hidden = !visible;
        checkRunAccess.disabled = false;
      }
    },
    inProgress: busy => {checkRunAccess.disabled = busy;},
  });
  $("run-dialog").addEventListener("close", () => {
    if ($("run-dialog").open) return;
    runDialogTurn++; stageRunHold.clear(); currentStageHold = null;
    runModelVersion++; clearCustomRunChoice();
    if (!suspendedRunDialog) {clearRunFileNames(); savedFileReview = null;}
  });
  function runSubmissionContext(record = library.active()) {
    return JSON.stringify([state.ownerEpoch, state.revision, runDialogVersion, runInputVersion, runModelVersion,
      record?.id, record?.revision, record?.contentHash, record?.collection]);
  }
  function clearCustomRunChoice() {
    customRunChoice = null;
    if (customRunActions) customRunActions.hidden = true;
  }
  function clearChangedRunChoice() {
    runInputVersion++;
    if (!customRunChoice) return;
    clearCustomRunChoice();
    inline("run-status", "Run inputs changed. Review them, then submit again.");
  }
  function offerCustomRun(saved, context, payload) {
    if (!customRunActions) {
      customRunActions = el("div", "run-access-actions custom-run-actions");
      const savedAction = btn("Open saved pipeline", "folder", "ghost");
      const customAction = btn("Run custom job", "play");
      savedAction.addEventListener("click", async () => {
        if (!customRunChoice || state.submitting || !$("run-dialog").open) return;
        const owner = state.ownerEpoch;
        clearCustomRunChoice(); $("run-dialog").close();
        try {if (await ensureSession() && owner === state.ownerEpoch) await library.open();}
        catch (error) {if (owner === state.ownerEpoch) status(error.message, true);}
      });
      customAction.addEventListener("click", event => {
        const choice = customRunChoice;
        if (choice) void submitRun(event, choice);
      });
      customRunActions.append(savedAction, customAction);
      const runStatus = $("run-status");
      runStatus.parentElement.insertBefore(customRunActions, $("run-summary").parentElement);
    }
    customRunChoice = {context, payload}; customRunActions.hidden = false;
    inline("run-status", `This run no longer matches saved revision ${saved.revision}. Open the saved pipeline or run these changes as a custom job.`);
    customRunActions.firstChild.focus({preventScroll: true});
  }
  function currentUnconfirmedRun(reference = library.active()) {
    return unconfirmedSavedRun?.owner === state.ownerEpoch && sameRunOrigin(unconfirmedSavedRun.origin, reference)
      ? unconfirmedSavedRun : null;
  }
  const runEditorSnapshot = () => JSON.stringify([state.graph, state.configuration, [...(savedFileReview?.changes || [])]]);

  function clearSuspendedRun() {
    suspendedRunDialog = null;
    if (returnRunAction) returnRunAction.hidden = true;
  }
  function showRunRecovery() {
    if (!runRecoveryActions) {
      runRecoveryActions = el("div", "run-access-actions");
      const view = btn("View Runs", "activity", "ghost");
      view.addEventListener("click", () => {
        const unresolved = currentUnconfirmedRun();
        if (!unresolved || state.submitting || !$("run-dialog").open) return;
        if (!returnRunAction) {
          returnRunAction = btn("Back to run settings", "undo", "ghost");
          returnRunAction.addEventListener("click", () => {
            if (!suspendedRunDialog || returnRunAction.hidden) return;
            if (!resumeRunDialog()) {
              switchView("canvas");
              status("The run settings changed. Open Run to review the current inputs.");
            }
          });
          $("job-list").parentElement.insertBefore(returnRunAction, $("job-list"));
        }
        suspendedRunDialog = {unresolved, dialog: runDialogVersion, snapshot: runEditorSnapshot(), view: state.view,
          heldError: stageRunHold.isHeld() ? currentStageHold : null};
        $("run-dialog").close();
        switchView("runs");
        returnRunAction.hidden = false;
        returnRunAction.focus({preventScroll: true});
      });
      runRecoveryActions.append(view);
      $("run-status").parentElement.insertBefore(runRecoveryActions, $("run-summary").parentElement);
    }
    runRecoveryActions.hidden = false;
  }
  function sayRunUnconfirmed() {
    showRunRecovery();
    inline("run-status", "Submission not confirmed. It may already be in Runs. Submit unchanged to retry the same request.", true);
  }
  function resumeRunDialog() {
    const saved = suspendedRunDialog;
    if (!saved) return false;
    clearSuspendedRun();
    if (state.submitting || runDialogVersion !== saved.dialog || saved.unresolved !== currentUnconfirmedRun()
        || runEditorSnapshot() !== saved.snapshot) return false;
    switchView(saved.view);
    // Give any delayed /run-access read a retired turn. Only a real earlier
    // held response on this unchanged saved owner/run may restore the hold.
    runDialogTurn++; stageRunHold.clear(); currentStageHold = null;
    $("run-dialog").showModal();
    if (saved.heldError && acceptStageHold(saved.heldError, state.ownerEpoch, runDialogTurn))
      $("run-submit").disabled = true;
    else { $("run-submit").disabled = false; sayRunUnconfirmed(); }
    $("run-name").focus({preventScroll: true});
    return true;
  }
  function rememberUnconfirmedRun(body, attempt, owner, visible) {
    if (owner !== state.ownerEpoch) return;
    unconfirmedSavedRun = {owner, origin: body.pipelineLibrary, attempt};
    if (visible && currentUnconfirmedRun()) sayRunUnconfirmed();
  }
  function savedRunFileReview() {
    const record = library.active();
    if (record?.collection !== "private" || record.owned !== true || !Array.isArray(record.inputs)) return null;
    const origin = library.origin(state.graph, [state.configuration]);
    if (!origin) return null;
    const inputs = new Map(), tasks = new Map(state.graph.tasks.map(task => [task.id, task]));
    for (const field of record.inputs) {
      const id = field.binding?.taskId, task = tasks.get(id);
      if (field.binding?.kind !== "source" || task?.adapter !== "candiapl.source.v1" || task.outputs[0]?.type !== "file") continue;
      if (inputs.has(id)) return null;
      const originalId = state.configuration.parameters[id]?.sourceId;
      const savedId = record.document?.configuration?.parameters?.[id]?.sourceId;
      inputs.set(id, {task, originalId, savedId,
        label: typeof field.label === "string" && field.label.trim() ? field.label.trim().slice(0, 120) : id.replaceAll("_", " ")});
    }
    // Several saved sources can share the same built-in adapter description.
    // For ambiguous labels, name the exact visible graph node in each control.
    const labelKey = label => label.replace(/\s+/g, " ").toLowerCase();
    const counts = new Map();
    for (const {label} of inputs.values()) {
      const key = labelKey(label);
      counts.set(key, (counts.get(key) || 0) + 1);
    }
    for (const [id, input] of inputs) {
      if (counts.get(labelKey(input.label)) > 1) input.label = id;
    }
    return inputs.size ? {origin, inputs, changes: new Map(), marks: new Map(), controls: new Map(), displayedScience: new Map(),
      owner: state.ownerEpoch, revision: state.revision, dialog: runDialogVersion} : null;
  }
  function currentFileReview(review) {
    const record = library.active();
    return review && review === savedFileReview && review.owner === state.ownerEpoch &&
      review.revision === state.revision && review.dialog === runDialogVersion &&
      record?.owned === true && sameRunOrigin(record, review.origin);
  }
  function currentRunSourceId(taskId) {
    return savedFileReview?.changes.get(taskId) ?? state.configuration.parameters[taskId]?.sourceId;
  }
  const savedFitsProblem = new Map([
    ["changed", "File changed. Select it again."],
    ["unmounted", "File is not mounted. Reopen SILKEN or choose another file."],
    ["missing", "File not found in the current workspace."],
    ["denied", "File is not accessible in the current workspace."],
    ["incompatible", "FITS metadata does not match this input."],
  ]);
  const runFileChoiceNote = "Selected for this run";
  function clearRunFileNames() {
    for (const {changed} of savedFileReview?.controls.values() || []) changed.textContent = runFileChoiceNote;
  }
  const declaredFits = port => port?.type === "file" &&
    (port.fileSchema?.format === "fits" || port.nestedSchema?.fileSchema?.format === "fits" ||
      /^(?:application\/(?:x-)?fits|image\/fits)$/i.test(port.mediaType || ""));
  function updateSavedFitsMark(review, taskId) {
    const mark = review.marks.get(taskId), control = review.controls.get(taskId)?.check;
    if (!control) return;
    const outcome = mark && mark.id === currentRunSourceId(taskId) ? mark.outcome : "";
    control.textContent = savedFitsProblem.get(outcome) ||
      (outcome === "observed" ? "FITS metadata checked." : outcome === "unknown" ? "Could not confirm metadata." : "");
    control.hidden = !control.textContent;
  }
  async function checkSavedRunFits(review, inputs, button, note) {
    const current = () => currentFileReview(review) && $("run-dialog").open &&
      $("run-mode").value === "single" && !state.submitting &&
      inputs.every(({taskId, id}) => currentRunSourceId(taskId) === id);
    if (button.disabled || !inputs.length || !current()) return;
    button.disabled = true; review.checking = true;
    note.textContent = "Checking selected FITS metadata.";
    try {
      if (!await ensureSession() || !current()) return;
      const result = await sources.checkSavedRunFits(inputs, current);
      if (!current()) return;
      for (const {taskId, id} of inputs) {
        const outcome = result.get(taskId), previous = review.marks.get(taskId);
        // A temporary failure doesn't clear a confirmed problem on the
        // very same selection. Only verified metadata or re-selection can.
        if (outcome !== "unknown" || previous?.id !== id || !savedFitsProblem.has(previous.outcome))
          review.marks.set(taskId, {id, outcome});
        const slot = review.inputs.get(taskId);
        if (slot?.originalId === id) slot.originalMark = review.marks.get(taskId);
        updateSavedFitsMark(review, taskId);
      }
      note.textContent = [...review.marks.values()].some(({outcome}) => savedFitsProblem.has(outcome))
        ? "Review the marked files before running."
        : [...result.values()].every(value => value === "observed")
          ? "Selected metadata checked. TRAIL still validates the files when it runs."
          : "Some files could not be confirmed. Review them or check again.";
    } catch (error) {
      if (current()) {
        if (error.code === SILKEN_WORKSPACE_REQUIRED) showWorkspaceConnection(note, outputPath, doc);
        else note.textContent = "Could not check the FITS files. Try again.";
      }
    } finally {
      review.checking = false;
      if (note.textContent === "Checking selected FITS metadata.") note.textContent = "";
      if (currentFileReview(review) && $("run-dialog").open) {
        if (!current()) note.textContent = "";
        button.disabled = false;
      }
    }
  }
  function mountSavedFileInputs(review) {
    if (!review) return;
    const section = el("section", "saved-run-file-inputs");
    const title = el("h3", "", "Saved file inputs");
    const choices = el("div", "run-input-grid");
    section.append(title, el("p", "muted", "Changes apply to this run only."), choices);
    for (const input of review.inputs.values()) {
      const {task, label, originalId, savedId} = input;
      const row = el("div", "saved-run-file-slot");
      const selectFile = btn((originalId ? "Review " : "Choose ") + label, "database", "compact");
      selectFile.dataset.runFile = task.id;
      const saved = Boolean(originalId && originalId === savedId);
      const restore = btn(saved ? "Restore saved file" : "Undo run-only choice", "undo", "compact ghost");
      restore.dataset.restoreRunFile = task.id;
      restore.setAttribute("aria-label", saved ? "Restore saved " + label + " file" : "Undo run-only " + label + " choice");
      restore.hidden = true;
      const changed = el("small", "muted", runFileChoiceNote); changed.hidden = true;
      changed.style.overflowWrap = "anywhere";
      const check = el("small", "muted"); check.hidden = true;
      review.controls.set(task.id, {selectFile, check, changed});
      row.append(selectFile, changed, check, restore); choices.append(row);
      const current = () => currentFileReview(review) && $("run-dialog").open &&
        $("run-mode").value === "single" && !state.submitting &&
        state.configuration.parameters[task.id]?.sourceId === originalId;
      const stale = () => inline("run-status", "The saved pipeline changed. Reopen Run to review its files.", true);
      const updateSelection = (basename = "") => {
        selectFile.querySelector("span").textContent = (currentRunSourceId(task.id) ? "Review " : "Choose ") + label;
        restore.hidden = changed.hidden = !review.changes.has(task.id);
        changed.textContent = !changed.hidden && basename && declaredFits(task.outputs[0])
          ? runFileChoiceNote + ": " + basename : runFileChoiceNote;
        updateSavedFitsMark(review, task.id);
        if (review.checkNote && !review.checking) review.checkNote.textContent = [...review.marks].some(([id, mark]) =>
          mark.id === currentRunSourceId(id) && savedFitsProblem.has(mark.outcome)) ? "Review the marked files before running." : "";
      };
      restore.addEventListener("click", () => {
        if (!current()) return stale();
        if (!review.changes.delete(task.id)) return;
        // Undo is not a fresh inspection. Retain the verdict for the exact
        // returned source, including a confirmed stale or inaccessible file.
        if (input.originalMark && input.originalMark.id === originalId) review.marks.set(task.id, input.originalMark);
        else review.marks.delete(task.id);
        clearChangedRunChoice();
        updateSelection();
        selectFile.focus({preventScroll: true});
      });
      selectFile.addEventListener("click", () => {
        if (!current()) return stale();
        sources.openRunFile(task, {label, previous: currentRunSourceId(task.id), current, confirm: (binding, basename) => {
          if (!current()) return false;
          if (binding.sourceId === originalId) {
            review.changes.delete(task.id);
            // Unlike Undo, the picker just validated this exact selection.
            input.originalMark = undefined;
          } else review.changes.set(task.id, binding.sourceId);
          review.marks.delete(task.id);
          clearChangedRunChoice();
          updateSelection(basename);
          return true;
        }});
      });
    }
    const fits = [...review.inputs.values()].filter(({task}) => declaredFits(task.outputs[0]));
    if (outputPath && fits.length && fits.length <= 8) {
      const toolbar = el("div", "run-access-actions");
      const note = review.checkNote = el("p", "inline-status");
      const check = btn("Check saved FITS", "activity", "compact ghost");
      note.setAttribute("role", "status"); toolbar.append(check);
      check.addEventListener("click", () => {
        const inputs = fits.map(({task}) => ({taskId: task.id, id: currentRunSourceId(task.id), port: task.outputs[0]}))
          .filter(({id}) => /^source-[a-f0-9]{24}$/.test(id || ""));
        if (!inputs.length) note.textContent = "Choose a FITS input first.";
        else return checkSavedRunFits(review, inputs, check, note);
      });
      section.insertBefore(toolbar, choices);
      section.append(note);
    }
    $("run-inputs").append(section);
  }
  function openRun() {
    if (resumeRunDialog()) return;
    if (!state.validation?.runnable || state.validating || state.submitting) return;
    clearRunFileNames();
    runDialogTurn++; runDialogVersion++; stageRunHold.clear(); currentStageHold = null; clearCustomRunChoice();
    $("run-name").value = state.graph.id; $("run-mode").value = "single"; $("run-item-id").value = "item-1"; $("run-bulk-json").value = ""; runMode();
    $("run-inputs").replaceChildren(); $("run-parameters").replaceChildren(); scienceRunEditors.clear();
    savedFileReview = savedRunFileReview(); mountSavedFileInputs(savedFileReview);
    if (state.graph.externalInputs.length) {
      $("run-inputs").append(el("h3", "", "Run inputs")); const fields = el("div", "run-input-grid");
      for (const binding of state.graph.externalInputs) {
        const port = state.graph.tasks.find(task => task.id === binding.task)?.inputs.find(port => port.name === binding.input);
        if (port) fields.append(runField(binding, port));
      }
      $("run-inputs").append(fields);
    }
    $("run-parameters").append(el("h3", "", "Tool settings"));
    for (const task of state.graph.tasks) {
      if (savedFileReview?.inputs.has(task.id)) continue;
      const details = el("details", "run-settings"); details.open = true; details.append(el("summary", "", task.id));
      if (task.adapter === "candiapl.source.v1") {
        const choose = btn(state.configuration.parameters[task.id]?.sourceId ? "Data selected · change" : "Choose data", "database"); choose.dataset.runSource = task.id; choose.addEventListener("click", () => sources.open(task, "run")); details.append(choose, el("small", "muted", "Test samples are excluded from runs.")); $("run-parameters").append(details); continue;
      }
      if (scienceAdapter(task)) {
        const editor = createScienceSettings({document: doc, task, value: state.configuration.parameters[task.id], imageIds: scienceImageIds(task), ...scienceConnectionOptions(task)});
        scienceRunEditors.set(task.id, editor);
        if (savedFileReview && Object.hasOwn(state.configuration.parameters, task.id)) {
          // The older hosted settings editor may render optional defaults.
          // Exact untouched controls must preserve the saved source bytes.
          try {savedFileReview.displayedScience.set(task.id, JSON.stringify(editor.read()));} catch {}
        }
        details.append(editor.element); $("run-parameters").append(details); continue;
      }
      const label = el("label", "", "Settings (JSON)");
      const input = el("textarea"); input.rows = 3; input.maxLength = 65536; input.dataset.task = task.id; input.placeholder = "{}"; input.value = JSON.stringify(state.configuration.parameters[task.id] || {}, null, 2); input.setAttribute("aria-label", `${task.id} settings`); label.append(input);
      if (["candiapl.cutout.v1", "astrophot.joint.v1"].includes(task.adapter)) label.append(el("small", "", "Supply target, cutout, and astrophot settings from your SILKEN setup."));
      else label.append(el("small", "", "Enter {} when no settings are needed."));
      details.append(label); $("run-parameters").append(details);
    }
    inline("run-status"); $("run-submit").disabled = false; $("run-summary").textContent = pipelineSizeLabel(state.graph);
    if (runRecoveryActions) runRecoveryActions.hidden = true;
    $("run-dialog").showModal();
    if (currentUnconfirmedRun()) sayRunUnconfirmed();
  }
  function runMode() {runModelVersion++; const bulk = $("run-mode").value === "bulk"; $("run-single").hidden = bulk; $("run-bulk").hidden = !bulk; $("run-item-id").required = !bulk;}
  function singleSlice() {
    if (savedFileReview?.changes.size && !currentFileReview(savedFileReview)) {
      throw new Error("The saved pipeline changed. Reopen Run to review its files.");
    }
    const parameters = {}, inputs = {};
    for (const task of state.graph.tasks.filter(task => task.adapter === "candiapl.source.v1")) {const sourceId = currentRunSourceId(task.id); if (!/^source-[a-f0-9]{24}$/.test(sourceId || "")) throw new Error(`${task.id}: choose data for this run. Test samples are not run inputs.`); parameters[task.id] = {sourceId};}
    for (const [taskId, editor] of scienceRunEditors) {
      const value = editor.read();
      const unchanged = currentFileReview(savedFileReview) &&
        savedFileReview.displayedScience.get(taskId) === JSON.stringify(value);
      parameters[taskId] = unchanged ? clone(state.configuration.parameters[taskId]) : value;
    }
    for (const control of $("run-parameters").querySelectorAll("textarea[data-task]")) {
      let value;
      try {value = JSON.parse(control.value);} catch {throw new Error(`${control.dataset.task}: enter JSON settings, or {} if none are needed.`);}
      parameters[control.dataset.task] = value;
    }
    for (const control of $("run-inputs").querySelectorAll("[data-port]")) {
      const task = state.graph.tasks.find(task => task.id === control.dataset.task), port = task.inputs.find(port => port.name === control.dataset.port);
      const value = inputValue(control.value, port);
      if (value !== undefined) {inputs[task.id] ||= {}; inputs[task.id][port.name] = value;}
    }
    return {id: $("run-item-id").value.trim(), parameters, inputs};
  }
  async function submitRun(event, choice = null) {
    event.preventDefault();
    if (!$("run-dialog").open || state.submitting || stageRunHold.isHeld() || !state.validation?.runnable || state.validating) return;
    const fileReview = savedFileReview;
    if (currentFileReview(fileReview) && $("run-mode").value === "single" && fileReview.checking) {
      inline("run-status", "Wait for the saved FITS check to finish."); return;
    }
    let body, encoded, runConfiguration;
    const saved = library.active(), context = runSubmissionContext(saved);
    try {
      if (savedFileReview?.changes.size && !currentFileReview(savedFileReview)) {
        throw new Error("The saved pipeline changed. Reopen Run to review its files.");
      }
      const raw = $("run-mode").value === "bulk" ? JSON.parse($("run-bulk-json").value) : [singleSlice()];
      const slices = validateSlices(state.graph, raw);
      for (const slice of slices) for (const task of state.graph.tasks) {
        if (task.adapter === "candiapl.source.v1" && !/^source-[a-f0-9]{24}$/.test(slice.parameters[task.id]?.sourceId || "")) throw new Error(`${task.id}: choose data for each run item.`);
        if (scienceAdapter(task)) validateGraphScienceSettings(task, slice.parameters[task.id] || {});
        if (task.adapter === "astrophot.joint.v1") {
          const settings = slice.parameters[task.id] || {};
          if (["target", "cutout", "astrophot"].some(key => !settings[key] || typeof settings[key] !== "object" || Array.isArray(settings[key]))) throw new Error(`${task.id} needs target, cutout, and astrophot settings.`);
        }
      }
      for (const [index, slice] of slices.entries()) {
        validateOrchardCompanionWires(state.graph, slice.parameters, slices.length > 1 ? "Item " + (index + 1) + ", " : "");
      }
      const name = $("run-name").value.trim(); if (!name) throw new Error("Give this run a name.");
      body = {schemaVersion: 1, pipeline: clone(state.graph), name, slices};
      const origin = library.origin(body.pipeline, slices); if (origin) body.pipelineLibrary = origin;
      if (!origin && fileReview?.changes.size)
        throw new Error("The run-only files require this exact saved revision. Restore its original graph and fixed settings before submitting.");
      if (origin && currentFileReview(fileReview) && $("run-mode").value === "single") {
        for (const [taskId, {id, outcome}] of fileReview.marks) {
          if (id !== slices[0].parameters[taskId]?.sourceId || !savedFitsProblem.has(outcome)) continue;
          fileReview.controls.get(taskId)?.selectFile.focus();
          throw new Error("Review " + fileReview.inputs.get(taskId).label + " before running. " + savedFitsProblem.get(outcome));
        }
      }
      // A saved run with temporary files leaves the canvas draft untouched,
      // including editor-normalized defaults that exist only in this run.
      if ($("run-mode").value === "single" && (!body.pipelineLibrary || !savedFileReview?.changes.size)) {
        const parameters = clone(slices[0].parameters);
        // Even the explicit custom path must not persist a run-only file.
        for (const taskId of savedFileReview?.changes.keys() || []) {
          if (Object.hasOwn(state.configuration.parameters, taskId)) parameters[taskId] = state.configuration.parameters[taskId];
          else delete parameters[taskId];
        }
        runConfiguration = draftConfiguration(state.graph, {parameters, inputs: slices[0].inputs});
      }
      encoded = JSON.stringify(body);
      if (new TextEncoder().encode(encoded).byteLength > 1_048_576) throw new Error("Split this submission into smaller runs (maximum 1 MiB).");
    } catch (error) {clearCustomRunChoice(); inline("run-status", error instanceof SyntaxError ? "Check the run items JSON." : error.message, true); return;}
    // A saved revision must not silently turn into a different compute job.
    // An explicit custom choice is valid only for this exact payload and editor.
    if (choice) {
      if (choice !== customRunChoice || !saved || body.pipelineLibrary || choice.context !== context || choice.payload !== encoded) {
        clearCustomRunChoice(); inline("run-status", "The run changed. Review these inputs and submit again.", true); return;
      }
    } else if (saved && !body.pipelineLibrary) {
      offerCustomRun(saved, context, encoded); return;
    }
    clearCustomRunChoice();
    const startingOwner = state.ownerEpoch, startingDialog = runDialogVersion;
    state.submitting = true; $("run-submit").disabled = true; updateControls();
    if (!await ensureSession() || !$("run-dialog").open || context !== runSubmissionContext()) {
      if (startingOwner === state.ownerEpoch) {
        state.submitting = false; $("run-submit").disabled = stageRunHold.isHeld(); updateControls();
        if (startingDialog === runDialogVersion && $("run-dialog").open && context !== runSubmissionContext())
          inline("run-status", "Run inputs changed. Review them, then submit again.", true);
      }
      return;
    }
    const owner = state.ownerEpoch, dialog = runDialogVersion, turn = runDialogTurn;
    const sameDialog = () => owner === state.ownerEpoch && dialog === runDialogVersion && turn === runDialogTurn && $("run-dialog").open;
    const stillCurrent = () => sameDialog() && context === runSubmissionContext();
    let inputCheck = "", attempt;
    try {
      const targets = body.pipelineLibrary ? directOrchardTargetTables(body.pipeline) : [];
      if (targets.length) {
        inputCheck = "target-table";
        inline("run-status", "Checking the selected Orchard target table.");
        await sources.checkOrchardTargetRows(targets, body.slices, stillCurrent);
        if (!stillCurrent()) throw new DOMException("The run inputs changed.", "AbortError");
        inputCheck = "";
      }
      const planes = body.pipelineLibrary ? directOrchardPlaneSources(body.pipeline, body.slices) : [];
      if (planes.length) {
        inputCheck = "FITS-plane";
        inline("run-status", "Checking the selected Orchard FITS plane.");
        await sources.checkOrchardImagePlanes(planes, body.slices, stillCurrent);
        if (!stillCurrent()) throw new DOMException("The run inputs changed.", "AbortError");
        inputCheck = "";
      }
      if (runConfiguration) state.configuration = runConfiguration;
      const previous = body.pipelineLibrary && currentUnconfirmedRun(body.pipelineLibrary)?.attempt;
      // A layout change can reset the editor attempt, but not a potentially
      // accepted saved submission. Reuse only the exact original request.
      attempt = previous?.body === encoded ? previous
        : state.runAttempt?.body === encoded ? state.runAttempt : {body: encoded, key: browser.crypto.randomUUID()};
      state.runAttempt = attempt;
      inline("run-status", "Submitting…");
      const result = await request(jobsPath || apiPath + "/jobs", {method: "POST", body, idempotencyKey: attempt.key});
      if (owner !== state.ownerEpoch) return;
      if (!acceptedSavedRunReceipt(result, body)) {
        if (!body.pipelineLibrary) throw new Error("The run was not acknowledged.");
        rememberUnconfirmedRun(body, attempt, owner, sameDialog());
        return;
      }
      if (unconfirmedSavedRun?.attempt === attempt) {unconfirmedSavedRun = null; clearSuspendedRun();}
      state.runAttempt = null;
      if (stillCurrent()) {
        $("run-dialog").close(); switchView("runs"); $("tab-runs").focus({preventScroll: true});
      } else {
        if (sameDialog()) inline("run-status", "Earlier run submitted. Review these edited inputs before submitting again.");
        if (state.view === "runs") monitor.update();
      }
      status(choice ? "Custom build submitted. Save it to record a library revision on future runs." : "Run submitted.");
    } catch (error) {
      // The exact rollout response speaks only for this request. In
      // particular it cannot resolve an older lost acknowledgement.
      if (attempt && stagingRolloutDraining(error)) {
        if (sameDialog()) {
          const earlier = body.pipelineLibrary && currentUnconfirmedRun(body.pipelineLibrary);
          if (earlier) showRunRecovery();
          inline("run-status", earlier
            ? "New runs are paused for a staging update. This retry did not start another job. Check Runs for the earlier unconfirmed submission."
            : stillCurrent()
              ? "New runs are paused for a staging update. No job started. Wait about 30 seconds, then submit again."
              : "New runs are paused for a staging update. No job started. Review your changed inputs before retrying.");
        }
        return;
      }
      // A transport failure or server-side timeout does not prove the job
      // was not accepted. An explicit pre-dispatch hold is different.
      if (attempt && body.pipelineLibrary && (error?.status === undefined || error.status === 408 || error.status >= 500)) {
        rememberUnconfirmedRun(body, attempt, owner, sameDialog());
      } else if (sameDialog()) {
        if (inputCheck) {
          const message = !stillCurrent() ? "Run inputs changed. Review them, then submit again."
            : error.name === "AbortError" ? "Input inspection was interrupted. Review the data and try again." : error.message;
          inline("run-status", message, true);
        } else if (error.name !== "AbortError" && !acceptStageHold(error, owner, turn)) {
          inline("run-status", runSubmissionError(error), true);
        }
      }
    }
    finally {if (owner === state.ownerEpoch) {state.submitting = false; $("run-submit").disabled = Boolean(stageRunHold.isHeld()); updateControls();}}
  }
  async function viewOutput(binding, preview, stillPresented = () => true) {
    const owner = state.ownerEpoch;
    const current = () => owner === state.ownerEpoch && stillPresented();
    if (!current()) return;
    const target = browser.open("about:blank", "_blank");
    if (target) target.opener = null;
    try {
      if (!await ensureSession() || !current()) throw new Error("Sign in again before opening an output.");
      const {jobId, ...selection} = binding;
      const handoff = await request(apiPath + "/jobs/" + encodeURIComponent(jobId) + "/handoffs", {method: "POST", body: {schemaVersion: 1, ...selection}});
      if (!current()) {target?.close(); return;}
      if (!/^[a-f0-9]{64}$/.test(handoff?.id || "") ||
          (preview && (handoff.schemaVersion !== 1 || handoff.kind !== preview.kind ||
            !Number.isFinite(handoff.expiresAt) || handoff.expiresAt <= 0)))
        throw new Error("TRAIL did not return a matching output handoff.");
      const destination = outputPath + "/app/index.html?trail_import=" + handoff.id;
      if (target) target.location.replace(destination);
      else if (preview) return {status: "link-ready", href: destination};
      else {
        const link = el("a", "", "Open output in SILKEN"); link.href = destination; link.target = "_blank"; link.rel = "noopener";
        status("Output ready. "); $("app-status").append(link);
      }
    } catch (error) {target?.close(); throw error;}
  }

  function resetAccount(account) {
    stageRunHold.clear(); currentStageHold = null;
    clearRunFileNames();
    unconfirmedSavedRun = null; savedFileReview = null; clearSuspendedRun();
    if (runRecoveryActions) runRecoveryActions.hidden = true;
    state.ownerEpoch++; state.account = account; state.authenticated = !!account;
    validationRequest.invalidate(); compilationRequest.invalidate(); catalogueRequest.invalidate(); clearTimeout(validationTimer);
    history.length = 0; future.length = 0; drafts.clear(); state.graph = emptyGraph(); state.positions = {}; state.outputPaths = []; state.configuration = {parameters: {}, inputs: {}}; state.samples = {}; state.samplePreview = null; state.tools = []; state.adapters = []; state.selected = null;
    state.definition = null; state.definitionId = ""; state.validation = null; state.compiling = false; state.submitting = false; state.runAttempt = null;
    monitor.reset(); sourcePalette.reset(); sources.reset(); library.reset(); if ($("run-dialog").open) $("run-dialog").close(); commit(state.graph, {record: false}); renderPalette();
  }
  function ensureSession() {
    if (!sessionPath) return Promise.resolve(state.authenticated);
    if (sessionProbe?.owner === state.ownerEpoch) return sessionProbe.promise;
    const probe = {owner: state.ownerEpoch, promise: null};
    sessionProbe = probe;
    const current = () => sessionProbe === probe && probe.owner === state.ownerEpoch;
    probe.promise = (async () => {
      try {
        // Focus and periodic refresh must never abort a user's action; share
        // the same read until the account context is replaced.
        const session = await requestJson(sessionPath);
        if (!current()) return false;
        let account = "", signInAvailable = false;
        if (stagingSession) {
          if (session?.schemaVersion !== 1 || Object.keys(session).length !== 3)
            throw Error("Could not confirm your CanDIAPL sign-in.");
          if (session.authenticated === true && typeof session.sessionEpoch === "string"
              && /^[a-f0-9]{64}$/.test(session.sessionEpoch)) account = session.sessionEpoch;
          else if (session.authenticated === false && typeof session.signInAvailable === "boolean")
            signInAvailable = session.signInAvailable;
          else throw Error("Could not confirm your CanDIAPL sign-in.");
        } else {
          const subject = session.user?.subject;
          account = session.authenticated && typeof subject === "string" && subject ? subject : "";
          signInAvailable = session.authenticated === false && session.cadcConfigured === true;
        }
        if (gateSignIn) gateSignIn.hidden = !!account || !signInAvailable;
        const signInStatus = stagingSession && !signInAvailable ? "CanDIAPL sign-in isn't available here."
          : gateSignIn && signInAvailable ? "Sign in to open your tools and pipelines."
          : "Sign in through CanDIAPL to use your tools and runs.";
        if (account !== state.account) {
          resetAccount(account);
          // The new epoch may start a fresh check immediately, even while
          // this check refreshes its catalogue. Never resume an old action.
          if (account) await loadTools();
          else status(signInStatus, !signInAvailable, "session");
          return false;
        }
        if (!account) status(signInStatus, !signInAvailable, "session");
        else if (statusOwner === "session") status("");
        return !!account;
      } catch (error) {
        if (current() && error.name !== "AbortError") {
          if (gateSignIn) gateSignIn.hidden = true;
          status(stagingSession ? "Could not confirm your CanDIAPL sign-in. Try again in a moment." : error.message, true, "session");
        }
        return false;
      } finally {
        if (sessionProbe === probe) sessionProbe = null;
      }
    })();
    return probe.promise;
  }
  async function refreshSession() {
    if (!sessionPath || sessionBusy || doc.hidden) return;
    sessionBusy = true;
    try {await ensureSession();} finally {sessionBusy = false;}
  }
  async function loadTools() {
    if (!apiPath || !state.authenticated) return;
    const operation = catalogueRequest.begin(), owner = state.ownerEpoch;
    status("Loading tools…", false, "catalogue");
    try {
      const [catalogue, types] = await Promise.all([
        request(apiPath + "/adapters", {signal: operation.signal}), request(apiPath + "/types", {signal: operation.signal}),
      ]);
      if (!operation.current() || owner !== state.ownerEpoch) return;
      state.adapters = Array.isArray(catalogue.adapters) ? catalogue.adapters : [];
      state.tools = Array.isArray(catalogue.tools) ? catalogue.tools : state.adapters.map(adapter => ({...adapter, adapter: adapter.id, runnable: true}));
      state.types = Array.isArray(types.types) ? types.types : []; state.baseTypes = Array.isArray(types.baseTypes) ? types.baseTypes : [];
      renderPalette(); state.local = localValidation(state.graph, state.baseTypes); canvas.render(state.graph, state.positions, currentValidation(), state.outputPaths);
      if (state.definition) loadDefinition(state.definitionId);
      if (statusOwner === "catalogue") status("");
      scheduleValidation();
    } catch (error) {
      if (!operation.current() || error.name === "AbortError") return;
      status(error.message, true); $("tool-list").replaceChildren(); const retry = btn("Retry tools", "refresh"); retry.addEventListener("click", loadTools); $("tool-list").append(retry);
    }
  }

  for (const name of ["canvas", "wrappers", "runs"]) {
    $("tab-" + name).addEventListener("click", () => switchView(name));
    $("tab-" + name).addEventListener("keydown", event => {
      if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
      event.preventDefault(); const views = ["canvas", "wrappers", "runs"], index = views.indexOf(name);
      const next = event.key === "Home" ? views[0] : event.key === "End" ? views.at(-1) : views[(index + (event.key === "ArrowRight" ? 1 : -1) + views.length) % views.length];
      switchView(next); $("tab-" + next).focus();
    });
  }
  $("tool-search").addEventListener("input", renderPalette);
  $("pipeline-id").addEventListener("change", () => commit({...state.graph, id: $("pipeline-id").value.trim()}));
  $("undo").addEventListener("click", () => {if (!history.length) return; future.push(snapshot()); const previous = history.pop(); commit(previous.graph, {positions: previous.positions, outputPaths: previous.outputPaths, configuration: previous.configuration, samples: previous.samples, record: false});});
  $("redo").addEventListener("click", () => {if (!future.length) return; history.push(snapshot()); const next = future.pop(); commit(next.graph, {positions: next.positions, outputPaths: next.outputPaths, configuration: next.configuration, samples: next.samples, record: false});});
  $("arrange").addEventListener("click", () => {
    const levels = new Map(state.graph.tasks.map(task => [task.id, 0]));
    for (let pass = 0; pass < state.graph.tasks.length; pass++) for (const edge of state.graph.connections) levels.set(edge.to.task, Math.min(state.graph.tasks.length - 1, Math.max(levels.get(edge.to.task) || 0, (levels.get(edge.from.task) || 0) + 1)));
    const rows = new Map(), positions = {};
    for (const task of state.graph.tasks) {const level = levels.get(task.id), y = rows.get(level) || 55; rows.set(level, y + Math.max(190, canvas.dimensions(task.id).height) + 50); positions[task.id] = {x: 48 + level * 345, y};}
    commit(state.graph, {positions});
  });
  $("import-draft").addEventListener("click", () => $("draft-file").click());
  $("new-draft").addEventListener("click", () => {drafts.clear(); library.newDocument(); commit(emptyGraph(), {positions: {}, outputPaths: [], configuration: {parameters: {}, inputs: {}}, samples: {}}); status("New pipeline. Undo restores the previous draft.");});
  $("draft-file").addEventListener("change", async () => {
    const picker = $("draft-file"), file = picker.files?.[0]; if (!file) return;
    const owner = state.ownerEpoch, revision = state.revision, request = ++draftImportRequest;
    const current = () => owner === state.ownerEpoch && revision === state.revision && request === draftImportRequest;
    picker.value = "";
    try {if (file.size > 1_048_576) throw new Error("Choose a pipeline file smaller than 1 MiB."); const value = JSON.parse(await file.text()); if (!current()) return; openDocument(value); library.newDocument(); status("Pipeline draft opened.");}
    catch (error) {if (current()) status(error instanceof SyntaxError ? "Choose a valid pipeline JSON file." : error.message, true);}
  });
  $("export-draft").addEventListener("click", () => {try {download((state.graph.id || "pipeline") + ".json", JSON.stringify(documentValue(), null, 2) + "\n", "application/json");} catch (error) {status(error.message, true);}});
  $("add-source").addEventListener("click", () => addSource());
  for (const [id, action] of [["pipeline-library", () => library.open()], ["save-pipeline", () => library.save()], ["publish-pipeline", () => library.publish()]]) $(id).addEventListener("click", async () => {try {if (await ensureSession()) await action();} catch (error) {status(error.message, true);}});
  $("generate").addEventListener("click", () => generate()); $("generate-from-wrappers").addEventListener("click", () => generate()); $("generate-task").addEventListener("click", () => generate(true));
  $("back-to-canvas").addEventListener("click", () => switchView("canvas")); $("wrapper-tool").addEventListener("change", () => loadDefinition($("wrapper-tool").value));
  $("apply-definition").addEventListener("click", applyDefinition); $("definition-form").addEventListener("submit", event => {event.preventDefault(); applyDefinition();});
  for (const [id, field] of [["definition-name", "id"], ["definition-description", "description"], ["definition-adapter", "adapter"]]) $(id).addEventListener("input", () => {if (!state.definition) return; state.definition[field] = $(id).value; definitionChanged();});
  $("generated-file").addEventListener("change", showGeneratedFile); $("download-generated").addEventListener("click", () => {const file = state.files[Number($("generated-file").value) || 0]; if (file) download(file.name, file.content, file.type);});
  $("run-open").addEventListener("click", openRun); $("run-close").addEventListener("click", () => $("run-dialog").close()); $("run-mode").addEventListener("change", runMode); $("run-form").addEventListener("submit", submitRun);
  $("run-dialog").addEventListener("input", clearChangedRunChoice);
  $("run-dialog").addEventListener("change", clearChangedRunChoice);
  $("run-bulk-template").addEventListener("click", () => {try {$("run-bulk-json").value = JSON.stringify(validateSlices(state.graph, [singleSlice()]), null, 2); $("run-mode").value = "bulk"; runMode(); inline("run-status");} catch (error) {inline("run-status", error.message, true);}});
  browser.addEventListener("focus", refreshSession); browser.addEventListener("pageshow", refreshSession); doc.addEventListener("visibilitychange", refreshSession);
  if (sessionPath) setInterval(refreshSession, 15000);
  commit(state.graph, {record: false});
  if (!apiPath) {status("An authenticated gateway is needed to load tools, generate wrappers, and view private runs."); renderPalette();}
  else if (sessionPath) refreshSession();
  else {state.account = "gateway"; loadTools();}
  return {switchView, refresh: loadTools};
}

if (typeof document !== "undefined" && document.getElementById("view-canvas")) createTrailApp();
