import {button, element, icon} from "./ui.js";
import {fileDtypes, unitOptions, nodeFileSchema} from "./scientific-contracts.js";
import {schemaType, validSchema, validPortSchema} from "./value-schema.js";
const copy = value => JSON.parse(JSON.stringify(value));
const own = (value, key) => Object.prototype.hasOwnProperty.call(value, key);
let sequence = 0;

/** Small, recursive editors for scientific values and file interiors. */
export function createContractEditor({document: doc = document, value = {}, onChange = () => {}, label = "Value", depth = 0, fixedType = false}) {
  let schema = copy(value);
  const el = (tag, cls, text) => element(tag, cls, text, doc), root = el("div", "contract-tree");
  const field = (text, control, cls = "") => {const node = el("label", cls, text); node.append(control); return node;};
  function emit() {onChange(copy(schema));}
  function select(options, current, title, change) {const input = el("select"); for (const [value, text] of options) {const option = el("option", "", text); option.value = value; input.append(option);} input.value = current; input.setAttribute("aria-label", title); input.addEventListener("change", () => change(input.value)); return input;}
  function textInput(value, title, update, placeholder = "") {const input = el("input"); input.value = value ?? ""; input.setAttribute("aria-label", title); input.placeholder = placeholder; input.maxLength = 4096; input.addEventListener("input", () => update(input.value, input)); return input;}
  function render() {
    root.replaceChildren();
    const kind = schemaType(schema).type;
    if (depth > 32 || !kind || ["$ref", "anyOf", "oneOf", "allOf", "prefixItems"].some(key => own(schema, key))) {
      const raw = el("textarea"); raw.rows = 3; raw.value = JSON.stringify(schema, null, 2); raw.setAttribute("aria-label", `${label} advanced schema`);
      raw.addEventListener("change", () => {try {const next = JSON.parse(raw.value); if (!validSchema(next)) throw new Error("Use a valid, explicit schema."); schema = next; raw.setCustomValidity(""); emit(); render();} catch (error) {raw.setCustomValidity(error.message); raw.reportValidity();}});
      root.append(field("Advanced schema", raw)); return;
    }
    const currentType = schema["x-trail"]?.type === "file" ? (schema.mediaType ?? schema["x-trail"]?.mediaType) === "application/x-hdf5" ? "hdf5" : "fits" : kind;
    const top = el("div", "contract-row");
    top.append(select([["object", "Object"], ["array", "Array"], ["string", "String"], ["number", "Number"], ["integer", "Integer"], ["boolean", "Boolean"], ["fits", "FITS file"], ["hdf5", "HDF5 file"]], currentType, `${label} type`, type => {
      if (["fits", "hdf5"].includes(type)) schema = {type: "string", "x-trail": {type: "file", mediaType: type === "fits" ? "application/fits" : "application/x-hdf5"}};
      else schema = {type, ...(type === "object" ? {properties: {}, required: []} : type === "array" ? {items: {type: "number"}} : {})};
      emit(); render();
    }));
    top.querySelector("select").disabled = fixedType;
    if (["number", "integer", "array"].includes(kind)) {
      const input = unitInput({doc, value: schema.units ?? schema["x-trail"]?.units, label: `${label} units`, onChange: value => {
        if (schema["x-trail"] && own(schema["x-trail"], "units")) delete schema["x-trail"].units;
        if (value) schema.units = value; else delete schema.units; emit();
      }}); top.append(field("Units", input));
    }
    root.append(top);
    if (kind === "object") {
      const fields = el("div", "contract-children"); schema.properties ||= {};
      for (const [name, child] of Object.entries(schema.properties)) {
        const row = el("details", "contract-member"); const summary = el("summary"); summary.append(icon("chevron", doc), el("span", "", name), el("small", "muted", schemaType(child).type || "schema")); row.append(summary);
        const controls = el("div", "contract-row");
        const rename = textInput(name, `${label}.${name} name`, () => {}); rename.maxLength = 128;
        rename.addEventListener("change", () => {const next = rename.value.trim(); if (!next || next !== name && own(schema.properties, next)) {rename.setCustomValidity("Choose a distinct field name."); rename.reportValidity(); return;} schema.properties = Object.fromEntries(Object.entries(schema.properties).map(([key, item]) => [key === name ? next : key, item])); schema.required = (schema.required || []).map(key => key === name ? next : key); emit(); render();});
        controls.append(field("Field", rename));
        const required = el("input"); required.type = "checkbox"; required.checked = (schema.required || []).includes(name); required.setAttribute("aria-label", `${label}.${name} required`); required.addEventListener("change", () => {schema.required = (schema.required || []).filter(key => key !== name); if (required.checked) schema.required.push(name); emit();}); controls.append(field("Required", required, "check-label"));
        const remove = button("", "trash", "icon-button ghost", doc); remove.setAttribute("aria-label", `Remove ${label}.${name}`); remove.addEventListener("click", () => {delete schema.properties[name]; schema.required = (schema.required || []).filter(key => key !== name); emit(); render();}); controls.append(remove);
        const editor = createContractEditor({document: doc, value: child, label: `${label}.${name}`, depth: depth + 1, onChange: next => {schema.properties[name] = next; emit();}});
        row.append(controls, editor.element); fields.append(row);
      }
      const add = button("Field", "plus", "ghost compact", doc); add.disabled = Object.keys(schema.properties).length >= 128;
      add.addEventListener("click", () => {let name = "field", i = 2; while (own(schema.properties, name)) name = `field_${i++}`; schema.properties[name] = {type: "string"}; schema.required = [...(schema.required || []), name]; emit(); render(); root.querySelector(".contract-member:last-of-type")?.setAttribute("open", "");});
      const closed = el("input"); closed.type = "checkbox"; closed.checked = schema.additionalProperties === false; closed.addEventListener("change", () => {if (closed.checked) schema.additionalProperties = false; else delete schema.additionalProperties; emit();});
      fields.append(add, field("Only these fields", closed, "check-label")); root.append(fields);
    } else if (kind === "array") {
      const item = createContractEditor({document: doc, value: schema.items && typeof schema.items === "object" ? schema.items : {type: "number"}, label: `${label} item`, depth: depth + 1, onChange: next => {schema.items = next; emit();}});
      const box = el("details", "contract-member"); box.open = depth < 1; box.append(el("summary", "", "Items"), item.element); root.append(box);
    }
    if (["fits", "hdf5"].includes(currentType)) {
      const file = createFileStructureEditor({document: doc, value: nodeFileSchema(schema), format: currentType, onChange: next => {if (schema["x-trail"]) delete schema["x-trail"].fileSchema; if (next) schema.fileSchema = next; else delete schema.fileSchema; emit();}}); root.append(file.element);
    }
    const rules = el("details", "contract-rules"); rules.append(el("summary", "", "Value rules")); const options = el("div", "contract-row");
    const mode = own(schema, "const") ? "fixed" : own(schema, "enum") ? "choices" : "any";
    options.append(select([["any", "Any value"], ["fixed", "Fixed value"], ["choices", "Allowed values"]], mode, `${label} value rule`, next => {delete schema.const; delete schema.enum; if (next !== "any") {const initial = kind === "boolean" ? true : ["number", "integer"].includes(kind) ? 0 : kind === "object" ? {} : kind === "array" ? [] : ""; if (next === "fixed") schema.const = initial; else schema.enum = [initial];} emit(); render();}));
    if (mode !== "any") {
      const control = mode === "fixed" && kind === "boolean" ? select([["true", "True"], ["false", "False"]], String(schema.const), `${label} fixed value`, value => {schema.const = value === "true"; emit();}) : el(mode === "choices" ? "textarea" : "input");
      if (!(mode === "fixed" && kind === "boolean")) {
        control.value = mode === "choices" ? schema.enum.map(value => kind === "string" ? value : JSON.stringify(value)).join("\n") : kind === "string" ? schema.const : JSON.stringify(schema.const); control.rows = 2; control.setAttribute("aria-label", `${label} ${mode === "fixed" ? "fixed value" : "allowed values"}`);
        control.addEventListener("change", () => {try {const parse = text => kind === "string" ? text : JSON.parse(text); const parsed = mode === "choices" ? control.value.split("\n").map(parse) : parse(control.value); const next = {...schema, [mode === "choices" ? "enum" : "const"]: parsed}; if (!validSchema(next)) throw new Error("Use distinct, correctly typed values."); schema = next; control.setCustomValidity(""); emit();} catch (error) {control.setCustomValidity(error.message); control.reportValidity();}});
      }
      options.append(field(mode === "choices" ? "One value per line" : "Value", control));
    }
    if (["number", "integer", "array", "string"].includes(kind)) {
      const [lo, hi] = kind === "array" ? ["minItems", "maxItems"] : kind === "string" ? ["minLength", "maxLength"] : ["minimum", "maximum"];
      for (const [key, title] of [[lo, "Minimum"], [hi, "Maximum"]]) {const input = textInput(schema[key], `${label} ${title.toLowerCase()}`, (value, control) => {if (!value.trim()) {delete schema[key]; control.setCustomValidity(""); emit(); return;} const number = Number(value); if (!Number.isFinite(number) || ["array", "string"].includes(kind) && (!Number.isSafeInteger(number) || number < 0)) {control.setCustomValidity("Enter a valid number."); return;} control.setCustomValidity(""); schema[key] = number; emit();}); input.type = "number"; input.step = ["array", "string", "integer"].includes(kind) ? "1" : "any"; options.append(field(title, input));}
    }
    rules.append(options); root.append(rules);
  }
  render(); return {element: root, read: () => copy(schema), refresh: next => {schema = copy(next); render();}};
}

