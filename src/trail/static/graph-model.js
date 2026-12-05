/* Data-only graph editing. View coordinates never enter compiler or run requests. */
export const LIMITS = Object.freeze({tasks: 16, connections: 64, ports: 32});
const own = (value, key) => Object.prototype.hasOwnProperty.call(value, key);
const reserved = new Set("False None True and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield match case self config config_json log metadata connections run runQuantum ConfigClass init inputs outputs json pexConfig pipeBase cT dispatch parameters values unwrap_value wrap_value".split(" "));
export const clone = value => JSON.parse(JSON.stringify(value));
export const emptyGraph = () => ({id: "my_pipeline", description: "", tasks: [], connections: [], externalInputs: []});
export const validIdentifier = value => typeof value === "string" && /^[A-Za-z][A-Za-z0-9_]{0,63}$/.test(value) && !reserved.has(value);
export const portKey = (task, port) => `${task}:${port}`;
export const edgeKey = edge => `${edge.from.task}:${edge.from.output}>${edge.to.task}:${edge.to.input}`;

export function validateJsonData(value, depth = 0) {
  if (depth > 16) throw new Error("JSON nesting exceeds the supported limit.");
  if (value === null || typeof value === "boolean") return;
  if (typeof value === "number") {if (!Number.isFinite(value)) throw new Error("All numbers must be finite."); return;}
  if (typeof value === "string") {if (value.length > 65536) throw new Error("A JSON string is too long."); return;}
  if (Array.isArray(value)) {
    if (value.length > 10000) throw new Error("A JSON array has too many entries.");
    for (const item of value) validateJsonData(item, depth + 1);
    return;
  }
  if (value && typeof value === "object") {
    if (Object.keys(value).length > 256) throw new Error("A JSON object has too many fields.");
    for (const item of Object.values(value)) validateJsonData(item, depth + 1);
    return;
  }
  throw new Error("Only JSON data values are accepted.");
}

export function nextTaskId(graph, label) {
  let stem = String(label || "tool").replace(/[^A-Za-z0-9_]/g, "_").replace(/_+/g, "_").slice(0, 38);
  if (!/^[A-Za-z]/.test(stem) || reserved.has(stem)) stem = `tool_${stem}`;
  let name = stem || "tool";
  for (let suffix = 2; graph.tasks.some(task => task.id === name); suffix++) name = `${stem}_${suffix}`;
  return name;
}

export function taskFromTool(graph, tool) {
  if (graph.tasks.length >= LIMITS.tasks) throw new Error("A pipeline supports up to 16 tools.");
  return {
    id: nextTaskId(graph, tool.label || tool.name || tool.id),
    adapter: tool.adapter || tool.id,
    description: tool.description || "",
    inputs: clone(tool.inputs || []),
    outputs: clone(tool.outputs || []),
  };
}

export function renameTask(graph, previous, next) {
  if (!validIdentifier(next)) throw new Error("Use a name starting with a letter, followed by letters, digits or underscores.");
  if (previous !== next && graph.tasks.some(task => task.id === next)) throw new Error("That tool name is already used in this pipeline.");
  return {
    ...graph,
    tasks: graph.tasks.map(task => task.id === previous ? {...task, id: next} : task),
    connections: graph.connections.map(edge => ({
      from: {...edge.from, task: edge.from.task === previous ? next : edge.from.task},
      to: {...edge.to, task: edge.to.task === previous ? next : edge.to.task},
    })),
    externalInputs: graph.externalInputs.map(input => input.task === previous ? {...input, task: next} : input),
  };
}

export function removeTask(graph, id) {
  return {...graph,
    tasks: graph.tasks.filter(task => task.id !== id),
    connections: graph.connections.filter(edge => edge.from.task !== id && edge.to.task !== id),
    externalInputs: graph.externalInputs.filter(input => input.task !== id),
  };
}

/** A new wire replaces the single binding for that input, even when incompatible. */
export function connect(graph, from, to) {
  const existing = graph.connections.filter(edge => edge.to.task !== to.task || edge.to.input !== to.input);
  if (existing.length >= LIMITS.connections) throw new Error("A pipeline supports up to 64 connections.");
  return {...graph,
    connections: [...existing, {from: {...from}, to: {...to}}],
    externalInputs: graph.externalInputs.filter(input => input.task !== to.task || input.input !== to.input),
  };
}

