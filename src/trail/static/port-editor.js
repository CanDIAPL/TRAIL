import {button, element, icon} from "./ui.js";
import {clone, validIdentifier, validateJsonData} from "./graph-model.js";

export function presetForPort(port, types) {
  return types.find(type => ["type", "semanticType", "mediaType"].every(key => (type.port?.[key] || "") === (port[key] || "")));
}

export function applyTypePreset(port, preset) {
  const next = {...port};
  for (const key of ["type", "semanticType", "mediaType"]) delete next[key];
  return {...next, ...clone(preset.port)};
}

export function typeLabel(port, types = []) {
  return presetForPort(port, types)?.label || (port.semanticType ? `${port.semanticType.replaceAll("_", " ")} · ${port.type}` : port.type || "Unspecified");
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
    const toggle = button(typeLabel(port, getTypes()), "chevron", "type-picker-toggle", doc);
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
        const option = button(preset.label, null, "type-option", doc);
        const selected = presetForPort(port, getTypes())?.id === preset.id;
        option.setAttribute("role", "option"); option.setAttribute("aria-selected", String(selected));
        if (selected) option.append(icon("check", doc));
        option.addEventListener("click", () => {port = applyTypePreset(port, preset); setPort(port); toggle.replaceChildren(el("span", "", preset.label), icon("chevron", doc)); closePicker(); toggle.focus();});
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
    return wrapper;
  }

  function portRow(kind, index) {
    let port = task[kind][index];
    const row = el("div", "port-editor-row");
    const fields = el("div", "port-main-fields");
    const name = el("input"); name.value = port.name; name.maxLength = 64; name.spellcheck = false;
    name.setAttribute("aria-label", `${kind} ${index + 1} name`);
    name.addEventListener("input", () => {port.name = name.value; changed();});
    const picker = typePicker(port, value => {port = value; task[kind][index] = value; changed();}, `${kind} ${index + 1} type`);
    const remove = button("", "trash", "icon-button ghost", doc); remove.setAttribute("aria-label", `Remove ${kind} ${index + 1}`);
    remove.addEventListener("click", () => {task[kind].splice(index, 1); changed(); render(task);});
    fields.append(field("Name", name), field("Data type", picker), remove); row.append(fields);
    const details = el("details", "port-options"); details.append(el("summary", "", "Options"));
    const advanced = el("div", "port-options-grid");
    const count = el("select");
    for (const [value, label] of [["one", "One"], ["optional", "Optional"], ["many", "Many"], ["unknown", "Unspecified"]]) {const option = el("option", "", label); option.value = value; count.append(option);}
    count.value = port.cardinality || "one"; count.addEventListener("change", () => {port.cardinality = count.value; changed();});
    const required = el("input"); required.type = "checkbox"; required.checked = port.required !== false;
    required.addEventListener("change", () => {port.required = required.checked; changed();});
    const requiredField = el("label", "check-label"); requiredField.append(required, el("span", "", "Required"));
    const nullable = el("input"); nullable.type = "checkbox"; nullable.checked = port.nullable === true; nullable.setAttribute("aria-label", `${kind} ${index + 1} allow null`);
    nullable.addEventListener("change", () => {port.nullable = nullable.checked; changed();});
    const nullableField = el("label", "check-label"); nullableField.append(nullable, el("span", "", "Allow null"));
    advanced.append(field("Count", count), requiredField, nullableField);
    for (const [key, label, maximum, wide] of [["description", "Description", 2048, true], ["units", "Units", 128, false], ["mediaType", "File format (MIME)", 128, false]]) {
      const input = el("input"); input.value = port[key] || ""; input.maxLength = maximum;
      input.addEventListener("input", () => {if (input.value) port[key] = input.value; else delete port[key]; changed();});
      advanced.append(field(label, input, wide ? "wide" : ""));
    }
    const schema = el("textarea"); schema.rows = 2; schema.spellcheck = false; schema.maxLength = 8192; schema.value = typeof port.nestedSchema === "string" ? port.nestedSchema : port.nestedSchema ? JSON.stringify(port.nestedSchema) : "";
    schema.addEventListener("input", () => {if (schema.value) port.nestedSchema = schema.value; else delete port.nestedSchema; changed();});
    advanced.append(field("Nested schema (JSON, optional)", schema, "wide"));
    details.append(advanced); row.append(details); return row;
  }
  function render(value) {
    closePicker(); task = value; root.replaceChildren();
    for (const kind of ["inputs", "outputs"]) {
      const group = el("fieldset", "port-editor");
      const legend = el("legend", "", kind === "inputs" ? "Inputs" : "Outputs");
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
    createTypePicker(port, setPort, accessibleLabel) {closePicker(); return typePicker(port, setPort, accessibleLabel);},
    validate() {
      if (!task) throw new Error("Choose a tool first.");
      if (!validIdentifier(task.id)) throw new Error("Choose a valid tool name.");
      const validated = clone(task);
      const names = new Set();
      for (const port of [...validated.inputs, ...validated.outputs]) {
        if (!validIdentifier(port.name) || names.has(port.name)) throw new Error("Port names must be valid and distinct.");
        names.add(port.name);
        if (port.nestedSchema !== undefined) {
          try {
            const schema = typeof port.nestedSchema === "string" ? JSON.parse(port.nestedSchema) : port.nestedSchema;
            if (!schema || typeof schema !== "object" || Array.isArray(schema)) throw new Error("Schema must be an object");
            validateJsonData(schema);
            port.nestedSchema = schema;
          } catch {throw new Error(`${port.name}: use a valid JSON object for its nested schema.`);}
        }
      }
      if (!validated.outputs.length) throw new Error("Add at least one output.");
      return validated;
    },
  };
}
