import {button, element, icon, svg} from "./ui.js";
import {SOURCE_MIME} from "./source-palette.js";
import {edgeKey, outputKey, outputLabel, outputChildren, resolveOutput, resolveInput, inputKey, inputLabel, formatOutputPath, OUTPUT_PATH_LIMIT} from "./graph-model.js";

const shortErrors = {
  numeric_mismatch_ack_required: "Choose how to handle numeric types", numeric_mismatch: "Numeric types differ", conversion_unavailable: "Converter needs updating", conversion_invalid: "Invalid converter",
  type_mismatch: "Incompatible types", semanticType_mismatch: "Incompatible data kinds", semantic_mismatch: "Incompatible data kinds",
  mediaType_mismatch: "Different file formats", media_mismatch: "Different file formats", units_mismatch: "Different units",
  nestedSchema_mismatch: "Different schemas", cardinality_mismatch: "Different counts", cardinality_unknown: "Count unspecified",
  path_invalid: "Invalid field path", path_missing: "Field is absent from schema", path_type: "Invalid field traversal", projection_required: "Declare the field type", projection_mismatch: "Field type differs from schema", nullable_mismatch: "Input does not accept null",
  optional_output: "Input needs a value", cycle: "Connection makes a loop", duplicate_binding: "Input already connected", missing_port: "Port removed",
};
export const shortError = error => shortErrors[error?.code] || String(error?.message || "Incompatible connection").slice(0, 65);

