/* Scientific metadata only: no fetches, path access or implicit unit conversion. */
const object = value => value !== null && typeof value === "object" && !Array.isArray(value);
const own = (value, key) => Object.prototype.hasOwnProperty.call(value, key);
const aliases = {dimensionless: "1", unitless: "1", jansky: "Jy", janskys: "Jy", parsec: "pc", parsecs: "pc", lightyear: "lyr", lightyears: "lyr", "light-year": "lyr", "astronomical unit": "AU", "astronomical units": "AU", au: "AU", "solar mass": "solMass", "solar masses": "solMass", m_sun: "solMass", msun: "solMass", degree: "deg", degrees: "deg", radian: "rad", radians: "rad", pixel: "pix", pixels: "pix", count: "ct", counts: "ct"};
export const unitOptions = ["1", "Jy", "mJy", "MJy/sr", "adu", "electron", "ct", "pix", "deg", "arcsec", "rad", "pc", "kpc", "Mpc", "lyr", "AU", "m", "km", "s", "yr", "K", "solMass", "kg", "km/s", "Hz", "mag"];
export function canonicalUnit(value) {if (typeof value !== "string" || value.length > 64 || /[\u0000-\u001f\u007f]/.test(value) || ["", "unknown", "unspecified", "not specified", "not applicable", "not-applicable", "none", "n/a", "?"].includes(value.trim().toLowerCase())) return null; const text = value.trim(); return aliases[text.toLowerCase()] || text;}
export const fileDtypes = ["bool", "string", "int8", "int16", "int32", "int64", "uint8", "uint16", "uint32", "uint64", "float16", "float32", "float64", "complex64", "complex128"];
export function sameData(a, b) {if (a === b) return true; if (Array.isArray(a) || Array.isArray(b)) return Array.isArray(a) && Array.isArray(b) && a.length === b.length && a.every((v, i) => sameData(v, b[i])); return object(a) && object(b) && Object.keys(a).length === Object.keys(b).length && Object.keys(a).every(k => own(b, k) && sameData(a[k], b[k]));}
export function nodeFileSchema(node) {const direct = node?.fileSchema, nested = node?.["x-trail"]?.fileSchema; if (direct != null && nested != null && !sameData(direct, nested)) throw new Error("Direct and nested file structures disagree."); return direct ?? nested;}
const unitValid = value => typeof value === "string" && value.length <= 64 && !/[\u0000-\u001f\u007f]/.test(value);
export function recognizedFileFormat(port) {
  if (port?.type !== "file") return null;
  const media = typeof port.mediaType === "string" ? port.mediaType.toLowerCase().split(";", 1)[0].trim() : "", semantic = typeof port.semanticType === "string" ? port.semanticType.toLowerCase() : "";
  if (["application/fits", "image/fits"].includes(media) || /(^|[_-])fits($|[_-])/.test(semantic)) return "fits";
  if (["application/x-hdf5", "application/hdf5"].includes(media) || /(^|[_-])hdf5?($|[_-])/.test(semantic)) return "hdf5";
  return null;
}
const internalPath = value => typeof value === "string" && value.length <= 1024 && value.startsWith("/") && !/[\\\u0000-\u001f\u007f]/.test(value) && (value === "/" || value.slice(1).split("/").every(part => part && ![".", ".."].includes(part)));
const axisBounds = axis => axis === null ? [0, Infinity] : Number.isSafeInteger(axis) ? [axis, axis] : [axis.minimum ?? 0, axis.maximum ?? Infinity];
export function validFileSchema(schema, validateSchema = () => true) {
  try {
    if (!object(schema) || schema.schemaVersion !== 1 || !["fits", "hdf5"].includes(schema.format) || new TextEncoder().encode(JSON.stringify(schema)).length > 32768) return false;
    const fields = schema.format === "fits" ? ["schemaVersion", "format", "hdus"] : ["schemaVersion", "format", "datasets", "groups"];
    if (Object.keys(schema).some(key => !fields.includes(key))) return false;
    const identities = new Set(); let count = 0;
    for (const collection of fields.slice(2)) {
      const members = schema[collection] || []; if (!Array.isArray(members)) return false; count += members.length;
      for (const member of members) {
        const allowed = collection === "hdus" ? ["selector", "kind", "required", "data", "header", "columns"] : collection === "datasets" ? ["path", "required", "data", "attributes"] : ["path", "required", "attributes"];
        if (!object(member) || Object.keys(member).some(key => !allowed.includes(key)) || own(member, "required") && typeof member.required !== "boolean") return false;
        let identity;
        if (collection === "hdus") {
          const selector = member.selector; if (!object(selector)) return false;
          if (own(selector, "index")) {if (Object.keys(selector).length !== 1 || !Number.isSafeInteger(selector.index) || selector.index < 0 || selector.index > 65535) return false; identity = "index:" + selector.index;}
          else {if (Object.keys(selector).some(key => !["name", "extver"].includes(key)) || typeof selector.name !== "string" || !selector.name.length || selector.name.length > 128 || /[\u0000-\u001f]/.test(selector.name) || own(selector, "extver") && (!Number.isSafeInteger(selector.extver) || selector.extver < 1 || selector.extver > 2147483647)) return false; identity = "name:" + selector.name.toUpperCase() + ":" + (selector.extver ?? "");}
          if (!["image", "table", "header"].includes(member.kind) || member.kind === "image" && (!member.data || own(member, "columns")) || member.kind === "table" && (!member.columns || own(member, "data")) || member.kind === "header" && (own(member, "data") || own(member, "columns"))) return false;
        } else {if (!internalPath(member.path) || collection === "datasets" && (member.path === "/" || !member.data)) return false; identity = "path:" + member.path;}
        if (identities.has(identity)) return false; identities.add(identity);
        if (own(member, "data")) {
          const data = member.data;
          if (!object(data) || Object.keys(data).some(key => !["dtype", "shape", "units"].includes(key)) || !fileDtypes.includes(data.dtype) || !Array.isArray(data.shape) || data.shape.length > 32 || own(data, "units") && !unitValid(data.units)) return false;
          for (const axis of data.shape) {
            if (axis === null) continue;
            if (Number.isSafeInteger(axis) && axis >= 0) continue;
            if (!object(axis) || !Object.keys(axis).length || Object.keys(axis).some(key => !["minimum", "maximum"].includes(key)) || Object.values(axis).some(value => !Number.isSafeInteger(value) || value < 0)) return false;
            const [lo, hi] = axisBounds(axis); if (lo > hi) return false;
          }
        }
        for (const field of ["header", "columns", "attributes"]) if (own(member, field) && (!object(member[field]) || member[field].type !== "object" || !validateSchema(member[field]))) return false;
      }
    }
    return count > 0 && count <= 64;
  } catch {return false;}
}
export function fileSchemasCompatible(source, target, schemaCompatible) {
  if (target == null) return true;
  if (source == null || !validFileSchema(source) || !validFileSchema(target) || source.format !== target.format) return false;
  const key = member => member.path !== undefined ? member.path : member.selector.name !== undefined ? {name: member.selector.name.toUpperCase(), ...(own(member.selector, "extver") ? {extver: member.selector.extver} : {})} : member.selector;
  for (const collection of ["hdus", "datasets", "groups"]) for (const wanted of target[collection] || []) {
    const actual = (source[collection] || []).find(candidate => sameData(key(candidate), key(wanted)));
    if (!actual || wanted.required !== false && actual.required === false || actual.kind !== wanted.kind) return false;
    if (wanted.data) {
      const from = actual.data, to = wanted.data;
      if (!from || from.dtype !== to.dtype || canonicalUnit(to.units) && canonicalUnit(from.units) !== canonicalUnit(to.units) || from.shape.length !== to.shape.length) return false;
      if (from.shape.some((axis, index) => {const [lo, hi] = axisBounds(axis), [min, max] = axisBounds(to.shape[index]); return lo < min || hi > max;})) return false;
    }
    for (const field of ["header", "columns", "attributes"]) if (own(wanted, field) && !schemaCompatible(actual[field] || {}, wanted[field])) return false;
  }
  return true;
}
export function missingUnitPaths(port) {
  const paths = [], report = path => {if (paths.length < 128) paths.push(path);};
  function file(schema, path) {for (const kind of ["hdus", "datasets", "groups"]) for (const [i, member] of (schema?.[kind] || []).entries()) {const here = `${path}.${kind}[${i}]`; if (member.data && !["bool", "string"].includes(member.data.dtype) && !canonicalUnit(member.data.units)) report(here + ".data"); for (const key of ["header", "columns", "attributes"]) walk(member[key], here + "." + key);}}
  function walk(node, path, inherited) {
    if (!object(node)) return;
    const types = Array.isArray(node.type) ? node.type : [node.type], units = canonicalUnit(node.units ?? node["x-trail"]?.units);
    if ((types.some(type => ["number", "integer"].includes(type)) || typeof node.const === "number" || node.enum?.some(value => typeof value === "number")) && !(units || inherited)) report(path);
    file(nodeFileSchema(node), path + ".fileSchema");
    for (const [name, child] of Object.entries(node.properties || {})) walk(child, path + "." + name);
    if (object(node.additionalProperties)) walk(node.additionalProperties, path + ".*");
    if (object(node.items)) walk(node.items, path + "[]", types.includes("array") ? units || inherited : undefined);
    for (const [i, child] of (node.prefixItems || []).entries()) walk(child, path + `[${i}]`);
  }
  const schema = typeof port.nestedSchema === "string" ? JSON.parse(port.nestedSchema) : port.nestedSchema;
  const units = canonicalUnit(port.units) || canonicalUnit(schema?.units ?? schema?.["x-trail"]?.units);
  if (["number", "integer"].includes(port.type) && !units) report(port.name || "value");
  walk(schema, port.name || "value", ["number", "integer", "array"].includes(port.type) ? units : undefined); file(port.fileSchema, "fileSchema");
  return [...new Set(paths)];
}
