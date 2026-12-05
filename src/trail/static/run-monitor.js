import {button, element, icon, fixedPath, requestJson} from "./ui.js";

/** Owner-scoped read-only polling; cancellation and output handoff need explicit clicks. */
export function createRunMonitor({document: doc = document, root, status, refresh, jobsPath, request = requestJson, isActive = () => true, onOutput, onRender, timer = setInterval, clearTimer = clearInterval}) {
  const base = fixedPath(jobsPath);
  const open = new Set(), pages = new Map(), offsets = new Map(), views = new Map(), loading = new Set();
  let generation = 0, updating = false, stopped = false;
  const el = (tag, className, text) => element(tag, className, text, doc);
  const btn = (label, symbol, className) => button(label, symbol, className, doc);
  const badge = value => el("span", "badge " + (["completed", "running", "queued", "pending", "failed", "partial", "cancelled"].includes(value) ? value : "pending"), value || "pending");
  const date = value => {
    const parsed = new Date(typeof value === "number" ? value * 1000 : value);
    return Number.isNaN(parsed.valueOf()) ? "" : parsed.toLocaleString();
  };
  function message(text, error = false) {status.textContent = text; status.className = "inline-status" + (error ? " error" : "");}
  if (!base) {
    message("An authenticated browser gateway is needed to view private runs.");
    refresh.hidden = true;
    return {update() {}, reset() {}, destroy() {}};
  }

  function renderSlice(job, slice) {
    const section = el("div", "slice");
    const heading = el("div", "slice-heading");
    const target = slice.target || {};
    const coordinates = Number.isFinite(target.ra) && Number.isFinite(target.dec) ? " · RA " + target.ra.toFixed(5) + "°, Dec " + target.dec.toFixed(5) + "°" : "";
    heading.append(el("span", "slice-title", (target.id || slice.id) + coordinates), badge(slice.status));
    section.append(heading);
    const stages = el("div", "stages");
    for (const [task, state] of Object.entries(slice.steps || {})) {
      const step = el("div", "step-group");
      step.append(el("span", "", task), badge(state.status || "pending"));
      stages.append(step);
    }
    section.append(stages);
    if (slice.error) section.append(el("p", "error-message", slice.error));
    const options = Array.isArray(slice.outputOptions) ? slice.outputOptions : [];
    if (options.length) {
      const outputs = el("div", "output-list");
      for (const output of options) {
        const chip = el("div", "output-chip");
        chip.append(icon(output.kind === "table" ? "layout" : "box", doc), el("span", "", output.label || output.outputName));
        const view = btn("View in SILKEN", "eye");
        view.disabled = !output.available || !onOutput;
        view.title = !onOutput ? "This deployment has no SILKEN viewer gateway." : output.reason || (output.available ? "Open this output in SILKEN" : "This output is not available to view");
        view.addEventListener("click", async () => {
          const owned = generation;
          view.disabled = true;
          try {await onOutput({jobId: job.id, sliceId: slice.id, taskId: output.taskId, outputName: output.outputName, ...(output.artifactId ? {artifactId: output.artifactId} : {})});}
          catch (error) {if (!stopped && owned === generation) message(error.message, true);}
          finally {if (!stopped && owned === generation) view.disabled = !output.available;}
        });
        chip.append(view); outputs.append(chip);
      }
      section.append(outputs);
    } else if (slice.artifacts?.length) section.append(el("p", "job-meta", slice.artifacts.length + " result artifacts available"));
    return section;
  }

  async function loadPage(job, force = false) {
    if (stopped || loading.has(job.id)) return;
    const cached = pages.get(job.id);
    if (!force && cached && Date.now() - cached.fetchedAt < 4000) return;
    loading.add(job.id);
    const owned = generation;
    const history = offsets.get(job.id) || [0];
    offsets.set(job.id, history);
    try {
      const data = await request(base + "/" + encodeURIComponent(job.id) + "?offset=" + history.at(-1) + "&limit=100");
      if (stopped || generation !== owned) return;
      pages.set(job.id, {data, fetchedAt: Date.now()});
      renderPage(job);
    } catch (error) {if (!stopped && generation === owned) message(error.message, true);}
    finally {if (generation === owned) loading.delete(job.id);}
  }

  function renderPage(job) {
    const slices = views.get(job.id);
    if (!slices) return;
    const data = pages.get(job.id)?.data;
    slices.replaceChildren();
    if (!data) {slices.append(el("p", "job-meta", "Loading item details…")); return;}
    for (const slice of data.slices || []) slices.append(renderSlice(job, slice));
    const actions = el("div", "actions");
    const history = offsets.get(job.id) || [0];
    if (history.length > 1) {
      const previous = btn("Previous", null);
      previous.addEventListener("click", () => {history.pop(); offsets.set(job.id, history); loadPage(job, true);});
      actions.append(previous);
    }
    const length = data.slices?.length || 0;
    actions.append(el("span", "job-meta", length ? `${data.sliceOffset + 1}–${data.sliceOffset + length} of ${data.totalSlices} items` : `0 of ${data.totalSlices || 0} items`));
    if (Number.isInteger(data.nextOffset)) {
      const next = btn("Next", null);
      next.addEventListener("click", () => {history.push(data.nextOffset); offsets.set(job.id, history); loadPage(job, true);});
      actions.append(next);
    }
    slices.append(actions);
    if (job.status !== "completed") {
      const controls = el("div", "actions");
      const cancel = btn(["running", "queued"].includes(job.status) ? "Cancel remaining items" : "Retry remote cleanup", "close", "danger");
      cancel.addEventListener("click", async () => {
        const owned = generation;
        cancel.disabled = true;
        try {
          await request(base + "/" + encodeURIComponent(job.id), {method: "DELETE"});
          if (!stopped && owned === generation) {pages.delete(job.id); await update();}
        } catch (error) {if (!stopped && owned === generation) message(error.message, true);}
        finally {if (!stopped && owned === generation) cancel.disabled = false;}
      });
      controls.append(cancel); slices.append(controls);
    }
  }

  function renderJob(job) {
    const details = el("details", "job");
    details.dataset.jobId = job.id;
    details.open = open.has(job.id);
    details.addEventListener("toggle", () => {
      if (details.open) {open.add(job.id); loadPage(job);}
      else open.delete(job.id);
      onRender?.(root);
    });
    const summary = el("summary");
    const info = el("div");
    info.append(el("div", "job-title", job.name || "Pipeline run"), el("div", "job-meta", date(job.createdAt)));
    const total = Object.values(job.counts || {}).reduce((sum, value) => sum + Number(value), 0);
    summary.append(info, el("span", "summary-count job-meta", (job.counts?.completed || 0) + "/" + total + " items complete"), badge(job.status));
    details.append(summary);
    const slices = el("div", "slices");
    views.set(job.id, slices); details.append(slices); renderPage(job);
    return details;
  }

  async function update() {
    if (stopped || updating || doc.hidden || !isActive()) return;
    updating = true; refresh.disabled = true;
    const owned = generation;
    try {
      const data = await request(base);
      if (stopped || generation !== owned) return;
      const jobs = Array.isArray(data.jobs) ? data.jobs : [];
      root.replaceChildren(...jobs.map(renderJob));
      onRender?.(root);
      await Promise.allSettled(jobs.filter(job => open.has(job.id)).map(job => loadPage(job)));
      if (stopped || generation !== owned) return;
      message(jobs.length ? "Updated " + new Date().toLocaleTimeString() + " · " + jobs.length + " runs" : "No pipeline runs yet.");
    } catch (error) {if (!stopped && generation === owned) message(error.message, true);}
    finally {if (generation === owned) {updating = false; refresh.disabled = false;}}
  }
  refresh.addEventListener("click", update);
  doc.addEventListener("visibilitychange", update);
  const interval = timer(update, 5000);
  return {
    update,
    reset() {generation++; updating = false; open.clear(); pages.clear(); offsets.clear(); views.clear(); loading.clear(); root.replaceChildren(); refresh.disabled = false; message("Open Runs to load your pipelines.");},
    destroy() {stopped = true; generation++; clearTimer(interval); refresh.removeEventListener("click", update); doc.removeEventListener("visibilitychange", update);},
  };
}
