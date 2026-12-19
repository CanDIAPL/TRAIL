import {clone, compatiblePorts, connect, taskFromTool, validateJsonData} from "./graph-model.js";
import {button, element} from "./ui.js";

export const CUTOUT_ADAPTER = "candiapl.cutout.v1";
export const CONNECTED_ORCHARD_ADAPTER = "candiapl.cutout.v2";
export const PREPARATION_ADAPTER = "candiapl.astrophot.prepare.v1";
export const scienceAdapter = task => [CUTOUT_ADAPTER, CONNECTED_ORCHARD_ADAPTER, PREPARATION_ADAPTER].includes(task?.adapter);

export function preparationOffer(graph, edge, adapters) {
  const source = graph.tasks.find(task => task.id === edge?.from?.task);
  const target = graph.tasks.find(task => task.id === edge?.to?.task);
  const adapter = adapters.find(item => item.id === PREPARATION_ADAPTER);
  if (!adapter || source?.adapter !== CUTOUT_ADAPTER || edge.from.output !== "cube" || edge.from.path?.length
      || !target?.adapter?.startsWith("mmp.") || (edge.to.input !== "cutouts" || edge.to.path?.length)) return null;
  for (const name of ["cutouts", "models"]) {
    const output = adapter.outputs?.find(port => port.name === name), input = target.inputs?.find(port => port.name === name);
    if (!output || !input || !compatiblePorts(output, input).compatible) return null;
  }
  const cube = source.outputs.find(port => port.name === "cube"), input = adapter.inputs?.find(port => port.name === "cube");
  return cube && input && compatiblePorts(cube, input).compatible ? {adapter, source, target} : null;
}

export function insertPreparation(graph, edge, adapters) {
  const offer = preparationOffer(graph, edge, adapters);
  if (!offer) throw new Error("This connection has no installed AstroPhot preparation adapter.");
  const task = taskFromTool(graph, offer.adapter, adapters);
  let next = {...clone(graph), tasks: [...clone(graph.tasks), task]};
  next = connect(next, edge.from, {task: task.id, input: "cube"});
  next = connect(next, {task: task.id, output: "cutouts"}, edge.to);
  const modelsBound = next.connections.some(item => item.to.task === offer.target.id && item.to.input === "models")
    || next.externalInputs.some(item => item.task === offer.target.id && item.input === "models");
  if (!modelsBound) next = connect(next, {task: task.id, output: "models"}, {task: offer.target.id, input: "models"});
  return {graph: next, task, sourceId: offer.source.id, targetId: offer.target.id, modelsConnected: !modelsBound};
}

export function defaultScienceSettings(task) {
  if (task.adapter === CUTOUT_ADAPTER) return {target: {id: "target-1", width_arcsec: 60, height_arcsec: 60},
    cutout: {pixels: 256, images: [{id: "image_1", type: "fits", path: "", hdu: 0}]}};
  if (task.adapter === PREPARATION_ADAPTER) return {calibration: {mode: "provided", per_image: {}},
    models: [{name: "source", type: "point model", params: {sampling_mode: "midpoint"}, offset_ra_arcsec: 0, offset_dec_arcsec: 0}]};
  return {};
}