export function unitInput({doc = document, value = "", label = "Units", onChange = () => {}}) {
  const root = element("span", "unit-input", undefined, doc), input = element("input", "", undefined, doc), list = element("datalist", "", undefined, doc); list.id = `units-${++sequence}`;
  input.value = value || ""; input.maxLength = 64; input.placeholder = "Unit · 1 = dimensionless"; input.setAttribute("aria-label", label); input.setAttribute("list", list.id);
  for (const unit of unitOptions) {const option = element("option", "", undefined, doc); option.value = unit; list.append(option);}
  input.addEventListener("input", () => onChange(input.value)); root.append(input, list); return root;
}

export function parseDimensions(text) {
  if (!text.trim()) return [];
  return text.split(/\s*(?:,|×|x)\s*/).map(part => {
    if (["*", "?"].includes(part)) return null;
    if (/^\d+$/.test(part) && Number.isSafeInteger(Number(part))) return Number(part);
    const range = part.match(/^(\d*)\.\.(\d*)$/); if (range && (range[1] || range[2])) {const result = {...(range[1] ? {minimum: Number(range[1])} : {}), ...(range[2] ? {maximum: Number(range[2])} : {})}; if (Object.values(result).every(Number.isSafeInteger) && (result.minimum ?? 0) <= (result.maximum ?? Infinity)) return result;}
    throw new Error("Use sizes such as 33 × 33, * for any size, or 1..4096.");
  });
}
const dimensionsText = shape => shape.map(axis => axis === null ? "*" : typeof axis === "number" ? axis : `${axis.minimum ?? ""}..${axis.maximum ?? ""}`).join(" × ");

