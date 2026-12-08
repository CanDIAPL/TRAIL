import {button, element, icon} from "./ui.js";
import {clone, validIdentifier, validateJsonData} from "./graph-model.js";
import {arrayItem, chooseType, numericDtype, shapeLabel, withArrayItem} from "./type-shape.js";
import {arrayItemsError, validPortSchema} from "./value-schema.js";
import {createContractEditor, createFileStructureEditor, unitInput} from "./contract-editor.js";

export function presetForPort(port, types) {
  return types.find(type => ["type", "semanticType", "mediaType"].every(key => (type.port?.[key] || "") === (port[key] || "")) && numericDtype(type.port) === numericDtype(port));
}

export function applyTypePreset(port, preset) {
  return chooseType(port, preset);
}

export function typeLabel(port, types = []) {
  const label = shapeLabel(port, types);
  return port.cardinality === "many" ? `Many × ${label}` : label;
}

/** Searchable type presets are supplied by the canonical server catalogue. */
export function createPortEditor(root, {getTypes, onChange, document: doc = document}) {
  let task, activePicker = null;
  const el = (tag, cls, text) => element(tag, cls, text, doc);
  function field(label, input, className = "") {const node = el("label", className, label); node.append(input); return node;}
  function changed() {onChange(task);}
  function closePicker() {activePicker?.close(); activePicker = null;}
  doc.addEventListener("pointerdown", event => {if (activePicker && !activePicker.root.contains(event.target)) closePicker();});

  function typePicker(port, setPort, accessibleLabel) {
    const wrapper = el("div", "type-picker");
    const labelFor = value => !value.type && accessibleLabel.endsWith(" item type") ? "Choose array item type" : shapeLabel(value, getTypes());
    const toggle = button(labelFor(port), "chevron", "type-picker-toggle", doc);
    toggle.setAttribute("aria-haspopup", "listbox"); toggle.setAttribute("aria-expanded", "false"); toggle.setAttribute("aria-label", accessibleLabel);
    const menu = el("div", "type-menu"); menu.hidden = true;
    const search = el("input"); search.type = "search"; search.placeholder = "Find a data type"; search.setAttribute("aria-label", "Find a data type");
    const options = el("div", "type-options"); options.setAttribute("role", "listbox"); options.setAttribute("aria-label", accessibleLabel);
    const close = () => {menu.hidden = true; toggle.setAttribute("aria-expanded", "false");};
    function renderOptions() {
      options.replaceChildren();
      const term = search.value.trim().toLowerCase();
      const matches = getTypes().filter(type => [type.label, type.category, type.baseType, type.id].join(" ").toLowerCase().includes(term));
      let category = "";
      for (const preset of matches) {
        if (preset.category !== category) {category = preset.category; options.append(el("div", "type-group", category));}
        const option = button(preset.port.type === "string" && !preset.port.semanticType ? "String" : preset.label, null, "type-option", doc);
        const selected = presetForPort(port, getTypes())?.id === preset.id;
        option.setAttribute("role", "option"); option.setAttribute("aria-selected", String(selected));
        if (selected) option.append(icon("check", doc));
        option.addEventListener("click", () => {port = applyTypePreset(port, preset); setPort(port); refresh(port); closePicker(); toggle.focus();});
        options.append(option);
      }
      if (!matches.length) options.append(el("p", "empty-inline", "No matching type."));
    }
    function open() {closePicker(); activePicker = {root: wrapper, close}; menu.hidden = false; toggle.setAttribute("aria-expanded", "true"); search.value = ""; renderOptions(); search.focus();}
    toggle.addEventListener("click", () => menu.hidden ? open() : closePicker());
    toggle.addEventListener("keydown", event => {if (event.key === "ArrowDown") {event.preventDefault(); open();}});
    search.addEventListener("input", renderOptions);
    menu.addEventListener("keydown", event => {
      if (event.key === "Escape") {event.preventDefault(); closePicker(); toggle.focus();}
      if (["ArrowDown", "ArrowUp"].includes(event.key)) {
        event.preventDefault(); const choices = [...options.querySelectorAll('[role="option"]')];
        const current = choices.indexOf(doc.activeElement), offset = event.key === "ArrowDown" ? 1 : -1;
        choices[(current + offset + choices.length) % choices.length]?.focus();
      }
    });
    wrapper.addEventListener("focusout", event => {if (!wrapper.contains(event.relatedTarget)) closePicker();});
    menu.append(search, options); wrapper.append(toggle, menu);
    function refresh(value) {port = value; const label = labelFor(port); toggle.replaceChildren(el("span", "", label), icon("chevron", doc)); toggle.title = label; toggle.setAttribute("aria-invalid", String(!!arrayItemsError(port)));}
    refresh(port);
    wrapper.refresh = refresh;
    return wrapper;
  }

  function shapePicker(value, setPort, label, depth = 0) {
    let port = value;
    const root = el("div", "type-shape-picker"), items = el("div", "array-item-fields");
    const picker = typePicker(port, next => {port = next; setPort(next); renderItems();}, label);
    function renderItems() {
      items.replaceChildren(); items.hidden = port.type !== "array";
      if (port.type !== "array") return;
      const item = arrayItem(port);
      if (["advanced", "invalid"].includes(item.mode) || depth >= 128) {
        items.append(el("small", "array-schema-note", arrayItemsError(port) ? "Choose array item type in the advanced schema." : "Advanced item schema · kept unchanged")); return;
      }
      const child = shapePicker(item.port, next => {port = withArrayItem(port, next); picker.refresh(port); setPort(port);}, `${label} item type`, depth + 1);
      items.append(field("Items", child));
    }
    root.append(picker, items); renderItems();
    root.refresh = next => {port = next; picker.refresh(next); renderItems();};
    return root;
  }

  function portRow(kind, index) {
    let port = task[kind][index];
    const row = el("div", "port-editor-row");
    const fields = el("div", "port-main-fields");
    const name = el("input"); name.value = port.name; name.maxLength = 64; name.spellcheck = false;
    name.setAttribute("aria-label", `${kind} ${index + 1} name`);
    name.addEventListener("input", () => {port.name = name.value; changed();});
    let schema;
    const picker = shapePicker(port, value => {port = value; task[kind][index] = value; schema.value = port.nestedSchema ? JSON.stringify(port.nestedSchema) : ""; updateCountLabels(); changed(); render(task);}, `${kind} ${index + 1} type`);
    const remove = button("", "trash", "icon-button ghost", doc); remove.setAttribute("aria-label", `Remove ${kind} ${index + 1}`);
    remove.addEventListener("click", () => {task[kind].splice(index, 1); changed(); render(task);});
    fields.append(field("Name", name), field("Data type", picker), remove); row.append(fields);
    const details = el("details", "port-options"); details.append(el("summary", "", "Options"));
    const advanced = el("div", "port-options-grid");
    const count = el("select");
    for (const [value, label] of [["one", "One"], ["optional", "Optional"], ["many", "Many"], ["unknown", "Unspecified"]]) {const option = el("option", "", label); option.value = value; count.append(option);}
    count.value = port.cardinality || "one"; count.addEventListener("change", () => {port.cardinality = count.value; changed();});
    function updateCountLabels() {for (const option of count.children) if (option.value === "one" || option.value === "many") option.textContent = port.type === "array" ? option.value === "one" ? "One array value" : "Many array values" : option.value === "one" ? "One" : "Many";}
    updateCountLabels();
    const required = el("input"); required.type = "checkbox"; required.checked = port.required !== false;
    required.addEventListener("change", () => {port.required = required.checked; changed();});
    const requiredField = el("label", "check-label"); requiredField.append(required, el("span", "", "Required"));
    const nullable = el("input"); nullable.type = "checkbox"; nullable.checked = port.nullable === true; nullable.setAttribute("aria-label", `${kind} ${index + 1} allow null`);
    nullable.addEventListener("change", () => {port.nullable = nullable.checked; changed();});
    const nullableField = el("label", "check-label"); nullableField.append(nullable, el("span", "", "Allow null"));
    advanced.append(field("Count", count), requiredField, nullableField);
    for (const [key, label, maximum, wide] of [["description", "Description", 2048, true], ["mediaType", "File format (MIME)", 128, false]]) {
      const input = el("input"); input.value = port[key] || ""; input.maxLength = maximum;
      input.addEventListener("input", () => {if (input.value) port[key] = input.value; else delete port[key]; changed();});
      advanced.append(field(label, input, wide ? "wide" : ""));
    }
    advanced.append(field("Units", unitInput({doc, value: port.units, label: `${kind} ${index + 1} units`, onChange: units => {if (units) port.units = units; else delete port.units; if (port.nestedSchema && typeof port.nestedSchema === "object") {delete port.nestedSchema.units; if (port.nestedSchema["x-trail"]) delete port.nestedSchema["x-trail"].units;} changed();}})));
    schema = el("textarea"); schema.rows = 2; schema.spellcheck = false; schema.maxLength = 8192; schema.value = typeof port.nestedSchema === "string" ? port.nestedSchema : port.nestedSchema ? JSON.stringify(port.nestedSchema) : "";
    schema.setAttribute("aria-label", `${kind} ${index + 1} advanced schema`);
    schema.addEventListener("input", () => {if (schema.value) port.nestedSchema = schema.value; else delete port.nestedSchema; picker.refresh(port); changed();});
    const raw = el("details", "wide"); raw.append(el("summary", "", "Advanced JSON"), field("Nested schema", schema)); advanced.append(raw);
    details.append(advanced); row.append(details);
    if (["object", "array", "number", "integer", "string", "boolean"].includes(port.type)) {
      let initial; try {initial = typeof port.nestedSchema === "string" ? JSON.parse(port.nestedSchema) : port.nestedSchema || {type: port.type, ...(port.type === "object" ? {properties: {}} : {})};} catch {initial = {};}
      const rules = el("details", "port-contract"); rules.append(el("summary", "", port.type === "object" || port.type === "array" ? "Fields & rules" : "Value rules"));
      const editor = createContractEditor({document: doc, value: initial, label: `${kind} ${index + 1}`, fixedType: true, onChange: next => {port.nestedSchema = next; const units = next.units ?? next["x-trail"]?.units; if (units) port.units = units; schema.value = JSON.stringify(next); picker.refresh(port); changed();}}); rules.append(editor.element); row.append(rules);
    }
    if (port.type === "file") {
      const editor = createFileStructureEditor({document: doc, value: port.fileSchema, format: port.mediaType?.includes("hdf5") ? "hdf5" : "fits", onChange: next => {if (next) {port.fileSchema = next; port.mediaType = next.format === "fits" ? "application/fits" : "application/x-hdf5";} else delete port.fileSchema; changed();}}); row.append(editor.element);
    }
    return row;
  }
  function render(value) {
    closePicker(); task = value; root.replaceChildren();
    for (const kind of ["inputs", "outputs"]) {
      const group = el("fieldset", "port-editor");
      const legend = el("legend"), title = el("span", "port-heading"); title.append(icon(kind === "inputs" ? "input" : "output", doc), el("span", "", kind === "inputs" ? "Inputs" : "Outputs")); legend.append(title);
      const add = button(kind === "inputs" ? "Input" : "Output", "plus", "ghost", doc); add.disabled = task[kind].length >= 32;
      add.addEventListener("click", () => {
        let name = kind === "inputs" ? "input_value" : "output_value", suffix = 2;
        const all = [...task.inputs, ...task.outputs];
        while (all.some(port => port.name === name)) name = `${kind === "inputs" ? "input_value" : "output_value"}_${suffix++}`;
        task[kind].push({name, type: "file", required: true, cardinality: "one", description: ""}); changed(); render(task);
      });
      legend.append(add); group.append(legend);
      if (!task[kind].length) group.append(el("p", "muted", kind === "inputs" ? "No inputs — this tool starts a pipeline." : "Add at least one output."));
      task[kind].forEach((port, index) => group.append(portRow(kind, index))); root.append(group);
    }
  }
  return {
    render,
    createTypePicker(port, setPort, accessibleLabel) {closePicker(); return shapePicker(port, setPort, accessibleLabel);},
    validate() {
      if (!task) throw new Error("Choose a tool first.");
      if (!validIdentifier(task.id)) throw new Error("Choose a valid tool name.");
      const validated = clone(task);
      const names = new Set();
      for (const port of [...validated.inputs, ...validated.outputs]) {
        if (!validIdentifier(port.name) || names.has(port.name)) throw new Error("Port names must be valid and distinct.");
        names.add(port.name);
        const incomplete = arrayItemsError(port);
        if (incomplete) throw new Error(`${port.name}: ${incomplete}`);
        if (port.nestedSchema !== undefined) {
          try {
            const schema = typeof port.nestedSchema === "string" ? JSON.parse(port.nestedSchema) : port.nestedSchema;
            if (!schema || typeof schema !== "object" || Array.isArray(schema)) throw new Error("Schema must be an object");
            validateJsonData(schema);
            port.nestedSchema = schema;
          } catch {throw new Error(`${port.name}: use a valid JSON object for its nested schema.`);}
        }
        if (!validPortSchema(port)) throw new Error(`${port.name}: use a valid schema matching its data type.`);
      }
      if (!validated.outputs.length) throw new Error("Add at least one output.");
      return validated;
    },
  };
}