const finite = (value, label, minimum, maximum, optional = false) => {
  if (optional && String(value).trim() === "") return undefined;
  if (String(value).trim() === "") throw new Error(label + " is required.");
  const number = Number(value);
  if (!Number.isFinite(number) || number < minimum || number > maximum) throw new Error(label + " must be between " + minimum + " and " + maximum + ".");
  return number;
};
const hdu = value => {
  const raw = String(value ?? "").trim();
  if (!raw) return 0;
  if (/^\d+$/.test(raw)) {const number = Number(raw); if (!Number.isSafeInteger(number) || number > 1024) throw new Error("HDU index must be between 0 and 1024."); return number;}
  if (!/^[A-Za-z][A-Za-z0-9_-]{0,63}$/.test(raw)) throw new Error("Use a valid HDU index or extension name.");
  return raw;
};
function alignmentChoice(selection) {
  const value = selection.alignedHdus;
  if (value === undefined) return;
  if (!value || typeof value !== "object" || Array.isArray(value)
      || !Object.keys(value).length || Object.keys(value).some(key => !["variance", "mask"].includes(key)))
    throw new Error("Choose measured variance or mask extensions from this FITS file.");
  if (selection.plane !== undefined) throw new Error("Aligned companions require a 2D science image.");
  const science = hdu(selection.hdu);
  const selected = Object.values(value).map(item => {
    if ((typeof item !== "string" && typeof item !== "number") || !String(item).trim()) throw new Error("Use a valid HDU index or extension name.");
    return hdu(item);
  });
  if (new Set([science, ...selected].map(item => String(item).toUpperCase())).size !== selected.length + 1)
    throw new Error("Science, variance, and mask need distinct HDUs.");
}

const name = (value, label) => {
  const text = String(value).trim();
  if (!/^[A-Za-z][A-Za-z0-9_]{0,63}$/.test(text)) throw new Error(label + " must start with a letter and contain letters, numbers, or underscores.");
  return text;
};
const identifier = (value, label) => {
  const text = String(value).trim();
  if (!/^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$/.test(text)) throw new Error(label + " must be a short identifier using letters, numbers, periods, underscores, or hyphens.");
  return text;
};
const file = (path, extension) => {
  const value = String(path ?? "").trim();
  if (!value || value.length > 2048 || /[\u0000-\u001f]/.test(value) || !value.startsWith("/arc/") || value.includes("\\") || value.split("/").slice(1).some(part => !part || part === "." || part === "..")) throw new Error("Choose an owner-accessible absolute /arc/ FITS path.");
  return {path: value, hdu: hdu(extension)};
};

function validateCutoutImages(task, cutout) {
  if (!cutout || !Array.isArray(cutout.images) || !cutout.images.length) throw new Error(task.id + " needs a sky target and science image.");
  const pixels = finite(cutout.pixels, "Image pixels", 64, 1024); if (!Number.isInteger(pixels)) throw new Error("Image pixels must be an integer.");
  if (cutout.images.length > 16) throw new Error("Choose at most 16 image sources.");
  const ids = new Set();
  for (const image of cutout.images) {
    identifier(image.id, "Image name"); if (ids.has(image.id)) throw new Error("Image names must be unique."); ids.add(image.id);
    if (image.type === "fits") {file(image.path, image.hdu); alignmentChoice(image);}
    else if (image.type === "hips") {let url; try {url = new URL(image.url);} catch {throw new Error("Use a complete HTTPS HiPS URL.");} if (url.protocol !== "https:" || url.username || url.password) throw new Error("Use a public HTTPS HiPS URL without credentials.");}
    else throw new Error("Choose FITS or HiPS in this editor.");
  }
}

// Match validate_connected_graph: check a whole table only when it declares
// columns, and don't infer a unit from its name or reject an omitted unit here.
// The owned-source resolver still verifies the actual selected sky columns.
function wholeTableColumnIssue(columns, name, axis) {
  if (!columns) return "";
  if (!Object.hasOwn(columns, name)) return `${axis} column "${name}" is not in the connected table. Choose an available column.`;
  const units = columns[name]?.units;
  if (typeof units === "string" && !["deg", "degree", "degrees"].includes(units.trim().toLowerCase()))
    return `${axis} column "${name}" declares ${units.trim() || "an empty unit"}, not degrees. Choose a degree column or convert it before Orchard.`;
  return "";
}

