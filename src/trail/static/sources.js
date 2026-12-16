import {button, element, icon, fixedPath} from "./ui.js";
import {clone, edgeKey, localValidation} from "./graph-model.js";
import {unitInput} from "./contract-editor.js";
import {catalogSelection, coneSelection, planeRangeSelection, regionSelection, sourceBinding} from "./source-palette.js";
import {canonicalUnit} from "./scientific-contracts.js";
const sourceId = value => typeof value === "string" && /^source-[a-f0-9]{24}$/.test(value);

/** Display the selected member, rather than its index in the declaration list. */
export function sourceIssueMessage(issue, port) {
  const message = issue.message || issue.code || "Source needs review";
  let location = typeof issue.path === "string" ? issue.path.slice(0, 160) : "";
  const match = /^fileSchema\.(hdus|datasets|groups)\[(\d+)\](.*)$/.exec(location);
  if (match) {
    const member = port?.fileSchema?.[match[1]]?.[Number(match[2])];
    if (member) {
      const selector = member.selector;
      const name = match[1] === "hdus" ? `HDU ${selector?.name ?? selector?.index}${selector?.extver === undefined ? "" : ` · EXTVER ${selector.extver}`}` : member.path;
      if (name) location = name + match[3].replace(/^\.data(?=\.|$)/, "").replaceAll(".", " ");
    }
  }
  return location ? `${location}: ${message}` : message;
}

const labelledCompatibility = (compatibility, port) => compatibility && ({...compatibility,
  issues: (compatibility.issues || []).map(issue => ({...issue, message: sourceIssueMessage(issue, port)}))});

export function previewPaths(graph, taskId, firstEdges, validation, sourceStatus = "compatible") {
  const sourceState = sourceStatus === "compatible" ? "observed" : sourceStatus === "incompatible" ? "blocked" : "unverified";
  const edges = {}, nodes = {[taskId]: sourceState}, queue = [taskId], visited = new Set();
  const priority = {observed: 0, declared: 1, unverified: 2, blocked: 3};
  while (queue.length) {
    const current = queue.shift(); if (visited.has(current)) continue; visited.add(current);
    for (const [index, edge] of graph.connections.entries()) if (edge.from.task === current) {
      const key = edgeKey(edge), declared = validation.connections?.find(item => item.index === index);
      const actual = current === taskId ? firstEdges[key] : null;
      const state = actual ? actual.status === "compatible" ? "observed" : actual.status === "incompatible" ? "blocked" : "unverified" : declared?.compatible ? "declared" : "blocked";
      edges[key] = {status: state, issues: actual?.issues || declared?.errors || []};
      if (!(edge.to.task in nodes) || priority[state] > priority[nodes[edge.to.task]]) nodes[edge.to.task] = state;
      if (["observed", "declared"].includes(state)) queue.push(edge.to.task);
    }
  }
  return {edges, nodes};
}