export function externalInput(graph, task, input, enabled) {
  return {...graph,
    connections: enabled ? graph.connections.filter(edge => edge.to.task !== task || edge.to.input !== input) : graph.connections,
    externalInputs: [...graph.externalInputs.filter(entry => entry.task !== task || entry.input !== input), ...(enabled ? [{task, input}] : [])],
  };
}

const problem = (code, message, fields = {}) => ({code, message, ...fields});
function schemaCompatible(output, input) {
  try {
    const parse = value => {
      if (typeof value === "string") value = JSON.parse(value);
      if (value !== undefined && (!value || typeof value !== "object" || Array.isArray(value))) throw new Error("Invalid schema");
      return value;
    };
    const target = parse(input);
    if (!target || !Object.keys(target).length) return true;
    const stable = value => Array.isArray(value) ? `[${value.map(stable).join(",")}]`
      : value && typeof value === "object" ? `{${Object.keys(value).sort().map(key => `${JSON.stringify(key)}:${stable(value[key])}`).join(",")}}` : JSON.stringify(value);
    const source = parse(output);
    return Boolean(source && stable(source) === stable(target));
  } catch {return false;}
}

/** Immediate feedback only. The latest server validation gates generation and execution. */
export function compatiblePorts(output, input, baseTypes = []) {
  const errors = [];
  if (!output || !input) return {compatible: false, errors: [problem("missing_port", "Port removed")]};
  const accepts = baseTypes.find(type => type.id === input.type)?.accepts;
  const baseMatch = accepts ? accepts.includes(output.type) : input.type === "any" || output.type === input.type || output.type === "integer" && input.type === "number";
  if (!baseMatch) errors.push(problem("type_mismatch", "Incompatible types"));
  const from = output.cardinality || "one", to = input.cardinality || "one";
  if (from !== to && !(from === "one" && to === "optional")) errors.push(problem("cardinality_mismatch", "Different counts"));
  if (from === "unknown" || to === "unknown") errors.push(problem("cardinality_unknown", "Count unspecified"));
  if ((from === "optional" || output.required === false) && input.required !== false && to !== "optional") errors.push(problem("optional_output", "Input needs a value"));
  for (const [field, code, message] of [
    ["semanticType", "semantic_mismatch", "Incompatible data kinds"],
    ["mediaType", "media_mismatch", "Different file formats"],
    ["units", "units_mismatch", "Different units"],
  ]) {
    if (input[field] && output[field] !== input[field]) errors.push(problem(code, message));
  }
  if (!schemaCompatible(output.nestedSchema, input.nestedSchema)) errors.push(problem("nestedSchema_mismatch", "Different schemas"));
  return {compatible: !errors.length, errors};
}

export function localValidation(graph, baseTypes = []) {
  const tasks = new Map(graph.tasks.map(task => [task.id, task]));
  const errors = [];
  if (!graph.tasks.length) errors.push(problem("empty_graph", "Add a tool to begin."));
  if (!validIdentifier(graph.id)) errors.push(problem("pipeline_id", "Choose a valid pipeline name."));
  const incoming = new Map();
  const adjacency = new Map(graph.tasks.map(task => [task.id, new Set()]));
  for (const edge of graph.connections) adjacency.get(edge.from.task)?.add(edge.to.task);
  function reaches(start, goal, seen = new Set()) {
    if (start === goal) return true;
    if (seen.has(start)) return false;
    seen.add(start);
    return [...(adjacency.get(start) || [])].some(next => reaches(next, goal, seen));
  }
  for (const edge of graph.connections) {
    const key = portKey(edge.to.task, edge.to.input);
    incoming.set(key, (incoming.get(key) || 0) + 1);
  }
  const connections = graph.connections.map((edge, index) => {
    const output = tasks.get(edge.from.task)?.outputs.find(port => port.name === edge.from.output);
    const input = tasks.get(edge.to.task)?.inputs.find(port => port.name === edge.to.input);
    const result = compatiblePorts(output, input, baseTypes);
    if ((incoming.get(portKey(edge.to.task, edge.to.input)) || 0) > 1) result.errors.push(problem("duplicate_binding", "Input already connected"));
    if (reaches(edge.to.task, edge.from.task)) result.errors.push(problem("cycle", "Connection makes a loop"));
    return {index, compatible: !result.errors.length, errors: result.errors};
  });
  const external = new Set(graph.externalInputs.map(item => portKey(item.task, item.input)));
  for (const task of graph.tasks) {
    if (!validIdentifier(task.id)) errors.push(problem("task_id", "Choose a valid tool name.", {task: task.id}));
    if (!task.outputs.length) errors.push(problem("output_required", "Add an output.", {task: task.id}));
    for (const input of task.inputs) {
      const key = portKey(task.id, input.name);
      if (input.required !== false && input.cardinality !== "optional" && !incoming.has(key) && !external.has(key)) errors.push(problem("missing_input", `${task.id}.${input.name} needs a connection or run input.`, {task: task.id, port: input.name}));
    }
  }
  return {valid: !errors.length && connections.every(edge => edge.compatible), connections, errors, warnings: []};
}