export function validateScienceSettings(task, value, connected, wholeTableColumns) {
  validateJsonData(value);
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error(task.id + " needs its settings.");
  if (task.adapter === CUTOUT_ADAPTER) {
    const target = value.target, cutout = value.cutout;
    if (!target || !cutout || !Array.isArray(cutout.images) || !cutout.images.length) throw new Error(task.id + " needs a sky target and science image.");
    finite(target.ra, "Right ascension", 0, 359.99999999999994); finite(target.dec, "Declination", -90, 90);
    finite(target.width_arcsec, "Width", .1, 3600); finite(target.height_arcsec, "Height", .1, 3600);
    identifier(target.id || "", "Target name");
    validateCutoutImages(task, cutout);
  } else if (task.adapter === CONNECTED_ORCHARD_ADAPTER) {
    const boundTable = connected?.has("targetTable") ?? Boolean(value.targetColumns);
    const boundImage = connected?.has("imageFile") ?? !Boolean(value.cutout?.images?.length);
    if (!boundTable && !boundImage) throw new Error("Connect a target table or scientific image to Orchard.");
    if (!value.target || !value.cutout) throw new Error("Save Orchard's target and image settings first.");
    identifier(value.target.id, "Target name");
    finite(value.target.width_arcsec, "Width", .1, 3600);
    finite(value.target.height_arcsec, "Height", .1, 3600);
    if (boundTable) {
      const {ra, dec} = value.targetColumns || {};
      if (typeof ra !== "string" || !ra.trim() || typeof dec !== "string" || !dec.trim() || ra === dec)
        throw new Error("Choose distinct RA and Dec columns in degrees.");
      const columnIssue = wholeTableColumnIssue(wholeTableColumns, ra, "RA") || wholeTableColumnIssue(wholeTableColumns, dec, "Dec");
      if (columnIssue) throw new Error(columnIssue);
      if (Object.hasOwn(value.target, "ra") || Object.hasOwn(value.target, "dec")) throw new Error("Save Orchard's settings for the connected table.");
      if (value.targetRow !== undefined && (!Number.isSafeInteger(value.targetRow) || value.targetRow < 0)) throw new Error("Choose a valid table row.");
    } else {
      finite(value.target.ra, "Right ascension", 0, 359.99999999999994);
      finite(value.target.dec, "Declination", -90, 90);
    }
    if (boundImage) {
      if (value.cutout.images?.length) throw new Error("Save Orchard's settings for the connected image.");
      hdu(value.imageSelection?.hdu);
      alignmentChoice(value.imageSelection || {});
      const plane = value.imageSelection?.plane;
      if (plane !== undefined && (!Number.isSafeInteger(plane) || plane < 0 || plane > 99999)) throw new Error("Choose a valid cube plane.");
    } else {
      validateCutoutImages(task, value.cutout);
    }
  } else if (task.adapter === PREPARATION_ADAPTER) {
    const calibration = value.calibration;
    if (!calibration || !["provided", "estimated"].includes(calibration.mode)) throw new Error("Choose measured or explicitly estimated calibration.");
    if (calibration.mode === "estimated") {
      if (calibration.acknowledged !== true) throw new Error("Confirm the estimated noise and Gaussian PSF choice.");
      finite(calibration.psf_fwhm_arcsec, "PSF FWHM", .01, 600);
      if (calibration.noise_sigma !== undefined) finite(calibration.noise_sigma, "Noise sigma", Number.MIN_VALUE, Number.MAX_VALUE);
    } else if (!calibration.per_image || !Object.keys(calibration.per_image).length) throw new Error("Supply variance and PSF files for each image.");
    else for (const entry of Object.values(calibration.per_image)) {file(entry.variance?.path || "", entry.variance?.hdu); file(entry.psf?.path || "", entry.psf?.hdu); if (entry.mask) file(entry.mask.path, entry.mask.hdu);}
    if (!Array.isArray(value.models) || value.models.length < 1 || value.models.length > 16) throw new Error("Choose 1–16 scene models.");
    const names = new Set();
    for (const model of value.models) {
      name(model.name, "Model name"); if (names.has(model.name)) throw new Error("Model names must be unique."); names.add(model.name);
      if (!String(model.type || "").trim()) throw new Error("Choose an AstroPhot model type.");
      finite(model.offset_ra_arcsec ?? 0, "RA offset", -1800, 1800); finite(model.offset_dec_arcsec ?? 0, "Dec offset", -1800, 1800);
      if (!model.params || typeof model.params !== "object" || Array.isArray(model.params)) throw new Error("Model parameters must be a JSON object.");
      if (model.params.sampling_mode !== undefined && !["midpoint", "auto"].includes(model.params.sampling_mode)) throw new Error("Choose midpoint or model-default sampling.");
    }
  }
  return clone(value);
}


