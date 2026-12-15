import {astroCalibrationDiagnostics} from "./astro-calibration-edge.js";
import {connectionCompatibility, conversionFields} from "./conversion-contract.js";
import {canonicalUnit, sameData} from "./scientific-contracts.js";
/* Data-only graph editing. View coordinates never enter compiler or run requests. */
import {arrayItemsError, compatibleSchemasForPorts, explicitJsonType, portSchema, schemaValueMatches, validSchema, validPortSchema} from "./value-schema.js";
export const LIMITS = Object.freeze({tasks: 16, connections: 64, ports: 32});
const own = (value, key) => Object.prototype.hasOwnProperty.call(value, key);
const reserved = new Set("False None True and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield match case self config config_json log metadata connections run runQuantum ConfigClass init inputs outputs json pexConfig pipeBase cT dispatch parameters values unwrap_value wrap_value prepare_inputs dispatch_bound".split(" "));
export const clone = value => JSON.parse(JSON.stringify(value));
export const emptyGraph = () => ({id: "my_pipeline", description: "", tasks: [], connections: [], externalInputs: []});
export const validIdentifier = value => typeof value === "string" && /^[A-Za-z][A-Za-z0-9_]{0,63}$/.test(value) && !reserved.has(value);
export const portKey = (task, port) => `${task}:${port}`;
export const outputKey = from => `${from.task}:${from.output}${from.path?.length ? ":" + JSON.stringify(from.path) : ""}`;
export const inputKey = to => `${to.task}:${to.input}${to.path?.length ? ":" + JSON.stringify(to.path) : ""}`;
export const edgeKey = edge => `${outputKey(edge.from)}>${inputKey(edge.to)}`;
export const pathsOverlap = (a = [], b = []) => {
  const size = Math.min(a.length, b.length);
  for (let index = 0; index < size; index++) if (a[index] !== b[index]) return false;
  return true;
};
export const OUTPUT_PATH_LIMIT = 128;
const projectionTypes = new Set(["any", "json", "object", "array", "string", "number", "integer", "boolean", "file", "directory", "table", "argv"]);
const projectionFields = ["type", "cardinality", "required", "nullable", "units", "semanticType", "mediaType", "nestedSchema", "fileSchema"];
const selectorError = (code, message) => Object.assign(new Error(message), {code});

export function outputPath(value = []) {
  if (!Array.isArray(value) || value.length > OUTPUT_PATH_LIMIT) throw selectorError("path_invalid", "Use at most 128 path keys or array indexes.");
  for (const token of value) if (!(typeof token === "string" || typeof token === "number" && Number.isSafeInteger(token) && token >= 0)) throw selectorError("path_invalid", "A path contains only text keys and nonnegative integer array indexes.");
  // Match the server's bounded, ASCII-escaped JSON token representation.
  const encoded = JSON.stringify(value).replace(/[^\x00-\x7f]/g, char => "\\u" + char.charCodeAt(0).toString(16).padStart(4, "0"));
  if (encoded.length + Math.max(0, value.length - 1) > 32768) throw selectorError("path_invalid", "This field path is too long.");
  return [...value];
}

