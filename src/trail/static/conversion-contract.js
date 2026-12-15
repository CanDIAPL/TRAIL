import {ASTRO_CALIBRATION, checkAstroCalibration} from "./astro-calibration-edge.js";
/* Conversion offers follow developer-declared types; defaults and examples do not change contracts. */
import {portSchema, sameJson, schemaType, validPortSchema} from "./value-schema.js";
import {shapeLabel} from "./type-shape.js";

const own = (value, key) => Object.prototype.hasOwnProperty.call(value, key);
const object = value => value !== null && typeof value === "object" && !Array.isArray(value);
const copy = value => JSON.parse(JSON.stringify(value));
const numeric = type => ["integer", "number"].includes(type);
const primitive = type => ["string", "integer", "number", "boolean"].includes(type);
const allowed = new Set(["type", "nullable", "items", "x-trail", "units", "semanticType", "mediaType", "title", "description", "$comment", "default", "examples", "$schema", "$id"]);
const issue = (code, message) => ({code, message});
const fileFormats = new Map([["application/fits", "fits"], ["image/fits", "fits"], ["application/x-hdf5", "hdf5"], ["application/hdf5", "hdf5"]]);
const fileFormat = port => port?.type === "file" ? fileFormats.get(port.mediaType) || null : null;
const conversionLabel = port => {const format = fileFormat(port); if (format) return format.toUpperCase(); let constrained = false; try {constrained = port?.type === "number" && schemaType(portSchema(port)).type === "integer";} catch {} return shapeLabel(port) + (constrained ? " (Integer values)" : "");};

/** Only these small declarations are persisted; target schemas come from the ports. */
export function conversionFields(edge) {
  const result = {};
  if (own(edge, "conversion")) {
    const value = edge.conversion;
    if (value?.kind === ASTRO_CALIBRATION) {
      if (own(edge, "allowNumericMismatch")) throw new Error("Choose a converter or an unconverted numeric connection.");
      return {conversion: copy(checkAstroCalibration(value))};
    }
    const keys = value?.kind === "cast" ? ["kind", "version", "rounding", "execution"] : value?.kind === "file-format" ? ["kind", "version", "execution", "hdf5Dataset"] : [];
    if (!object(value) || !keys.length || Object.keys(value).some(key => !keys.includes(key))
        || value.version !== 1 || own(value, "rounding") && value.rounding !== "truncate"
        || own(value, "execution") && !["inline", "per-slice"].includes(value.execution)) {
      throw new Error("Use a supported converter declaration and execution mode.");
    }
    if (own(value, "hdf5Dataset") && (typeof value.hdf5Dataset !== "string" || [...value.hdf5Dataset].length > 1024
        || !value.hdf5Dataset.startsWith("/") || /[\\\\\u0000-\u001f\u007f]/.test(value.hdf5Dataset)
        || value.hdf5Dataset.split("/").slice(1).some(part => !part || [".", ".."].includes(part)))) {
      throw new Error("Use an absolute HDF5 dataset path, such as /science/cube, without empty, dot, or parent segments.");
    }
    result.conversion = copy(value);
  }
  if (own(edge, "allowNumericMismatch")) {
    if (edge.allowNumericMismatch !== true) throw new Error("A numeric mismatch needs an explicit acknowledgement.");
    result.allowNumericMismatch = true;
  }
  if (result.conversion && result.allowNumericMismatch) throw new Error("Choose a converter or an unconverted numeric connection.");
  return result;
}

export const conversionExecution = declaration => declaration?.execution || (declaration?.kind === "file-format" ? "per-slice" : "inline");
const identity = declaration => {const value = copy(declaration); delete value.execution; delete value.hdf5Dataset; return value;};

function fileFormatOffer(output, input, strictCheck, unavailable) {
  const sourceFormat = fileFormat(output), targetFormat = fileFormat(input);
  if (!sourceFormat || !targetFormat || sourceFormat === targetFormat) return unavailable;
  if ([output, input].some(port => port.semanticType && !["image", "cube", "spectrum", "mask", "psf"].includes(port.semanticType))) return unavailable;
  const transformed = {...copy(output), mediaType: input.mediaType};
  if (output.nestedSchema !== undefined) {
    const schema = copy(portSchema(output));
    if (own(schema, "mediaType")) schema.mediaType = input.mediaType;
    if (object(schema["x-trail"]) && own(schema["x-trail"], "mediaType")) schema["x-trail"].mediaType = input.mediaType;
    transformed.nestedSchema = schema;
  }
  const checked = strictCheck(transformed, input);
  if (!checked.compatible) return {...unavailable, errors: checked.errors};
  return {...unavailable, available: true, sourceFormat, targetFormat,
    descriptor: {kind: "file-format", version: 1, execution: "per-slice"},
    warnings: [issue("file_format_runtime", "Converts image data and preserves FITS headers. Unsupported or ambiguous file layouts fail at run time.")],
  };
}