/** Mirror the wired companion requirement of the installed connected Orchard adapter.
 * The ordinary settings and native runtime remain responsible for validating the HDU itself. */
export function validateOrchardCompanionWires(graph, parameters, item = "") {
  const orchard = new Set(graph.tasks.filter(task => task.adapter === CONNECTED_ORCHARD_ADAPTER).map(task => task.id));
  const boundImages = new Set(graph.connections.filter(({to}) => to.input === "imageFile").map(({to}) => to.task));
  for (const {from} of graph.connections) {
    const [list, index, role] = from.path || [];
    if (!orchard.has(from.task) || from.output !== "cube" || list !== "files" ||
        !Number.isSafeInteger(index) || index < 0 || (role !== "variance" && role !== "mask")) continue;
    const value = parameters[from.task] || {}, bound = boundImages.has(from.task);
    const image = bound ? index === 0 ? value.imageSelection || {} : undefined : value.cutout?.images?.[index];
    const wire = item + from.task + ".cube.files[" + index + "]." + role;
    if (!image) throw new Error(wire + " is wired, but image " + (index + 1) + " is not selected. Wire an existing Orchard image output.");
    if ((!bound && image.type !== "fits") || Object.hasOwn(image, "plane")) {
      throw new Error(wire + " is wired. In Tool settings, choose a 2D FITS image without a cube plane to use its aligned " + role + " HDU.");
    }
    if (!Object.hasOwn(image.alignedHdus || {}, role)) {
      throw new Error(wire + " is wired. In Tool settings, enter the Aligned " + role + " HDU for image " + (index + 1) + ".");
    }
  }
}

/** Typed, visible settings for this installed integration; execution validates again. */
let planeHintSerial = 0;

let coordinateHintSerial = 0;

