import {button, element, icon, fixedPath, requestJson} from "./ui.js";
import {savedRevisionFromRun} from "./pipeline-library.js";

const PAGE_SIZE = 100;
const DONE = new Set(["completed", "partial", "failed", "cancelled"]);
const isSavedPage = (job, data) => job?.pipelineLibrary != null || data?.pipelineLibrary != null;
const opaqueArtifact = /^[a-f0-9]{64}$/;
const portId = /^[A-Za-z][A-Za-z0-9_]{0,63}$/;
const supportedOutput = new Set(["image", "cube", "table"]);
const denied = error => [401, 403, 404, 410].includes(error?.status);
const runStatuses = {
  completed: ["Completed", "check"], running: ["Running", "activity"], queued: ["Queued", "grip"],
  pending: ["Pending", "grip"], failed: ["Failed", "close"], partial: ["Partial", "activity"],
  cancelled: ["Cancelled", "close"],
};

function savedOutputAvailable(job, confirmed, slice, output) {
  return output.available === true && typeof output.taskId === "string" && portId.test(output.taskId) &&
    typeof output.outputName === "string" && portId.test(output.outputName) &&
    typeof output.artifactId === "string" && opaqueArtifact.test(output.artifactId) &&
    supportedOutput.has(output.kind) && slice.steps?.[output.taskId]?.status === "completed" &&
    (!DONE.has(job.status) || confirmed.status === job.status);
}

function stageLabel(slice, task) {
  const label = slice.steps?.[task]?.label;
  return typeof label === "string" && label ? label : task;
}