export function createCanvas({document: doc = document, viewport, stage, nodes, edges, empty, onSelect, onMove, onConnect, onAdd, onAddSource = () => {}, onDisconnect, onNotice, onAddPath = () => {}, onConversion = () => {}, typeLabel}) {
  let graph = {tasks: [], connections: [], externalInputs: []}, positions = {}, validation = {connections: []}, extraOutputs = [];
  let selected = null, wire = null, drag = null, frame = 0, ignoreReleaseClick = false, samplePreview = null;
  const nodeElements = new Map(), portElements = new Map(), expanded = new Set(), knownRoots = new Set(), knownPaths = new Set(), searches = new Map(), rowLimits = new Map(), inputIndexes = new Map();
  const dotEndpoints = new WeakMap();
  const samePrefix = (path, prefix) => prefix.length <= path.length && prefix.every((token, index) => token === path[index]);
  const rootKey = (task, output) => outputKey({task, output});
  const el = (tag, className, text) => element(tag, className, text, doc);
  const point = event => {
    const rect = stage.getBoundingClientRect();
    return {x: event.clientX - rect.left, y: event.clientY - rect.top};
  };
  const path = (from, to) => {
    const reach = Math.max(55, Math.min(180, Math.abs(to.x - from.x) * .45));
    return `M ${from.x} ${from.y} C ${from.x + reach} ${from.y}, ${to.x - reach} ${to.y}, ${to.x} ${to.y}`;
  };
  function anchor(task, kind, name, from = null) {
    let port;
    if (kind === "output") {
      const path = [...(from?.path || [])];
      do {port = portElements.get("out:" + outputKey({task, output: name, path})); if (port || !path.length) break; path.pop();} while (true);
    } else {
      const path = [...(from?.path || [])];
      do {port = portElements.get("in:" + inputKey({task, input: name, path})); if (port || !path.length) break; path.pop();} while (true);
    }
    if (port) {
      const rect = port.getBoundingClientRect(), base = stage.getBoundingClientRect();
      return {x: rect.left - base.left + rect.width / 2, y: rect.top - base.top + rect.height / 2};
    }
    const position = positions[task];
    return position ? {x: position.x + (kind === "output" ? 238 : 0), y: position.y + 26} : null;
  }
  function bounds() {
    const entries = Object.entries(positions);
    stage.style.width = Math.max(viewport.clientWidth, 950, ...entries.map(([id, p]) => p.x + (nodeElements.get(id)?.getBoundingClientRect().width || 238) + 100)) + "px";
    stage.style.height = Math.max(viewport.clientHeight, 680, ...entries.map(([id, p]) => p.y + (nodeElements.get(id)?.getBoundingClientRect().height || 280) + 100)) + "px";
  }
  function draw() {
    frame = 0;
    const focusedKey = doc.activeElement?.closest?.(".edge")?.dataset.connectionKey;
    edges.replaceChildren();
    graph.connections.forEach((connection, index) => {
      const from = anchor(connection.from.task, "output", connection.from.output, connection.from);
      const to = anchor(connection.to.task, "input", connection.to.input, connection.to);
      if (!from || !to) return;
      const result = validation.connections?.find(item => item.index === index);
      const state = result?.status || (result ? result.compatible ? "compatible" : "incompatible" : "pending");
      const invalid = state === "incompatible", warning = state === "warning";
      const key = edgeKey(connection), offer = result?.offer;
      const description = invalid ? shortError(result.errors?.[0]) : warning ? connection.allowNumericMismatch ? "Numeric types differ; passed unchanged" : "Choose how to handle numeric types" : state === "pending" ? "Checking connection" : connection.conversion ? "Converter added; declared types compatible" : "Compatible";
      const group = svg("g", {class: "edge" + (invalid ? " invalid" : warning ? " warning" : state === "pending" ? " pending" : "") + (selected?.edge === key ? " selected" : ""), tabindex: 0, role: "button", "aria-label": `${outputLabel(connection.from)} to ${inputLabel(connection.to)}: ${description}${connection.conversion && offer ? ". " + offer.sourceLabel + " to " + offer.targetLabel : ""}`, "data-connection-index": index, "data-connection-key": key, "data-compatible": result ? String(result.compatible) : "pending", "data-status": state}, doc);
      if (samplePreview) {const preview = samplePreview.edges[key]; group.classList.add(preview ? `sample-${preview.status}` : "sample-muted"); if (preview) group.setAttribute("data-sample-status", preview.status);}
      const gap = to.x - from.x, midpoint = {x: (from.x + to.x) / 2, y: (from.y + to.y) / 2};
      let d = path(from, to);
      // A close or backwards connection needs a short detour to keep its control outside the tool cards.
      if (gap < 58) {
        const sourceTop = positions[connection.from.task]?.y || 24, targetTop = positions[connection.to.task]?.y || 24;
        const top = Math.min(sourceTop, targetTop);
        midpoint.y = top >= 58 ? top - 28 : Math.max(sourceTop + (nodeElements.get(connection.from.task)?.getBoundingClientRect().height || 130), targetTop + (nodeElements.get(connection.to.task)?.getBoundingClientRect().height || 130)) + 28;
        d = path(from, midpoint) + " " + path(midpoint, to);
      }
      const available = Math.max(24, gap - 22);
      group.append(svg("path", {d, class: "edge-hit"}, doc), svg("path", {d, class: "edge-path"}, doc));
      const title = svg("title", {}, doc); title.textContent = description + (connection.conversion && offer ? ": " + offer.sourceLabel + " → " + offer.targetLabel + ". Select to edit or remove the converter." : ". Select to add operations or inspect this connection."); group.append(title);
      if (!connection.conversion) {
        const add = svg("g", {class: "connection-add", "aria-hidden": "true"}, doc);
        add.append(svg("circle", {class: "conversion-hit", cx: midpoint.x, cy: midpoint.y, r: 14}, doc),
          svg("circle", {class: "connection-add-ring", cx: midpoint.x, cy: midpoint.y, r: 6}, doc),
          svg("path", {class: "connection-add-mark", d: "M " + (midpoint.x - 2.5) + " " + midpoint.y + " h 5 M " + midpoint.x + " " + (midpoint.y - 2.5) + " v 5"}, doc));
        group.append(add);
      }
      if (connection.conversion) {
        group.setAttribute("data-conversion", connection.conversion.kind);
        const dot = svg("g", {class: "conversion-node", "aria-hidden": "true"}, doc);
        dot.append(
          svg("circle", {class: "conversion-hit", cx: midpoint.x, cy: midpoint.y, r: 17}, doc),
          svg("circle", {class: "conversion-ring", cx: midpoint.x, cy: midpoint.y, r: 10}, doc),
          svg("circle", {class: "conversion-dot", cx: midpoint.x, cy: midpoint.y, r: 5.5}, doc),
        );
        dot.addEventListener("click", event => {
          event.stopPropagation(); onSelect({edge: key});
          const base = stage.getBoundingClientRect();
          onConversion(key, {clientX: base.left + midpoint.x, clientY: base.top + midpoint.y});
        });
        group.append(dot);
      } else if (invalid || warning || connection.from.path?.length) {
        const text = invalid ? shortError(result.errors?.[0]) : warning ? connection.allowNumericMismatch ? "Numeric types differ · unchanged" : "Numeric types differ · choose conversion" : connection.from.output + formatOutputPath(connection.from.path);
        if ((invalid || warning) && available < text.length * 6 + 16) {
          const badge = svg("g", {class: "connection-badge"}, doc);
          badge.append(svg("rect", {x: midpoint.x - 12, y: midpoint.y - 31, width: 24, height: 24, rx: 12}, doc));
          const mark = svg("text", {x: midpoint.x, y: midpoint.y - 15}, doc); mark.textContent = "!"; badge.append(mark); group.append(badge);
        } else if (available >= 70) {
          const label = svg("text", {x: midpoint.x, y: midpoint.y - 11}, doc), limit = Math.min(58, Math.floor(available / 6));
          label.textContent = text.length > limit ? text.slice(0, limit - 1) + "…" : text; group.append(label);
        }
      }
      group.addEventListener("click", event => {event.stopPropagation(); onSelect({edge: key}); const base = stage.getBoundingClientRect(); onConversion(key, {clientX: base.left + midpoint.x, clientY: base.top + midpoint.y});});
      group.addEventListener("keydown", event => {
        if (["Enter", " "].includes(event.key)) {event.preventDefault(); event.stopPropagation(); onSelect({edge: key}); const base = stage.getBoundingClientRect(); onConversion(key, {clientX: base.left + midpoint.x, clientY: base.top + midpoint.y});}
        if (["Backspace", "Delete"].includes(event.key)) {event.preventDefault(); onDisconnect(key);}
      });
      edges.append(group);
      if (focusedKey === key) group.focus({preventScroll: true});
    });
    if (wire) {
      const active = wire.endpoint, output = wire.direction === "output";
      const start = anchor(active.task, wire.direction, output ? active.output : active.input, active);
      if (start) {
        const end = wire.point || {x: start.x + (output ? 80 : -80), y: start.y};
        edges.append(svg("path", {d: output ? path(start, end) : path(end, start), class: "draft-wire"}, doc));
      }
    }
  }
  function queueDraw() {if (!frame) frame = requestAnimationFrame(draw);}
  function clearWire() {
    wire = null;
    for (const port of portElements.values()) port.classList.remove("connecting");
    onNotice("");
    queueDraw();
  }
  function activateDot(endpoint, direction, event) {
    if (ignoreReleaseClick) return;
    if (wire && wire.direction !== direction) {finishWire(endpoint, direction, event); return;}
    clearWire();
    wire = {endpoint, direction, point: null, start: null, moved: false};
    if (event?.type === "pointerdown") wire.point = wire.start = point(event);
    portElements.get(direction === "output" ? "out:" + outputKey(endpoint) : "in:" + inputKey(endpoint))?.classList.add("connecting");
    onNotice(direction === "output" ? "Choose an input, or drag to its dot. Escape cancels." : "Choose an output, or drag to its dot. Escape cancels.");
    queueDraw();
  }
  function finishWire(endpoint, direction, event) {
    if (!wire || wire.direction === direction) return;
    const from = direction === "output" ? endpoint : wire.endpoint;
    const to = direction === "input" ? endpoint : wire.endpoint;
    if (event?.type === "pointerup" || event?.type === "pointerdown") {ignoreReleaseClick = true; requestAnimationFrame(() => {ignoreReleaseClick = false;});}
    clearWire();
    const rect = portElements.get("in:" + inputKey(to))?.getBoundingClientRect();
    onConnect(from, to, {clientX: direction === "input" && Number.isFinite(event?.clientX) ? event.clientX : rect?.left, clientY: direction === "input" && Number.isFinite(event?.clientY) ? event.clientY : rect?.bottom});
  }

  function inputEndpoint(task, name, path = []) {return {task, input: name, ...(path.length ? {path} : {})};}
  function portDot(task, port, direction, reference = {task: task.id, output: port.name}) {
    const dot = button("", null, `port-dot ${direction}`, doc);
    dot.dataset.task = task.id; dot.dataset.port = port.name; dot.dataset.direction = direction;
    const target = inputEndpoint(task.id, port.name, reference.path);
    const selected = direction === "output" ? resolveOutput(port, reference) : resolveInput(port, target);
    const label = direction === "output" ? outputLabel(reference) : inputLabel(target);
    const declared = direction === "output" && reference.path?.length && !selected.known && !selected.errors.length;
    const kind = selected.port ? typeLabel(selected.port) + (selected.port.nullable ? " · nullable" : "") + (declared ? " · declared type" : "") : "Type needed";
    dot.setAttribute("aria-label", `${direction === "input" ? "Input" : "Output"} ${label}, ${kind}`); dot.title = `${label} · ${kind}`;
    if (direction === "input" && !target.path?.length && graph.externalInputs.some(binding => binding.task === task.id && binding.input === port.name)) dot.classList.add("external");
    dot.dataset.path = JSON.stringify(reference.path || []);
    const endpoint = direction === "output" ? reference : target;
    dotEndpoints.set(dot, {endpoint, direction});
    dot.addEventListener("pointerdown", event => {
      if (event.button !== 0) return;
      event.preventDefault(); event.stopPropagation(); activateDot(endpoint, direction, event);
    });
    dot.addEventListener("click", event => {
      event.stopPropagation();
      if (event.detail === 0 || wire?.direction !== direction) activateDot(endpoint, direction, event);
    });
    portElements.set(direction === "output" ? "out:" + outputKey(endpoint) : "in:" + inputKey(endpoint), dot);
    return dot;
  }
  function sourceReferences(task, port, direction = "output") {
    const references = new Map();
    if (direction === "input") {
      for (const to of graph.connections.map(edge => edge.to)) {
        if (to.task !== task.id || to.input !== port.name || !to.path?.length) continue;
        references.set(inputKey(to), {task: task.id, output: port.name, path: to.path});
      }
      for (const ref of inputIndexes.get(rootKey(task.id, port.name))?.values() || []) references.set(fieldKey("input", ref), ref);
      return [...references.values()];
    }
    for (const reference of [...graph.connections.map(edge => edge.from), ...extraOutputs]) {
      if (reference.task === task.id && reference.output === port.name && reference.path?.length) references.set(outputKey(reference), reference);
    }
    return [...references.values()];
  }
  const fieldKey = (direction, reference) => (direction === "input" ? "in:" : "") + outputKey(reference) + (reference.examples?.length ? ":schema:" + reference.examples.join(",") : "");
  const fieldLabel = reference => reference.examples?.length
    ? reference.task + "." + reference.output + reference.path.map((token, i) => reference.examples.includes(i) ? "[item]" : formatOutputPath([token])).join("")
    : outputLabel(reference);
  function childReferences(task, port, reference, sources) {
    const path = reference.path, examples = reference.examples;
    const values = new Map(), parent = outputChildren(port, path);
    for (const child of parent.children) values.set(JSON.stringify(child.path), {task: task.id, output: port.name, path: child.path, ...(examples?.length ? {examples} : {})});
    if (!examples?.length) for (const saved of sources) {
      if (saved.path.length <= path.length || !samePrefix(saved.path, path)) continue;
      const childPath = saved.path.slice(0, path.length + 1), exact = saved.path.length === childPath.length;
      const key = JSON.stringify(childPath);
      if (exact || !values.has(key)) values.set(key, exact ? saved : {task: task.id, output: port.name, path: childPath});
    }
    const children = [...values.values()];
    if (parent.itemIndex != null) children.push({task: task.id, output: port.name, path: [...path, parent.itemIndex], examples: [...(examples || []), path.length]});
    return {parent, children};
  }
  function toggleBranch(reference, direction, force, focusField = false) {
    const key = fieldKey(direction, reference), open = force ?? !expanded.has(key);
    open ? expanded.add(key) : expanded.delete(key); renderNodes();
    const toggle = [...nodes.querySelectorAll("[data-port-branch]")].find(node => node.dataset.portBranch === key);
    (focusField ? toggle?.parentElement.querySelector(".nested-output-label") : toggle)?.focus({preventScroll: true});
  }
  function fieldTree(task, port, direction) {
    const output = direction === "output", root = {task: task.id, output: port.name, path: []};
    const key = fieldKey(direction, root), panel = el("section", "node-field-tree " + (output ? "output-tree" : "input-tree"));
    panel.dataset[output ? "outputTree" : "inputTree"] = key;
    panel.setAttribute("aria-label", direction + " " + port.name + " structure");
    const list = el("div", "output-tree-list"); list.setAttribute("role", "tree"); list.setAttribute("aria-label", `Fields of ${direction} ${task.id}.${port.name}`);
    const search = el("input", "output-field-search"); search.type = "search"; search.value = searches.get(key) || ""; search.placeholder = "Find a field"; search.setAttribute("aria-label", `Find fields in ${task.id}.${port.name}`); panel.append(list, search);
    const sources = sourceReferences(task, port, direction);
    const rootDetails = childReferences(task, port, root, sources);
    function inputIndexControl(reference) {
      const row = el("div", "input-array-index");
      const input = el("input"); input.type = "text"; input.inputMode = "numeric"; input.placeholder = "Item index";
      input.setAttribute("aria-label", `Item index for input ${fieldLabel(reference)}`);
      const add = button("Add index", "plus", "ghost", doc);
      const choose = () => {
        const value = input.value.trim(), index = Number(value);
        if (!/^\d+$/.test(value) || !Number.isSafeInteger(index)) {onNotice("Enter a nonnegative integer item index."); return;}
        const path = [...reference.path, index], selected = resolveInput(port, inputEndpoint(task.id, port.name, path));
        if (!selected.port || selected.errors.length) {onNotice("This index is not defined by the input array schema."); return;}
        const ref = {task: task.id, output: port.name, path}, key = rootKey(task.id, port.name);
        const list = inputIndexes.get(key) || new Map();
        list.set(JSON.stringify(path), ref); inputIndexes.set(key, list);
        if (reference.path.length) expanded.add(fieldKey("input", reference));
        renderNodes();
        portElements.get("in:" + inputKey(inputEndpoint(task.id, port.name, path)))?.focus({preventScroll: true});
      };
      input.addEventListener("keydown", event => {if (event.key === "Enter") {event.preventDefault(); choose();}});
      add.addEventListener("click", choose);
      row.append(input, add); return row;
    }
    function renderRows() {
      list.replaceChildren();
      for (const id of portElements.keys()) if (id.startsWith((output ? "out:" + key : key) + ":")) portElements.delete(id);
      const term = search.value.trim().toLowerCase(), stack = [...rootDetails.children].reverse(), rows = [];
      const limit = rowLimits.get(key) || 40;
      while (stack.length && rows.length <= limit) {
        const reference = stack.pop(), details = childReferences(task, port, reference, sources);
        const selected = output ? resolveOutput(port, reference) : resolveInput(port, inputEndpoint(task.id, port.name, reference.path)), addable = output && !reference.examples?.length && details.parent.canAdd;
        const branch = fieldKey(direction, reference), open = expanded.has(branch);
        const expandable = reference.path.length < OUTPUT_PATH_LIMIT && Boolean(details.children.length || addable);
        if (!term || fieldLabel(reference).toLowerCase().includes(term) || (selected.port?.type || "").includes(term)) rows.push({reference, selected, details, expandable, addable, open});
        if (reference.path.length < OUTPUT_PATH_LIMIT && (term || open)) for (let index = details.children.length - 1; index >= 0; index--) stack.push(details.children[index]);
      }
      for (const {reference, selected, details, expandable, addable, open} of rows.slice(0, limit)) {
        const row = el("div", "output-tree-row" + (selected.errors.length && output && !reference.examples?.length ? " unresolved" : ""));
        row.setAttribute("role", "treeitem"); row.setAttribute("aria-level", String(reference.path.length));
        row.style.setProperty("--field-indent", `${Math.min(reference.path.length - 1, 5) * 4}px`);
        row.dataset[output && !reference.examples?.length ? "outputPath" : "schemaPath"] = JSON.stringify(reference.path);
        if (expandable) row.setAttribute("aria-expanded", String(open));
        const toggle = button("", expandable ? "chevron" : null, "field-expand" + (expandable ? "" : " placeholder"), doc);
        toggle.disabled = !expandable; toggle.dataset.portBranch = fieldKey(direction, reference);
        if (output && !reference.examples?.length) toggle.dataset.outputBranch = outputKey(reference);
        toggle.setAttribute("aria-label", `${open ? "Collapse" : "Expand"} ${fieldLabel(reference)}`);
        if (expandable) toggle.setAttribute("aria-expanded", String(open));
        toggle.addEventListener("click", () => toggleBranch(reference, direction)); row.append(toggle);
        const token = reference.path.at(-1), example = reference.examples?.includes(reference.path.length - 1);
        const name = example ? "Array item" : typeof token === "number" ? `[${token}]` : token === "" ? '""' : token;
        const selectable = output && !reference.examples?.length;
        const label = expandable || selectable ? button(name, null, "nested-output-label", doc) : el("span", "nested-output-label schema-leaf", name);
        label.title = fieldLabel(reference); label.setAttribute("aria-label", `Inspect ${output ? "" : "input "}${fieldLabel(reference)}`);
        if (!expandable && !selectable) label.tabIndex = 0;
        if (expandable) label.setAttribute("aria-expanded", String(open));
        if (expandable || selectable) label.addEventListener("click", () => expandable ? toggleBranch(reference, direction, undefined, true) : onSelect({...reference}));
        const navigate = event => {
          if (expandable && ["ArrowRight", "ArrowLeft"].includes(event.key)) {event.preventDefault(); toggleBranch(reference, direction, event.key === "ArrowRight", true);}
          else if (["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) {
            event.preventDefault(); const labels = [...list.querySelectorAll(".nested-output-label")], current = labels.indexOf(label);
            const next = event.key === "Home" ? 0 : event.key === "End" ? labels.length - 1 : Math.max(0, Math.min(labels.length - 1, current + (event.key === "ArrowDown" ? 1 : -1))); labels[next]?.focus();
          }
        };
        label.addEventListener("keydown", navigate); toggle.addEventListener("keydown", navigate); row.append(label);
        const type = selected.port ? typeLabel(selected.port) : "";
        const units = selected.port?.units, withUnits = units && !type.includes(` · ${units}`) ? type + " · " + units : type;
        const kind = el("small", "nested-output-type", selected.port ? withUnits + (selected.port.nullable ? "?" : "") : selectable ? "Type needed" : "Not declared");
        kind.title = kind.textContent;
        if (reference.projection && !selected.known && !selected.errors.length) {kind.title = "Declared type: " + withUnits; kind.setAttribute("aria-label", kind.title);}
        row.append(kind);
        if (!reference.examples?.length) row.append(portDot(task, port, direction, reference));
        list.append(row);
        if (!output && !term && open && !reference.examples?.length && details.parent.itemIndex != null && reference.path.length < OUTPUT_PATH_LIMIT) list.append(inputIndexControl(reference));
        if (!term && open && addable && reference.path.length < OUTPUT_PATH_LIMIT) {
          const more = button(details.parent.kind === "array" ? "Choose item index…" : "Add nested path…", "plus", "field-add ghost", doc);
          more.style.setProperty("--field-indent", `${Math.min(reference.path.length, 6) * 8}px`);
          more.setAttribute("aria-label", `Add a nested path under ${outputLabel(reference)}`);
          more.addEventListener("click", () => onAddPath({task: task.id, output: port.name, path: [...reference.path, details.parent.kind === "array" ? 0 : ""]}, true)); list.append(more);
        }
      }
      if (!output && rootDetails.parent.itemIndex != null && !term) list.append(inputIndexControl(root));
      if (output && rootDetails.parent.kind === "array" && rootDetails.parent.canAdd && !term) {
        const index = button("Item index", "plus", "field-add output-add-path ghost", doc);
        index.setAttribute("aria-label", "Choose an item index for " + outputLabel(root));
        index.addEventListener("click", () => onAddPath({task: task.id, output: port.name, path: [0]}, true)); list.append(index);
      }
      if (rows.length > limit) {
        const more = button("Show more fields", null, "field-more ghost", doc);
        more.addEventListener("click", () => {
          rowLimits.set(key, limit + 40); renderRows();
          list.querySelectorAll(".nested-output-label")[limit]?.focus({preventScroll: true});
        }); list.append(more);
      }
      if (output && rootDetails.parent.kind !== "array" && rootDetails.parent.canAdd && !term) {
        const add = button("Path", "plus", "output-add-path ghost", doc); add.setAttribute("aria-label", "Add a field path to " + task.id + "." + port.name);
        add.addEventListener("click", () => onAddPath({task: task.id, output: port.name, path: [""]}, true)); list.append(add);
      }
      if (!rows.length) list.append(el("p", "output-fields-empty", term ? "No matching declared fields." : !rootDetails.parent.canAdd ? "This type declares no fields." : output ? "No fields are declared. Add an exact path and its type." : "No fields are declared for this input."));
      bounds(); queueDraw();
    }
    search.addEventListener("input", () => {searches.set(key, search.value); rowLimits.delete(key); renderRows();}); renderRows();
    return panel;
  }
  function renderNodes() {
    nodeElements.clear(); portElements.clear(); nodes.replaceChildren(...graph.tasks.map(renderNode)); empty.hidden = !!graph.tasks.length;
    if (wire) portElements.get(wire.direction === "output" ? "out:" + outputKey(wire.endpoint) : "in:" + inputKey(wire.endpoint))?.classList.add("connecting");
    bounds(); queueDraw();
  }

  function renderNode(task) {
    const node = el("article", "graph-node" + (selected?.task === task.id ? " selected" : "") + (task.adapter === "candiapl.source.v1" ? " source-node" : ""));
    node.dataset.taskId = task.id;
    node.setAttribute("aria-label", `${task.id} ${task.adapter === "candiapl.source.v1" ? "source" : "tool"}`);
    const location = positions[task.id] || {x: 50, y: 60};
    node.style.transform = `translate(${location.x}px, ${location.y}px)`;
    const heading = el("div", "node-heading");
    heading.tabIndex = 0; heading.setAttribute("role", "button"); heading.setAttribute("aria-label", `Move or select ${task.id}. Use arrow keys to move.`);
    const title = el("div"); title.append(el("div", "node-name", task.id), el("div", "node-adapter", task.adapter === "candiapl.source.v1" ? "Data source" : task.adapter));
    heading.append(icon(task.adapter === "candiapl.source.v1" ? "database" : "box", doc), title);
    heading.addEventListener("pointerdown", event => {
      if (event.button !== 0) return;
      event.preventDefault(); event.stopPropagation();
      onSelect({task: task.id});
      drag = {task: task.id, pointer: event.pointerId, start: point(event), origin: {...positions[task.id]}, moved: false};
      heading.setPointerCapture?.(event.pointerId); node.classList.add("dragging");
    });
    heading.addEventListener("keydown", event => {
      if (["Enter", " "].includes(event.key)) {event.preventDefault(); onSelect({task: task.id});}
      const directions = {ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1]};
      const direction = directions[event.key];
      if (direction) {
        event.preventDefault(); const step = event.shiftKey ? 5 : 20;
        onMove(task.id, {x: Math.max(24, positions[task.id].x + direction[0] * step), y: Math.max(24, positions[task.id].y + direction[1] * step)}, true);
      }
    });
    node.append(heading);
    const rows = el("div", "node-ports");
    for (const kind of ["inputs", "outputs"]) {
      const column = el("div", "port-column " + kind);
      for (const port of task[kind]) {
        const group = el("div", "port-group");
        const item = el("div", "port");
        const direction = kind === "inputs" ? "input" : "output";
        const reference = {task: task.id, output: port.name};
        const state = outputChildren(port);
        const hasPaths = direction === "output" && sourceReferences(task, port).length;
        const inspectable = state.children.length || state.itemIndex != null || ["object", "array"].includes(state.kind) || direction === "output" && (state.canAdd || hasPaths);
        const name = el("span", "port-name", port.name), type = el("span", "port-type", typeLabel(port));
        if (inspectable) {
          const root = fieldKey(direction, reference), open = expanded.has(root);
          const toggle = button("", "chevron", "port-expand " + (direction === "output" ? "output-expand" : "input-expand"), doc);
          const label = el("span", "port-expand-label"); label.append(name, type); toggle.append(label);
          toggle.dataset.portBranch = root;
          if (direction === "output") toggle.dataset.outputBranch = root;
          toggle.setAttribute("aria-label", direction === "output" ? `Explore fields of ${task.id}.${port.name}` : `Explore fields of input ${task.id}.${port.name}`);
          toggle.setAttribute("aria-expanded", String(open));
          toggle.addEventListener("click", event => {event.stopPropagation(); toggleBranch(reference, direction);}); item.append(toggle);
        } else item.append(name, type);
        const dot = portDot(task, port, direction);
        item.append(dot); group.append(item);
        if (expanded.has(fieldKey(direction, reference))) group.append(fieldTree(task, port, direction));
        column.append(group);
      }
      if (!task[kind].length) column.append(el("span", "port-empty", kind === "inputs" ? "Source tool" : "No outputs"));
      rows.append(column);
    }
    node.append(rows);
    node.addEventListener("click", event => {if (!event.target.closest("button")) onSelect({task: task.id});});
    nodeElements.set(task.id, node);
    return node;
  }

  let pan = null;
  const isBackground = target => [viewport, stage, nodes, edges].includes(target);
  function endPan() {
    if (!pan) return;
    if (pan.moved) {
      viewport.classList.remove("panning");
      ignoreReleaseClick = true;
      requestAnimationFrame(() => {ignoreReleaseClick = false;});
    }
    pan = null;
  }
  viewport.addEventListener("pointerdown", event => {
    if (event.button !== 0 || event.pointerType === "touch" || !isBackground(event.target) || wire || drag || pan) return;
    pan = {pointer: event.pointerId, x: event.clientX, y: event.clientY, left: viewport.scrollLeft, top: viewport.scrollTop, moved: false};
  });
  function pointerMove(event) {
    if (pan && pan.pointer === event.pointerId) {
      const dx = event.clientX - pan.x, dy = event.clientY - pan.y;
      if (!pan.moved && Math.abs(dx) + Math.abs(dy) < 5) return;
      if (!pan.moved) {pan.moved = true; viewport.classList.add("panning"); viewport.setPointerCapture?.(event.pointerId);}
      event.preventDefault();
      viewport.scrollLeft = Math.max(0, pan.left - dx); viewport.scrollTop = Math.max(0, pan.top - dy);
      return;
    }
    if (drag && event.pointerId === drag.pointer) {
      const current = point(event), x = Math.max(24, drag.origin.x + current.x - drag.start.x), y = Math.max(24, drag.origin.y + current.y - drag.start.y);
      drag.moved ||= Math.abs(current.x - drag.start.x) + Math.abs(current.y - drag.start.y) > 3;
      onMove(drag.task, {x, y}, false); return;
    }
    if (wire) {
      const current = point(event);
      wire.moved ||= !!wire.start && Math.abs(current.x - wire.start.x) + Math.abs(current.y - wire.start.y) > 4;
      wire.point = current; queueDraw();
    }
  }
  function pointerUp(event) {
    if (pan && pan.pointer === event.pointerId) {endPan(); return;}
    if (drag && event.pointerId === drag.pointer) {
      nodeElements.get(drag.task)?.classList.remove("dragging");
      if (drag.moved) onMove(drag.task, positions[drag.task], true);
      drag = null; return;
    }
    if (wire) {
      const dot = doc.elementFromPoint(event.clientX, event.clientY)?.closest(".port-dot");
      const target = dotEndpoints.get(dot);
      if (target && target.direction !== wire.direction) finishWire(target.endpoint, target.direction, event);
      else if (wire.moved) {clearWire(); onNotice("");}
    }
  }
  doc.addEventListener("pointermove", pointerMove);
  doc.addEventListener("pointerup", pointerUp);
  doc.addEventListener("pointercancel", event => {
    if (pan && pan.pointer === event.pointerId) {endPan(); return;}
    if (drag) {nodeElements.get(drag.task)?.classList.remove("dragging"); if (drag.moved) onMove(drag.task, positions[drag.task], true);}
    drag = null; clearWire();
  });
  viewport.addEventListener("lostpointercapture", event => {if (pan?.pointer === event.pointerId) endPan();});
  viewport.addEventListener("keydown", event => {
    if (event.key === "Escape") {endPan(); clearWire(); onNotice("");}
    if (event.target !== viewport || event.altKey || event.ctrlKey || event.metaKey) return;
    const directions = {ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1]};
    if (!Object.hasOwn(directions, event.key)) return;
    event.preventDefault();
    const [dx, dy] = directions[event.key], step = event.shiftKey ? 152 : 38;
    viewport.scrollLeft = Math.max(0, viewport.scrollLeft + dx * step);
    viewport.scrollTop = Math.max(0, viewport.scrollTop + dy * step);
  });
  viewport.addEventListener("click", event => {if ([viewport, stage, nodes, edges].includes(event.target)) {if (ignoreReleaseClick) {ignoreReleaseClick = false; return;} clearWire(); onSelect(null);}});
  viewport.addEventListener("dragover", event => {if (["application/x-trail-tool", SOURCE_MIME].some(type => event.dataTransfer?.types.includes(type))) {event.preventDefault(); event.dataTransfer.dropEffect = "copy"; viewport.classList.add("drag-over");}});
  viewport.addEventListener("dragleave", event => {if (!viewport.contains(event.relatedTarget)) viewport.classList.remove("drag-over");});
  viewport.addEventListener("drop", event => {
    viewport.classList.remove("drag-over");
    const source = event.dataTransfer?.getData(SOURCE_MIME);
    const tool = event.dataTransfer?.getData("application/x-trail-tool");
    if (!source && !tool) return;
    event.preventDefault();
    const location = point(event), position = {x: Math.max(24, location.x - 115), y: Math.max(24, location.y - 25)};
    if (source) onAddSource(source, position); else onAdd(tool, position);
  });
  if (typeof ResizeObserver !== "undefined") new ResizeObserver(queueDraw).observe(viewport);
  return {
    render(nextGraph, nextPositions, nextValidation, paths = []) {
      graph = nextGraph; positions = nextPositions; validation = nextValidation; extraOutputs = paths; clearWire();
      const roots = new Set(graph.tasks.flatMap(task => [...task.inputs.map(port => fieldKey("input", {task: task.id, output: port.name})), ...task.outputs.map(port => rootKey(task.id, port.name))]));
      for (const key of roots) knownRoots.add(key);
      for (const key of [...knownRoots]) if (!roots.has(key)) {knownRoots.delete(key); searches.delete(key); rowLimits.delete(key); for (const branch of [...expanded]) if (branch === key || branch.startsWith(key + ":")) expanded.delete(branch);}
      for (const key of inputIndexes.keys()) if (!roots.has("in:" + key)) inputIndexes.delete(key);
      const currentPaths = new Set();
      for (const task of graph.tasks) for (const [direction, ports] of [["input", task.inputs], ["output", task.outputs]]) for (const port of ports) {
        for (const reference of sourceReferences(task, port, direction)) {
          const pathKey = fieldKey(direction, reference); currentPaths.add(pathKey);
          if (!knownPaths.has(pathKey)) for (let length = 0; length < reference.path.length; length++) expanded.add(fieldKey(direction, {...reference, path: reference.path.slice(0, length)}));
        }
      }
      knownPaths.clear(); for (const key of currentPaths) knownPaths.add(key);
      renderNodes();
    },
    revealOutput(reference) {expanded.add(rootKey(reference.task, reference.output)); for (let length = 0; length < (reference.path?.length || 0); length++) expanded.add(outputKey({...reference, path: reference.path.slice(0, length)})); renderNodes();},
    dimensions(task) {const rect = nodeElements.get(task)?.getBoundingClientRect(); return {width: rect?.width || 238, height: rect?.height || 150};},
    validate(nextValidation) {validation = nextValidation; queueDraw();},
    preview(value) {samplePreview = value; for (const [id, node] of nodeElements) {for (const name of ["observed", "declared", "blocked", "unverified"]) node.classList.toggle(`sample-${name}`, value?.nodes[id] === name); node.classList.toggle("sample-muted", !!value && !value.nodes[id]);} queueDraw();},
    select(value) {selected = value; for (const [id, node] of nodeElements) node.classList.toggle("selected", selected?.task === id); queueDraw();},
    move(task, value) {positions[task] = value; const node = nodeElements.get(task); if (node) node.style.transform = `translate(${value.x}px, ${value.y}px)`; bounds(); queueDraw();},
    focus(task) {nodeElements.get(task)?.querySelector(".node-heading")?.focus({preventScroll: true});},
    focusConnection(key) {const index = graph.connections.findIndex(edge => edgeKey(edge) === key); edges.querySelector(`[data-connection-index="${index}"]`)?.focus({preventScroll: true});},
    focusInput(reference) {portElements.get("in:" + inputKey(reference))?.focus({preventScroll: true});},
    connectionAnchor(reference) {const rect = portElements.get("in:" + inputKey(reference))?.getBoundingClientRect(); return rect ? {clientX: rect.left, clientY: rect.bottom} : null;},
    cancel: clearWire,
  };
}