export function projectionDeclaration(value) {
  if (!value || typeof value !== "object" || Array.isArray(value) || Object.keys(value).some(key => !projectionFields.includes(key)) || !projectionTypes.has(value.type)) throw selectorError("projection_invalid", "Choose a valid projected data type.");
  if (own(value, "cardinality") && !["one", "optional", "many", "unknown"].includes(value.cardinality)) throw selectorError("projection_invalid", "Choose a valid projected count.");
  for (const key of ["required", "nullable"]) if (own(value, key) && typeof value[key] !== "boolean") throw selectorError("projection_invalid", "Projected flags must be true or false.");
  for (const key of ["units", "semanticType", "mediaType"]) if (own(value, key) && (typeof value[key] !== "string" || value[key].length > 128)) throw selectorError("projection_invalid", "Projected type details must be short text.");
  if (own(value, "units") && (value.units.length > 64 || /[\u0000-\u001f]/.test(value.units))) throw selectorError("projection_invalid", "Projected units must be a short text label.");
  if (own(value, "mediaType") && !/^[a-z0-9][a-z0-9.+-]*\/[a-z0-9][a-z0-9.+-]*$/.test(value.mediaType)) throw selectorError("projection_invalid", "Choose a valid lowercase file format (MIME). ");
  if (own(value, "nestedSchema") && (!value.nestedSchema || typeof value.nestedSchema !== "object" || Array.isArray(value.nestedSchema))) throw selectorError("projection_invalid", "A projected schema must be a JSON object.");
  const incomplete = arrayItemsError(value);
  if (incomplete) throw selectorError("array_items_required", incomplete);
  if (!validPortSchema(value)) throw selectorError("projection_invalid", "The projected item schema or numeric precision is invalid.");
  validateJsonData(value);
  return clone(value);
}

/** Labels are presentation only; the exact token array is the stored identity. */
export function formatOutputPath(path = []) {
  return path.map(token => typeof token === "number" ? `[${token}]` : /^[A-Za-z_$][A-Za-z0-9_$]*$/.test(token) ? `.${token}` : `[${JSON.stringify(token)}]`).join("");
}
export const outputLabel = from => `${from.task}.${from.output}${formatOutputPath(from.path || [])}`;
export const inputLabel = to => `${to.task}.${to.input}${formatOutputPath(to.path || [])}`;
export function inputReference(to) {
  const next = {task: to.task, input: to.input};
  if (own(to, "path")) {
    const path = outputPath(to.path);
    if (path.length) next.path = path;
  }
  return next;
}

export function outputReference(from) {
  const next = {task: from.task, output: from.output};
  if (own(from, "path")) next.path = outputPath(from.path);
  if (own(from, "projection")) {
    if (!next.path?.length) throw selectorError("projection_root", "The whole output uses its declared port type.");
    next.projection = projectionDeclaration(from.projection);
  }
  return next;
}

const schemaObject = value => value !== null && typeof value === "object" && !Array.isArray(value);
function schemaType(schema) {
  if (!schemaObject(schema) || own(schema, "$ref") || own(schema, "$dynamicRef") || ["oneOf", "anyOf", "allOf", "not", "if", "then", "else"].some(key => own(schema, key))) return null;
  let type = schema.type, nullable = schema.nullable === true;
  if (Array.isArray(type)) {
    const others = type.filter(value => value !== "null");
    if (type.length !== 2 || others.length !== 1) return null;
    type = others[0]; nullable = true;
  }
  if (type === undefined || type === null) type = schemaObject(schema.properties) ? "object" : own(schema, "items") || own(schema, "prefixItems") ? "array" : null;
  return ["object", "array", "string", "number", "integer", "boolean", "null"].includes(type) ? {type, nullable: nullable || type === "null"} : null;
}
function rootSchema(port) {
  let schema = port.nestedSchema;
  if (typeof schema === "string") {try {schema = JSON.parse(schema);} catch {schema = null;}}
  const item = schemaObject(schema) ? clone(schema) : {};
  if (!own(item, "type") && ["object", "array", "string", "number", "integer", "boolean", "null"].includes(port.type)) item.type = port.type;
  if (port.nullable) item.nullable = true;
  if (port.units && ["array", "number", "integer"].includes(port.type) && !item.units && !item["x-trail"]?.units) item.units = port.units;
  return port.cardinality === "many" ? {type: "array", items: item} : item;
}
function missingAssemblyPath(schema, paths, base, path = []) {
  if (paths.some(tail => !tail.length)) return null;
  const type = schemaType(schema)?.type, grouped = new Map();
  for (const [first, ...tail] of paths) {
    if (!grouped.has(first)) grouped.set(first, []);
    grouped.get(first).push(tail);
  }
  if (type === "object") {
    const defaults = schemaObject(base) ? base : {};
    const properties = schemaObject(schema.properties) ? schema.properties : {};
    for (const key of Array.isArray(schema.required) ? schema.required : []) {
      if (!own(defaults, key) && !grouped.has(key)) return ["missing_required_field", [...path, key]];
    }
    for (const [key, children] of grouped) {
      if (typeof key !== "string" || !own(properties, key)) continue;
      const issue = missingAssemblyPath(properties[key], children, own(defaults, key) ? defaults[key] : undefined, [...path, key]);
      if (issue) return issue;
    }
  } else if (type === "array") {
    const defaults = Array.isArray(base) ? base : [], prefix = Array.isArray(schema.prefixItems) ? schema.prefixItems : [];
    let length = defaults.length;
    for (const index of [...grouped.keys()].filter(Number.isSafeInteger).sort((a, b) => a - b)) {
      if (index > length) return ["missing_array_index", [...path, length]];
      length = Math.max(length, index + 1);
      const issue = missingAssemblyPath(index < prefix.length ? prefix[index] : schema.items, grouped.get(index), defaults[index], [...path, index]);
      if (issue) return issue;
    }
  }
  return null;
}

