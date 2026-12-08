import {button, element, icon, svg} from "./ui.js";
import {edgeKey, outputKey, outputLabel, outputChildren, resolveOutput, formatOutputPath} from "./graph-model.js";

const shortErrors = {
  numeric_mismatch_ack_required: "Choose how to handle numeric types", numeric_mismatch: "Numeric types differ", conversion_unavailable: "Converter needs updating", conversion_invalid: "Invalid converter",
  type_mismatch: "Incompatible types", semanticType_mismatch: "Incompatible data kinds", semantic_mismatch: "Incompatible data kinds",
  mediaType_mismatch: "Different file formats", media_mismatch: "Different file formats", units_mismatch: "Different units",
  nestedSchema_mismatch: "Different schemas", cardinality_mismatch: "Different counts", cardinality_unknown: "Count unspecified",
  path_invalid: "Invalid field path", path_missing: "Field is absent from schema", path_type: "Invalid field traversal", projection_required: "Declare the field type", projection_mismatch: "Field type differs from schema", nullable_mismatch: "Input does not accept null",
  optional_output: "Input needs a value", cycle: "Connection makes a loop", duplicate_binding: "Input already connected", missing_port: "Port removed",
};
export const shortError = error => shortErrors[error?.code] || String(error?.message || "Incompatible connection").slice(0, 65);

