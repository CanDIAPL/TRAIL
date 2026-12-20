import {button, element, icon} from "./ui.js";

export const SOURCE_MIME = "application/x-trail-source";
export const sourceKind = item => item?.kind === "image-layer" ? "Images & cubes" : "Catalog tables";

const sourceSymbol = item => item?.kind === "image-layer" ? (item.planeRange ? "box" : "eye") : "database";
const reportedSourceText = value => typeof value === "string" ? value.trim() : "";
export function describeSourceItem(item) {
  const label = reportedSourceText(item?.label) || "Unnamed data";
  const scope = reportedSourceText(item?.scope);
  const format = reportedSourceText(item?.formatHint).slice(0, 24);
  const bands = Array.isArray(item?.wavebands) ? item.wavebands.map(reportedSourceText).filter(Boolean).slice(0, 8) : [];
  return {label, scope, format, bands, symbol: sourceSymbol(item), kind: sourceKind(item)};
}
export function searchableSourceItem(item) {
  const data = describeSourceItem(item);
  return [data.label, data.scope, data.kind, item?.kind, data.format, ...data.bands].join(" ").toLocaleLowerCase();
}
export function paintSourceMessage(node, text, tone, doc) {
  node.setAttribute("data-tone", tone);
  if (!text) {node.replaceChildren(); return;}
  const mark = tone === "loading" ? "activity" : tone === "error" ? "sliders"
    : tone === "empty" ? "search" : tone === "ready" ? "check" : "database";
  node.replaceChildren(icon(mark, doc), element("span", "source-message-copy", text, doc));
}
export function sourceBrowserFilters(doc, label, onChange) {
  const controls = element("div", "source-kind-filters", undefined, doc);
  controls.setAttribute("role", "group"); controls.setAttribute("aria-label", label);
  const options = [["", "All", "layout"], ["Catalog tables", "Tables", "database"], ["Images & cubes", "Layers", "eye"]];
  const entries = options.map(([value, name, symbol]) => {
    const control = button(name, symbol, "source-kind", doc);
    control.addEventListener("click", () => onChange(value)); controls.append(control);
    return [value, control];
  });
  return {controls, paint(value) {for (const [key, control] of entries) control.setAttribute("aria-pressed", String(value === key));}};
}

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

export const SILKEN_WORKSPACE_REQUIRED = "silken-workspace-required";
export const SILKEN_WORKSPACE_GUIDANCE = "Launch or open a SILKEN workspace. Sign in if asked, then retry here.";

export function showWorkspaceConnection(status, workspacePath, doc) {
  status.setAttribute("data-tone", "workspace");
  const note = element("span", "source-workspace-note", undefined, doc);
  note.append(icon("lock", doc), element("span", "", SILKEN_WORKSPACE_GUIDANCE, doc));
  if (workspacePath !== "/workspace") {status.replaceChildren(note); return;}
  // Open separately: even an unsaved graph and its undo history stay here.
  const link = element("a", "source-open-workspace", undefined, doc);
  link.setAttribute("href", "/workspace");
  link.setAttribute("target", "_blank");
  link.setAttribute("rel", "noopener noreferrer");
  link.setAttribute("aria-label", "Open SILKEN in a new tab");
  link.append(icon("eye", doc), element("span", "", "Open SILKEN", doc));
  status.replaceChildren(note, link);
}

