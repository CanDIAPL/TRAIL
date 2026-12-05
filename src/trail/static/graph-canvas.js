import {button, element, icon, svg} from "./ui.js";
import {edgeKey} from "./graph-model.js";

const shortErrors = {
  type_mismatch: "Incompatible types", semanticType_mismatch: "Incompatible data kinds", semantic_mismatch: "Incompatible data kinds",
  mediaType_mismatch: "Different file formats", media_mismatch: "Different file formats", units_mismatch: "Different units",
  nestedSchema_mismatch: "Different schemas", cardinality_mismatch: "Different counts", cardinality_unknown: "Count unspecified",
  optional_output: "Input needs a value", cycle: "Connection makes a loop", duplicate_binding: "Input already connected", missing_port: "Port removed",
};
export const shortError = error => shortErrors[error?.code] || String(error?.message || "Incompatible connection").slice(0, 65);

export function createCanvas({document: doc = document, viewport, stage, nodes, edges, empty, onSelect, onMove, onConnect, onAdd, onDisconnect, onNotice, typeLabel}) {
  let graph = {tasks: [], connections: [], externalInputs: []}, positions = {}, validation = {connections: []};
  let selected = null, wire = null, drag = null, frame = 0;
  const nodeElements = new Map(), portElements = new Map();
  const el = (tag, className, text) => element(tag, className, text, doc);
  const point = event => {
    const rect = stage.getBoundingClientRect();
    return {x: event.clientX - rect.left, y: event.clientY - rect.top};
  };
  const path = (from, to) => {
    const reach = Math.max(55, Math.min(180, Math.abs(to.x - from.x) * .45));
    return `M ${from.x} ${from.y} C ${from.x + reach} ${from.y}, ${to.x - reach} ${to.y}, ${to.x} ${to.y}`;
  };
  function anchor(task, kind, name) {
    const port = portElements.get(`${task}:${kind}:${name}`);
    if (port) {
      const rect = port.getBoundingClientRect(), base = stage.getBoundingClientRect();
      return {x: rect.left - base.left + rect.width / 2, y: rect.top - base.top + rect.height / 2};
    }
    const position = positions[task];
    return position ? {x: position.x + (kind === "output" ? 238 : 0), y: position.y + 26} : null;
  }
  function bounds() {
    const points = Object.values(positions);
    stage.style.width = Math.max(viewport.clientWidth, 950, ...points.map(p => p.x + 340)) + "px";
    stage.style.height = Math.max(viewport.clientHeight, 680, ...points.map(p => p.y + 380)) + "px";
  }
  function draw() {
    frame = 0;
    edges.replaceChildren();
    graph.connections.forEach((connection, index) => {
      const from = anchor(connection.from.task, "output", connection.from.output);
      const to = anchor(connection.to.task, "input", connection.to.input);
      if (!from || !to) return;
      const result = validation.connections?.find(item => item.index === index);
      const invalid = result && !result.compatible;
      const key = edgeKey(connection);
      const group = svg("g", {class: "edge" + (invalid ? " invalid" : result ? "" : " pending") + (selected?.edge === key ? " selected" : ""), tabindex: 0, role: "button", "aria-label": `${connection.from.task}.${connection.from.output} to ${connection.to.task}.${connection.to.input}${invalid ? ": " + shortError(result.errors?.[0]) : ": compatible"}`, "data-connection-index": index, "data-compatible": result ? String(result.compatible) : "pending"}, doc);
      const d = path(from, to);
      group.append(svg("path", {d, class: "edge-hit"}, doc), svg("path", {d, class: "edge-path"}, doc));
      if (invalid) {
        const label = svg("text", {x: (from.x + to.x) / 2, y: (from.y + to.y) / 2 - 11}, doc);
        label.textContent = shortError(result.errors?.[0]); group.append(label);
      }
      group.addEventListener("click", event => {event.stopPropagation(); onSelect({edge: key});});
      group.addEventListener("keydown", event => {
        if (["Enter", " "].includes(event.key)) {event.preventDefault(); onSelect({edge: key});}
        if (["Backspace", "Delete"].includes(event.key)) {event.preventDefault(); onDisconnect(key);}
      });
      edges.append(group);
    });
    if (wire) {
      const from = anchor(wire.from.task, "output", wire.from.output);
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
  function beginWire(task, name, event) {
    clearWire();
    wire = {from: {task, output: name}, point: event ? point(event) : null, start: event ? point(event) : null, moved: false};
    portElements.get(`${task}:output:${name}`)?.classList.add("connecting");
    onNotice("Choose an input, or drag to its dot. Escape cancels.");
    queueDraw();
  }
  function finishWire(task, name) {
    if (!wire) return;
    const from = wire.from;
    clearWire();
    onConnect(from, {task, input: name});
  }

  function renderNode(task) {
    const node = el("article", "graph-node" + (selected?.task === task.id ? " selected" : ""));
    node.dataset.taskId = task.id;
    node.setAttribute("aria-label", `${task.id} tool`);
    const location = positions[task.id] || {x: 50, y: 60};
    node.style.transform = `translate(${location.x}px, ${location.y}px)`;
    const heading = el("div", "node-heading");
    heading.tabIndex = 0; heading.setAttribute("role", "button"); heading.setAttribute("aria-label", `Move or select ${task.id}. Use arrow keys to move.`);
    const title = el("div"); title.append(el("div", "node-name", task.id), el("div", "node-adapter", task.adapter));
    heading.append(icon("box", doc), title);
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
        const dot = button("", null, `port-dot ${direction}`, doc);
        dot.dataset.task = task.id; dot.dataset.port = port.name; dot.dataset.direction = direction;
        dot.setAttribute("aria-label", `${direction === "input" ? "Input" : "Output"} ${task.id}.${port.name}, ${typeLabel(port)}`);
        dot.title = `${port.name} · ${typeLabel(port)}`;
        if (direction === "input" && graph.externalInputs.some(binding => binding.task === task.id && binding.input === port.name)) dot.classList.add("external");
        if (direction === "output") {
          dot.addEventListener("pointerdown", event => {if (event.button === 0) {event.preventDefault(); event.stopPropagation(); beginWire(task.id, port.name, event);}});
          dot.addEventListener("click", event => {if (event.detail === 0) beginWire(task.id, port.name);});
        } else dot.addEventListener("click", event => {event.stopPropagation(); if (wire) finishWire(task.id, port.name); else onSelect({task: task.id, port: port.name});});
        portElements.set(`${task.id}:${direction}:${port.name}`, dot);
        item.append(dot); column.append(item);
      }
      if (!task[kind].length) column.append(el("span", "port-empty", kind === "inputs" ? "Source tool" : "No outputs"));
      rows.append(column);
    }
    node.append(rows);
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
      if (target) finishWire(target.dataset.task, target.dataset.port);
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
  viewport.addEventListener("click", event => {if ([viewport, stage, nodes, edges].includes(event.target)) {clearWire(); onSelect(null);}});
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
    render(nextGraph, nextPositions, nextValidation) {graph = nextGraph; positions = nextPositions; validation = nextValidation; clearWire(); nodeElements.clear(); portElements.clear(); nodes.replaceChildren(...graph.tasks.map(renderNode)); empty.hidden = !!graph.tasks.length; bounds(); queueDraw();},
    validate(nextValidation) {validation = nextValidation; queueDraw();},
    select(value) {selected = value; for (const [id, node] of nodeElements) node.classList.toggle("selected", selected?.task === id); queueDraw();},
    move(task, value) {positions[task] = value; const node = nodeElements.get(task); if (node) node.style.transform = `translate(${value.x}px, ${value.y}px)`; bounds(); queueDraw();},
    focus(task) {nodeElements.get(task)?.querySelector(".node-heading")?.focus({preventScroll: true});},
    cancel: clearWire,
  };
}