function fitImageRole(output) {
  if (output.kind !== "image" || typeof output.label !== "string") return null;
  const tagged = /^([A-Za-z0-9][A-Za-z0-9._-]*)_(model|residual)\.fits$/i.exec(output.label);
  const declared = output.outputName === "model" || output.outputName === "residual" ? output.outputName : null;
  // AstroPhot's published names encode the band. Don't infer a pairing from
  // unrelated task outputs, ambiguous filenames, or contradictory port roles.
  if (tagged) {
    const role = tagged[2].toLowerCase();
    return !declared || declared === role ? {stem: tagged[1], role} : null;
  }
  return declared && output.label.toLowerCase() === declared + ".fits" ? {stem: "", role: declared} : null;
}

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
  function badge(value, className = "") {
    const known = Object.hasOwn(runStatuses, value);
    const [label, symbol] = known ? runStatuses[value] : [value || "Pending", "grip"];
    const node = el("span", "badge run-status " + (known ? value : "pending") + (className ? " " + className : ""));
    node.append(icon(symbol, doc), el("span", "", label));
    return node;
  }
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

    const current = () => !stopped && ownerGeneration === generation && isActive() && record.details.open &&
      cards.get(job.id) === record && record.presentation === presentation && exactSavedPage(record.job, confirmed, confirmed.sliceOffset);
    const indication = el("div", "muted output-preview-status");
    indication.setAttribute("role", "status"); chip.append(view, indication);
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
      } finally {if (current()) view.disabled = false;}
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

  function disclosure(record, key, label, className = "", count) {
    const details = el("details", "run-disclosure " + className);
    const summary = el("summary", "run-disclosure-title");
    summary.append(icon("chevron", doc), el("span", "", label));
    if (count !== undefined) summary.append(el("span", "run-disclosure-count", count));
    details.append(summary);
    details.open = record.disclosures.has(key);
    const presentation = record.presentation;
    details.addEventListener("toggle", () => {
      if (record.presentation !== presentation) return;
      if (details.open) record.disclosures.add(key);
      else record.disclosures.delete(key);
    });
    return details;
  }

  function fitField(list, label, value, title = "") {
    const row = el("div", "run-fit-field");
    const displayed = el("dd", "", value);
    if (title) displayed.title = title;
    row.append(el("dt", "", label), displayed);
    list.append(row);
  }

  function fitDetails(record, slice, fit, fullMessage = "", reportedConvergence = "") {
    const tangent = fitCoordinates(fit.tangentOriginDeg);
    const models = Array.isArray(fit.models) ? fit.models : [];
    if (!tangent && !models.length && !fullMessage && !reportedConvergence) return null;
    const details = disclosure(record, JSON.stringify([slice.id, "fit", fit.taskId]), "Fit details", "run-fit-details");
    const body = el("div", "run-fit-detail-body");
    if (fullMessage) body.append(el("p", "run-optimizer-original", "Optimizer reported: " + fullMessage));
    if (reportedConvergence) body.append(el("p", "run-optimizer-original", reportedConvergence));
    if (tangent) {
      const coordinates = el("dl", "run-fit-fields");
      fitField(coordinates, "Tangent point (RA, Dec)", tangent);
      body.append(coordinates);
    }
    const appendParameters = (list, values, prefix = "") => {
      for (const [name, quantity] of Object.entries(values || {})) {
        const value = fitQuantity(quantity?.value);
        if (!value) continue;
        const uncertainty = fitQuantity(quantity.uncertainty);
        const units = quantity.units && quantity.units !== "none" ? " " + quantity.units : "";
        fitField(list, prefix + name, value + (uncertainty ? " ± " + uncertainty : "") + units);
      }
    };
    if (models.length) {
      body.append(el("p", "run-detail-label", "Fitted parameters"));
      for (const model of models) {
        const entry = el("div", "run-fit-model");
        const name = el("p", "run-fit-model-title");
        name.append(el("strong", "", model.name));
        if (model.modelType) name.append(el("span", "", model.modelType));
        const position = fitCoordinates(model.positionDeg), values = el("dl", "run-fit-fields");
        if (position) fitField(values, "Fitted RA, Dec", position);
        appendParameters(values, model.shared);
        for (const image of model.perImage || []) appendParameters(values, image.parameters, image.name + " · ");
        entry.append(name, values);
        body.append(entry);
      }
    }
    details.append(body);
    return details;
  }

  function renderFit(record, slice, fit) {
    const info = el("section", "run-fit-summary");
    const title = el("h4", "run-panel-title"), label = stageLabel(slice, fit.taskId);
    title.append(icon("activity", doc), el("span", "", "AstroPhot fit"));
    if (label && label.toLowerCase() !== "astrophot") title.append(el("span", "run-panel-context", label));
    info.append(title);
    const metricsAndStatus = el("div", "run-fit-main");
    const reported = typeof fit.fitMessage === "string" ? fit.fitMessage : "";
    const exit = fit.fitExitReason;
    const exitText = exit === "optimizer_success" ? "Optimizer reported success. Convergence was not separately reported."
      : exit === "iteration_limit" ? "Optimizer stopped at the iteration limit."
      : exit === "no_parameters" ? "No parameters to optimize." : "";
    const stoppedByImmobility = exit === "immobility" || fit.warning === "convergence_not_guaranteed" ||
      reported === "success by immobility. Could not find step to improve Chi^2. Convergence not guaranteed";
    const explicitConvergence = typeof fit.converged === "boolean"
      ? fit.converged ? "Fit converged (reported by tool)." : "Fit did not converge (reported by tool)."
      : "";
    const verdict = el("p", "run-optimizer" + (stoppedByImmobility || exit === "iteration_limit" || fit.converged === false ? " run-optimizer-caution" : ""));
    const verdictText = stoppedByImmobility ? "Stopped by immobility. Convergence is not guaranteed."
      : explicitConvergence || exitText || (reported ? "Optimizer reported: " + reported : "Fit convergence was not reported.");
    verdict.append(icon("activity", doc), el("span", "", verdictText));
    metricsAndStatus.append(verdict);
    const metrics = el("dl", "run-fit-metrics");
    if (Number.isFinite(fit.chi2Ndf))
      fitField(metrics, "Reduced χ²", fitQuantity(fit.chi2Ndf), "Chi-squared / degrees of freedom: " + fit.chi2Ndf);
    if (Number.isInteger(fit.iterations)) fitField(metrics, "Iterations", fit.iterations);
    if (metrics.children.length) metricsAndStatus.append(metrics);
    info.append(metricsAndStatus);
    const details = fitDetails(record, slice, fit, stoppedByImmobility || explicitConvergence || exitText ? reported : "",
      stoppedByImmobility ? explicitConvergence : "");
    if (details) info.append(details);
    return info;
  }

  function outputLabel(output) {
    return output.label || output.outputName || "Output";
  }

  function renderOutput(record, slice, confirmed, output, primaryRole = "") {
    const {job} = record;
    const saved = isSavedPage(job, confirmed);
    const available = saved ? savedOutputAvailable(job, confirmed, slice, output) : Boolean(output.available);
    const canOpen = available && Boolean(onOutput);
    const item = el("li", "output-chip " + (primaryRole ? "run-fit-output" : "run-output-item"));
    const label = outputLabel(output), stage = stageLabel(slice, output.taskId);
    if (!primaryRole || !canOpen) {
      const about = el("div", "run-output-about");
      about.append(icon(output.kind === "table" ? "layout" : "box", doc));
      const name = el("span", "run-output-label");
      name.append(el("strong", "", label));
      if (stage) name.append(el("span", "run-output-source", stage));
      about.append(name); item.append(about);
    }
    if (!canOpen) {
      const unavailable = el("span", "run-output-unavailable", "Preview unavailable");
      unavailable.title = !onOutput ? "This deployment has no SILKEN viewer gateway."
        : output.reason || "The exact completed output is not available to view.";
      item.append(unavailable);
      return item;
    }
    const view = btn(primaryRole ? "Open " + primaryRole : "Preview", "eye", primaryRole ? "run-fit-preview" : "ghost run-file-preview");
    view.title = label;
    view.setAttribute("aria-label", (primaryRole ? "Open " + primaryRole : "View " + label) +
      (primaryRole ? " (" + label + ")" : "") + " in SILKEN" + (stage ? " from " + stage : ""));
    if (saved) {
      savedOutput(record, confirmed, slice, output, view, item);
      return item;
    }
    view.addEventListener("click", async () => {
      const owned = generation;
      view.disabled = true;
      try {await onOutput({jobId: job.id, sliceId: slice.id, taskId: output.taskId, outputName: output.outputName, ...(output.artifactId ? {artifactId: output.artifactId} : {})});}
      catch (error) {if (!stopped && owned === generation) message(error.message, true);}
      finally {if (!stopped && owned === generation) view.disabled = !output.available;}
    });
    item.append(view);
    return item;
  }

  function renderOutputs(record, slice, confirmed, fitSummaries) {
    const options = Array.isArray(slice.outputOptions) ? slice.outputOptions.filter(output => output && typeof output === "object") : [];
    if (!options.length) return null;
    const knownFits = new Set(fitSummaries.map(fit => fit.taskId));
    const groups = new Map(), promoted = new Set();
    for (const output of options) {
      if (!knownFits.has(output.taskId) || slice.steps?.[output.taskId]?.status !== "completed" || output.available !== true) continue;
      const identity = fitImageRole(output);
      if (!identity) continue;
      const key = JSON.stringify([output.taskId, identity.stem]);
      if (!groups.has(key)) groups.set(key, {taskId: output.taskId, stem: identity.stem, model: [], residual: []});
      groups.get(key)[identity.role].push(output);
    }
    const outputs = el("section", "run-output-panel");
    const pairs = [...groups.values()].filter(group => group.model.length < 2 && group.residual.length < 2);
    if (pairs.length) {
      const title = el("h4", "run-panel-title");
      const hasModel = pairs.some(pair => pair.model.length), hasResidual = pairs.some(pair => pair.residual.length);
      const heading = hasModel && hasResidual ? "Model & residual" : hasModel ? "Model output" : "Residual output";
      title.append(icon("output", doc), el("span", "", heading));
      if (onOutput) title.append(el("span", "run-output-destination", "SILKEN previews"));
      outputs.append(title);
      for (const pair of pairs) {
        const group = el("div", "run-fit-output-group");
        const context = [pairs.length > 1 ? stageLabel(slice, pair.taskId) : "", pair.stem].filter(Boolean).join(" · ");
        if (context) group.append(el("p", "run-fit-output-label", context));
        const actions = el("ul", "run-fit-output-actions");
        for (const role of ["model", "residual"]) {
          if (!pair[role].length) continue;
          const output = pair[role][0];
          promoted.add(output);
          actions.append(renderOutput(record, slice, confirmed, output, role));
        }
        group.append(actions);
        outputs.append(group);
      }
    }
    const other = options.filter(output => !promoted.has(output));
    // Keep ordinary run results one click away. With paired fit outputs, only
    // the fit previews are promoted; inputs and metadata stay discoverable.
    const plain = !pairs.length ? other.filter(output => output.available === true) : [];
    if (plain.length) {
      const title = el("h4", "run-panel-title"), files = el("ul", "run-output-rows");
      title.append(icon("output", doc), el("span", "", "Outputs"));
      for (const output of plain) files.append(renderOutput(record, slice, confirmed, output));
      outputs.append(title, files);
    }
    const secondary = other.filter(output => !plain.includes(output));
    if (secondary.length) {
      const details = disclosure(record, JSON.stringify([slice.id, "files"]), "Files & metadata", "run-secondary-files", secondary.length);
      const files = el("ul", "run-output-rows");
      for (const output of secondary) files.append(renderOutput(record, slice, confirmed, output));
      details.append(files);
      outputs.append(details);
    }
    return outputs;
  }

  function renderSlice(record, slice, confirmed) {
    const section = el("section", "slice");
    const heading = el("div", "slice-heading");
    const target = slice.target || {};
    const info = el("div", "run-target-name"), title = el("h3", "slice-title", target.id || slice.id);
    info.append(icon("globe", doc), title);
    if (Number.isFinite(target.ra) && Number.isFinite(target.dec)) {
      const coordinates = el("span", "run-coordinates", "RA " + target.ra.toFixed(5) + "°, Dec " + target.dec.toFixed(5) + "°");
      coordinates.title = "RA " + target.ra + "°, Dec " + target.dec + "°";
      info.append(coordinates);
    }
    heading.append(info, badge(slice.status));
    section.append(heading);
    const stages = el("ul", "stages");
    stages.setAttribute("aria-label", "Stage status");
    for (const [task, state] of Object.entries(slice.steps || {})) {
      const step = el("li", "step-group"), status = state?.status;
      const stateBadge = badge(status, "run-stage-state");
      if (status === "completed") stateBadge.querySelector("span")?.classList.add("sr-only");
      step.append(stateBadge, el("span", "run-stage-name", stageLabel(slice, task)));
      stages.append(step);
    }
    if (stages.children.length) section.append(stages);
    if (slice.error) section.append(el("p", "error-message", slice.error));
    const fitSummaries = Array.isArray(slice.fitSummaries) ? slice.fitSummaries.filter(fit => fit && typeof fit.taskId === "string") : [];
    const outputs = renderOutputs(record, slice, confirmed, fitSummaries);
    if (fitSummaries.length || outputs) {
      const results = el("div", "run-results" + (fitSummaries.length && outputs ? " run-results-split" : ""));
      if (fitSummaries.length) {
        const fits = el("div", "run-fit-stack");
        for (const fit of fitSummaries) fits.append(renderFit(record, slice, fit));
        results.append(fits);
      }
      if (outputs) results.append(outputs);
      section.append(results);
    }
    if (!outputs && slice.artifacts?.length)
      section.append(el("p", "job-meta", slice.artifacts.length + " result artifacts available"));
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
    const actions = el("div", "actions run-page-actions");
    if (history.length > 1) {
      const previous = btn("Previous", "arrow-right", "run-page-previous");
      previous.addEventListener("click", () => loadPage(record.job, true, history.slice(0, -1)));
      actions.append(previous);
    }
    const length = data.slices?.length || 0;
    actions.append(el("span", "job-meta", length ? `${data.sliceOffset + 1}–${data.sliceOffset + length} of ${data.totalSlices} items` : `0 of ${data.totalSlices || 0} items`));
    if (Number.isInteger(data.nextOffset)) {
      const next = btn("Next", "arrow-right");
      next.addEventListener("click", () => loadPage(record.job, true, [...history, data.nextOffset]));
      actions.append(next);
    }
    if (history.length > 1 || Number.isInteger(data.nextOffset) || length !== 1) slices.append(actions);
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
    const summary = el("summary", "run-job-summary"), slices = el("div", "slices");
    const record = {job, details, summary, summaryKey: null, pageKey: null, disclosures: new Set()};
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
    record.details.classList.toggle("has-saved-review", Boolean(origin));
    if (!origin) return;
    const id = record.job.id, row = el("div", "job-review-actions");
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
    const revision = savedRevisionFromRun(job)?.revision ?? null;
    const key = JSON.stringify([job.name, job.createdAt, job.counts, job.status, revision]);
    if (record.summaryKey !== key) {
      const info = el("div", "run-job-info");
      const meta = el("div", "job-meta");
      const timestamp = date(job.createdAt);
      if (timestamp) meta.append(el("span", "", timestamp));
      info.append(el("h3", "job-title", job.name || "Pipeline run"), meta);
      if (revision !== null) {
        const provenance = el("span", "run-revision");
        provenance.append(icon("workflow", doc), el("span", "", "Revision " + revision));
        meta.append(provenance);
      }
      const total = Object.values(job.counts || {}).reduce((sum, value) => sum + Number(value), 0);
      const state = el("div", "run-job-state");
      if (total > 1) state.append(el("span", "summary-count", (job.counts?.completed || 0) + "/" + total + " items complete"));
      state.append(badge(job.status));
      const caret = icon("chevron", doc); caret.classList.add("run-job-caret");
      record.summary.replaceChildren(info, state, caret);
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
