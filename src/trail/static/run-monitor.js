import {button, element, icon, fixedPath, requestJson} from "./ui.js";
import {savedRevisionFromRun} from "./pipeline-library.js";

const PAGE_SIZE = 100;
const DONE = new Set(["completed", "partial", "failed", "cancelled"]);
const isSavedPage = (job, data) => job?.pipelineLibrary != null || data?.pipelineLibrary != null;
const opaqueArtifact = /^[a-f0-9]{64}$/;
const portId = /^[A-Za-z][A-Za-z0-9_]{0,63}$/;
const supportedOutput = new Set(["image", "cube", "table"]);
const denied = error => [401, 403, 404, 410].includes(error?.status);

function exactSavedPage(job, data, offset) {
  const expected = savedRevisionFromRun(job), actual = savedRevisionFromRun(data, job.id);
  if (!expected || !actual || !["id", "revision", "contentHash", "collection"].every(key => expected[key] === actual[key]) ||
      typeof job.pipeline !== "string" || !job.pipeline || data.pipeline !== job.pipeline || data.sliceOffset !== offset ||
      !Number.isSafeInteger(data.totalSlices) || data.totalSlices < 0 ||
      (job.totalSlices !== undefined && data.totalSlices !== job.totalSlices) ||
      !Array.isArray(data.slices) || data.slices.length > PAGE_SIZE || offset + data.slices.length > data.totalSlices) return false;
  if (!data.slices.length) return offset === 0 && data.totalSlices === 0 && data.nextOffset === null;
  if (!data.slices.every((slice, i) => slice?.id === "slice-" + String(offset + i).padStart(5, "0"))) return false;
  const end = offset + data.slices.length;
  return data.nextOffset === (end < data.totalSlices ? end : null);
}