export function createCanvas({document: doc = document, viewport, stage, nodes, edges, empty, onSelect, onMove, onConnect, onAdd, onDisconnect, onNotice, onAddPath = () => {}, onConversion = () => {}, typeLabel}) {
  let graph = {tasks: [], connections: [], externalInputs: []}, positions = {}, validation = {connections: []}, extraOutputs = [];
  let selected = null, wire = null, drag = null, frame = 0, ignoreReleaseClick = false, samplePreview = null;
  const nodeElements = new Map(), portElements = new Map(), expanded = new Set(), knownRoots = new Set(), knownPaths = new Set(), searches = new Map(), rowLimits = new Map();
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
    } else port = portElements.get(`in:${task}:${name}`);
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
      const to = anchor(connection.to.task, "input", connection.to.input);
      if (!from || !to) return;
      const result = validation.connections?.find(item => item.index === index);
      const state = result?.status || (result ? result.compatible ? "compatible" : "incompatible" : "pending");
      const invalid = state === "incompatible", warning = state === "warning";
      const key = edgeKey(connection), offer = result?.offer;
      const description = invalid ? shortError(result.errors?.[0]) : warning ? connection.allowNumericMismatch ? "Numeric types differ; passed unchanged" : "Choose how to handle numeric types" : state === "pending" ? "Checking connection" : connection.conversion ? "Converter added; declared types compatible" : "Compatible";
      const group = svg("g", {class: "edge" + (invalid ? " invalid" : warning ? " warning" : state === "pending" ? " pending" : "") + (selected?.edge === key ? " selected" : ""), tabindex: 0, role: "button", "aria-label": `${outputLabel(connection.from)} to ${connection.to.task}.${connection.to.input}: ${description}${connection.conversion && offer ? ". " + offer.sourceLabel + " to " + offer.targetLabel : ""}`, "data-connection-index": index, "data-connection-key": key, "data-compatible": result ? String(result.compatible) : "pending", "data-status": state}, doc);
      if (samplePreview) {const preview = samplePreview.edges[key]; group.classList.add(preview ? `sample-${preview.status}` : "sample-muted"); if (preview) group.setAttribute("data-sample-status", preview.status);}
      const gap = to.x - from.x, midpoint = {x: (from.x + to.x) / 2, y: (from.y + to.y) / 2};
      let d = path(from, to);
      // A close or backwards connection needs a short detour to keep its control outside the tool cards.
      if (gap < 58 && (connection.conversion || invalid || warning)) {
        const sourceTop = positions[connection.from.task]?.y || 24, targetTop = positions[connection.to.task]?.y || 24;
        const top = Math.min(sourceTop, targetTop);
        midpoint.y = top >= 58 ? top - 28 : Math.max(sourceTop + (nodeElements.get(connection.from.task)?.getBoundingClientRect().height || 130), targetTop + (nodeElements.get(connection.to.task)?.getBoundingClientRect().height || 130)) + 28;
        d = path(from, midpoint) + " " + path(midpoint, to);
      }
      const available = Math.max(24, gap - 22);
      group.append(svg("path", {d, class: "edge-hit"}, doc), svg("path", {d, class: "edge-path"}, doc));
      const title = svg("title", {}, doc); title.textContent = description + (connection.conversion && offer ? ": " + offer.sourceLabel + " → " + offer.targetLabel + ". Select to edit or remove the converter." : ". Select to choose a converter or inspect this connection."); group.append(title);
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
          badge.append(svg("rect", {x: midpoint.x - 12, y: midpoint.y - 12, width: 24, height: 24, rx: 12}, doc));
          const mark = svg("text", {x: midpoint.x, y: midpoint.y + 4}, doc); mark.textContent = "!"; badge.append(mark); group.append(badge);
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
      const from = anchor(wire.from.task, "output", wire.from.output, wire.from);
      if (from) edges.append(svg("path", {d: path(from, wire.point || {x: from.x + 80, y: from.y}), class: "draft-wire"}, doc));
    }
  }
  function queueDraw() {if (!frame) frame = requestAnimationFrame(draw);}
  function clearWire() {
    wire = null;
    for (const port of portElements.values()) port.classList.remove("connecting");
    onNotice("");
    queueDraw();
  }
  function beginWire(from, event) {
    clearWire();
    wire = {from, point: event ? point(event) : null, start: event ? point(event) : null, moved: false};
    portElements.get("out:" + outputKey(from))?.classList.add("connecting");
    onNotice("Choose an input, or drag to its dot. Escape cancels.");
    queueDraw();
  }
  function finishWire(task, name, event) {
    if (!wire) return;
    const from = wire.from;
    if (event?.type === "pointerup") {ignoreReleaseClick = true; requestAnimationFrame(() => {ignoreReleaseClick = false;});}
    clearWire();
    const rect = portElements.get(`in:${task}:${name}`)?.getBoundingClientRect();
    onConnect(from, {task, input: name}, {clientX: Number.isFinite(event?.clientX) ? event.clientX : rect?.left, clientY: Number.isFinite(event?.clientY) ? event.clientY : rect?.bottom});
  }

  function portDot(task, port, direction, reference = {task: task.id, output: port.name}) {
    const dot = button("", null, `port-dot ${direction}`, doc);
    dot.dataset.task = task.id; dot.dataset.port = port.name; dot.dataset.direction = direction;
    const selected = direction === "output" ? resolveOutput(port, reference) : {port, errors: []};
    const label = direction === "output" ? outputLabel(reference) : `${task.id}.${port.name}`;
    const declared = direction === "output" && reference.path?.length && !selected.known && !selected.errors.length;
    const kind = selected.port ? typeLabel(selected.port) + (selected.port.nullable ? " · nullable" : "") + (declared ? " · declared type" : "") : "Type needed";
    dot.setAttribute("aria-label", `${direction === "input" ? "Input" : "Output"} ${label}, ${kind}`); dot.title = `${label} · ${kind}`;
    if (direction === "input" && graph.externalInputs.some(binding => binding.task === task.id && binding.input === port.name)) dot.classList.add("external");
    if (direction === "output") {
      dot.dataset.path = JSON.stringify(reference.path || []);
      dot.addEventListener("pointerdown", event => {if (event.button === 0) {event.preventDefault(); event.stopPropagation(); beginWire(reference, event);}});
      dot.addEventListener("click", event => {if (event.detail === 0) beginWire(reference);});
      portElements.set("out:" + outputKey(reference), dot);
    } else {
      dot.addEventListener("click", event => {event.stopPropagation(); if (wire) finishWire(task.id, port.name, event); else onSelect({task: task.id, port: port.name});});
      portElements.set(`in:${task.id}:${port.name}`, dot);
    }
    return dot;
  }
  function sourceReferences(task, port) {
    const references = new Map();
    for (const reference of [...graph.connections.map(edge => edge.from), ...extraOutputs]) {
      if (reference.task === task.id && reference.output === port.name && reference.path?.length) references.set(outputKey(reference), reference);
    }
    return [...references.values()];
  }
  function childReferences(task, port, path) {
    const values = new Map(), parent = outputChildren(port, path);
    for (const child of parent.children) values.set(JSON.stringify(child.path), {task: task.id, output: port.name, path: child.path});
    for (const reference of sourceReferences(task, port)) {
      if (reference.path.length <= path.length || !samePrefix(reference.path, path)) continue;
      const childPath = reference.path.slice(0, path.length + 1), exact = reference.path.length === childPath.length;
      const key = JSON.stringify(childPath);
      if (exact || !values.has(key)) values.set(key, exact ? reference : {task: task.id, output: port.name, path: childPath});
    }
    return {parent, children: [...values.values()]};
  }
  function toggleBranch(reference, force, focusField = false) {
    clearWire(); const key = outputKey(reference), open = force ?? !expanded.has(key);
    open ? expanded.add(key) : expanded.delete(key); renderNodes();
    const toggle = [...nodes.querySelectorAll("[data-output-branch]")].find(node => node.dataset.outputBranch === key);
    (focusField ? toggle?.parentElement.querySelector(".nested-output-label") : toggle)?.focus({preventScroll: true});
  }
  function outputTree(task, port) {
    const key = rootKey(task.id, port.name), panel = el("section", "output-tree"); panel.dataset.outputTree = key;
    const heading = el("div", "output-tree-heading"); heading.append(el("strong", "", port.name + " fields"));
    const add = button("Path", "plus", "output-add-path ghost", doc); add.setAttribute("aria-label", `Add a field path to ${task.id}.${port.name}`);
    add.addEventListener("click", () => onAddPath({task: task.id, output: port.name, path: [""]}, true)); heading.append(add); panel.append(heading);
    const search = el("input", "output-field-search"); search.type = "search"; search.value = searches.get(key) || ""; search.placeholder = "Find a field"; search.setAttribute("aria-label", `Find fields in ${task.id}.${port.name}`); panel.append(search);
    const list = el("div", "output-tree-list"); list.setAttribute("role", "tree"); list.setAttribute("aria-label", `Fields of ${task.id}.${port.name}`); panel.append(list);
    function renderRows() {
      list.replaceChildren();
      for (const [id, dot] of portElements) if (id.startsWith("out:" + key + ":")) portElements.delete(id);
      const term = search.value.trim().toLowerCase(), stack = [...childReferences(task, port, []).children].reverse(), rows = [];
      let examined = 0;
      while (stack.length && examined++ < 10000) {
        const reference = stack.pop(), details = childReferences(task, port, reference.path);
        const selected = resolveOutput(port, reference), expandable = reference.path.length < 128 && (details.children.length || details.parent.canAdd);
        if (!term || outputLabel(reference).toLowerCase().includes(term) || (selected.port?.type || "").includes(term)) rows.push({reference, details, selected, expandable});
        if (reference.path.length < 128 && (term || expanded.has(outputKey(reference)))) stack.push(...[...details.children].reverse());
      }
      const limit = rowLimits.get(key) || 40;
      for (const {reference, details, selected, expandable} of rows.slice(0, limit)) {
        const row = el("div", "output-tree-row" + (selected.errors.length ? " unresolved" : "")); row.setAttribute("role", "treeitem"); row.setAttribute("aria-level", String(reference.path.length));
        row.style.setProperty("--field-indent", `${Math.min(reference.path.length - 1, 5) * 9}px`); row.dataset.outputPath = JSON.stringify(reference.path);
        if (expandable) row.setAttribute("aria-expanded", String(expanded.has(outputKey(reference))));
        const toggle = button("", expandable ? "chevron" : null, "field-expand" + (expandable ? "" : " placeholder"), doc);
        toggle.disabled = !expandable; toggle.dataset.outputBranch = outputKey(reference); toggle.setAttribute("aria-label", `Explore ${outputLabel(reference)}`);
        toggle.addEventListener("click", () => toggleBranch(reference)); row.append(toggle);
        const token = reference.path.at(-1), name = typeof token === "number" ? `[${token}]` : token === "" ? '""' : token;
        const label = button(name, null, "nested-output-label", doc); label.title = outputLabel(reference); label.setAttribute("aria-label", `Inspect ${outputLabel(reference)}`);
        label.addEventListener("click", () => onSelect({...reference}));
        const navigate = event => {
          if (expandable && ["ArrowRight", "ArrowLeft"].includes(event.key)) {event.preventDefault(); toggleBranch(reference, event.key === "ArrowRight", true);}
          else if (["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) {
            event.preventDefault(); const labels = [...list.querySelectorAll(".nested-output-label")], current = labels.indexOf(label);
            const next = event.key === "Home" ? 0 : event.key === "End" ? labels.length - 1 : Math.max(0, Math.min(labels.length - 1, current + (event.key === "ArrowDown" ? 1 : -1))); labels[next]?.focus();
          }
        };
        label.addEventListener("keydown", navigate); toggle.addEventListener("keydown", navigate); row.append(label);
        const kind = el("small", "nested-output-type", selected.port ? typeLabel(selected.port) + (selected.port.nullable ? "?" : "") : "Type needed");
        if (reference.projection && !selected.known && !selected.errors.length) {kind.title = "Declared type: " + typeLabel(selected.port); kind.setAttribute("aria-label", kind.title);}
        row.append(kind, portDot(task, port, "output", reference)); list.append(row);
        if (!term && expanded.has(outputKey(reference)) && details.parent.canAdd && reference.path.length < 128) {
          const more = button(details.parent.kind === "array" ? "Choose item index…" : "Add nested path…", "plus", "field-add ghost", doc);
          more.setAttribute("aria-label", `Add a nested path under ${outputLabel(reference)}`);
          more.addEventListener("click", () => onAddPath({task: task.id, output: port.name, path: [...reference.path, details.parent.kind === "array" ? 0 : ""]}, true)); list.append(more);
        }
      }
      const root = outputChildren(port);
      if (root.kind === "array" && !term) {
        const index = button("Choose item index…", "plus", "field-add ghost", doc);
        index.addEventListener("click", () => onAddPath({task: task.id, output: port.name, path: [0]}, true)); list.append(index);
      }
      if (rows.length > limit) {
        const more = button(`Show ${Math.min(40, rows.length - limit)} more fields`, null, "field-more ghost", doc);
        more.addEventListener("click", () => {rowLimits.set(key, limit + 40); renderRows();}); list.append(more);
      }
      if (!rows.length) list.append(el("p", "output-fields-empty", term ? "No matching fields. Add an exact path if the schema is unknown." : "No fields are declared. Add an exact path and its type."));
      if (stack.length) list.append(el("p", "output-fields-empty", "This search is large. Browse a branch or add its exact path."));
      bounds(); queueDraw();
    }
    search.addEventListener("input", () => {searches.set(key, search.value); rowLimits.delete(key); renderRows();}); renderRows();
    return panel;
  }
  function renderNodes() {
    nodeElements.clear(); portElements.clear(); nodes.replaceChildren(...graph.tasks.map(renderNode)); empty.hidden = !!graph.tasks.length; bounds(); queueDraw();
  }

  function renderNode(task) {
    const node = el("article", "graph-node" + (selected?.task === task.id ? " selected" : "") + (task.adapter === "candiapl.source.v1" ? " source-node" : ""));
    node.dataset.taskId = task.id;
    node.setAttribute("aria-label", `${task.id} tool`);
    const location = positions[task.id] || {x: 50, y: 60};
    node.style.transform = `translate(${location.x}px, ${location.y}px)`;
    const heading = el("div", "node-heading");
    heading.tabIndex = 0; heading.setAttribute("role", "button"); heading.setAttribute("aria-label", `Move or select ${task.id}. Use arrow keys to move.`);
    const title = el("div"); title.append(el("div", "node-name", task.id), el("div", "node-adapter", task.adapter));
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
        const item = el("div", "port");
        item.append(el("span", "port-name", port.name), el("span", "port-type", typeLabel(port)));
        const direction = kind === "inputs" ? "input" : "output";
        if (direction === "output") {
          const state = outputChildren(port);
          const hasPaths = sourceReferences(task, port).some(ref => ref.path?.length);
          if (state.children.length || state.canAdd || hasPaths) {
            const toggle = button("", "chevron", "output-expand", doc);
            toggle.dataset.outputBranch = rootKey(task.id, port.name);
            toggle.setAttribute("aria-label", `Explore fields of ${task.id}.${port.name}`);
            toggle.setAttribute("aria-expanded", String(expanded.has(rootKey(task.id, port.name))));
            toggle.addEventListener("click", event => {event.stopPropagation(); toggleBranch({task: task.id, output: port.name});}); item.append(toggle);
          }
        }
        const dot = portDot(task, port, direction);
        item.append(dot); column.append(item);
      }
      if (!task[kind].length) column.append(el("span", "port-empty", kind === "inputs" ? "Source tool" : "No outputs"));
      rows.append(column);
    }
    node.append(rows);
    for (const port of task.outputs) if (expanded.has(rootKey(task.id, port.name))) node.append(outputTree(task, port));
    node.addEventListener("click", event => {if (!event.target.closest("button")) onSelect({task: task.id});});
    nodeElements.set(task.id, node);
    return node;
  }

  function pointerMove(event) {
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
    if (drag && event.pointerId === drag.pointer) {
      nodeElements.get(drag.task)?.classList.remove("dragging");
      if (drag.moved) onMove(drag.task, positions[drag.task], true);
      drag = null; return;
    }
    if (wire) {
      const target = doc.elementFromPoint(event.clientX, event.clientY)?.closest('[data-direction="input"]');
      if (target) finishWire(target.dataset.task, target.dataset.port, event);
      else if (wire.moved) {clearWire(); onNotice("");}
    }
  }
  doc.addEventListener("pointermove", pointerMove);
  doc.addEventListener("pointerup", pointerUp);
  doc.addEventListener("pointercancel", () => {
    if (drag) {nodeElements.get(drag.task)?.classList.remove("dragging"); if (drag.moved) onMove(drag.task, positions[drag.task], true);}
    drag = null; clearWire();
  });
  viewport.addEventListener("keydown", event => {if (event.key === "Escape") {clearWire(); onNotice("");}});
  viewport.addEventListener("click", event => {if ([viewport, stage, nodes, edges].includes(event.target)) {if (ignoreReleaseClick) {ignoreReleaseClick = false; return;} clearWire(); onSelect(null);}});
  viewport.addEventListener("dragover", event => {if (event.dataTransfer?.types.includes("application/x-trail-tool")) {event.preventDefault(); event.dataTransfer.dropEffect = "copy"; viewport.classList.add("drag-over");}});
  viewport.addEventListener("dragleave", event => {if (!viewport.contains(event.relatedTarget)) viewport.classList.remove("drag-over");});
  viewport.addEventListener("drop", event => {
    viewport.classList.remove("drag-over");
    const id = event.dataTransfer?.getData("application/x-trail-tool");
    if (!id) return;
    event.preventDefault(); const location = point(event); onAdd(id, {x: Math.max(24, location.x - 115), y: Math.max(24, location.y - 25)});
  });
  if (typeof ResizeObserver !== "undefined") new ResizeObserver(queueDraw).observe(viewport);
  return {
    render(nextGraph, nextPositions, nextValidation, paths = []) {
      graph = nextGraph; positions = nextPositions; validation = nextValidation; extraOutputs = paths; clearWire();
      const roots = new Set(graph.tasks.flatMap(task => task.outputs.map(port => rootKey(task.id, port.name))));
      for (const key of [...knownRoots]) if (!roots.has(key)) {knownRoots.delete(key); searches.delete(key); rowLimits.delete(key); for (const branch of [...expanded]) if (branch === key || branch.startsWith(key + ":")) expanded.delete(branch);}
      const currentPaths = new Set();
      for (const task of graph.tasks) for (const port of task.outputs) {
        const key = rootKey(task.id, port.name);
        knownRoots.add(key);
        for (const reference of sourceReferences(task, port)) {
          const pathKey = outputKey(reference); currentPaths.add(pathKey);
          if (!knownPaths.has(pathKey)) for (let length = 0; length < reference.path.length; length++) expanded.add(outputKey({...reference, path: reference.path.slice(0, length)}));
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
    focusInput(reference) {portElements.get(`in:${reference.task}:${reference.input}`)?.focus({preventScroll: true});},
    connectionAnchor(reference) {const rect = portElements.get(`in:${reference.task}:${reference.input}`)?.getBoundingClientRect(); return rect ? {clientX: rect.left, clientY: rect.bottom} : null;},
    cancel: clearWire,
  };
}