/** Browser-owned data picker. Private tokens exist only until one create POST. */
export function createSourceManager({document: doc = document, basePath, getState, onBind, onPreview, onStatus = () => {}}) {
  const base = fixedPath(basePath), el = (tag, cls, text) => element(tag, cls, text, doc), btn = (text, name, cls) => button(text, name, cls, doc);
  let csrf = "", csrfOwner = null, epoch = 0, tabRender = 0, inspectionRequest = 0, chosenTask = null, mode = "run", activeTab = "files", selected = null, inspecting = false;
  const dialog = el("dialog", "source-dialog"), heading = el("div", "dialog-heading"), title = el("h2", "", "Choose data"), close = btn("", "close", "icon-button"); title.id = "source-dialog-heading"; dialog.setAttribute("aria-labelledby", title.id); close.setAttribute("aria-label", "Close data picker"); close.addEventListener("click", () => dialog.close()); heading.append(title, close);
  const modeRow = el("div", "source-modes"), tabs = el("div", "source-tabs"), content = el("div", "source-picker-content"), status = el("p", "inline-status"), result = el("div", "source-result"), actions = el("div", "form-actions"); status.setAttribute("role", "status");
  const savedStatus = el("p", "inline-status");
  savedStatus.setAttribute("data-saved-source-status", "");
  savedStatus.setAttribute("role", "status");
  function showSavedStatus(text = "") {savedStatus.textContent = text; savedStatus.hidden = !text;}
  showSavedStatus();
  for (const [value, text, symbol] of [["run", "Pipeline input", "database"], ["sample", "Test sample", "flask"]]) {const control = btn(text, symbol); control.dataset.mode = value; control.addEventListener("click", () => {mode = value; renderMode();}); modeRow.append(control);}
  for (const [value, text, symbol] of [["upload", "Upload", "upload"], ["files", "ARC / Vault", "folder"], ["silken", "SILKEN", "eye"], ["url", "URL", "link"]]) {const control = btn(text, symbol); control.dataset.tab = value; control.addEventListener("click", () => {activeTab = value; renderTab();}); tabs.append(control);}
  const observedLabel = el("label", "check-label"), observed = el("input"); observed.type = "checkbox"; observedLabel.append(observed, el("span", "", "Use observed type and file structure")); const use = btn("Use for runs", "check", "primary"); use.disabled = true; actions.append(observedLabel, use); dialog.append(heading, modeRow, tabs, content, status, savedStatus, result, actions); doc.body.append(dialog);
  const bindingNeedsReview = () => mode === "run" && configuredPort() &&
    ["unverified", "incompatible"].includes(selected?.compatibility?.status);
  function refreshUse() {
    use.disabled = inspecting || !selected || Boolean(bindingNeedsReview() && !(observed.checked && selected?.suggestedPort));
  }
  function inspectionStatus(fallback) {
    status.textContent = bindingNeedsReview() ? "This data does not yet match the declared input. Review the issues below." : fallback;
  }
  observed.addEventListener("change", refreshUse);
  const operationEpoch = () => `${epoch}:${getState().ownerEpoch}`;
  const current = value => value === operationEpoch();
  function renderMode() {for (const control of modeRow.children) control.setAttribute("aria-pressed", String(control.dataset.mode === mode)); use.querySelector("span").textContent = mode === "run" ? "Use for runs" : "Keep test sample"; refreshUse();}
  function assertCurrent(started) {
    if (!current(started)) throw new DOMException("The account changed.", "AbortError");
  }
  async function session(started) {
    assertCurrent(started);
    if (!base) throw new Error("This deployment has no SILKEN data service.");
    const owner = getState().ownerEpoch;
    if (csrf && csrfOwner === owner) return;
    const unavailable = "SILKEN is temporarily unavailable. Wait a moment, then retry loading data sources.";
    let response;
    try {
      response = await fetch(base + "/session/identity", {credentials: "same-origin", cache: "no-store", redirect: "error", headers: {Accept: "application/json"}});
    } catch {
      assertCurrent(started);
      throw new Error(unavailable);
    }
    assertCurrent(started);
    if (response.status === 401 || response.status === 403) {
      throw Object.assign(new Error("Open SILKEN and sign in, then retry loading data sources."), {code: "silken-sign-in-required"});
    }
    if (!response.ok) throw new Error(unavailable);
    let data;
    try {data = await response.json();} catch {data = null;}
    assertCurrent(started);
    if (typeof data?.csrf_token !== "string" || !data.csrf_token.trim()) throw new Error(unavailable);
    csrf = data.csrf_token; csrfOwner = owner;
  }
  async function api(suffix, {method = "GET", body, upload} = {}) {
    const started = operationEpoch(), headers = {Accept: "application/json"};
    await session(started); assertCurrent(started);
    if (method !== "GET") headers["X-CSRF-Token"] = csrf;
    if (upload) {headers["Content-Type"] = "application/octet-stream"; headers["X-SILKEN-Filename"] = encodeURIComponent(upload.name);}
    else if (body !== undefined) headers["Content-Type"] = "application/json";
    const response = await fetch(base + suffix, {method, credentials: "same-origin", cache: "no-store", redirect: "error", headers, ...(upload ? {body: upload} : body === undefined ? {} : {body: JSON.stringify(body)})});
    let data; try {data = await response.json();} catch {data = {};}
    if (!current(started)) throw new DOMException("The account changed.", "AbortError");
    if (!response.ok) {if (response.status === 401) {csrf = ""; csrfOwner = null;} const message = [data.message, data.detail, data.error].find(value => typeof value === "string" && value.trim()) || "The data source could not be inspected."; throw new Error(message.trim().slice(0, 240));}
    return data;
  }
  async function inspect(id, expectedPort) {if (!sourceId(id)) throw new Error("Choose a valid owned data source."); return api(`/api/trail/sources/${id}/inspect`, {method: "POST", body: expectedPort ? {expectedPort} : {}});}
  function configuredPort() {const port = chosenTask?.outputs[0]; return port && (port.fileSchema || port.nestedSchema || port.units || port.mediaType || port.semanticType) ? port : undefined;}
  function showInspection(data) {
    result.replaceChildren(); const inspection = data.inspection || {}, source = data.source || {};
    result.append(el("strong", "", source.label || "Selected data"));
    if (source.sourceSelection?.kind === "fits-plane-range-v1") {
      const {start, stop, step} = source.sourceSelection;
      result.append(el("p", "muted", `Spectral planes [${start}, ${stop}) · stride ${step}`));
    }
    if (source.sourceSelection?.kind === "sky-region") {
      const {ra, dec, fov} = source.sourceSelection;
      if ([ra, dec, fov].every(Number.isFinite) && ra >= 0 && ra < 360 && dec >= -90 && dec <= 90 && fov > 0 && fov <= 360)
        result.append(el("p", "muted", `Sky region: RA ${ra}°, Dec ${dec}° · field of view ${fov}°`));
    }
    const count = inspection.hdus?.length ?? inspection.datasets?.length;
    result.append(el("p", "muted", `${inspection.format || source.format || "Data"}${count == null ? "" : ` · ${count} ${inspection.hdus ? "HDUs" : "datasets"}`}`));
    const issues = data.compatibility?.issues || []; if (issues.length) {const list = el("ul", "source-issues"); for (const issue of issues) list.append(el("li", issue.severity === "error" ? "error" : "", sourceIssueMessage(issue, configuredPort()))); result.append(list);}
    const file = data.suggestedPort?.fileSchema;
    if (file) {
      const tree = el("div", "inspection-tree");
      for (const kind of ["hdus", "datasets", "groups"]) for (const member of file[kind] || []) {const name = member.path || member.selector?.name || `HDU ${member.selector?.index}`; tree.append(el("div", "", `${name}${member.data ? ` · ${member.data.dtype} [${member.data.shape.join(" × ")}] · ${member.data.units || "units not specified"}` : ""}`));} result.append(tree);
    }
    const missing = [];
    const numeric = node => {
      if (!node) return false; if (/^(?:float|int|uint|complex)/.test(node.dtype || "")) return true;
      const types = (Array.isArray(node.type) ? node.type : [node.type]).filter(type => type !== "null");
      return types.length === 1 && (["number", "integer"].includes(types[0]) || types[0] === "array" && numeric(node.items));
    };
    for (const collection of ["hdus", "datasets"]) for (const [index, member] of (inspection[collection] || []).entries()) {
      const name = member.path || member.name || member.selector?.name || `HDU ${index}`;
      if (numeric(member.data) && !canonicalUnit(member.data.units) && !["declared", "asserted", "conflicting"].includes(member.data.unitStatus)) missing.push({path: [collection, index, "data"], label: name});
      for (const [columnName, column] of Object.entries(member.columns || {})) if (numeric(column) && !canonicalUnit(column.units) && !["declared", "asserted", "conflicting"].includes(column.unitStatus)) missing.push({path: [collection, index, "columns", columnName], label: `${name}.${columnName}`});
    }
    for (const column of inspection.columns || []) if (numeric(column) && !canonicalUnit(column.units || column.unit) && !["declared", "asserted", "conflicting"].includes(column.unitStatus)) missing.push({path: ["columns", column.name], label: column.name});
    for (const option of inspection.unitDeclarationOptions || []) if (Array.isArray(option.path) && !missing.some(item => JSON.stringify(item.path) === JSON.stringify(option.path))) missing.push({path: option.path, label: `${option.label}${option.expectedUnits ? ` · needs ${option.expectedUnits}` : ""}`});
    if (missing.length) {
      const details = el("details", "source-unit-declarations"), entries = new Map(); details.append(el("summary", "", `${missing.length} numeric ${missing.length === 1 ? "field has" : "fields have"} no units`));
      details.append(el("p", "muted", "If you know these units, declare them here. They remain marked as your declaration; the original file is unchanged."));
      const rows = el("div", "source-unit-fields");
      const confirmLabel = el("label", "check-label"), acknowledge = el("input"); acknowledge.type = "checkbox"; confirmLabel.append(acknowledge, el("span", "", "I have checked these units")); const apply = btn("Confirm units", "check"); apply.disabled = true;
      const update = () => {apply.disabled = !acknowledge.checked || ![...entries.values()].some(item => canonicalUnit(item.units));};
      for (const field of missing) {const label = el("label", "", field.label); label.append(unitInput({doc, label: `${field.label} declared units`, onChange: units => {entries.set(JSON.stringify(field.path), {path: field.path, units}); update();}})); rows.append(label);}
      acknowledge.addEventListener("change", update);
      apply.addEventListener("click", async () => {const started = operationEpoch(), requestId = ++inspectionRequest; inspecting = true; use.disabled = true; apply.disabled = true; status.textContent = "Saving your unit declarations…"; try {const created = await api(`/api/trail/sources/${source.id}/units`, {method: "POST", body: {acknowledged: true, units: [...entries.values()].filter(item => canonicalUnit(item.units))}}); const next = await inspect(created.source.id, configuredPort()); if (!current(started) || requestId !== inspectionRequest) return; selected = next; showInspection(next); inspectionStatus(mode === "run" ? "Units confirmed. Select Use for runs to bind the new private snapshot. The original data is unchanged." : "Units confirmed. Select Keep test sample to use this new private snapshot. The original data is unchanged.");} catch (error) {if (current(started) && requestId === inspectionRequest && error.name !== "AbortError") {status.textContent = error.message; update();}} finally {if (current(started) && requestId === inspectionRequest) {inspecting = false; refreshUse();}}});
      details.append(rows, confirmLabel, apply); result.append(details);
    }
  }
  function clearUnboundInspection() {
    showSavedStatus();
    selected = null; result.replaceChildren(); observedLabel.hidden = true; use.disabled = true;
  }
  async function create(body, upload) {
    if (inspecting) return; const started = operationEpoch(), requestId = ++inspectionRequest; inspecting = true; clearUnboundInspection(); status.textContent = "Inspecting data…";
    try {
      const created = await api(upload ? "/api/trail/sources/upload" : "/api/trail/sources", {method: "POST", body, upload});
      if (!sourceId(created.source?.id)) throw new Error("The source service returned an invalid data binding.");
      const data = await inspect(created.source.id, configuredPort()); if (!current(started) || requestId !== inspectionRequest) return; selected = data; showInspection(data); observedLabel.hidden = !data.suggestedPort; observed.checked = !configuredPort(); inspectionStatus("Ready. Review the structure and units.");
    } catch (error) {if (current(started) && requestId === inspectionRequest && error.name !== "AbortError") status.textContent = error.message;} finally {if (current(started) && requestId === inspectionRequest) {inspecting = false; refreshUse();}}
  }
  function input(label, type = "text", placeholder = "") {const field = el("label", "", label), control = el("input"); control.type = type; control.placeholder = placeholder; field.append(control); return {field, control};}
  const catalogue = workspaceId => api(`/api/trail/sources/catalog${workspaceId ? `?workspaceSessionId=${encodeURIComponent(workspaceId)}` : ""}`);
  function configureCatalogueItem(container, item, workspaceId) {
    const binding = sourceBinding(item, workspaceId);
    container.replaceChildren(el("strong", "", item.label));
    const planeRange = item.planeRange?.kind === "fits-plane-range-v1" && item.kind === "image-layer";
    if (!planeRange && item.availability !== "selection_required") {create(binding); return;}
    const submit = (label, fields, read, target = container) => {
      const action = btn(label, "search");
      const run = () => {
        if (inspecting) return;
        try {create({...binding, selection: read()});}
        catch (error) {clearUnboundInspection(); status.textContent = error.message;}
      };
      for (const field of fields) {
        target.append(field.field);
        field.control.addEventListener("keydown", event => {if (event.key === "Enter") {event.preventDefault(); run();}});
      }
      action.addEventListener("click", run); target.append(action);
    };
    if (planeRange) {
      const whole = btn("Use whole FITS file", "database");
      whole.addEventListener("click", () => create(binding)); container.append(whole);
      const range = el("details", "source-plane-range");
      range.append(el("summary", "", "Select spectral planes"),
        el("p", "muted", "For single-image FITS cubes; this keeps the sky and spectral coordinates."));
      const start = input("Start plane · zero-based", "number"), stop = input("Stop plane · exclusive", "number"), step = input("Stride", "number");
      start.control.value = "0"; step.control.value = "1";
      for (const field of [start, stop, step]) {field.control.step = "1"; field.control.min = field === start ? "0" : "1";}
      container.append(range);
      const fieldGroup = el("div", "source-picker-content"); range.append(fieldGroup);
      submit("Inspect selected planes", [start, stop, step], () => planeRangeSelection(start.control.value, stop.control.value, step.control.value), fieldGroup);
    } else if (item.selection?.kind === "sky-region") {
      const ra = input("RA · deg", "number"), dec = input("Dec · deg", "number"), fov = input("Field of view · deg", "number");
      for (const field of [ra, dec, fov]) field.control.step = "any";
      fov.control.value = "0.02";
      submit("Inspect region", [ra, dec, fov], () => regionSelection(ra.control.value, dec.control.value, fov.control.value));
    } else if (item.selection?.kind === "catalog-query" && item.kind !== "image-layer") {
      const columns = input("Columns · comma separated", "text"), limit = input("Rows", "number");
      columns.control.value = (item.columns || []).map(column => column.name).filter(Boolean).join(", ");
      limit.control.value = "100"; limit.control.min = "1"; limit.control.max = "5000";
      const fields = [columns, limit];
      if (item.selection.coneSearch === true) {
        const ra = input("Cone RA · deg", "number"), dec = input("Cone Dec · deg", "number"), radius = input("Cone radius · arcsec", "number");
        for (const field of [ra, dec, radius]) field.control.step = "any";
        const cone = el("details", "source-query-cone");
        cone.append(el("summary", "", "Filter by sky region"), ra.field, dec.field, radius.field);
        submit("Inspect rows", fields, () => {
          const selection = catalogSelection(columns.control.value, Number(limit.control.value));
          const region = coneSelection(ra.control.value, dec.control.value, radius.control.value);
          return region ? {...selection, cone: region} : selection;
        });
        const action = container.querySelector("button"); container.insertBefore(cone, action);
        for (const field of [ra, dec, radius]) field.control.addEventListener("keydown", event => {
          if (event.key === "Enter") {event.preventDefault(); action.click();}
        });
      } else submit("Inspect rows", fields, () => catalogSelection(columns.control.value, Number(limit.control.value)));
    } else status.textContent = "This layer does not expose a supported data selection.";
  }
  async function renderTab() {
    const renderId = ++tabRender;
    content.replaceChildren(); status.textContent = ""; for (const control of tabs.children) control.setAttribute("aria-pressed", String(control.dataset.tab === activeTab));
    if (activeTab === "upload") {const file = input("Local file", "file"); file.control.accept = ".fits,.fit,.fts,.h5,.hdf5,.csv,.json"; file.control.addEventListener("change", () => {const chosen = file.control.files?.[0]; if (chosen) create(undefined, chosen);}); content.append(file.field);}
    if (activeTab === "url") {
      const url = input("Data URL", "url", "https://…"), token = input("Bearer token · optional", "password"); token.control.autocomplete = "off"; token.control.maxLength = 8192; url.control.maxLength = 4096;
      const fetchButton = btn("Inspect URL", "search"); fetchButton.addEventListener("click", async () => {let value; try {value = new URL(url.control.value); if (!["http:", "https:"].includes(value.protocol) || value.username || value.password || token.control.value && value.protocol !== "https:") throw new Error();} catch {status.textContent = "Use a public HTTP(S) URL. A bearer token requires HTTPS."; return;} const bearerToken = token.control.value; token.control.value = ""; await create({kind: "url", url: value.href, ...(bearerToken ? {bearerToken} : {})});});
      content.append(url.field, token.field, el("small", "muted", "The token is used once to fetch this file and is never saved in the pipeline."), fetchButton);
    }
    if (activeTab === "files") {
      const path = input("Folder", "text", "/arc/home/…"), locations = el("div", "source-locations"), files = el("div", "source-files"); path.control.value = "/arc";
      async function browse(location) {const started = operationEpoch(); status.textContent = "Loading files…"; files.replaceChildren(); try {const tree = await api("/api/ide/tree", {method: "POST", body: {path: location, depth: 0, directories_only: false}}); if (!current(started) || activeTab !== "files") return; path.control.value = tree.path || location; status.textContent = ""; if (location !== "/arc" && location !== "/vault") {const up = btn("Parent folder", "folder", "ghost"); up.addEventListener("click", () => browse(location.slice(0, location.lastIndexOf("/")) || "/arc")); files.append(up);} for (const item of tree.children || []) {if (!["file", "directory"].includes(item.kind)) continue; const row = btn(item.name, item.kind === "directory" ? "folder" : "database", "source-file"); row.title = item.path; row.addEventListener("click", () => item.kind === "directory" ? browse(item.path) : create({kind: "storage", path: item.path})); files.append(row);} if (!(tree.children || []).length) files.append(el("p", "muted", "No files in this folder."));} catch (error) {if (current(started) && error.name !== "AbortError") status.textContent = error.message;}}
      for (const [name, location] of [["ARC", "/arc"], ["Projects", "/arc/projects"], ["Vault", "/vault"]]) {const control = btn(name, "folder", "ghost"); control.addEventListener("click", () => browse(location)); locations.append(control);} const go = btn("Browse", "search"); go.addEventListener("click", () => browse(path.control.value)); path.control.addEventListener("keydown", event => {if (event.key === "Enter") {event.preventDefault(); browse(path.control.value);}}); content.append(locations, path.field, go, files); browse("/arc");
    }
    if (activeTab === "silken") {
      const query = input("Find a layer or catalogue", "search"), choices = el("div", "source-files"), workspaceLabel = el("label", "", "Saved workspace"), workspace = el("select");
      workspace.setAttribute("aria-label", "SILKEN saved workspace"); workspaceLabel.append(workspace); content.append(workspaceLabel, query.field, choices);
      let inventory = {items: []}, catalogRequest = 0;
      function render() {
        choices.replaceChildren();
        for (const item of inventory.items || []) {
          if (!`${item.label} ${item.kind}`.toLowerCase().includes(query.control.value.toLowerCase())) continue;
          const card = el("div", "source-catalogue-item"), choose = btn(item.label, item.kind === "image-layer" ? "eye" : "database", "source-file"); choose.title = `${item.scope || "SILKEN"} · ${item.kind}`;
          choose.addEventListener("click", () => configureCatalogueItem(card, item, workspace.value));
          card.append(choose, el("small", "muted", `${item.kind} · ${item.scope || "SILKEN"}`)); choices.append(card);
        }
        if (!choices.children.length) choices.append(el("p", "muted", "No matching layers or catalogues in this workspace."));
      }
      async function loadCatalogue() {
        const requestId = ++catalogRequest, workspaceId = workspace.value || ""; status.textContent = "Loading SILKEN data…"; choices.replaceChildren();
        try {
          const response = await catalogue(workspaceId);
          if (renderId !== tabRender || requestId !== catalogRequest || activeTab !== "silken") return;
          inventory = response; workspace.replaceChildren(); const currentWorkspace = el("option", "", "Current saved workspace"); currentWorkspace.value = ""; workspace.append(currentWorkspace);
          for (const item of response.workspaces || []) {if (!item.id) continue; const option = el("option", "", item.label || item.id); option.value = item.id; workspace.append(option);}
          workspace.value = workspaceId; workspaceLabel.hidden = workspace.children.length < 2; status.textContent = ""; render();
        } catch (error) {if (renderId === tabRender && requestId === catalogRequest && error.name !== "AbortError") status.textContent = error.message;}
      }
      workspace.addEventListener("change", loadCatalogue); query.control.addEventListener("input", render); await loadCatalogue();
    }
  }
  use.addEventListener("click", () => {
    if (!selected || !chosenTask || use.disabled) return;
    const source = selected.source, suggested = observed.checked ? selected.suggestedPort : null;
    onBind(chosenTask.id, {sourceId: source.id, label: String(source.label || "Data sample").slice(0, 120)}, mode, suggested); dialog.close(); onStatus(mode === "sample" ? "Test sample saved. Check its path without running tools." : "Data bound to this pipeline input.");
  });
  async function check(task) {
    const state = getState(), sample = state.samples[task.id]; if (!sample) return open(task, "sample");
    const started = operationEpoch(), revision = state.revision; onStatus("Checking sample types, units and file structure…");
    try {
      const self = await inspect(sample.sourceId, task.outputs[0]); if (!current(started) || getState().revision !== revision) return;
      self.compatibility = labelledCompatibility(self.compatibility, task.outputs[0]);
      const first = {}, summary = [...(self.compatibility?.issues || [])];
      for (const edge of state.graph.connections.filter(edge => edge.from.task === task.id)) {
        if (self.compatibility?.status !== "compatible") first[edgeKey(edge)] = self.compatibility;
        else if (!edge.from.path?.length && !edge.to.path?.length && !edge.conversion) {const target = state.graph.tasks.find(tool => tool.id === edge.to.task)?.inputs.find(port => port.name === edge.to.input); const checked = await inspect(sample.sourceId, target); checked.compatibility = labelledCompatibility(checked.compatibility, target); first[edgeKey(edge)] = checked.compatibility; summary.push(...(checked.compatibility?.issues || []));}
        else first[edgeKey(edge)] = {status: "unverified", issues: [{message: "This projection or conversion is checked from its declared contract; no transformed sample was executed."}]};
        if (!current(started) || getState().revision !== revision) return;
      }
      const preview = previewPaths(state.graph, task.id, first, state.validation || localValidation(state.graph, state.baseTypes), self.compatibility?.status); onPreview({...preview, taskId: task.id, label: sample.label, issues: summary});
      onStatus("Sample checked. Solid paths use inspected data; dashed paths use declared contracts. No science job was run.");
    } catch (error) {if (current(started) && error.name !== "AbortError") onStatus(error.message, true);}
  }
  function open(task, nextMode = "run") {
    showSavedStatus(); epoch++; inspecting = false; chosenTask = clone(task); mode = nextMode; selected = null; use.disabled = true; result.replaceChildren(); observedLabel.hidden = true; title.textContent = nextMode === "sample" ? "Choose test sample" : "Choose pipeline data"; renderMode(); if (!dialog.open) dialog.showModal(); renderTab();
    const binding = mode === "sample" ? getState().samples[task.id]?.sourceId : getState().configuration.parameters[task.id]?.sourceId;
    if (sourceId(binding)) {const started = operationEpoch(), requestId = ++inspectionRequest; showSavedStatus("Checking saved source."); inspect(binding, configuredPort()).then(data => {if (!current(started) || requestId !== inspectionRequest) return; showSavedStatus(); selected = data; showInspection(data); observedLabel.hidden = !data.suggestedPort; observed.checked = false; inspectionStatus(""); refreshUse();}).catch(error => {if (current(started) && requestId === inspectionRequest && error.name !== "AbortError") showSavedStatus(error.message);});}
  }
  function openCatalogueItem(task, item, workspaceId) {
    showSavedStatus(); epoch++; tabRender++; inspecting = false; chosenTask = clone(task); selected = null; mode = "run"; activeTab = "silken";
    use.disabled = true; content.replaceChildren(); result.replaceChildren(); observedLabel.hidden = true;
    status.textContent = ""; title.textContent = "Configure pipeline source"; renderMode();
    modeRow.hidden = true; tabs.hidden = true;
    if (!dialog.open) dialog.showModal();
    configureCatalogueItem(content, item, workspaceId);
  }
  dialog.addEventListener("close", () => {
    epoch++; inspecting = false; modeRow.hidden = false; tabs.hidden = false;
  });
  function inspector(task) {
    const root = el("div", "source-controls"), binding = getState().configuration.parameters[task.id]?.sourceId, sample = getState().samples[task.id];
    const bind = btn(binding ? "Change run data" : "Choose run data", "database"), choose = btn(sample ? "Change sample" : "Test sample", "flask", "ghost"); bind.addEventListener("click", () => open(task, "run")); choose.addEventListener("click", () => open(task, "sample")); root.append(bind, choose);
    if (binding) root.append(el("small", "muted", "Run data bound privately."));
    if (sample) {const checkButton = btn("Check path", "activity"), clear = btn("", "close", "icon-button ghost"); checkButton.addEventListener("click", () => check(task)); clear.setAttribute("aria-label", "Remove test sample"); clear.addEventListener("click", () => onBind(task.id, null, "sample")); root.append(el("small", "muted", `Sample: ${sample.label}`), checkButton, clear);}
    return root;
  }
  return {open, openCatalogueItem, catalogue, check, inspector, reset: () => {epoch++; csrf = ""; csrfOwner = null; chosenTask = null; selected = null; inspecting = false; content.replaceChildren(); result.replaceChildren(); if (dialog.open) dialog.close();}, inspect};
}
