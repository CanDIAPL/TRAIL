import {button, element, icon} from "./ui.js";

export const SOURCE_MIME = "application/x-trail-source";
export const sourceKind = item => item?.kind === "image-layer" ? "Images & cubes" : "Catalog tables";

export function sourceBinding(item, workspaceId = "") {
  return {kind: "catalog", catalogKey: item.catalogKey, ...(workspaceId ? {workspaceSessionId: workspaceId} : {})};
}

export function catalogSelection(columns, limit) {
  const names = [...new Set(columns.split(",").map(name => name.trim()).filter(Boolean))];
  if (!Number.isInteger(limit) || limit < 1 || limit > 5000 || !names.length)
    throw new Error("Choose columns and a row limit between 1 and 5,000.");
  return {kind: "catalog-query", columns: names, limit};
}

export function coneSelection(raText, decText, radiusText) {
  if (![raText, decText, radiusText].some(value => value.trim())) return undefined;
  const [ra_deg, dec_deg, radius_arcsec] = [raText, decText, radiusText].map(Number);
  if (![raText, decText, radiusText].every(value => value.trim())
      || !(ra_deg >= 0 && ra_deg < 360 && dec_deg >= -90 && dec_deg <= 90 && radius_arcsec > 0 && radius_arcsec <= 3600))
    throw new Error("Cone search needs a valid RA, Dec, and a radius up to 3,600 arcsec.");
  return {ra_deg, dec_deg, radius_arcsec};
}

export function planeRangeSelection(startText, stopText, stepText) {
  const [start, stop, step] = [startText, stopText, stepText].map(Number);
  if (![startText, stopText, stepText].every(value => value.trim())
      || ![start, stop, step].every(Number.isSafeInteger)
      || !(start >= 0 && start < stop && stop <= 2147483647 && step >= 1 && step <= 4096)
      || Math.ceil((stop - start) / step) > 256)
    throw new Error("Choose up to 256 planes with zero-based start, exclusive stop, and a positive stride.");
  return {kind: "fits-plane-range-v1", start, stop, step};
}

export function regionSelection(raText, decText, fovText) {
  const [ra, dec, fov] = [raText, decText, fovText].map(Number);
  if (!raText.trim() || !decText.trim() || !fovText.trim() || !(ra >= 0 && ra < 360 && dec >= -90 && dec <= 90 && fov > 0 && fov <= 360))
    throw new Error("Choose RA in [0°, 360°), Dec in [−90°, 90°], and a positive field of view.");
  return {kind: "sky-region", ra, dec, fov};
}

export function createSourcePalette({document: doc, root, load, onAdd}) {
  const el = (tag, cls, text) => element(tag, cls, text, doc);
  const details = el("details", "source-palette");
  const heading = el("summary", "source-palette-heading");
  heading.append(icon("database", doc), el("strong", "", "Data sources")); details.append(heading);
  const controls = el("div", "source-palette-controls");
  const find = el("input"); find.type = "search"; find.placeholder = "Find tables or layers"; find.setAttribute("aria-label", "Find tables or layers");
  const refresh = button("", "refresh", "icon-button", doc); refresh.title = "Refresh data sources"; refresh.setAttribute("aria-label", refresh.title);
  controls.append(find, refresh);
  const session = el("select"); session.setAttribute("aria-label", "SILKEN workspace"); session.hidden = true;
  const status = el("div", "muted"); status.setAttribute("role", "status");
  const list = el("div", "source-palette-items"); details.append(controls, session, status, list); root.replaceChildren(details);
  let request = 0, items = new Map(), current = "", loaded = false;

  function render() {
    list.replaceChildren();
    const term = find.value.trim().toLowerCase();
    for (const group of ["Catalog tables", "Images & cubes"]) {
      const matches = [...items.values()].filter(item => sourceKind(item) === group && `${item.label} ${item.scope || ""} ${item.formatHint || ""}`.toLowerCase().includes(term));
      if (!matches.length) continue;
      const section = el("section", "source-palette-group");
      section.append(el("h3", "", group));
      for (const item of matches) {
        const caption = item.label || "Unnamed data";
        const row = button(caption, group === "Catalog tables" ? "database" : "eye", "palette-source", doc);
        row.title = `${caption} · ${item.scope || group}`; row.setAttribute("aria-label", `Add ${caption} source`);
        row.draggable = true;
        row.addEventListener("dragstart", event => {
          if (!event.dataTransfer) return;
          event.dataTransfer.effectAllowed = "copy";
          event.dataTransfer.setData(SOURCE_MIME, item.catalogKey);
        });
        row.addEventListener("click", () => add(item.catalogKey));
        section.append(row);
      }
      list.append(section);
    }
    if (!list.children.length && loaded) status.textContent = term ? "No matching data sources." : "No saved SILKEN tables or layers.";
    else if (loaded) status.textContent = "";
  }

  async function reload(workspaceId = current) {
    const started = ++request; current = workspaceId; items.clear(); loaded = false;
    session.disabled = true; refresh.disabled = true; status.textContent = "Loading data sources…"; render();
    try {
      const value = await load(workspaceId); if (started !== request) return;
      const groups = new Set(["catalog", "catalog-table", "image-layer"]);
      items = new Map((value.items || []).filter(item => groups.has(item?.kind) && typeof item.catalogKey === "string").map(item => [item.catalogKey, item]));
      session.replaceChildren();
      const defaultOption = el("option", "", "Current saved workspace"); defaultOption.value = ""; session.append(defaultOption);
      for (const ws of value.workspaces || []) {
        if (!ws?.id) continue;
        const option = el("option", "", ws.label || ws.id); option.value = ws.id; session.append(option);
      }
      session.value = current; session.hidden = session.children.length < 2;
      loaded = true; render();
    } catch (err) {
      if (started === request && err?.name !== "AbortError") status.textContent = err?.message || "Data sources unavailable.";
    } finally {
      if (started === request) {session.disabled = false; refresh.disabled = false;}
    }
  }

  function add(key, position) {
    const item = items.get(key);
    if (item) onAdd(item, current, position);
  }

  details.addEventListener("toggle", () => {if (details.open && !loaded && !refresh.disabled) reload();});
  session.addEventListener("change", () => reload(session.value));
  find.addEventListener("input", render);
  refresh.addEventListener("click", () => reload());
  return {add, reset() {
    request++; items.clear(); current = ""; loaded = false; details.open = false; session.replaceChildren(); session.hidden = true;
    session.disabled = false; refresh.disabled = false; status.textContent = ""; find.value = ""; render();
  }};
}
