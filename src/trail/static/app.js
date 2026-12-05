import {clone, connect, edgeKey, emptyGraph, externalInput, graphRequest, importDraft, inputValue, latestRequest, localValidation, removeTask, renameTask, taskFromTool, validateSlices} from "./graph-model.js";
import {createCanvas, shortError} from "./graph-canvas.js";
import {createPortEditor, typeLabel} from "./port-editor.js";
import {createRunMonitor} from "./run-monitor.js";
import {button, download, element, fixedPath, icon, requestJson} from "./ui.js";
import {createMotion} from "./motion.js";

export function createTrailApp(doc = document, browser = window) {
  const $ = id => doc.getElementById(id);
  const el = (tag, className, text) => element(tag, className, text, doc);
  const btn = (label, symbol, className) => button(label, symbol, className, doc);
  const jobsPath = fixedPath(doc.body.dataset.jobsPath);
  const apiPath = fixedPath(doc.body.dataset.apiPath) || (jobsPath.endsWith("/jobs") ? jobsPath.slice(0, -5) : "");
  const sessionPath = fixedPath(doc.body.dataset.sessionPath);
  const outputPath = fixedPath(doc.body.dataset.outputPath);
  const state = {
    graph: emptyGraph(), positions: {}, selected: null, tools: [], adapters: [], types: [], baseTypes: [], view: "canvas",
    revision: 0, ownerEpoch: 0, account: "", authenticated: !sessionPath, validation: null, local: null, validating: false,
    compiling: false, definition: null, definitionId: "", definitionDirty: false, files: [], runAttempt: null, submitting: false,
  };
  const history = [], future = [], drafts = new Map();
  const validationRequest = latestRequest(), compilationRequest = latestRequest(), catalogueRequest = latestRequest(), sessionRequest = latestRequest();
  let validationTimer, sessionBusy = false, moveSnapshot = null, statusOwner = null;
  const status = (message = "", error = false, owner = null) => {statusOwner = owner; $("app-status").textContent = message; $("app-status").className = "app-status" + (error ? " error" : "");};
  const inline = (id, message = "", error = false) => {$(id).textContent = message; $(id).className = "inline-status" + (error ? " error" : "");};
  for (const placeholder of doc.querySelectorAll("[data-icon]")) placeholder.replaceWith(icon(placeholder.dataset.icon, doc));
  const motion = createMotion(doc, browser);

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
    onSelect: select, onMove: move, onConnect: (from, to) => {
      try {commit(connect(state.graph, from, to)); select({edge: edgeKey({from, to})}); status("");}
      catch (error) {status(error.message, true);}
    },
    onAdd: addTool, onDisconnect: key => commit({...state.graph, connections: state.graph.connections.filter(edge => edgeKey(edge) !== key)}),
    onNotice: message => {canvasNotice.textContent = message; canvasNotice.hidden = !message;}, typeLabel: displayType,
  });
  const portEditor = createPortEditor($("port-editors"), {document: doc, getTypes: () => state.types, onChange: () => {state.definitionDirty = true; inline("definition-status", "Unapplied changes");}});
  const monitor = createRunMonitor({document: doc, root: $("job-list"), status: $("status"), refresh: $("refresh"), jobsPath,
    request, isActive: () => state.view === "runs" && state.authenticated,
    onRender: motion.view,
    ...(outputPath ? {onOutput: viewOutput} : {}),
  });

  function snapshot() {return {graph: clone(state.graph), positions: clone(state.positions)};}
  function remember(value = snapshot()) {history.push(value); if (history.length > 40) history.shift(); future.length = 0;}
  function clearGenerated() {
    state.files = [];
    $("generated-result").hidden = true; $("generated-empty").hidden = false;
    $("generated-code").textContent = ""; $("generated-hash").textContent = "";
  }
  function commit(next, {positions = state.positions, record = true} = {}) {
    if (record) remember();
    state.graph = next; state.positions = positions; state.revision++;
    state.validation = null; state.compiling = false;
    validationRequest.invalidate(); compilationRequest.invalidate(); clearGenerated();
    state.runAttempt = null;
    for (const task of state.graph.tasks) if (!Object.hasOwn(state.positions, task.id)) state.positions[task.id] = {x: 48 + (state.graph.tasks.indexOf(task) % 3) * 310, y: 65 + Math.floor(state.graph.tasks.indexOf(task) / 3) * 220};
    if (state.selected?.task && !state.graph.tasks.some(task => task.id === state.selected.task)) state.selected = null;
    if (state.selected?.edge && !state.graph.connections.some(edge => edgeKey(edge) === state.selected.edge)) state.selected = null;
    state.local = localValidation(state.graph, state.baseTypes);
    $("pipeline-id").value = state.graph.id;
    canvas.render(state.graph, state.positions, state.local); canvas.select(state.selected);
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
      const task = taskFromTool(state.graph, {...tool, adapter: tool.adapter || (tool.runnable === false ? "unbound" : tool.id)});
      const index = state.graph.tasks.length;
      const locations = {...state.positions, [task.id]: position || {x: 48 + (index % 3) * 310, y: 65 + Math.floor(index / 3) * 230}};
      commit({...state.graph, tasks: [...state.graph.tasks, task]}, {positions: locations}); select({task: task.id});
      status("");
    } catch (error) {status(error.message, true);}
  }
  function select(value) {state.selected = value; canvas.select(value); renderInspector();}
  function currentValidation() {return state.validation || state.local || localValidation(state.graph, state.baseTypes);}
  function updateControls() {
    const validation = currentValidation();
    const badEdges = validation.connections?.filter(edge => !edge.compatible).length || 0;
    const label = $("graph-status");
    label.className = "graph-status";
    if (!state.graph.tasks.length) label.textContent = "Empty canvas";
    else if (badEdges) {label.textContent = `${badEdges} incompatible ${badEdges === 1 ? "link" : "links"}`; label.classList.add("invalid");}
    else if (state.validating) label.textContent = "Checking graph…";
    else if (state.validation?.valid && state.validation?.runnable) {label.textContent = "Ready to run"; label.classList.add("valid");}
    else if (state.validation?.valid) {label.textContent = "Valid draft · runtime unavailable"; label.classList.add("valid");}
    else label.textContent = validation.errors?.[0]?.message || "Graph needs attention";
    label.title = [...(validation.errors || []), ...(validation.warnings || [])].map(error => error.message).filter(Boolean).join("\n");
    label.dataset.valid = String(!!state.validation?.valid); label.dataset.runnable = String(!!state.validation?.runnable);
    const canGenerate = !!apiPath && state.authenticated && !!state.validation?.valid && !state.validating && !state.compiling;
    for (const id of ["generate", "generate-from-wrappers"]) $(id).disabled = !canGenerate;
    $("run-open").disabled = !canGenerate || !state.validation?.runnable || state.submitting;
    $("undo").disabled = !history.length; $("redo").disabled = !future.length; $("arrange").disabled = !state.graph.tasks.length;
    $("generate-task").disabled = !state.definition || !apiPath || !state.authenticated || state.compiling;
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
      state.validation = result; canvas.validate(result); renderInspector();
    } catch (error) {
      if (operation.current() && error.name !== "AbortError") {state.validation = null; status(error.message, true);}
    } finally {if (operation.current() && owner === state.ownerEpoch) {state.validating = false; updateControls();}}
  }

  function renderPalette() {
    const term = $("tool-search").value.trim().toLowerCase();
    const matches = state.tools.filter(tool => [tool.label, tool.name, tool.id, tool.description].join(" ").toLowerCase().includes(term));
    $("tool-count").textContent = String(state.tools.length);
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
  function bindingSelect(task, port) {
    const label = el("label");
    const heading = el("span", "binding-label"); heading.append(el("span", "", port.name), el("small", "", displayType(port))); label.append(heading);
    const select = el("select", "binding-select"); select.setAttribute("aria-label", `${task.id}.${port.name} source`);
    const options = [["", "Unconnected"], ["external", "Supply at run time"]];
    for (const source of state.graph.tasks) for (const output of source.outputs) options.push([`${source.id}:${output.name}`, `${source.id}.${output.name}`]);
    for (const [value, text] of options) {const option = el("option", "", text); option.value = value; select.append(option);}
    const binding = state.graph.connections.find(edge => edge.to.task === task.id && edge.to.input === port.name);
    select.value = binding ? `${binding.from.task}:${binding.from.output}` : state.graph.externalInputs.some(input => input.task === task.id && input.input === port.name) ? "external" : "";
    select.addEventListener("change", () => {
      if (select.value === "external") commit(externalInput(state.graph, task.id, port.name, true));
      else if (select.value) {const [from, output] = select.value.split(":"); commit(connect(state.graph, {task: from, output}, {task: task.id, input: port.name}));}
      else commit({...externalInput(state.graph, task.id, port.name, false), connections: state.graph.connections.filter(edge => edge.to.task !== task.id || edge.to.input !== port.name)});
    });
    label.append(select); return label;
  }
  function renderInspector() {
    const root = $("inspector"); root.replaceChildren();
    if (state.selected?.edge) {
      const index = state.graph.connections.findIndex(edge => edgeKey(edge) === state.selected.edge), edge = state.graph.connections[index];
      if (!edge) return;
      root.append(el("h2", "", "Connection"));
      const details = el("div", "connection-details"); details.append(el("span", "", `${edge.from.task}.${edge.from.output}`), icon("arrow-right", doc), el("span", "", `${edge.to.task}.${edge.to.input}`)); root.append(details);
      const result = currentValidation().connections?.find(item => item.index === index);
      if (result?.compatible) root.append(el("p", "connection-valid", "Compatible"));
      else for (const error of result?.errors || []) root.append(el("p", "connection-error", shortError(error)));
      const disconnect = btn("Disconnect", "trash", "danger"); disconnect.addEventListener("click", () => commit({...state.graph, connections: state.graph.connections.filter((edge, position) => position !== index)})); root.append(disconnect);
      return;
    }
    const task = state.graph.tasks.find(task => task.id === state.selected?.task);
    if (!task) {
      const empty = el("div", "inspector-empty"); empty.append(icon("sliders", doc), el("p", "", "Select a tool or connection.")); root.append(empty); return;
    }
    const heading = el("div", "panel-heading"); heading.append(el("h2", "", "Tool"));
    const remove = btn("", "trash", "icon-button ghost"); remove.setAttribute("aria-label", `Remove ${task.id}`); remove.addEventListener("click", () => {drafts.delete(task.id); commit(removeTask(state.graph, task.id));}); heading.append(remove); root.append(heading);
    const nameLabel = el("label", "", "Name"), name = el("input"); name.value = task.id; name.maxLength = 64; name.spellcheck = false;
    name.addEventListener("change", () => {
      try {
        const next = renameTask(state.graph, task.id, name.value.trim()), positions = {...state.positions, [name.value.trim()]: state.positions[task.id]};
        delete positions[task.id]; state.selected = {task: name.value.trim()}; drafts.delete(task.id); commit(next, {positions}); status("");
      } catch (error) {name.value = task.id; status(error.message, true);}
    });
    nameLabel.append(name); root.append(nameLabel, el("p", "inspector-adapter", task.adapter === "unbound" ? "Runtime adapter not installed" : task.adapter));
    if (task.description) root.append(el("p", "inspector-description", task.description));
    if (task.inputs.length) {root.append(el("h3", "", "Inputs")); for (const port of task.inputs) root.append(bindingSelect(task, port));}
    else root.append(el("p", "inspector-description", "Source tool · no upstream inputs"));
    if (task.outputs.length) {
      root.append(el("h3", "", "Outputs"));
      for (const port of task.outputs) {const row = el("div", "binding-label"); row.append(el("span", "muted", port.name), el("small", "", displayType(port))); root.append(row);}
    }
    const issues = (currentValidation().errors || []).filter(issue => issue.task === task.id);
    if (issues.length) {const list = el("ul", "issue-list"); for (const issue of issues) list.append(el("li", "", issue.message)); root.append(list);}
    const actions = el("div", "inspector-actions"), edit = btn("Edit ports", "sliders"), wrap = btn("Wrapper", "code");
    edit.addEventListener("click", () => openWrapper(task.id)); wrap.addEventListener("click", () => openWrapper(task.id)); actions.append(edit, wrap); root.append(actions);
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
    for (const adapter of state.adapters) {const option = el("option", "", adapter.label || adapter.id); option.value = adapter.id; $("definition-adapter").append(option);}
    if (!state.adapters.some(adapter => adapter.id === state.definition.adapter)) {const option = el("option", "", "No installed runtime binding"); option.value = state.definition.adapter; $("definition-adapter").append(option);}
    $("definition-adapter").value = state.definition.adapter;
    portEditor.render(state.definition); inline("definition-status", state.definitionDirty ? "Unapplied changes" : ""); updateControls();
  }
  function openWrapper(id) {switchView("wrappers"); loadDefinition(id); $("definition-name").focus({preventScroll: true});}
  function applyDefinition() {
    if (!state.definition) return false;
    try {
      const task = clone(portEditor.validate()), previous = state.definitionId;
      const renamed = renameTask(state.graph, previous, task.id);
      const next = {...renamed, tasks: renamed.tasks.map(value => value.id === task.id ? task : value)};
      const positions = {...state.positions}; if (previous !== task.id) {positions[task.id] = positions[previous]; delete positions[previous];}
      drafts.delete(previous); drafts.delete(task.id); state.definitionId = task.id; state.selected = {task: task.id};
      commit(next, {positions}); loadDefinition(task.id); inline("definition-status", "Applied to canvas."); return true;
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
    label.append(control); return label;
  }
  function openRun() {
    if (!state.validation?.runnable || state.validating || state.submitting) return;
    $("run-name").value = state.graph.id; $("run-mode").value = "single"; $("run-item-id").value = "item-1"; $("run-bulk-json").value = ""; runMode();
    $("run-inputs").replaceChildren(); $("run-parameters").replaceChildren();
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
      const details = el("details", "run-settings"); details.open = true; details.append(el("summary", "", task.id));
      const label = el("label", "", "Settings (JSON)");
      const input = el("textarea"); input.rows = 3; input.maxLength = 65536; input.dataset.task = task.id; input.placeholder = "{}"; input.setAttribute("aria-label", `${task.id} settings`); label.append(input);
      if (["candiapl.cutout.v1", "astrophot.joint.v1"].includes(task.adapter)) label.append(el("small", "", "Supply target, cutout and astrophot settings from your SILKEN setup."));
      else label.append(el("small", "", "Enter {} when no settings are needed."));
      details.append(label); $("run-parameters").append(details);
    }
    inline("run-status"); $("run-submit").disabled = false; $("run-summary").textContent = `${state.graph.tasks.length} tools · ${state.graph.connections.length} connections`;
    $("run-dialog").showModal();
  }
  function runMode() {const bulk = $("run-mode").value === "bulk"; $("run-single").hidden = bulk; $("run-bulk").hidden = !bulk; $("run-item-id").required = !bulk;}
  function singleSlice() {
    const parameters = {}, inputs = {};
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
  async function submitRun(event) {
    event.preventDefault();
    if (state.submitting || !state.validation?.runnable || state.validating) return;
    let body;
    try {
      const raw = $("run-mode").value === "bulk" ? JSON.parse($("run-bulk-json").value) : [singleSlice()];
      const slices = validateSlices(state.graph, raw);
      for (const slice of slices) for (const task of state.graph.tasks) {
        if (["candiapl.cutout.v1", "astrophot.joint.v1"].includes(task.adapter)) {
          const settings = slice.parameters[task.id] || {};
          if (["target", "cutout", "astrophot"].some(key => !settings[key] || typeof settings[key] !== "object" || Array.isArray(settings[key]))) throw new Error(`${task.id} needs target, cutout and astrophot settings.`);
        }
      }
      const name = $("run-name").value.trim(); if (!name) throw new Error("Give this run a name.");
      body = {schemaVersion: 1, pipeline: clone(state.graph), name, slices};
      if (new TextEncoder().encode(JSON.stringify(body)).byteLength > 1_048_576) throw new Error("Split this submission into smaller runs (maximum 1 MiB).");
    } catch (error) {inline("run-status", error instanceof SyntaxError ? "Check the run items JSON." : error.message, true); return;}
    const startingOwner = state.ownerEpoch, submittedRevision = state.revision;
    state.submitting = true; $("run-submit").disabled = true; updateControls();
    if (!await ensureSession() || state.revision !== submittedRevision) {if (startingOwner === state.ownerEpoch) {state.submitting = false; $("run-submit").disabled = false; updateControls();} return;}
    const encoded = JSON.stringify(body);
    const attempt = state.runAttempt?.body === encoded ? state.runAttempt : {body: encoded, key: browser.crypto.randomUUID()};
    state.runAttempt = attempt;
    const owner = state.ownerEpoch;
    inline("run-status", "Submitting…");
    try {
      const result = await request(jobsPath || apiPath + "/jobs", {method: "POST", body, idempotencyKey: attempt.key});
      if (owner !== state.ownerEpoch) return;
      if (typeof result.id !== "string" || !/^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i.test(result.id)) throw new Error("The run was not acknowledged. Retry uses the same submission key.");
      state.runAttempt = null;
      $("run-dialog").close(); switchView("runs"); status("Run submitted."); monitor.update();
    } catch (error) {if (owner === state.ownerEpoch && error.name !== "AbortError") inline("run-status", error.message + " Retry keeps the same submission key.", true);}
    finally {if (owner === state.ownerEpoch) {state.submitting = false; $("run-submit").disabled = false; updateControls();}}
  }
  async function viewOutput(binding) {
    const owner = state.ownerEpoch;
    const target = browser.open("about:blank", "_blank");
    if (target) target.opener = null;
    try {
      if (!await ensureSession() || owner !== state.ownerEpoch) throw new Error("Sign in again before opening an output.");
      const {jobId, ...selection} = binding;
      const handoff = await request(apiPath + "/jobs/" + encodeURIComponent(jobId) + "/handoffs", {method: "POST", body: {schemaVersion: 1, ...selection}});
      if (owner !== state.ownerEpoch || !/^[a-f0-9]{64}$/.test(handoff.id)) throw new Error("TRAIL did not return a valid output handoff.");
      const destination = outputPath + "/app/index.html?trail_import=" + handoff.id;
      if (target) target.location.replace(destination);
      else {
        const link = el("a", "", "Open output in SILKEN"); link.href = destination; link.target = "_blank"; link.rel = "noopener";
        status("Output ready. "); $("app-status").append(link);
      }
    } catch (error) {target?.close(); throw error;}
  }

  function resetAccount(account) {
    state.ownerEpoch++; state.account = account; state.authenticated = !!account;
    validationRequest.invalidate(); compilationRequest.invalidate(); catalogueRequest.invalidate(); clearTimeout(validationTimer);
    history.length = 0; future.length = 0; drafts.clear(); state.graph = emptyGraph(); state.positions = {}; state.tools = []; state.adapters = []; state.selected = null;
    state.definition = null; state.definitionId = ""; state.validation = null; state.compiling = false; state.submitting = false; state.runAttempt = null;
    monitor.reset(); if ($("run-dialog").open) $("run-dialog").close(); commit(state.graph, {record: false}); renderPalette();
  }
  async function ensureSession() {
    if (!sessionPath) return state.authenticated;
    const operation = sessionRequest.begin();
    try {
      const session = await requestJson(sessionPath, {signal: operation.signal});
      if (!operation.current()) return false;
      const subject = session.user?.subject;
      const account = session.authenticated && typeof subject === "string" && subject ? subject : "";
      const changed = account !== state.account;
      if (changed) {resetAccount(account); if (account) await loadTools();}
      if (!operation.current()) return false;
      if (!account) status("Sign in through CanDIAPL to use your tools and runs.", true, "session");
      else if (statusOwner === "session") status("");
      return !!account && !changed;
    } catch (error) {if (operation.current() && error.name !== "AbortError") status(error.message, true, "session"); return false;}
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
      renderPalette(); state.local = localValidation(state.graph, state.baseTypes); canvas.render(state.graph, state.positions, currentValidation());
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
  $("undo").addEventListener("click", () => {if (!history.length) return; future.push(snapshot()); const previous = history.pop(); commit(previous.graph, {positions: previous.positions, record: false});});
  $("redo").addEventListener("click", () => {if (!future.length) return; history.push(snapshot()); const next = future.pop(); commit(next.graph, {positions: next.positions, record: false});});
  $("arrange").addEventListener("click", () => {
    const levels = new Map(state.graph.tasks.map(task => [task.id, 0]));
    for (let pass = 0; pass < state.graph.tasks.length; pass++) for (const edge of state.graph.connections) levels.set(edge.to.task, Math.min(state.graph.tasks.length - 1, Math.max(levels.get(edge.to.task) || 0, (levels.get(edge.from.task) || 0) + 1)));
    const rows = new Map(), positions = {};
    for (const task of state.graph.tasks) {const level = levels.get(task.id), row = rows.get(level) || 0; rows.set(level, row + 1); positions[task.id] = {x: 48 + level * 345, y: 55 + row * 240};}
    commit(state.graph, {positions});
  });
  $("import-draft").addEventListener("click", () => $("draft-file").click());
  $("new-draft").addEventListener("click", () => {drafts.clear(); commit(emptyGraph(), {positions: {}}); status("New pipeline. Undo restores the previous draft.");});
  $("draft-file").addEventListener("change", async () => {
    const file = $("draft-file").files?.[0], owner = state.ownerEpoch; if (!file) return;
    try {if (file.size > 1_048_576) throw new Error("Choose a pipeline file smaller than 1 MiB."); const imported = importDraft(JSON.parse(await file.text())); if (owner !== state.ownerEpoch) return; drafts.clear(); commit(imported.graph, {positions: imported.positions}); status("Pipeline draft opened.");}
    catch (error) {if (owner === state.ownerEpoch) status(error instanceof SyntaxError ? "Choose a valid pipeline JSON file." : error.message, true);}
    finally {$("draft-file").value = "";}
  });
  $("export-draft").addEventListener("click", () => download((state.graph.id || "pipeline") + ".json", JSON.stringify({...graphRequest(state.graph), layout: {nodes: state.positions}}, null, 2) + "\n", "application/json"));
  $("generate").addEventListener("click", () => generate()); $("generate-from-wrappers").addEventListener("click", () => generate()); $("generate-task").addEventListener("click", () => generate(true));
  $("back-to-canvas").addEventListener("click", () => switchView("canvas")); $("wrapper-tool").addEventListener("change", () => loadDefinition($("wrapper-tool").value));
  $("apply-definition").addEventListener("click", applyDefinition); $("definition-form").addEventListener("submit", event => {event.preventDefault(); applyDefinition();});
  for (const [id, field] of [["definition-name", "id"], ["definition-description", "description"], ["definition-adapter", "adapter"]]) $(id).addEventListener("input", () => {if (!state.definition) return; state.definition[field] = $(id).value; state.definitionDirty = true; inline("definition-status", "Unapplied changes");});
  $("generated-file").addEventListener("change", showGeneratedFile); $("download-generated").addEventListener("click", () => {const file = state.files[Number($("generated-file").value) || 0]; if (file) download(file.name, file.content, file.type);});
  $("run-open").addEventListener("click", openRun); $("run-close").addEventListener("click", () => $("run-dialog").close()); $("run-mode").addEventListener("change", runMode); $("run-form").addEventListener("submit", submitRun);
  $("run-bulk-template").addEventListener("click", () => {try {$("run-bulk-json").value = JSON.stringify(validateSlices(state.graph, [singleSlice()]), null, 2); $("run-mode").value = "bulk"; runMode(); inline("run-status");} catch (error) {inline("run-status", error.message, true);}});
  browser.addEventListener("focus", refreshSession); browser.addEventListener("pageshow", refreshSession); doc.addEventListener("visibilitychange", refreshSession);
  if (sessionPath) setInterval(refreshSession, 15000);
  commit(state.graph, {record: false});
  if (!apiPath) {status("An authenticated gateway is needed to load tools, generate wrappers and view private runs."); renderPalette();}
  else if (sessionPath) refreshSession();
  else {state.account = "gateway"; loadTools();}
  return {switchView, refresh: loadTools};
}

if (typeof document !== "undefined" && document.getElementById("view-canvas")) createTrailApp();