export function createSourcePalette({document: doc, root, load, onAdd, workspacePath = ""}) {
  const el = (tag, cls, text) => element(tag, cls, text, doc);
  const details = el("details", "source-palette");
  const heading = el("summary", "source-palette-heading"), count = el("span", "source-palette-count");
  const mark = el("span", "source-palette-mark"); mark.append(icon("database", doc));
  count.setAttribute("aria-hidden", "true"); count.hidden = true;
  heading.append(mark, el("strong", "", "Data sources"), count, icon("chevron", doc));
  const body = el("div", "source-palette-body"), controls = el("div", "source-palette-controls");
  const search = el("label", "source-icon-search");
  const find = el("input"); find.type = "search"; find.placeholder = "Find tables or layers"; find.setAttribute("aria-label", "Find tables or layers");
  search.append(icon("search", doc), find);
  const refresh = button("", "refresh", "source-icon-button icon-button", doc); refresh.title = "Refresh data sources"; refresh.setAttribute("aria-label", refresh.title);
  controls.append(search, refresh);
  const session = el("select"); session.setAttribute("aria-label", "SILKEN workspace"); session.hidden = true;
  const workspace = el("label", "source-origins-control"); workspace.hidden = true;
  workspace.append(icon("folder", doc), session);
  const status = el("div", "source-feedback"); status.setAttribute("role", "status");
  const list = el("div", "source-palette-items");
  const categories = sourceBrowserFilters(doc, "Data source type", value => {kind = value; list.scrollTop = 0; render();});
  const filters = el("div", "source-filter-controls");
  const scopeFilter = el("select"); scopeFilter.setAttribute("aria-label", "Source scope");
  const order = el("select"); order.setAttribute("aria-label", "Sort data sources");
  const option = (value, label) => {const entry = el("option", "", label); entry.value = value; return entry;};
  order.append(option("az", "A–Z"), option("za", "Z–A")); order.value = "az";
  const grouping = el("select"); grouping.setAttribute("aria-label", "Group data sources");
  grouping.append(option("kind", "By kind"), option("scope", "By scope")); grouping.value = "kind";
  const groupControl = el("label", "source-group-control");
  groupControl.append(icon("layout", doc), grouping);
  const scopeControl = el("label", "source-origins-control");
  scopeControl.append(icon("sliders", doc), scopeFilter);
  filters.append(groupControl, order);
  body.append(workspace, controls, categories.controls, filters, scopeControl, status, list);
  details.append(heading, body); root.replaceChildren(details);
  const scopeOf = item => item.scope || "Other sources";
  const hiddenGroups = new Set();
  let kind = "";
  let request = 0, items = new Map(), current = "", loaded = false;

  function render() {
    list.replaceChildren();
    const terms = find.value.toLowerCase().trim().split(/\s+/).filter(Boolean);
    categories.paint(kind); count.hidden = !loaded; count.textContent = loaded ? String(items.size) : "";
    const scopes = [...new Set([...items.values()].filter(item => !kind || sourceKind(item) === kind).map(scopeOf))].sort((a, b) => a.localeCompare(b));
    const prior = scopeFilter.value;
    scopeFilter.replaceChildren(option("", "All scopes"), ...scopes.map(scope => option(scope, scope)));
    scopeFilter.value = scopes.includes(prior) ? prior : ""; scopeFilter.hidden = scopes.length < 2; scopeControl.hidden = scopeFilter.hidden;
    const inventory = [...items.values()];
    const names = new Map();
    for (const item of inventory) {
      const name = String(item.label || "").toLowerCase();
      names.set(name, (names.get(name) || 0) + 1);
    }
    const groupByScope = grouping.value === "scope", buckets = new Map();
    for (const item of inventory) {
      const itemKind = sourceKind(item), scope = scopeOf(item);
      if ((kind && kind !== itemKind) || (scopeFilter.value && scope !== scopeFilter.value)) continue;
      const searchable = (String(item.label || '') + ' ' + scope + ' ' + (item.formatHint || '')).toLowerCase();
      if (!terms.every(term => searchable.includes(term))) continue;
      const group = groupByScope ? scope : itemKind;
      if (!buckets.has(group)) buckets.set(group, []);
      buckets.get(group).push(item);
    }
    for (const group of groupByScope ? scopes : ["Catalog tables", "Images & cubes"]) {
      const matches = buckets.get(group);
      if (!matches?.length) continue;
      matches.sort((a, b) => (order.value === "za" ? -1 : 1) * String(a.label || "").localeCompare(String(b.label || ""), undefined, {numeric: true})
        || scopeOf(a).localeCompare(scopeOf(b)) || a.catalogKey.localeCompare(b.catalogKey));
      const collapseKey = JSON.stringify([grouping.value, group]), section = el("details", "source-palette-group");
      section.open = !!terms.length || !hiddenGroups.has(collapseKey);
      section.addEventListener("toggle", () => {if (!terms.length && list.contains(section)) section.open ? hiddenGroups.delete(collapseKey) : hiddenGroups.add(collapseKey);});
      const captionHeading = el("summary", "source-group-heading");
      captionHeading.append(icon("chevron", doc), el("span", "source-group-name", group),
        el("span", "source-group-count", String(matches.length))); section.append(captionHeading);
      for (const item of matches) {
        const presentation = describeSourceItem(item), caption = presentation.label, scope = scopeOf(item);
        const row = button(caption, presentation.symbol, "palette-source", doc), label = row.querySelector("span");
        label.className = "source-row-copy";
        const duplicate = names.get(String(item.label || "").toLowerCase()) > 1;
        if (duplicate) label.append(el("small", "source-provider", scope));
        else if (presentation.scope || presentation.format) {
          const annotation = [presentation.scope, presentation.format].filter(Boolean).join(" · ");
          label.setAttribute("data-source-detail", annotation);
          row.setAttribute("aria-description", annotation);
        }
        row.append(icon("plus", doc));
        row.title = `${caption} · ${scope}`;
        row.setAttribute("aria-label", `Add ${caption} source${duplicate ? " · " + scope : ""}`);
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
    if (!list.children.length && loaded) paintSourceMessage(status,
      terms.length || kind || scopeFilter.value ? "No matching data sources." : "No saved SILKEN tables or layers.", "empty", doc);
    else if (loaded) paintSourceMessage(status, "", "info", doc);
  }

  async function reload(workspaceId = current) {
    const started = ++request; current = workspaceId; items.clear(); loaded = false;
    session.disabled = true; refresh.disabled = true; list.setAttribute("aria-busy", "true");
    paintSourceMessage(status, "Loading data sources…", "loading", doc); render();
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
      session.value = current; session.hidden = session.children.length < 2; workspace.hidden = session.hidden;
      loaded = true; render();
    } catch (err) {
      if (started === request && err?.name !== "AbortError") {
        if (err?.code === SILKEN_WORKSPACE_REQUIRED) showWorkspaceConnection(status, workspacePath, doc);
        else paintSourceMessage(status, err?.message || "Data sources unavailable.", "error", doc);
      }
    } finally {
      if (started === request) {session.disabled = false; refresh.disabled = false; list.setAttribute("aria-busy", "false");}
    }
  }

  function add(key, position) {
    const item = items.get(key);
    if (item) onAdd(item, current, position);
  }

  details.addEventListener("toggle", () => {if (details.open && !loaded && !refresh.disabled) reload();});
  session.addEventListener("change", () => reload(session.value));
  const rerender = () => {list.scrollTop = 0; render();};
  find.addEventListener("input", rerender);
  scopeFilter.addEventListener("change", rerender);
  order.addEventListener("change", rerender);
  grouping.addEventListener("change", rerender);
  refresh.addEventListener("click", () => reload());
  return {add, reset() {
    request++; items.clear(); current = ""; loaded = false; details.open = false; session.replaceChildren(); session.hidden = true;
    workspace.hidden = true; session.disabled = false; refresh.disabled = false; list.setAttribute("aria-busy", "false");
    paintSourceMessage(status, "", "info", doc); find.value = ""; kind = ""; scopeFilter.value = ""; order.value = "az"; grouping.value = "kind"; hiddenGroups.clear(); render();
  }};
}