function selectedSchema(port, path) {
  let schema = rootSchema(port);
  for (const token of path) {
    const kind = schemaType(schema);
    if (!kind) return {known: false};
    if (kind.type === "object") {
      if (typeof token !== "string") throw selectorError("path_type", "Object fields need text keys.");
      if (schemaObject(schema.properties) && own(schema.properties, token)) schema = schema.properties[token];
      else if (schema.additionalProperties === false) throw selectorError("path_missing", "Field is absent from this closed schema.");
      else return {known: false};
    } else if (kind.type === "array") {
      if (typeof token !== "number") throw selectorError("path_type", "Array items need integer indexes.");
      if (Array.isArray(schema.prefixItems) && token < schema.prefixItems.length) schema = schema.prefixItems[token];
      else if (schema.items === false) throw selectorError("path_missing", "Index is absent from this tuple schema.");
      else if (schemaObject(schema.items)) {const units = schema.units ?? schema["x-trail"]?.units; schema = clone(schema.items); if (units && ["array", "number", "integer"].includes(schemaType(schema)?.type) && !schema.units && !schema["x-trail"]?.units) schema.units = units;}
      else return {known: false};
    } else throw selectorError("path_type", "This value has no nested fields.");
  }
  const kind = schemaType(schema);
  const wildcard = explicitJsonType(schema);
  if (wildcard) return {known: true, schema, type: wildcard, nullable: true, wildcard: true};
  return kind ? {known: true, schema, ...kind} : {known: false};
}
function inferredProjection(selected) {
  const value = {type: selected.type === "null" ? "json" : selected.type, cardinality: "one", required: true, nullable: selected.nullable};
  const annotation = own(selected.schema, "x-trail") ? selected.schema["x-trail"] : {};
  const allowed = ["type", "nullable", "units", "semanticType", "mediaType", "dtype", "fileSchema"];
  if (!schemaObject(annotation) || Object.keys(annotation).some(key => !allowed.includes(key))) throw selectorError("projection_invalid", "The field schema has an invalid type annotation.");
  const type = own(annotation, "type") ? annotation.type : value.type;
  const representations = {file: ["string", "object"], directory: ["string", "object"], table: ["object", "array"], argv: ["array"], number: ["integer", "number"], json: ["object", "array", "string", "number", "integer", "boolean", "null"], any: ["object", "array", "string", "number", "integer", "boolean", "null"]};
  if (!projectionTypes.has(type) || !selected.wildcard && !(representations[type] || [type]).includes(selected.type) || annotation.nullable === false && selected.nullable) throw selectorError("projection_invalid", "The field type annotation conflicts with its JSON value.");
  Object.assign(value, Object.fromEntries(Object.entries(annotation).filter(([key]) => key !== "dtype")));
  for (const key of ["units", "semanticType", "mediaType", "fileSchema"]) if (own(selected.schema, key)) value[key] = selected.schema[key];
  value.nestedSchema = clone(selected.schema);
  return projectionDeclaration(value);
}
const projectionDefaults = value => ({cardinality: "one", required: true, nullable: false, ...value});