export function graphRequest(graph) {
  return {schemaVersion: 1, pipeline: clone(graph)};
}

export function importDraft(value) {
  validateJsonData(value);
  const pipeline = value?.pipeline;
  if (value?.schemaVersion !== 1 || !pipeline || typeof pipeline !== "object" || Array.isArray(pipeline)) throw new Error("Choose a TRAIL pipeline JSON file.");
  if (!Array.isArray(pipeline.tasks) || pipeline.tasks.length > LIMITS.tasks || !Array.isArray(pipeline.connections) || pipeline.connections.length > LIMITS.connections || !Array.isArray(pipeline.externalInputs || [])) throw new Error("The pipeline has too many tools or connections.");
  if (!validIdentifier(pipeline.id)) throw new Error("The pipeline name is invalid.");
  const names = new Set();
  const fields = ["name", "dataset", "type", "required", "cardinality", "description", "defaultValue", "units", "nestedSchema", "semanticType", "mediaType"];
  const tasks = pipeline.tasks.map(task => {
    if (!validIdentifier(task.id) || names.has(task.id)) throw new Error("Tool names must be valid and unique.");
    if (typeof task.adapter !== "string" || !/^[a-z][a-z0-9_.-]{0,95}$/.test(task.adapter)) throw new Error("A tool has an invalid adapter.");
    names.add(task.id);
    const result = {id: task.id, adapter: task.adapter, description: String(task.description || "").slice(0, 2048)};
    const portNames = new Set();
    for (const kind of ["inputs", "outputs"]) {
      if (!Array.isArray(task[kind]) || task[kind].length > LIMITS.ports) throw new Error("A tool supports up to 32 inputs and outputs.");
      result[kind] = task[kind].map(port => {
        if (!port || !validIdentifier(port.name) || portNames.has(port.name)) throw new Error("Port names must be valid and distinct.");
        portNames.add(port.name);
        return Object.fromEntries(fields.filter(key => own(port, key)).map(key => [key, clone(port[key])]));
      });
    }
    return result;
  });
  const connections = pipeline.connections.map(edge => {
    if (!edge || !validIdentifier(edge.from?.task) || !validIdentifier(edge.from?.output) || !validIdentifier(edge.to?.task) || !validIdentifier(edge.to?.input)) throw new Error("A connection has an invalid port reference.");
    return {from: {task: edge.from.task, output: edge.from.output}, to: {task: edge.to.task, input: edge.to.input}};
  });
  const externalInputs = (pipeline.externalInputs || []).map(input => {
    if (!validIdentifier(input?.task) || !validIdentifier(input?.input)) throw new Error("A run input has an invalid reference.");
    return {task: input.task, input: input.input};
  });
  const positions = {};
  for (const task of tasks) {
    const point = value.layout?.nodes?.[task.id];
    if (point && Number.isFinite(point.x) && Number.isFinite(point.y)) positions[task.id] = {x: Math.max(24, Math.min(12000, point.x)), y: Math.max(24, Math.min(12000, point.y))};
  }
  return {graph: {id: pipeline.id, description: String(pipeline.description || "").slice(0, 2048), tasks, connections, externalInputs}, positions};
}