export function createFileStructureEditor({document: doc = document, value, format = "fits", onChange = () => {}}) {
  let schema = value ? copy(value) : null;
  const el = (tag, cls, text) => element(tag, cls, text, doc), root = el("details", "file-structure-editor");
  const field = (text, input) => {const label = el("label", "", text); label.append(input); return label;};
  const emit = () => onChange(schema ? copy(schema) : undefined);
  function input(value, title, change) {const control = el("input"); control.value = value ?? ""; control.maxLength = 1024; control.setAttribute("aria-label", title); control.addEventListener("change", () => change(control.value, control)); return control;}
  function select(options, current, title, change) {const control = el("select"); for (const [key, text] of options) {const option = el("option", "", text); option.value = key; control.append(option);} control.value = current; control.setAttribute("aria-label", title); control.addEventListener("change", () => change(control.value)); return control;}
  function addMember(collection) {
    schema ||= {schemaVersion: 1, format, ...(format === "fits" ? {hdus: []} : {datasets: [], groups: []})}; schema[collection] ||= [];
    const index = schema[collection].length;
    schema[collection].push(collection === "hdus" ? {selector: {index}, kind: "image", required: true, data: {dtype: "float64", shape: [null, null]}} : {path: collection === "groups" ? `/group_${index + 1}` : `/data_${index + 1}`, required: true, ...(collection === "datasets" ? {data: {dtype: "float64", shape: [null, null]}} : {})});
    emit(); render(); root.open = true; root.querySelector(".file-member:last-of-type")?.setAttribute("open", "");
  }
  function render() {
    root.replaceChildren(); const summary = el("summary"); summary.append(icon("database", doc), el("span", "", "File structure")); root.append(summary);
    const activeFormat = schema?.format || format, top = el("div", "contract-row");
    top.append(field("Format", select([["fits", "FITS"], ["hdf5", "HDF5"]], activeFormat, "File structure format", next => {format = next; schema = null; emit(); render();})));
    if (schema) {const clear = button("Remove", "trash", "ghost compact", doc); clear.addEventListener("click", () => {schema = null; emit(); render();}); top.append(clear);} root.append(top);
    const members = el("div", "contract-children");
    for (const collection of activeFormat === "fits" ? ["hdus"] : ["datasets", "groups"]) for (const [index, member] of (schema?.[collection] || []).entries()) {
      const title = collection === "hdus" ? member.selector.name || `HDU ${member.selector.index}` : member.path;
      const card = el("details", "file-member"), heading = el("summary"); heading.append(icon("chevron", doc), el("span", "", title), el("small", "muted", member.data ? `${member.data.dtype} · ${dimensionsText(member.data.shape)}${member.data.units ? " · " + member.data.units : ""}` : member.kind || "Group")); card.append(heading);
      const row = el("div", "contract-row");
      if (collection === "hdus") {
        const named = own(member.selector, "name");
        row.append(select([["name", "Name"], ["index", "Index"]], named ? "name" : "index", `${title} selector`, next => {member.selector = next === "name" ? {name: "SCI"} : {index}; emit(); render();}));
        row.append(field(named ? "HDU name" : "HDU index", input(named ? member.selector.name : member.selector.index, `${title} selector value`, (text, control) => {if (!named && (!/^\d+$/.test(text) || Number(text) > 65535) || named && (!text.trim() || text.length > 128)) {control.setCustomValidity("Enter a valid HDU selector."); control.reportValidity(); return;} control.setCustomValidity(""); member.selector = named ? {...member.selector, name: text.trim()} : {index: Number(text)}; emit(); render();})));
        if (named) row.append(field("EXTVER", input(member.selector.extver, `${title} EXTVER`, (text, control) => {if (text && (!/^\d+$/.test(text) || Number(text) < 1 || Number(text) > 2147483647)) {control.setCustomValidity("Use a positive version number."); control.reportValidity(); return;} control.setCustomValidity(""); if (text) member.selector.extver = Number(text); else delete member.selector.extver; emit();})));
        row.append(select([["image", "Image"], ["table", "Table"], ["header", "Header only"]], member.kind, `${title} kind`, kind => {member.kind = kind; delete member.data; delete member.columns; if (kind === "image") member.data = {dtype: "float64", shape: [null, null]}; if (kind === "table") member.columns = {type: "object", properties: {}, required: []}; emit(); render();}));
      } else row.append(field("Internal path", input(member.path, `${title} internal path`, text => {member.path = text; emit();})));
      const required = el("input"); required.type = "checkbox"; required.checked = member.required !== false; required.addEventListener("change", () => {member.required = required.checked; emit();}); const needed = el("label", "check-label", "Required"); needed.append(required); row.append(needed);
      const remove = button("", "trash", "icon-button ghost", doc); remove.setAttribute("aria-label", `Remove ${title}`); remove.addEventListener("click", () => {schema[collection].splice(index, 1); if (!["hdus", "datasets", "groups"].some(key => schema[key]?.length)) schema = null; emit(); render();}); row.append(remove); card.append(row);
      if (member.data) {
        const data = el("div", "contract-row"); data.append(field("Data type", select(fileDtypes.map(type => [type, type]), member.data.dtype, `${title} data type`, dtype => {member.data.dtype = dtype; emit();})), field("Dimensions", input(dimensionsText(member.data.shape), `${title} dimensions`, (text, control) => {try {const shape = parseDimensions(text); if (shape.length > 32) throw new Error("Use at most 32 axes."); member.data.shape = shape; control.setCustomValidity(""); emit();} catch (error) {control.setCustomValidity(error.message); control.reportValidity();}})), field("Units", unitInput({doc, value: member.data.units, label: `${title} data units`, onChange: units => {if (units) member.data.units = units; else delete member.data.units; emit();}}))); card.append(data);
      }
      for (const key of collection === "hdus" ? member.kind === "table" ? ["columns", "header"] : ["header"] : ["attributes"]) {
        const box = el("details", "contract-member"); box.append(el("summary", "", key === "columns" ? "Columns" : key === "header" ? "Header requirements" : "Attributes"));
        const editor = createContractEditor({document: doc, value: member[key] || {type: "object", properties: {}, required: []}, label: `${title} ${key}`, fixedType: true, onChange: next => {member[key] = next; emit();}}); box.append(editor.element); card.append(box);
      }
      members.append(card);
    }
    root.append(members); const buttons = el("div", "contract-row"); for (const [collection, title] of activeFormat === "fits" ? [["hdus", "HDU"]] : [["datasets", "Dataset"], ["groups", "Group"]]) {const add = button(title, "plus", "ghost compact", doc); add.disabled = ["hdus", "datasets", "groups"].reduce((total, key) => total + (schema?.[key]?.length || 0), 0) >= 64; add.addEventListener("click", () => {format = activeFormat; addMember(collection);}); buttons.append(add);} root.append(buttons);
  }
  render(); return {element: root, read: () => schema ? copy(schema) : undefined, validate: () => validPortSchema({type: "file", fileSchema: schema})};
}