/** The server remains authoritative. This mirrors its data-only selector contract. */
export function resolveOutput(port, from = {}) {
  if (!port) return {known: false, port: null, errors: [{code: "missing_port", message: "Port removed"}]};
  try {
    const reference = outputReference(from), path = reference.path || [];
    if (!path.length) return {known: true, port, errors: []};
    const selected = selectedSchema(port, path);
    const declared = reference.projection ? projectionDefaults(reference.projection) : null;
    if (declared?.cardinality === "unknown") throw selectorError("cardinality_unknown", "Declare a known count for this field.");
    if (!selected.known) {
      if (!declared) throw selectorError("projection_required", "Declare the type for this unknown field path.");
      return {known: false, port: declared, errors: []};
    }
    const inferred = inferredProjection(selected);
    if (declared && Object.keys(reference.projection).some(key => {
      if (key === "nestedSchema") return !schemaCompatible(inferred[key], declared[key]) || !schemaCompatible(declared[key], inferred[key]);
      if (key === "fileSchema") return !sameData(inferred[key], declared[key]);
      return inferred[key] !== declared[key];
    })) throw selectorError("projection_mismatch", "Declared type differs from the known field schema.");
    return {known: true, port: inferred, schema: selected.schema, errors: []};
  } catch (error) {return {known: false, port: null, errors: [{code: error.code || "path_invalid", message: error.message}]};}
}

export function resolveInput(port, to = {}) {
  return resolveOutput(port, {task: to.task, output: to.input, ...(own(to, "path") ? {path: to.path} : {})});
}

/** Immediate children only: deep trees are expanded on demand, never eagerly mounted. */
export function outputChildren(port, path = []) {
  try {
    const selected = selectedSchema(port, outputPath(path));
    if (!selected.known || selected.wildcard) return {children: [], kind: "unknown", canAdd: true};
    if (selected.type === "object") return {
      kind: "object", canAdd: selected.schema.additionalProperties !== false,
      children: Object.keys(schemaObject(selected.schema.properties) ? selected.schema.properties : {}).map(key => ({path: [...path, key], token: key})),
    };
    if (selected.type === "array") return {
      kind: "array", canAdd: selected.schema.items !== false,
      itemIndex: schemaObject(selected.schema.items) ? (selected.schema.prefixItems?.length || 0) : null,
      children: (Array.isArray(selected.schema.prefixItems) ? selected.schema.prefixItems : []).map((_, index) => ({path: [...path, index], token: index})),
    };
    return {children: [], kind: selected.type, canAdd: false};
  } catch (error) {return {children: [], kind: "invalid", canAdd: false, error: error.message};}
}