export function inputValue(raw, port) {
  if (!String(raw).trim()) {
    if (port.required !== false && port.cardinality !== "optional") throw new Error(`${port.name} needs a value.`);
    return undefined;
  }
  let value = raw;
  if (port.cardinality === "many" || ["array", "object", "table", "any", "json", "argv"].includes(port.type)) {
    try {value = JSON.parse(raw);} catch {throw new Error(`${port.name} needs valid JSON.`);}
  } else if (port.type === "boolean") {
    if (!["true", "false"].includes(raw)) throw new Error(`${port.name} needs True or False.`);
    value = raw === "true";
  } else if (["number", "integer"].includes(port.type)) {
    value = Number(raw);
  }
  if (!inputMatches(value, port)) throw new Error(`${port.name} does not match its ${port.type} type.`);
  validateJsonData(value);
  return value;
}

export function inputMatches(value, port) {
  if (value === null && (port.required === false || port.cardinality === "optional")) return true;
  const matches = item => {
    if (port.type === "any" || port.type === "json") return true;
    if (port.type === "integer") return Number.isSafeInteger(item);
    if (port.type === "number") return typeof item === "number" && Number.isFinite(item);
    if (port.type === "array") return Array.isArray(item);
    if (port.type === "argv") return Array.isArray(item) && item.every(argument => typeof argument === "string");
    if (port.type === "directory") return typeof item === "string";
    if (port.type === "file") return typeof item === "string" || item !== null && typeof item === "object" && !Array.isArray(item);
    if (port.type === "table") return item !== null && typeof item === "object";
    if (port.type === "object") return item !== null && typeof item === "object" && !Array.isArray(item);
    return typeof item === port.type;
  };
  return port.cardinality === "many" ? Array.isArray(value) && value.every(matches) : matches(value);
}

export function validateSlices(graph, slices) {
  validateJsonData(slices);
  if (!Array.isArray(slices) || !slices.length || slices.length > 1000) throw new Error("Use 1–1,000 run items.");
  const names = new Set();
  const tasks = new Map(graph.tasks.map(task => [task.id, task]));
  const external = new Set(graph.externalInputs.map(item => portKey(item.task, item.input)));
  return slices.map((item, index) => {
    if (!item || typeof item !== "object" || Array.isArray(item)) throw new Error(`Item ${index + 1} must be an object.`);
    if (Object.keys(item).some(key => !["id", "parameters", "inputs"].includes(key))) throw new Error(`Item ${index + 1} contains an unknown field.`);
    const id = item.id ?? `item-${index + 1}`;
    if (typeof id !== "string" || !id.trim() || id.length > 128 || /[\u0000-\u001f]/.test(id) || names.has(id)) throw new Error("Run item names must be unique and nonempty.");
    names.add(id);
    const parameters = item.parameters || {};
    const inputs = item.inputs || {};
    for (const value of [parameters, inputs]) if (typeof value !== "object" || Array.isArray(value) || Object.keys(value).some(key => !tasks.has(key))) throw new Error(`${id} refers to an unknown tool.`);
    for (const [task, settings] of Object.entries(parameters)) {
      if (!settings || typeof settings !== "object" || Array.isArray(settings) || ["identity", "jobId", "sliceId", "taskId"].some(key => own(settings, key))) throw new Error(`${task} settings must be a JSON object without execution identity fields.`);
    }
    for (const [task, values] of Object.entries(inputs)) {
      if (!values || typeof values !== "object" || Array.isArray(values)) throw new Error(`${task} inputs must be an object.`);
      for (const [name, value] of Object.entries(values)) {
        const port = tasks.get(task).inputs.find(port => port.name === name);
        if (!port || !external.has(portKey(task, name))) throw new Error(`${task}.${name} is not a declared run input.`);
        if (!inputMatches(value, port)) throw new Error(`${task}.${name} does not match its declared type.`);
      }
    }
    for (const binding of graph.externalInputs) {
      const port = tasks.get(binding.task)?.inputs.find(port => port.name === binding.input);
      if (!port) throw new Error("A run input refers to a removed port.");
      if (port.required !== false && port.cardinality !== "optional" && !own(inputs[binding.task] || {}, binding.input)) throw new Error(`${id} needs ${binding.task}.${binding.input}.`);
    }
    return {id, parameters: clone(parameters), inputs: clone(inputs)};
  });
}

/** Cancellation and revision ownership for validation/generation responses. */
export function latestRequest() {
  let revision = 0;
  let controller;
  return {
    begin() {controller?.abort(); controller = new AbortController(); const current = ++revision; return {signal: controller.signal, current: () => current === revision && !controller.signal.aborted};},
    invalidate() {revision++; controller?.abort();},
  };
}