function castSchema(source, target, depth = 0) {
  if (depth > 320 || !object(source) || !object(target)) return null;
  if ([...Object.keys(source), ...Object.keys(target)].some(key => !allowed.has(key))) return null;
  const from = schemaType(source), to = schemaType(target);
  const sourceAnnotation = object(source["x-trail"]) ? source["x-trail"] : {};
  const targetAnnotation = object(target["x-trail"]) ? target["x-trail"] : {};
  // A semantic representation such as a file or table needs its own adapter.
  if (sourceAnnotation.type && sourceAnnotation.type !== from.type || targetAnnotation.type && targetAnnotation.type !== to.type) return null;
  if (from.type === "array" || to.type === "array") {
    if (from.type !== "array" || to.type !== "array") return null;
    const item = castSchema(source.items, target.items, depth + 1);
    if (!item) return null;
    const schema = {...copy(source), items: item.schema};
    if (targetAnnotation.type === "array") schema["x-trail"] = {...schema["x-trail"], type: "array"};
    return {...item, schema};
  }
  if (!primitive(from.type) || !primitive(to.type)) return null;
  const numericOnly = numeric(from.type) && numeric(to.type);
  const supported = from.type === to.type || numericOnly || from.type === "boolean" && numeric(to.type) || numeric(from.type) && to.type === "boolean"
    || from.type === "string" && ["integer", "number", "boolean"].includes(to.type)
    || to.type === "string" && ["integer", "number", "boolean"].includes(from.type);
  if (!supported) return null;
  const changed = from.type !== to.type || sourceAnnotation.dtype !== targetAnnotation.dtype;
  const schema = copy(source);
  schema.type = Array.isArray(source.type) ? [to.type, "null"] : to.type;
  const annotation = {...sourceAnnotation};
  if (annotation.type === from.type || targetAnnotation.type === to.type) annotation.type = to.type;
  delete annotation.dtype;
  if (targetAnnotation.dtype) annotation.dtype = targetAnnotation.dtype;
  if (Object.keys(annotation).length) schema["x-trail"] = annotation;
  else delete schema["x-trail"];
  return {
    schema, changed, numericOnly,
    booleanNumericMessage: from.type === "boolean" && numeric(to.type) ? "Boolean values become 0 (false) or 1 (true)." : numeric(from.type) && to.type === "boolean" ? "Zero becomes false; every other finite number becomes true." : "",
    requiresTruncation: from.type === "number" && to.type === "integer",
    losesPrecision: ["integer", "string"].includes(from.type) && to.type === "number"
      || to.type === "number" && from.type !== "boolean" && targetAnnotation.dtype === "float32" && (from.type !== "number" || sourceAnnotation.dtype !== "float32"),
  };
}

/** The strict compatibility function checks every constraint after changing only type/dtype. */
export function conversionOffer(output, input, strictCheck) {
  const unavailable = {
    available: false, numericOnly: false, requiresTruncation: false, descriptor: null,
    sourceLabel: conversionLabel(output), targetLabel: conversionLabel(input), warnings: [], errors: [],
  };
  if (!output || !input || !validPortSchema(output) || !validPortSchema(input)) return unavailable;
  if (output.type === "file" && input.type === "file") return fileFormatOffer(output, input, strictCheck, unavailable);
  if (!["array", "string", "integer", "number", "boolean"].includes(output.type)
      || !["array", "string", "integer", "number", "boolean"].includes(input.type)) return unavailable;
  let plan;
  try {plan = castSchema(portSchema(output), portSchema(input));} catch {return unavailable;}
  const declarationChanged = numeric(output.type) && numeric(input.type) && output.type !== input.type;
  if (!plan || !plan.changed && !declarationChanged) return unavailable;
  const transformed = {...copy(output), type: input.type, nestedSchema: plan.schema};
  const checks = strictCheck(transformed, input);
  if (!checks.compatible) return {...unavailable, errors: checks.errors};
  const warnings = [];
  if (plan.booleanNumericMessage) warnings.push(issue("boolean_numeric_conversion", plan.booleanNumericMessage));
  if (plan.requiresTruncation) warnings.push(issue("conversion_truncates_decimals", "Converting to Integer truncates decimals toward zero."));
  if (plan.losesPrecision) warnings.push(issue("conversion_precision_loss", "This conversion can lose numeric precision."));
  return {
    available: true, numericOnly: plan.numericOnly, requiresTruncation: plan.requiresTruncation,
    descriptor: {kind: "cast", version: 1, ...(plan.requiresTruncation ? {rounding: "truncate"} : {})},
    sourceLabel: conversionLabel(output), targetLabel: conversionLabel(input), warnings, errors: [],
  };
}

export function connectionCompatibility(output, input, edge, strictCheck) {
  const strict = strictCheck(output, input), offer = conversionOffer(output, input, strictCheck);
  const result = {compatible: strict.compatible, status: strict.compatible ? "compatible" : "incompatible", errors: strict.errors, warnings: [], offer};
  let fields;
  try {fields = conversionFields(edge);}
  catch (error) {return {...result, compatible: false, status: "incompatible", errors: [issue("conversion_invalid", error.message)]};}
  if (fields.conversion) {
    if (!offer.available || !sameJson(identity(fields.conversion), identity(offer.descriptor))
        || own(fields.conversion, "hdf5Dataset") && (offer.sourceFormat !== "hdf5" || offer.targetFormat !== "fits")) {
      return {...result, compatible: false, status: "incompatible", errors: [issue("conversion_unavailable", "This converter no longer matches the connected types. Remove it or update the connection.")]};
    }
    return {...result, compatible: true, status: "compatible", errors: [], warnings: [...offer.warnings]};
  }
  if (fields.allowNumericMismatch) {
    if (!offer.available || !offer.numericOnly) return {...result, compatible: false, status: "incompatible", errors: [issue("numeric_mismatch_invalid", "Only compatible numeric types can be passed without a converter.")]};
    return {...result, compatible: true, status: "warning", errors: [], warnings: [issue("numeric_mismatch", "Numeric types differ. Values pass unchanged at your own risk.")]};
  }
  if (offer.available && offer.numericOnly) {
    return {...result, compatible: false, status: "warning", errors: [issue("numeric_mismatch_ack_required", "Choose a converter, or acknowledge passing different numeric types unchanged.")], warnings: [issue("numeric_mismatch", "Numeric types differ; a decision is needed.")]};
  }
  return result;
}
