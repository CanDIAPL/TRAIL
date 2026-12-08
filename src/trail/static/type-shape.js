/* JSON-only type editing. Array items describe one value; cardinality stays separate. */
import {arrayItemsError, explicitJsonType, jsonTypeUnion} from "./value-schema.js";
const own = (value, key) => Object.prototype.hasOwnProperty.call(value, key);
const object = value => value !== null && typeof value === "object" && !Array.isArray(value);
const copy = value => JSON.parse(JSON.stringify(value));
const complex = ["$ref", "$dynamicRef", "oneOf", "anyOf", "allOf", "not", "if", "then", "else"];
export function parseTypeSchema(value) {
  if (value === undefined || value === "") return undefined;
  try {const parsed = typeof value === "string" ? JSON.parse(value) : value; return object(parsed) ? parsed : null;} catch {return null;}
}
export function schemaKind(schema) {
  if (!object(schema) || complex.some(key => own(schema, key))) return null;
  let type = schema.type, nullable = schema.nullable === true;
  if (Array.isArray(type)) {const kinds = type.filter(item => item !== "null"); if (type.length !== 2 || kinds.length !== 1) return null; type = kinds[0]; nullable = true;}
  if (type === undefined) type = object(schema.properties) ? "object" : own(schema, "items") || own(schema, "prefixItems") ? "array" : null;
  return ["array", "object", "string", "integer", "number", "boolean", "null"].includes(type) ? {type, nullable: nullable || type === "null"} : null;
}
export function numericDtype(port) {
  const schema = parseTypeSchema(port?.nestedSchema);
  return object(schema?.["x-trail"]) ? schema["x-trail"].dtype : undefined;
}
export function schemaPort(schema) {
  const wildcard = explicitJsonType(schema);
  if (wildcard) return {type: wildcard, nestedSchema: copy(schema)};
  const kind = schemaKind(schema);
  if (!kind) return {type: "", nestedSchema: copy(schema || {})};
  const annotation = object(schema["x-trail"]) ? schema["x-trail"] : {};
  const port = {type: annotation.type || (kind.type === "null" ? "json" : kind.type), nullable: kind.nullable || annotation.nullable === true, nestedSchema: copy(schema)};
  for (const key of ["units", "semanticType", "mediaType", "fileSchema"]) if (own(schema, key) || own(annotation, key)) port[key] = own(schema, key) ? schema[key] : annotation[key];
  return port;
}
export function arrayItem(port) {
  if (port?.type !== "array") return {mode: "none"};
  const schema = parseTypeSchema(port.nestedSchema);
  if (schema === null) return {mode: "invalid"};
  if (schema && (complex.some(key => own(schema, key)) || own(schema, "prefixItems") || Array.isArray(schema.items) || schema.items === false)) return {mode: "advanced"};
  if (!object(schema?.items) || !Object.keys(schema.items).length) return {mode: "incomplete", port: {type: ""}};
  return {mode: schemaKind(schema.items) || explicitJsonType(schema.items) ? "typed" : "advanced", port: schemaPort(schema.items)};
}
export function shapeLabel(port, types = [], depth = 0) {
  if (!port || depth > 128) return "…";
  if (port.type === "array") {
    if (arrayItemsError(port)) return "Array…";
    const item = arrayItem(port);
    const schema = parseTypeSchema(port.nestedSchema);
    const tuple = Array.isArray(schema?.prefixItems) && schema.items === false ? `(${schema.prefixItems.map(child => {const value = schemaPort(child); return shapeLabel(value, types, depth + 1) + (value.nullable ? " | null" : "");}).join(", ")})` : null;
    const label = item.mode === "typed" ? shapeLabel(item.port, types, depth + 1) + (item.port.nullable ? " | null" : "") : tuple || "Declared schema";
    return `Array[${label}]`;
  }
  if (port.type === "number") {const dtype = numericDtype(port); return dtype === "float32" ? "Float32" : dtype === "float64" ? "Float64" : "Number";}
  if (port.type === "string" && !port.semanticType) return "String";
  if (port.type === "json") return "JSON";
  if (port.type === "any") return "Any";
  const match = types.find(item => ["type", "semanticType", "mediaType"].every(key => (item.port?.[key] || "") === (port[key] || "")) && numericDtype(item.port) === numericDtype(port));
  return match?.label || (port.semanticType ? `${port.semanticType.replaceAll("_", " ")} · ${port.type}` : ({integer: "Integer", boolean: "Boolean", object: "Object", file: "File", directory: "Directory", table: "Table", argv: "Argument list"}[port.type] || "Choose type"));
}
export function chooseType(port, preset) {
  const next = {...port};
  for (const key of ["type", "semanticType", "mediaType"]) delete next[key];
  if (port.type !== preset.port.type) delete next.nestedSchema;
  if (preset.port.type !== "file" || port.mediaType !== preset.port.mediaType) delete next.fileSchema;
  Object.assign(next, copy(preset.port));
  if (preset.port.type === "number") {
    const old = parseTypeSchema(port.type === "number" ? port.nestedSchema : undefined);
    if (old && !complex.some(key => own(old, key))) {
      const schema = copy(old), annotation = {...schema["x-trail"]}; delete annotation.dtype;
      const dtype = numericDtype(preset.port); if (dtype) annotation.dtype = dtype;
      if (Object.keys(annotation).length) schema["x-trail"] = annotation; else delete schema["x-trail"];
      next.nestedSchema = schema;
    }
  }
  return next;
}
export function schemaForType(port) {
  const prior = parseTypeSchema(port.nestedSchema), schema = prior ? copy(prior) : {};
  if (["json", "any"].includes(port.type)) return explicitJsonType(prior) === port.type ? schema : {type: [...jsonTypeUnion], "x-trail": {type: port.type}};
  const physical = ["array", "object", "string", "integer", "number", "boolean"].includes(port.type) ? port.type : ["file", "directory"].includes(port.type) ? "string" : port.type === "argv" ? "array" : port.type === "table" ? "object" : null;
  if (physical) schema.type = port.nullable ? [physical, "null"] : physical;
  const annotation = object(schema["x-trail"]) ? {...schema["x-trail"]} : {};
  if (physical && physical !== port.type) annotation.type = port.type;
  for (const key of ["semanticType", "mediaType", "units", "fileSchema"]) if (port[key]) annotation[key] = port[key];
  if (Object.keys(annotation).length) schema["x-trail"] = annotation;
  if (port.type === "argv" && !own(schema, "items")) schema.items = {type: "string"};
  return schema;
}
export function withArrayItem(port, item) {
  const info = arrayItem(port);
  if (["advanced", "invalid", "none"].includes(info.mode)) throw new Error("Edit this array's advanced schema without replacing its tuple or constraints.");
  const schema = copy(parseTypeSchema(port.nestedSchema) || {type: "array"});
  schema.items = schemaForType(item);
  return {...port, nestedSchema: schema};
}