export function validateJsonData(value, depth = 0) {
  if (depth > 320) throw new Error("JSON nesting exceeds the supported limit.");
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

export function taskFromTool(graph, tool, installedAdapters = []) {
  if (graph.tasks.length >= LIMITS.tasks) throw new Error("A pipeline supports up to 16 tools.");
  const installed = installedAdapters.find(adapter => adapter.id === (tool.adapter || tool.id));
  const contract = value => ({type: "any", cardinality: "one", required: true, nullable: false, ...value});
  const outputs = clone(tool.outputs || []).map(output => {
    const current = installed?.outputs?.find(port => port.name === output.name);
    if (own(output, "nestedSchema") || !current || !own(current, "nestedSchema")) return output;
    const declared = contract(output), authoritative = contract(current);
    if (["type", "cardinality", "required", "nullable", "units", "semanticType", "mediaType"].every(key => declared[key] === authoritative[key])) output.nestedSchema = clone(current.nestedSchema);
    return output;
  });
  return {
    id: nextTaskId(graph, tool.label || tool.name || tool.id),
    adapter: tool.adapter || tool.id,
    description: tool.description || "",
    inputs: clone(tool.inputs || []),
    outputs,
  };
}

export function renameTask(graph, previous, next) {
  if (!validIdentifier(next)) throw new Error("Use a name starting with a letter, followed by letters, digits, or underscores.");
  if (previous !== next && graph.tasks.some(task => task.id === next)) throw new Error("That tool name is already used in this pipeline.");
  return {
    ...graph,
    tasks: graph.tasks.map(task => task.id === previous ? {...task, id: next} : task),
    connections: graph.connections.map(edge => ({
      ...edge, from: {...edge.from, task: edge.from.task === previous ? next : edge.from.task},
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

/** Exact-target replacement is preserved. Ancestor and descendant bindings cannot overlap. */
export function connect(graph, from, to) {
  const source = graph.tasks.find(task => task.id === from.task)?.outputs.find(port => port.name === from.output);
  const destination = graph.tasks.find(task => task.id === to.task)?.inputs.find(port => port.name === to.input);
  to = inputReference(to);
  const selected = resolveOutput(source, from), target = resolveInput(destination, to);
  for (const port of [source, selected.port, destination, target.port].filter(Boolean)) {const issue = arrayItemsError(port); if (issue) throw new Error(issue);}
  if (selected.errors.some(error => error.code === "array_items_required")) throw new Error("Choose array item type.");
  const targetKey = inputKey(to);
  for (const edge of graph.connections) {
    if (edge.to.task === to.task && edge.to.input === to.input && inputKey(edge.to) !== targetKey && pathsOverlap(edge.to.path, to.path)) {
      throw new Error("Destination bindings overlap. Remove the whole or parent field wire before connecting its child.");
    }
  }
  if (to.path?.length && graph.externalInputs.some(input => input.task === to.task && input.input === to.input)) throw new Error("Remove the whole run-input binding before connecting its fields.");
  const existing = graph.connections.filter(edge => inputKey(edge.to) !== targetKey);
  if (existing.length >= LIMITS.connections) throw new Error("A pipeline supports up to 64 connections.");
  return {...graph,
    connections: [...existing, {from: outputReference(from), to: {...to}}],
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
    if (field === "units") {if (canonicalUnit(input[field]) && canonicalUnit(output[field]) !== canonicalUnit(input[field])) errors.push(problem(code, message));}
    else if (input[field] && output[field] !== input[field]) errors.push(problem(code, message));
  }
  if (output.nullable === true && !["json", "any"].includes(input.type) && input.nullable !== true) errors.push(problem("nullable_mismatch", "Input does not accept null"));
  if (!compatibleSchemasForPorts(output, input)) errors.push(problem("nestedSchema_mismatch", "Incompatible array items or schemas"));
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
    if (!incoming.has(key)) incoming.set(key, []);
    incoming.get(key).push(edge);
  }
  const connections = graph.connections.map((edge, index) => {
    const output = tasks.get(edge.from.task)?.outputs.find(port => port.name === edge.from.output);
    const input = tasks.get(edge.to.task)?.inputs.find(port => port.name === edge.to.input);
    const selected = resolveOutput(output, edge.from), target = resolveInput(input, edge.to);
    const failures = [...selected.errors, ...target.errors];
    const result = failures.length ? {compatible: false, status: "incompatible", errors: failures, warnings: []} : (astroCalibrationDiagnostics(edge, tasks.get(edge.from.task), tasks.get(edge.to.task), selected.port, target.port)
      ?? connectionCompatibility(selected.port, target.port, edge, (source, targetPort) => compatiblePorts(source, targetPort, baseTypes)));
    if (incoming.get(portKey(edge.to.task, edge.to.input)).some(other => other !== edge && pathsOverlap(other.to.path, edge.to.path))) result.errors.push(problem("duplicate_binding", "Destination bindings overlap"));
    if (reaches(edge.to.task, edge.from.task)) result.errors.push(problem("cycle", "Connection makes a loop"));
    return {...result, index, compatible: !result.errors.length, status: result.errors.some(error => error.code !== "numeric_mismatch_ack_required") ? "incompatible" : result.status};
  });
  const external = new Set(graph.externalInputs.map(item => portKey(item.task, item.input))), assemblyErrors = [];
  for (const task of graph.tasks) {
    if (!validIdentifier(task.id)) errors.push(problem("task_id", "Choose a valid tool name.", {task: task.id}));
    if (!task.outputs.length) errors.push(problem("output_required", "Add an output.", {task: task.id}));
    for (const port of [...task.inputs, ...task.outputs]) {
      const incomplete = arrayItemsError(port);
      if (incomplete) errors.push(problem("array_items_required", `${task.id}.${port.name}: ${incomplete}`, {task: task.id, port: port.name}));
    }
    for (const input of task.inputs) {
      const key = portKey(task.id, input.name);
      if (input.required !== false && input.cardinality !== "optional" && !incoming.has(key) && !external.has(key)) errors.push(problem("missing_input", `${task.id}.${input.name} needs a connection or run input.`, {task: task.id, port: input.name}));
      const paths = (incoming.get(key) || []).map(edge => edge.to.path || []);
      if (!paths.length || paths.some(path => !path.length)) continue;
      const missing = missingAssemblyPath(rootSchema(input), paths, input.defaultValue);
      if (missing) {
        const [code, path] = missing;
        const label = task.id + "." + input.name + path.map(key => JSON.stringify([key])).join("");
        const message = code === "missing_required_field" ? label + " is a required receiving field; connect it or supply a default."
          : label + " is missing; connect earlier receiving array items or supply a default.";
        assemblyErrors.push(problem(code, message, {task: task.id, port: input.name, path}));
      }
    }
  }
  const valid = !errors.length && connections.every(edge => edge.compatible);
  return {valid, runnable: valid && !assemblyErrors.length, connections, errors: [...errors, ...assemblyErrors], warnings: connections.flatMap(edge => (edge.warnings || []).map(warning => ({...warning, connection: edge.index})))};
}

export function graphRequest(graph) {
  const incomplete = graphArrayError(graph); if (incomplete) throw new Error(incomplete);
  return {schemaVersion: 1, pipeline: clone(graph)};
}

export function graphArrayError(graph) {
  for (const task of graph.tasks) for (const port of [...task.inputs, ...task.outputs]) {
    const issue = arrayItemsError(port); if (issue) return `${task.id}.${port.name}: ${issue}`;
  }
  for (const edge of graph.connections) if (edge.from.projection) {
    const issue = arrayItemsError(edge.from.projection); if (issue) return `${outputLabel(edge.from)}: ${issue}`;
  }
  return "";
}

/** Saved run configuration is inert data, separate from executable port contracts. */
export function draftConfiguration(graph, raw = {}) {
  validateJsonData(raw);
  if (!raw || typeof raw !== "object" || Array.isArray(raw) || Object.keys(raw).some(key => !["parameters", "inputs"].includes(key))) throw new Error("Saved tool settings need parameters and inputs objects.");
  const taskIds = new Set(graph.tasks.map(task => task.id));
  const result = {};
  for (const kind of ["parameters", "inputs"]) {
    const values = raw[kind] || {};
    if (!values || typeof values !== "object" || Array.isArray(values) || Object.keys(values).some(key => !taskIds.has(key))) throw new Error("Saved settings refer to an unknown tool.");
    result[kind] = {};
    for (const [taskId, value] of Object.entries(values)) {
      if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("Each tool's saved settings must be an object.");
      if (kind === "parameters" && ["identity", "jobId", "sliceId", "taskId", "sourcePort"].some(key => own(value, key))) throw new Error("Execution identity cannot be stored in tool settings.");
      if (kind === "inputs") {
        const names = new Set(graph.tasks.find(task => task.id === taskId).inputs.map(port => port.name));
        if (Object.keys(value).some(key => !names.has(key))) throw new Error("Saved inputs refer to an unknown port.");
      }
      result[kind][taskId] = clone(value);
    }
  }
  return result;
}

export function importDraft(value) {
  validateJsonData(value);
  const pipeline = value?.pipeline;
  if (value?.schemaVersion !== 1 || !pipeline || typeof pipeline !== "object" || Array.isArray(pipeline)) throw new Error("Choose a TRAIL pipeline JSON file.");
  if (!Array.isArray(pipeline.tasks) || pipeline.tasks.length > LIMITS.tasks || !Array.isArray(pipeline.connections) || pipeline.connections.length > LIMITS.connections || !Array.isArray(pipeline.externalInputs || [])) throw new Error("The pipeline has too many tools or connections.");
  if (!validIdentifier(pipeline.id)) throw new Error("The pipeline name is invalid.");
  const names = new Set();
  const fields = ["name", "dataset", "type", "required", "cardinality", "description", "defaultValue", "units", "nestedSchema", "fileSchema", "semanticType", "mediaType", "nullable"];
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
    return {from: outputReference(edge.from), to: inputReference(edge.to), ...conversionFields(edge)};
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
  const savedPaths = value.layout?.outputPaths || [];
  if (!Array.isArray(savedPaths) || savedPaths.length > 256) throw new Error("A draft supports up to 256 explored output paths.");
  const outputPaths = savedPaths.map(from => {
    if (!validIdentifier(from?.task) || !validIdentifier(from?.output)) throw new Error("An explored output path has an invalid port reference.");
    return outputReference(from);
  }).filter(from => from.path?.length && tasks.some(task => task.id === from.task && task.outputs.some(port => port.name === from.output)));
  const graph = {id: pipeline.id, description: String(pipeline.description || "").slice(0, 2048), tasks, connections, externalInputs};
  const incomplete = graphArrayError(graph); if (incomplete) throw new Error(incomplete);
  return {graph, positions, outputPaths, samples: draftSamples(graph, value.samples), ...(own(value, "configuration") ? {configuration: draftConfiguration(graph, value.configuration)} : {})};
}

/** Private test samples never become run bindings or public template values. */
export function draftSamples(graph, value = {}) {
  if (!schemaObject(value) || Object.keys(value).length > 16) throw new Error("Use one test sample per source.");
  const result = {};
  for (const [id, sample] of Object.entries(value)) {
    if (!graph.tasks.some(task => task.id === id && task.adapter === "candiapl.source.v1") || !schemaObject(sample) || Object.keys(sample).some(key => !["sourceId", "label"].includes(key)) || typeof sample.sourceId !== "string" || !/^[A-Za-z0-9_-]{16,128}$/.test(sample.sourceId) || typeof sample.label !== "string" || sample.label.length > 160 || /[\u0000-\u001f]/.test(sample.label)) throw new Error("A test sample must reference an owned source.");
    result[id] = clone(sample);
  }
  return result;
}

export function inputValue(raw, port) {
  if (!String(raw).trim()) {
    if (port.required !== false && port.cardinality !== "optional") throw new Error(`${port.name} needs a value.`);
    return undefined;
  }
  let value = raw;
  if (port.nullable === true && raw.trim() === "null") value = null;
  else if (port.cardinality === "many" || ["array", "object", "table", "any", "json", "argv"].includes(port.type)) {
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
  if (!validPortSchema(port)) return false;
  const nullMatches = () => {try {const schema = portSchema(port); return !own(schema, "const") && !own(schema, "enum") || schemaValueMatches(null, {...schema, nullable: true});} catch {return false;}};
  if (value === null && (port.nullable === true || port.required === false || port.cardinality === "optional")) return nullMatches();
  const matches = item => {
    if (item === null && port.nullable === true) return nullMatches();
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
  const checked = item => {
    if (!matches(item)) return false;
    if (item === null && port.nullable === true) return nullMatches();
    if (!port.nestedSchema) return true;
    try {const schema = portSchema(port); return validSchema(schema) && schemaValueMatches(item, schema);} catch {return false;}
  };
  return port.cardinality === "many" ? Array.isArray(value) && value.every(checked) : checked(value);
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
