/* Supported JSON shape guarantees; no coercion, reference fetch or file inspection. */
import {canonicalUnit, nodeFileSchema, validFileSchema, fileSchemasCompatible} from "./scientific-contracts.js";
const own = (value, key) => Object.prototype.hasOwnProperty.call(value, key);
const object = value => value !== null && typeof value === "object" && !Array.isArray(value);
const jsonTypes = ["object", "array", "string", "integer", "number", "boolean", "null"];
const annotations = ["title", "description", "$comment", "default", "examples", "$schema", "$id"];
const supported = new Set(["type", "nullable", "items", "prefixItems", "properties", "required", "additionalProperties", "x-trail", "units", "semanticType", "mediaType", "fileSchema", "const", "enum", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "minItems", "maxItems", "minLength", "maxLength", ...annotations]);
const structural = new Set(["prefixItems", "properties", "required", "additionalProperties"]);
/** Same primitive/array subset as the server's _CAST_SCHEMA_KEYS. */
export const conversionSchemaSupported = schema => object(schema)
  && Object.keys(schema).every(key => supported.has(key) && !structural.has(key));
const trailFields = ["type", "nullable", "units", "semanticType", "mediaType", "dtype", "fileSchema"];
const opaque = ["$ref", "$dynamicRef", "anyOf", "oneOf", "allOf", "not", "if", "then", "else"];
const schemaMaps = ["properties", "patternProperties", "dependentSchemas", "$defs", "definitions"];
const schemaLists = ["allOf", "anyOf", "oneOf"];
const schemaSingles = ["not", "if", "then", "else", "contains", "propertyNames", "unevaluatedProperties", "unevaluatedItems"];
const empty = value => object(value) && Object.keys(value).length === 0;
export const jsonTypeUnion = ["null", "boolean", "integer", "number", "string", "object", "array"];
export function explicitJsonType(schema) {
  if (!object(schema) || Object.keys(schema).some(key => !["type", "x-trail", ...annotations].includes(key))) return null;
  const types = schema.type, annotation = schema["x-trail"];
  return Array.isArray(types) && types.length === jsonTypes.length && new Set(types).size === jsonTypes.length && types.every(type => jsonTypes.includes(type))
    && object(annotation) && Object.keys(annotation).length === 1 && ["json", "any"].includes(annotation.type) ? annotation.type : null;
}
export function schemaType(schema) {
  if (!object(schema) || opaque.some(key => own(schema, key))) return {type: null, nullable: false};
  let type = schema.type, nullable = schema.nullable === true;
  if (Array.isArray(type)) {if (type.length !== 2 || !type.includes("null") || new Set(type).size !== 2) return {type: null, nullable: false}; type = type.find(item => item !== "null"); nullable = true;}
  if (type == null && object(schema.properties)) type = "object";
  if (type == null && (own(schema, "items") || own(schema, "prefixItems"))) type = "array";
  return typeof type === "string" && jsonTypes.includes(type) ? {type, nullable: nullable || type === "null"} : {type: null, nullable: false};
}
export function validSchema(schema, depth = 0, item = false, forceArray = false) {
  if (depth > 320) return false;
  if (typeof schema === "boolean") return !item;
  if (!object(schema)) return false;
  if (explicitJsonType(schema)) return true;
  if (item && (empty(schema) || !own(schema, "type") && !schemaType(schema).type)) return false;
  if (own(schema, "type")) {const values = Array.isArray(schema.type) ? schema.type : [schema.type]; if (!values.length || values.some(type => !jsonTypes.includes(type)) || new Set(values).size !== values.length) return false;}
  for (const [minimum, maximum] of [["minItems", "maxItems"], ["minLength", "maxLength"]]) {
    for (const key of [minimum, maximum]) if (own(schema, key) && (!Number.isSafeInteger(schema[key]) || schema[key] < 0 || schema[key] > 1000000)) return false;
    if (own(schema, minimum) && own(schema, maximum) && schema[minimum] > schema[maximum]) return false;
  }
  if (own(schema, "nullable") && typeof schema.nullable !== "boolean") return false;
  for (const key of ["minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"]) if (own(schema, key) && (typeof schema[key] !== "number" || !Number.isFinite(schema[key]))) return false;
  if (own(schema, "minimum") && own(schema, "maximum") && schema.minimum > schema.maximum) return false;
  if (own(schema, "const") && !jsonValue(schema.const, depth)) return false;
  if (own(schema, "enum") && (!Array.isArray(schema.enum) || !schema.enum.length || schema.enum.length > 64 || schema.enum.some((value, i) => !jsonValue(value, depth) || schema.enum.slice(0, i).some(earlier => sameJson(value, earlier))))) return false;
  for (const node of [schema, schema["x-trail"] || {}]) if (own(node, "units") && (typeof node.units !== "string" || node.units.length > 64 || /[\u0000-\u001f]/.test(node.units))) return false;
  try {
    const file = nodeFileSchema(schema);
    if (file != null && (!["string", "object"].includes(schemaType(schema).type) || !validFileSchema(file, child => validSchema(child, depth + 1)))) return false;
    if (canonicalUnit(schema.units) && canonicalUnit(schema["x-trail"]?.units) && canonicalUnit(schema.units) !== canonicalUnit(schema["x-trail"].units)) return false;
  } catch {return false;}
  if (own(schema, "x-trail")) {
    const annotation = schema["x-trail"];
    if (!object(annotation) || Object.keys(annotation).some(key => !trailFields.includes(key))) return false;
    if (own(annotation, "nullable") && typeof annotation.nullable !== "boolean") return false;
    if (annotation.nullable === false && schemaType(schema).nullable) return false;
    if (own(annotation, "dtype") && (!["float32", "float64"].includes(annotation.dtype) || schemaType(schema).type !== "number" || (annotation.type || "number") !== "number")) return false;
  }
  for (const key of schemaMaps) if (own(schema, key) && (!object(schema[key]) || Object.values(schema[key]).some(child => !validSchema(child, depth + 1)))) return false;
  if (own(schema, "required") && (!Array.isArray(schema.required) || schema.required.some(key => typeof key !== "string") || new Set(schema.required).size !== schema.required.length)) return false;
  const kinds = Array.isArray(schema.type) ? schema.type : [schema.type];
  if (forceArray || schemaType(schema).type === "array" || kinds.includes("array")) {
    if (!own(schema, "items") || schema.items === true || empty(schema.items)) return false;
    if (schema.items === false && !(Array.isArray(schema.prefixItems) && schema.prefixItems.length)) return false;
  }
  for (const key of ["items", "additionalProperties"]) if (own(schema, key)) {
    if (key === "items" && Array.isArray(schema[key])) return false;
    if (!validSchema(schema[key], depth + 1, key === "items" && schema[key] !== false)) return false;
  }
  if (own(schema, "prefixItems") && !(Array.isArray(schema.prefixItems) && schema.prefixItems.every(child => validSchema(child, depth + 1, true)))) return false;
  for (const key of schemaLists) if (own(schema, key) && !(Array.isArray(schema[key]) && schema[key].every(child => validSchema(child, depth + 1)))) return false;
  for (const key of schemaSingles) if (own(schema, key) && !validSchema(schema[key], depth + 1)) return false;
  if (own(schema, "dependencies") && (!object(schema.dependencies) || Object.values(schema.dependencies).some(child => !(Array.isArray(child) && child.every(key => typeof key === "string")) && !validSchema(child, depth + 1)))) return false;
  return true;
}
/** Incomplete array construction may live in an editor, never in a saved declaration. */
export function arrayItemsError(port) {
  let schema;
  try {schema = port.nestedSchema === undefined || port.nestedSchema === "" ? undefined : typeof port.nestedSchema === "string" ? JSON.parse(port.nestedSchema) : port.nestedSchema;}
  catch {return port.type === "array" ? "Choose array item type, or correct the array schema." : "";}
  function complete(node, force = false, item = false, depth = 0) {
    if (depth > 320) return false;
    if (explicitJsonType(node)) return !force;
    if (!object(node)) return !force && !item;
    if (item && (empty(node) || !own(node, "type") && !schemaType(node).type)) return false;
    const kinds = Array.isArray(node.type) ? node.type : [node.type];
    if (force || schemaType(node).type === "array" || kinds.includes("array")) {
      if (!own(node, "items") || node.items === true || empty(node.items)) return false;
      if (node.items === false && !(Array.isArray(node.prefixItems) && node.prefixItems.length)) return false;
    }
    if (own(node, "items") && (Array.isArray(node.items) || !complete(node.items, false, node.items !== false, depth + 1))) return false;
    if (Array.isArray(node.prefixItems) && node.prefixItems.some(child => !complete(child, false, true, depth + 1))) return false;
    for (const key of schemaMaps) if (object(node[key]) && Object.values(node[key]).some(child => !complete(child, false, false, depth + 1))) return false;
    for (const key of schemaLists) if (Array.isArray(node[key]) && node[key].some(child => !complete(child, false, false, depth + 1))) return false;
    for (const key of [...schemaSingles, "additionalProperties"]) if (own(node, key) && !complete(node[key], false, false, depth + 1)) return false;
    if (object(node.dependencies) && Object.values(node.dependencies).some(child => !Array.isArray(child) && !complete(child, false, false, depth + 1))) return false;
    return true;
  }
  return complete(schema, port.type === "array") ? "" : "Choose array item type.";
}
export function sameJson(a, b) {
  if (a === b) return true;
  if (Array.isArray(a) || Array.isArray(b)) return Array.isArray(a) && Array.isArray(b) && a.length === b.length && a.every((item, index) => sameJson(item, b[index]));
  if (!object(a) || !object(b)) return false;
  const keys = Object.keys(a); return keys.length === Object.keys(b).length && keys.every(key => own(b, key) && sameJson(a[key], b[key]));
}
export function portSchema(port) {
  let schema = port.nestedSchema === undefined ? {} : typeof port.nestedSchema === "string" ? JSON.parse(port.nestedSchema) : port.nestedSchema;
  if (!object(schema)) throw new Error("A nested schema must be an object.");
  schema = {...schema};
  if (!own(schema, "type") && jsonTypes.includes(port.type)) schema.type = port.type;
  if (port.units && ["number", "integer", "array"].includes(port.type) && !schema.units && !schema["x-trail"]?.units) schema.units = port.units;
  if (port.type === "argv" && empty(schema)) schema = {type: "array", items: {type: "string"}};
  return schema;
}
export function validPortSchema(port) {
  try {
    if (own(port, "fileSchema") && (port.type !== "file" || !validFileSchema(port.fileSchema, validSchema))) return false;
    if (port.nestedSchema === undefined) return port.type !== "array";
    const schema = typeof port.nestedSchema === "string" ? JSON.parse(port.nestedSchema) : port.nestedSchema;
    if (!object(schema) || !validSchema(schema, 0, false, port.type === "array")) return false;
    const embedded = nodeFileSchema(schema), units = schema.units ?? schema["x-trail"]?.units;
    if (embedded != null && port.fileSchema != null && !sameJson(embedded, port.fileSchema)) return false;
    if (canonicalUnit(port.units) && canonicalUnit(units) && canonicalUnit(port.units) !== canonicalUnit(units)) return false;
    if (explicitJsonType(schema)) return ["json", "any"].includes(port.type);
    const physical = schemaType(schema).type;
    const representations = {file: ["string", "object"], directory: ["string", "object"], table: ["object", "array"], argv: ["array"], number: ["integer", "number"], json: jsonTypes, any: jsonTypes};
    return !physical || physical === "null" && port.nullable === true || (representations[port.type] || [port.type]).includes(physical);
  } catch {return false;}
}
export function schemasCompatible(source, target) {
  if (explicitJsonType(target)) return true;
  if (explicitJsonType(source)) return false;
  if (target === true || empty(target)) return true;
  if (target === false) return source === false;
  if (source === false) return true;
  if (!object(source) || !object(target)) return false;
  if ([...Object.keys(source), ...Object.keys(target)].some(key => !supported.has(key))) return sameJson(source, target);
  const from = schemaType(source), to = schemaType(target);
  from.nullable ||= object(source["x-trail"]) && source["x-trail"].nullable === true;
  to.nullable ||= object(target["x-trail"]) && target["x-trail"].nullable === true;
  if (to.type === null && target.type != null) return sameJson(source, target);
  if (to.type && (!from.type || from.type !== to.type && !(from.type === "integer" && to.type === "number"))) return false;
  if (from.nullable && !to.nullable) return false;
  for (const [minimum, maximum] of [["minItems", "maxItems"], ["minLength", "maxLength"]]) {
    if (own(target, minimum) && (source[minimum] ?? 0) < target[minimum]) return false;
    if (own(target, maximum) && (!own(source, maximum) || source[maximum] > target[maximum])) return false;
  }
  const actual = object(source["x-trail"]) ? source["x-trail"] : {}, expected = object(target["x-trail"]) ? target["x-trail"] : {};
  if (expected.dtype && actual.dtype !== expected.dtype && !(actual.dtype === "float32" && expected.dtype === "float64")) return false;
  if (Object.keys(expected).some(key => !["dtype", "nullable", "units", "semanticType", "mediaType", "fileSchema"].includes(key) && actual[key] !== expected[key])) return false;
  for (const key of ["units", "semanticType", "mediaType"]) {
    let wanted = target[key] ?? expected[key], value = source[key] ?? actual[key];
    if (key === "units") {wanted = canonicalUnit(wanted); value = canonicalUnit(value); if (from.type === "array" && to.type === "array") continue;}
    if (wanted != null && value !== wanted) return false;
  }
  if (!fileSchemasCompatible(nodeFileSchema(source), nodeFileSchema(target), schemasCompatible)) return false;
  const finite = own(source, "const") ? [source.const] : source.enum;
  if (finite !== undefined) return finite.every(value => schemaValueMatches(value, target));
  if (own(target, "const") || own(target, "enum")) return false;
  const interval = schema => {
    const lows = ["minimum", "exclusiveMinimum"].filter(key => own(schema, key)).map(key => [schema[key], key === "exclusiveMinimum"]);
    const highs = ["maximum", "exclusiveMaximum"].filter(key => own(schema, key)).map(key => [schema[key], key === "exclusiveMaximum"]);
    return [lows.sort((a, b) => b[0] - a[0] || Number(b[1]) - Number(a[1]))[0] || [-Infinity, false], highs.sort((a, b) => a[0] - b[0] || Number(b[1]) - Number(a[1]))[0] || [Infinity, false]];
  };
  const [low, high] = interval(source), [min, max] = interval(target);
  if (low[0] < min[0] || low[0] === min[0] && min[1] && !low[1] || high[0] > max[0] || high[0] === max[0] && max[1] && !high[1]) return false;
  if (from.type === "array" || to.type === "array") {
    if (own(source, "prefixItems") || own(target, "prefixItems") || Array.isArray(source.items) || Array.isArray(target.items)) return sameJson(source, target);
    const inherited = schema => {let child = own(schema, "items") ? schema.items : true; const units = schema.units ?? schema["x-trail"]?.units; if (object(child) && units && ["array", "number", "integer"].includes(schemaType(child).type) && !child.units && !child["x-trail"]?.units) child = {...child, units}; return child;};
    if (own(target, "items")) return schemasCompatible(inherited(source), inherited(target));
  }
  if (from.type === "object" || to.type === "object") {
    const fromFields = source.properties || {}, toFields = target.properties || {}, fromExtra = source.additionalProperties ?? true, toExtra = target.additionalProperties ?? true;
    if ((target.required || []).some(key => !(source.required || []).includes(key))) return false;
    for (const [key, constraint] of Object.entries(toFields)) {const candidate = own(fromFields, key) ? fromFields[key] : fromExtra; if (candidate !== false && !schemasCompatible(candidate, constraint)) return false;}
    for (const [key, constraint] of Object.entries(fromFields)) if (!own(toFields, key) && !schemasCompatible(constraint, toExtra)) return false;
    if (!schemasCompatible(fromExtra, toExtra)) return false;
  }
  return true;
}
export function compatibleSchemasForPorts(output, input) {
  try {
    const source = portSchema(output), target = portSchema(input);
    return validPortSchema(output) && validPortSchema(input) && fileSchemasCompatible(output.fileSchema, input.fileSchema, schemasCompatible) && (!input.nestedSchema || schemasCompatible(source, target));
  } catch {return false;}
}
export function schemaValueMatches(value, schema, depth = 0) {
  if (depth > 320) return false;
  if (explicitJsonType(schema)) return jsonValue(value, depth);
  if (schema === true || empty(schema)) return true;
  if (schema === false || !object(schema) || Object.keys(schema).some(key => !supported.has(key))) return false;
  const kind = schemaType(schema);
  if (own(schema, "const") && !sameJson(value, schema.const) || own(schema, "enum") && !schema.enum.some(option => sameJson(value, option))) return false;
  if (value === null && (kind.nullable || object(schema["x-trail"]) && schema["x-trail"].nullable === true)) return true;
  const matches = {string: typeof value === "string", integer: typeof value === "number" && Number.isSafeInteger(value), number: typeof value === "number", boolean: typeof value === "boolean", object: object(value), array: Array.isArray(value), null: value === null};
  if (own(schema, "type") && kind.type === null) {
    const primitives = ["string", "integer", "number", "boolean", "null"];
    if (!Array.isArray(schema.type) || schema.type.length < 2 || schema.type.some(item => !primitives.includes(item)) || !schema.type.some(item => matches[item])) return false;
  }
  if (kind.type && !matches[kind.type] || typeof value === "number" && !Number.isFinite(value)) return false;
  if (typeof value === "number" && (own(schema, "minimum") && value < schema.minimum || own(schema, "maximum") && value > schema.maximum || own(schema, "exclusiveMinimum") && value <= schema.exclusiveMinimum || own(schema, "exclusiveMaximum") && value >= schema.exclusiveMaximum)) return false;
  const bounds = typeof value === "string" ? ["minLength", "maxLength"] : Array.isArray(value) ? ["minItems", "maxItems"] : null;
  if (bounds) {
    const length = typeof value === "string" ? [...value].length : value.length, [minimum, maximum] = bounds;
    if (own(schema, minimum) && length < schema[minimum] || own(schema, maximum) && length > schema[maximum]) return false;
  }
  const precision = object(schema["x-trail"]) ? schema["x-trail"].dtype : undefined;
  if (precision && (typeof value !== "number" || !Number.isFinite(value) || precision === "float32" && Math.fround(value) !== value)) return false;
  if (Array.isArray(value)) {
    if (Array.isArray(schema.items)) return false;
    const prefix = Array.isArray(schema.prefixItems) ? schema.prefixItems : [];
    if (!value.every((item, index) => schemaValueMatches(item, index < prefix.length ? prefix[index] : own(schema, "items") ? schema.items : true, depth + 1))) return false;
  }
  if (object(value)) {
    if (Array.isArray(schema.required) && schema.required.some(key => !own(value, key))) return false;
    const properties = object(schema.properties) ? schema.properties : {};
    if (!Object.entries(value).every(([key, item]) => schemaValueMatches(item, own(properties, key) ? properties[key] : own(schema, "additionalProperties") ? schema.additionalProperties : true, depth + 1))) return false;
  }
  return true;
}
function jsonValue(value, depth) {
  if (depth > 320) return false;
  if (value === null || typeof value === "string" || typeof value === "boolean") return true;
  if (typeof value === "number") return Number.isFinite(value);
  if (Array.isArray(value)) return value.every(child => jsonValue(child, depth + 1));
  return object(value) && [Object.prototype, null].includes(Object.getPrototypeOf(value)) && Object.values(value).every(child => jsonValue(child, depth + 1));
}