/** Owner-scoped read-only polling; cancellation and output handoff need explicit clicks. */
export function createRunMonitor({document: doc = document, root, status, refresh, jobsPath, request = requestJson, isActive = () => true, onOutput, onReviewSaved, onRender, timer = setInterval, clearTimer = clearInterval}) {
  const base = fixedPath(jobsPath);
  const open = new Set(), pages = new Map(), offsets = new Map(), views = new Map(), loading = new Set(), cards = new Map();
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

  function savedOutput(record, confirmed, slice, output, view, chip) {
    const ownerGeneration = generation, presentation = record.presentation, job = record.job;
    const canOpen = output.available === true && typeof output.taskId === "string" && portId.test(output.taskId) &&
      typeof output.outputName === "string" && portId.test(output.outputName) &&
      typeof output.artifactId === "string" && opaqueArtifact.test(output.artifactId) &&
      supportedOutput.has(output.kind) && slice.steps?.[output.taskId]?.status === "completed" &&
      (!DONE.has(job.status) || confirmed.status === job.status);
    const current = () => !stopped && ownerGeneration === generation && isActive() && record.details.open &&
      cards.get(job.id) === record && record.presentation === presentation && exactSavedPage(record.job, confirmed, confirmed.sliceOffset);
    const indication = el("div", "muted output-preview-status");
    indication.setAttribute("role", "status"); chip.append(view, indication);
    view.disabled = !canOpen || !onOutput;
    if (!canOpen) view.title = "The exact completed output is not available to view.";
    view.addEventListener("click", async () => {
      if (view.disabled || !current()) return;
      view.disabled = true; indication.textContent = "Preparing this output.";
      try {
        const result = await onOutput({jobId: job.id, sliceId: slice.id, taskId: output.taskId,
          outputName: output.outputName, artifactId: output.artifactId}, {kind: output.kind}, current);
        if (!current()) return;
        if (result?.status === "link-ready") {
          if (typeof result.href !== "string" || result.href.startsWith("//") ||
              !/^\/[A-Za-z0-9_/-]+\/app\/index\.html\?trail_import=[a-f0-9]{64}$/.test(result.href))
            throw new Error("Invalid output link.");
          const link = el("a", "", "Open output in SILKEN");
          link.href = result.href; link.target = "_blank"; link.rel = "noopener noreferrer";
          link.addEventListener("click", event => { if (!current()) event.preventDefault(); });
          indication.replaceChildren(link);
        } else indication.textContent = "Opened the selected output in SILKEN.";
      } catch (error) {
        if (!current()) return;
        if (denied(error) || error?.status === 409)
          retireSavedPage(record, offsets.get(job.id) || [0], "This output is no longer confirmed. Check the run again.");
        else if (error?.name !== "AbortError") indication.textContent = "Could not open this output. Retry this same preview.";
      } finally {if (current()) view.disabled = !canOpen || !onOutput;}
    });
  }

  function fitCoordinates(value) {
    return Array.isArray(value) && value.length === 2 && value.every(Number.isFinite)
      ? value.map(coordinate => coordinate + "°").join(", ") : "";
  }

  function fitQuantity(value) {
    const format = number => String(Number(number.toPrecision(7)));
    if (Number.isFinite(value)) return format(value);
    return Array.isArray(value) && value.length && value.every(Number.isFinite)
      ? "[" + value.map(format).join(", ") + "]" : "";
  }

  function fittedParameters(info, models) {
    if (!Array.isArray(models) || !models.length) return;
    const details = el("details", "", ""), entries = el("ul", "");
    const appendParameters = (list, values, prefix = "") => {
      for (const [name, quantity] of Object.entries(values || {})) {
        const value = fitQuantity(quantity?.value);
        if (!value) continue;
        const uncertainty = fitQuantity(quantity.uncertainty);
        const units = quantity.units && quantity.units !== "none" ? " " + quantity.units : "";
        list.append(el("li", "", prefix + name + ": " + value + (uncertainty ? " ± " + uncertainty : "") + units));
      }
    };
    for (const model of models) {
      const entry = el("li", "", model.name + (model.modelType ? " · " + model.modelType : ""));
      const position = fitCoordinates(model.positionDeg), values = el("ul", "");
      if (position) values.append(el("li", "", "Fitted RA, Dec: " + position));
      appendParameters(values, model.shared);
      for (const image of model.perImage || []) appendParameters(values, image.parameters, image.name + " · ");
      entry.append(values); entries.append(entry);
    }
    details.append(el("summary", "", "Fitted parameters"), entries); info.append(details);
  }

  function renderSlice(record, slice, confirmed) {
    const {job} = record;
    const section = el("div", "slice");
    const heading = el("div", "slice-heading");
    const target = slice.target || {};
    const coordinates = Number.isFinite(target.ra) && Number.isFinite(target.dec) ? " · RA " + target.ra.toFixed(5) + "°, Dec " + target.dec.toFixed(5) + "°" : "";
    heading.append(el("span", "slice-title", (target.id || slice.id) + coordinates), badge(slice.status));
    section.append(heading);
    const stages = el("div", "stages");
    for (const [task, state] of Object.entries(slice.steps || {})) {
      const step = el("div", "step-group");
      step.append(el("span", "", typeof state.label === "string" && state.label ? state.label : task), badge(state.status || "pending"));
      stages.append(step);
    }
    section.append(stages);
    if (slice.error) section.append(el("p", "error-message", slice.error));
    const fitSummaries = Array.isArray(slice.fitSummaries) ? slice.fitSummaries : [];
    for (const fit of fitSummaries) {
      const info = el("div", "job-meta fit-summary");
      info.append(el("strong", "", fit.taskId + " fit"));
      if (typeof fit.fitMessage === "string" && fit.fitMessage) {
        info.append(el("p", "", "Optimizer reported: " + fit.fitMessage));
      } else {
        if (fit.converged === true) info.append(el("p", "", "Fit converged (reported by tool)."));
        if (fit.converged === false) info.append(el("p", "", "Fit did not converge (reported by tool)."));
        if (fit.warning === "convergence_not_guaranteed") info.append(el("p", "", "Fit stopped by immobility. Convergence is not guaranteed."));
        if (typeof fit.converged !== "boolean" && !fit.warning) info.append(el("p", "", "Fit convergence was not reported."));
      }
      const metrics = [];
      if (Number.isFinite(fit.chi2Ndf)) metrics.push("Chi-squared / degrees of freedom: " + Number(fit.chi2Ndf.toPrecision(7)));
      if (Number.isInteger(fit.iterations)) metrics.push("Iterations: " + fit.iterations);
      if (metrics.length) info.append(el("p", "", metrics.join(" · ")));
      const tangent = fitCoordinates(fit.tangentOriginDeg);
      if (tangent) info.append(el("p", "", "Fit tangent point (RA, Dec): " + tangent));
      fittedParameters(info, fit.models);
      section.append(info);
    }
    const options = Array.isArray(slice.outputOptions) ? slice.outputOptions : [];
    if (options.length) {
      const outputs = el("div", "output-list");
      for (const output of options) {
        if (!output || typeof output !== "object") continue;
        const chip = el("div", "output-chip");
        chip.append(icon(output.kind === "table" ? "layout" : "box", doc), el("span", "", output.label || output.outputName));
        const view = btn("View in SILKEN", "eye");
        if (isSavedPage(job, confirmed)) {savedOutput(record, confirmed, slice, output, view, chip); outputs.append(chip); continue;}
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

  function retireSavedPage(record, history, text) {
    pages.delete(record.job.id); offsets.delete(record.job.id);
    record.resultProblem = {history, text};
    renderPage(record.job);
  }

  async function loadPage(job, force = false, nextHistory) {
    const record = cards.get(job.id);
    if (stopped || !record || loading.has(job.id)) return;
    const cached = pages.get(job.id);
    if (!force && cached && Date.now() - cached.fetchedAt < 4000) return;
    loading.add(job.id);
    const owned = generation, history = nextHistory || offsets.get(job.id) || [0], offset = history.at(-1);
    const active = () => !stopped && generation === owned && cards.get(job.id) === record && record.details.open && isActive();
    try {
      const data = await request(base + "/" + encodeURIComponent(job.id) + "?offset=" + offset + "&limit=" + PAGE_SIZE);
      if (!active()) return;
      if ((isSavedPage(job, data) || isSavedPage(record.job, data)) &&
          (!exactSavedPage(job, data, offset) || !exactSavedPage(record.job, data, offset))) {
        retireSavedPage(record, history, "These items did not match the saved run. No outputs are shown.");
        return;
      }
      record.resultProblem = null;
      offsets.set(job.id, history);
      pages.set(job.id, {data, signature: JSON.stringify(data), fetchedAt: Date.now()});
      renderPage(record.job);
    } catch (error) {
      if (active()) {
        if (isSavedPage(record.job, cached?.data)) {
          if (denied(error)) retireSavedPage(record, history, "Access to these items could not be confirmed.");
          else {
            record.resultProblem = {history, text: cached ? "Could not check the items. Showing the last confirmed page." : "Could not check the items."};
            renderPage(record.job);
          }
        } else message(error.message, true);
      }
    } finally {if (generation === owned && cards.get(job.id) === record) loading.delete(job.id);}
  }

  function renderPage(job) {
    const record = cards.get(job.id), slices = views.get(job.id);
    if (!record || !slices) return;
    const page = pages.get(job.id), data = page?.data;
    const history = offsets.get(job.id) || [0];
    const key = JSON.stringify([page?.signature, job.status, history.length, record.resultProblem]);
    if (record.pageKey === key) return;
    record.pageKey = key;
    record.presentation = (record.presentation || 0) + 1;
    slices.replaceChildren();
    const problem = record.resultProblem;
    if (problem) {
      const note = el("p", "inline-status", problem.text);
      note.setAttribute("role", "status");
      const retry = btn("Retry item read", "refresh");
      retry.addEventListener("click", () => {if (record.resultProblem === problem) loadPage(record.job, true, problem.history);});
      slices.append(note, retry);
    }
    if (!data) {if (!problem) slices.append(el("p", "job-meta", "Loading item details…")); return;}
    for (const slice of data.slices || []) slices.append(renderSlice(record, slice, data));
    const actions = el("div", "actions");
    if (history.length > 1) {
      const previous = btn("Previous", null);
      previous.addEventListener("click", () => loadPage(record.job, true, history.slice(0, -1)));
      actions.append(previous);
    }
    const length = data.slices?.length || 0;
    actions.append(el("span", "job-meta", length ? `${data.sliceOffset + 1}–${data.sliceOffset + length} of ${data.totalSlices} items` : `0 of ${data.totalSlices || 0} items`));
    if (Number.isInteger(data.nextOffset)) {
      const next = btn("Next", null);
      next.addEventListener("click", () => loadPage(record.job, true, [...history, data.nextOffset]));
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
    const summary = el("summary"), slices = el("div", "slices");
    const record = {job, details, summary, summaryKey: null, pageKey: null};
    cards.set(job.id, record); views.set(job.id, slices);
    details.dataset.jobId = job.id;
    details.open = open.has(job.id);
    details.addEventListener("toggle", () => {
      if (details.open) {open.add(job.id); loadPage(record.job);}
      else open.delete(job.id);
      onRender?.(root);
    });
    details.append(summary, slices);
    return record;
  }


  function paintSavedReview(record) {
    if (!onReviewSaved) return;
    const origin = savedRevisionFromRun(record.job), key = origin && JSON.stringify(origin);
    if (record.review?.key === key) return;
    record.review?.row.remove(); record.review = null;
    if (!origin) return;
    const id = record.job.id, row = el("div", "actions job-review-actions");
    const control = btn("Review saved revision", "workflow", "ghost");
    const review = {row, key}; record.review = review;
    control.addEventListener("click", () => {
      const owned = generation;
      const current = () => !stopped && generation === owned && isActive() && record.details.open &&
        cards.get(id) === record && record.review === review;
      if (current()) onReviewSaved(id, origin, base, current);
    });
    row.append(control);
    record.details.insertBefore(row, views.get(id));
  }
  function updateJob(record, job) {
    record.job = job;
    const confirmed = pages.get(job.id)?.data;
    if (confirmed && isSavedPage(job, confirmed) && !exactSavedPage(job, confirmed, confirmed.sliceOffset))
      retireSavedPage(record, [0], "The saved run changed. Check its items again.");
    paintSavedReview(record);
    const origin = job.pipelineLibrary;
    const revision = origin && ["private", "candiapl", "community"].includes(origin.collection)
        && /^[a-f0-9]{64}$/.test(origin.contentHash || "") && Number.isSafeInteger(origin.revision) && origin.revision > 0
        ? origin.revision : null;
    const key = JSON.stringify([job.name, job.createdAt, job.counts, job.status, revision]);
    if (record.summaryKey !== key) {
      const info = el("div");
      const meta = el("div", "job-meta", date(job.createdAt));
      info.append(el("div", "job-title", job.name || "Pipeline run"), meta);
      if (revision !== null) {
        const provenance = el("span", "run-revision");
        provenance.append(icon("workflow", doc), el("span", "", "Revision " + revision));
        meta.append(provenance);
      }
      const total = Object.values(job.counts || {}).reduce((sum, value) => sum + Number(value), 0);
      record.summary.replaceChildren(info, el("span", "summary-count job-meta", (job.counts?.completed || 0) + "/" + total + " items complete"), badge(job.status));
      record.summaryKey = key;
    }
    renderPage(job);
  }

  async function update() {
    if (stopped || updating || doc.hidden || !isActive()) return;
    updating = true; refresh.disabled = true;
    const owned = generation;
    try {
      const data = await request(base);
      if (stopped || generation !== owned) return;
      const jobs = Array.isArray(data.jobs) ? data.jobs : [];
      const ids = new Set(jobs.map(job => job.id));
      for (const [id, record] of cards) if (!ids.has(id)) {
        record.details.remove(); cards.delete(id); open.delete(id); pages.delete(id); offsets.delete(id); views.delete(id); loading.delete(id);
      }
      for (const [index, job] of jobs.entries()) {
        const record = cards.get(job.id) || renderJob(job);
        updateJob(record, job);
        if (root.children[index] !== record.details) root.insertBefore(record.details, root.children[index] || null);
      }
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
    reset() {generation++; updating = false; open.clear(); pages.clear(); offsets.clear(); views.clear(); loading.clear(); cards.clear(); root.replaceChildren(); refresh.disabled = false; message("Open Runs to load your pipelines.");},
    destroy() {stopped = true; generation++; clearTimer(interval); refresh.removeEventListener("click", update); doc.removeEventListener("visibilitychange", update);},
  };
}