export function createScienceSettings({document: doc, task, value, imageIds = ["image_1"], onSave, connected = new Set(), tableColumns = [], wholeTableColumns}) {
  const el = (tag, className = "", text = "") => element(tag, className, text, doc);
  const root = el("section", "science-settings");
  const current = clone(value || defaultScienceSettings(task));
  const status = el("p", "inline-status"); status.setAttribute("role", "status");
  const field = (parent, title, value = "", options = {}) => {
    const label = el("label", "", title), input = el("input"); input.type = options.type || "text"; input.value = value ?? ""; input.maxLength = options.maxLength || 2048; input.setAttribute("aria-label", task.id + " " + title);
    if (options.type === "number") input.step = options.step || "any";
    if (options.placeholder) input.placeholder = options.placeholder;
    label.append(input); parent.append(label); return input;
  };
  const select = (parent, title, values, value) => {
    const label = el("label", "", title), input = el("select"); input.setAttribute("aria-label", task.id + " " + title);
    for (const [key, text] of values) {const option = el("option", "", text); option.value = key; input.append(option);} input.value = value; label.append(input); parent.append(label); return input;
  };
  const fitsFields = (parent, title, spec = {}, optional = false) => {
    const line = el("div", "science-file-fields"); parent.append(line);
    const path = field(line, title + (optional ? " (optional)" : ""), spec.path || "", {placeholder: "/arc/home/…/image.fits"});
    const extension = field(line, title + " HDU", spec.hdu ?? 0);
    return () => optional && !path.value.trim() ? undefined : file(path.value, extension.value);
  };
  let readValue;
  if (task.adapter === CONNECTED_ORCHARD_ADAPTER) {
    const recipe = (boundTable, boundImage) => {
      const target = current.target || {}, cutout = current.cutout || {};
      const grid = el("div", "science-fields"); root.append(grid);
      const targetName = field(grid, "Target name", target.id || "target-1");
      const width = field(grid, "Width (arcsec)", target.width_arcsec ?? 60, {type: "number"});
      const height = field(grid, "Height (arcsec)", target.height_arcsec ?? 60, {type: "number"});
      let ra, dec, row;
      if (boundTable) {
        const chooseColumn = (title, original) => {
          if (!tableColumns.length) return field(grid, title, original, {maxLength: 256});
          const options = [["", "Choose a column"], ...tableColumns.map(name => {
            const units = wholeTableColumns?.[name]?.units;
            return [name, typeof units === "string" && units.trim() ? `${name} · ${units.trim()}` : name];
          })];
          if (wholeTableColumns && original && !Object.hasOwn(wholeTableColumns, original))
            options.push([original, `${original} · not in the connected table`]);
          return select(grid, title, options, original || "");
        };
        ra = chooseColumn("RA column (degrees)", current.targetColumns?.ra);
        dec = chooseColumn("Dec column (degrees)", current.targetColumns?.dec);
        if (wholeTableColumns) {
          status.id = `${task.id}-target-columns-status-${++coordinateHintSerial}`;
          const refreshColumnFeedback = () => {
            let firstIssue = "";
            for (const [control, axis] of [[ra, "RA"], [dec, "Dec"]]) {
              const issue = control.value && wholeTableColumnIssue(wholeTableColumns, control.value, axis);
              if (issue) {
                control.setAttribute("aria-invalid", "true"); control.setAttribute("aria-describedby", status.id);
                firstIssue ||= issue;
              } else {
                control.removeAttribute("aria-invalid"); control.removeAttribute("aria-describedby");
              }
            }
            status.className = "inline-status" + (firstIssue ? " error" : "");
            status.textContent = firstIssue;
          };
          ra.addEventListener("change", refreshColumnFeedback); dec.addEventListener("change", refreshColumnFeedback);
          refreshColumnFeedback();
        }
        row = field(grid, "Table row (1-based; blank for single row)", current.targetRow === undefined ? "" : current.targetRow + 1, {type: "number", step: "1"});
      } else {
        ra = field(grid, "Right ascension (degrees)", target.ra, {type: "number"});
        dec = field(grid, "Declination (degrees)", target.dec, {type: "number"});
      }
      let path, extension, plane, hips, sourceKind;
      const configured = cutout.images?.[0] || {};
      if (!boundImage) {
        sourceKind = select(grid, "Image source", [["fits", "Owner FITS file"], ["hips", "Public HiPS survey"]], configured.type || "fits");
        path = field(grid, "Science FITS path", configured.path, {placeholder: "/arc/home/…/image.fits"});
        hips = field(grid, "HiPS URL", configured.url || (configured.hips_id?.includes("://") ? configured.hips_id : ""), {placeholder: "https://…"});
      }
      extension = field(grid, "FITS HDU", boundImage ? current.imageSelection?.hdu ?? 0 : configured.hdu ?? 0);
      plane = field(grid, boundImage ? "Plane in connected FITS (optional, 0-based)" : "Cube plane (optional, zero-based)", boundImage ? current.imageSelection?.plane : configured.plane, {type: "number", step: "1"});
      const savedAlignment = (boundImage ? current.imageSelection : configured)?.alignedHdus || {};
      const variance = field(grid, "Aligned variance HDU (optional)", savedAlignment.variance, {placeholder: "VAR"});
      const mask = field(grid, "Aligned mask HDU (optional)", savedAlignment.mask, {placeholder: "MASK"});
      if (boundImage) {
        const hint = el("small", "muted", "For a selected range, the first retained plane is 0.");
        hint.id = `${task.id}-connected-fits-plane-hint-${++planeHintSerial}`;
        plane.setAttribute("aria-describedby", hint.id);
        plane.parentElement.append(hint);
      }
      if (sourceKind) {
        const update = () => {const isFits = sourceKind.value === "fits"; for (const control of [path, extension, plane, variance, mask]) control.parentElement.hidden = !isFits; hips.parentElement.hidden = isFits;};
        sourceKind.addEventListener("change", update); update();
      }
      return () => {
        if (!boundTable && !boundImage) throw new Error("Connect a target table or scientific image to Orchard.");
        const result = {target: {id: identifier(targetName.value, "Target name"),
          width_arcsec: finite(width.value, "Width", .1, 3600), height_arcsec: finite(height.value, "Height", .1, 3600)},
          cutout: boundImage ? clone(cutout) : {pixels: cutout.pixels ?? 256}};
        if (boundTable) {
          if (!ra.value.trim() || !dec.value.trim() || ra.value === dec.value) throw new Error("Choose distinct RA and Dec columns in degrees.");
          result.targetColumns = {ra: ra.value, dec: dec.value};
          if (row.value !== "") {const index = finite(row.value, "Table row", 1, Number.MAX_SAFE_INTEGER); if (!Number.isInteger(index)) throw new Error("Table row must be a whole number."); result.targetRow = index - 1;}
        } else Object.assign(result.target, {ra: finite(ra.value, "Right ascension", 0, 359.99999999999994), dec: finite(dec.value, "Declination", -90, 90)});
        const selection = {};
        if (boundImage || sourceKind.value === "fits") {
          selection.hdu = hdu(extension.value);
          const companions = {};
          if (variance.value.trim() !== "") companions.variance = hdu(variance.value);
          if (mask.value.trim() !== "") companions.mask = hdu(mask.value);
          if (Object.keys(companions).length) selection.alignedHdus = companions;
          if (plane.value !== "") {const index = finite(plane.value, "Cube plane", 0, 99999); if (!Number.isInteger(index)) throw new Error("Cube plane must be a whole number."); selection.plane = index;}
          alignmentChoice(selection);
        }
        if (boundImage) result.imageSelection = selection;
        else if (sourceKind.value === "fits") result.cutout.images = [{id: configured.id || "image_1", type: "fits", ...file(path.value, selection.hdu), ...selection}];
        else {
          let url; try {url = new URL(hips.value);} catch {throw new Error("Use a complete HTTPS HiPS URL.");}
          if (url.protocol !== "https:" || url.username || url.password) throw new Error("Use a public HTTPS HiPS URL without credentials.");
          result.cutout.images = [{id: configured.id || "image_1", type: "hips", url: hips.value}];
        }
        if (!boundImage && cutout.images?.length > 1) result.cutout.images.push(...cutout.images.slice(1));
        return result;
      };
    };
    readValue = recipe(connected.has("targetTable"), connected.has("imageFile"));
  } else if (task.adapter === CUTOUT_ADAPTER) {
    root.append(el("h3", "", "Sky cutout"), el("p", "muted", "Crop actual science pixels around one sky coordinate. FITS inputs need celestial WCS."));
    const grid = el("div", "science-fields"); root.append(grid);
    const target = current.target || {}, cutout = current.cutout || {};
    const targetName = field(grid, "Target name", target.id || "target-1");
    const ra = field(grid, "Right ascension (degrees)", target.ra, {type: "number"}), dec = field(grid, "Declination (degrees)", target.dec, {type: "number"});
    const width = field(grid, "Width (arcsec)", target.width_arcsec ?? 60, {type: "number"}), height = field(grid, "Height (arcsec)", target.height_arcsec ?? 60, {type: "number"});
    const pixels = field(grid, "HiPS image pixels", cutout.pixels ?? 256, {type: "number", step: "1"});
    root.append(el("p", "muted", "FITS keeps its native pixel scale; the pixel setting controls HiPS sampling."));
    const images = el("div", "science-images"); root.append(images); const readers = [];
    function addImage(initial = {}) {
      const card = el("fieldset", "science-item"), legend = el("legend", "", "Science image"); card.append(legend); images.append(card);
      const id = field(card, "Image name", initial.id || "image_" + (readers.length + 1));
      const kind = select(card, "Image source", [["fits", "Owner FITS file"], ["hips", "Public HiPS survey"]], initial.type || "fits");
      const fitsPanel = el("div"), hipsPanel = el("div"); card.append(fitsPanel, hipsPanel);
      const readFits = fitsFields(fitsPanel, "Science FITS", initial);
      const plane = field(fitsPanel, "Cube plane (optional)", initial.plane, {type: "number", step: "1"});
      const url = field(hipsPanel, "HiPS URL", initial.url || "", {placeholder: "https://…"});
      const switchKind = () => {fitsPanel.hidden = kind.value !== "fits"; hipsPanel.hidden = kind.value !== "hips";}; kind.addEventListener("change", switchKind); switchKind();
      const entry = {card, read: () => {
        const result = {id: identifier(id.value, "Image name"), type: kind.value};
        if (kind.value === "fits") {Object.assign(result, readFits()); if (plane.value.trim()) {const number = finite(plane.value, "Cube plane", 0, 99999); if (!Number.isInteger(number)) throw new Error("Cube plane must be an integer."); result.plane = number;}}
        else result.url = url.value.trim();
        return result;
      }};
      readers.push(entry);
      const remove = button("Remove image", "trash", "ghost", doc); remove.addEventListener("click", () => {readers.splice(readers.indexOf(entry), 1); card.remove();}); card.append(remove);
    }
    for (const image of cutout.images || [{id: "image_1", type: "fits"}]) addImage(image);
    const add = button("Add image", "plus", "ghost", doc); add.addEventListener("click", () => {if (readers.length < 16) addImage();}); root.append(add);
    readValue = () => ({target: {id: targetName.value.trim(), ra: finite(ra.value, "Right ascension", 0, 359.99999999999994), dec: finite(dec.value, "Declination", -90, 90), width_arcsec: finite(width.value, "Width", .1, 3600), height_arcsec: finite(height.value, "Height", .1, 3600)},
      cutout: {pixels: finite(pixels.value, "Image pixels", 64, 1024), images: readers.map(entry => entry.read())}});
  } else {
    root.append(el("h3", "", "AstroPhot input preparation"), el("p", "muted", "The preparation step creates real image, variance, mask, and normalized PSF files. The separate AstroPhot tool performs the fit."));
    const calibration = current.calibration || {}, mode = select(root, "Calibration", [["provided", "Provided variance and PSF"], ["estimated", "Explicitly estimated noise and Gaussian PSF"]], calibration.mode || "provided");
    const provided = el("div"), estimated = el("div"); root.append(provided, estimated);
    const providedReaders = [];
    for (const id of [...new Set(imageIds.length ? imageIds : Object.keys(calibration.per_image || {}))]) {
      const card = el("fieldset", "science-item"); card.append(el("legend", "", id)); provided.append(card);
      const entry = calibration.per_image?.[id] || {};
      const variance = fitsFields(card, id + " variance FITS", entry.variance), psf = fitsFields(card, id + " PSF FITS", entry.psf), mask = fitsFields(card, id + " mask FITS", entry.mask, true);
      providedReaders.push(() => {const value = {variance: variance(), psf: psf()}, masked = mask(); if (masked) value.mask = masked; return [id, value];});
    }
    provided.append(el("p", "muted", "Variance and mask must align with the science pixel grid. Omitted masks are derived from invalid pixels. Provide an odd-sized, sampled PSF."));
    const fwhm = field(estimated, "Gaussian PSF FWHM (arcsec)", calibration.psf_fwhm_arcsec, {type: "number"});
    const noise = field(estimated, "Noise sigma (optional)", calibration.noise_sigma, {type: "number"});
    estimated.append(el("p", "muted", "A blank noise sigma uses robust MAD from the cutout. These estimates are recorded in provenance and may be unsuitable for scientific inference."));
    const ackLabel = el("label", "check-label"), ack = el("input"); ack.type = "checkbox"; ack.checked = calibration.acknowledged === true; ack.setAttribute("aria-label", task.id + " Confirm estimated calibration"); ackLabel.append(ack, el("span", "", "Use estimated noise and a Gaussian PSF")); estimated.append(ackLabel);
    const switchMode = () => {provided.hidden = mode.value !== "provided"; estimated.hidden = mode.value !== "estimated";}; mode.addEventListener("change", switchMode); switchMode();
    const modelPanel = el("div", "science-models"); root.append(el("h3", "", "Scene models"), modelPanel); const readers = [];
    function addModel(initial = {}) {
      const card = el("fieldset", "science-item"); card.append(el("legend", "", "Model")); modelPanel.append(card);
      const modelName = field(card, "Model name", initial.name || "source_" + (readers.length + 1)), kind = field(card, "Model type", initial.type || "point model");
      const ra = field(card, "RA offset (arcsec)", initial.offset_ra_arcsec ?? 0, {type: "number"}), dec = field(card, "Dec offset (arcsec)", initial.offset_dec_arcsec ?? 0, {type: "number"});
      const sampling = select(card, "PSF sampling", [["midpoint", "Pixel-sampled PSF (midpoint)"], ["auto", "AstroPhot model default"]], initial.params?.sampling_mode || "auto");
      card.append(el("p", "muted", "Offsets start at the cutout target. Midpoint preserves an already pixel-sampled PSF; model-default sampling may integrate it again."));
      const label = el("label", "", "Initial model parameters (JSON)"), params = el("textarea"); params.rows = 3; params.maxLength = 65536; params.setAttribute("aria-label", task.id + " Initial model parameters (JSON)");
      const initialParams = {...initial.params}; delete initialParams.sampling_mode; params.value = JSON.stringify(initialParams, null, 2); label.append(params); card.append(label);
      const entry = {card, read: () => {let values; try {values = JSON.parse(params.value || "{}");} catch {throw new Error("Initial model parameters need valid JSON.");} if (!values || typeof values !== "object" || Array.isArray(values)) throw new Error("Initial model parameters must be an object."); delete values.sampling_mode; if (sampling.value === "midpoint") values.sampling_mode = "midpoint"; return {name: name(modelName.value, "Model name"), type: kind.value.trim(), params: values, offset_ra_arcsec: finite(ra.value, "RA offset", -1800, 1800), offset_dec_arcsec: finite(dec.value, "Dec offset", -1800, 1800)};}};
      readers.push(entry); const remove = button("Remove model", "trash", "ghost", doc); remove.addEventListener("click", () => {readers.splice(readers.indexOf(entry), 1); card.remove();}); card.append(remove);
    }
    for (const model of current.models || [{name: "source", type: "point model", params: {sampling_mode: "midpoint"}}]) addModel(model);
    const add = button("Add model", "plus", "ghost", doc); add.addEventListener("click", () => {if (readers.length < 16) addModel({params: {sampling_mode: "midpoint"}});}); root.append(add);
    readValue = () => {
      let result;
      if (mode.value === "provided") result = {mode: "provided", per_image: Object.fromEntries(providedReaders.map(read => read()))};
      else {result = {mode: "estimated", acknowledged: ack.checked, psf_fwhm_arcsec: finite(fwhm.value, "PSF FWHM", .01, 600)}; const sigma = finite(noise.value, "Noise sigma", Number.MIN_VALUE, Number.MAX_VALUE, true); if (sigma !== undefined) result.noise_sigma = sigma;}
      return {calibration: result, models: readers.map(entry => entry.read())};
    };
  }
  const read = () => validateScienceSettings(task, readValue(), connected, wholeTableColumns);
  if (wholeTableColumns) root.append(status);
  if (onSave) {const save = button("Save tool settings", "check", "primary", doc); save.addEventListener("click", () => {try {onSave(read()); status.textContent = "Tool settings saved with this pipeline draft."; status.className = "inline-status";} catch (error) {status.textContent = error.message; status.className = "inline-status error";}}); root.append(save); if (!wholeTableColumns) root.append(status);}
  return {element: root, read};
}
