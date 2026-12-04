"use strict";
(() => {
  const root = document.getElementById("job-list");
  const status = document.getElementById("status");
  const refresh = document.getElementById("refresh");
  const base = document.body.dataset.jobsPath;
  if (!base) {
    status.textContent = "An authenticated browser gateway is needed to view private runs. Configure its same-origin jobs route in this deployment.";
    refresh.hidden = true;
    return;
  }
  let updating = false;
  const open = new Set();
  const pages = new Map();
  const offsets = new Map();
  const views = new Map();
  const loading = new Set();
  const node = (tag, className, text) => {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = String(text);
    return element;
  };
  const badge = (value) => node("span", "badge " + (["completed", "running", "queued", "pending", "failed", "partial", "cancelled"].includes(value) ? value : "pending"), value || "pending");
  const date = (value) => {
    const parsed = new Date(typeof value === "number" ? value * 1000 : value);
    return Number.isNaN(parsed.valueOf()) ? "" : parsed.toLocaleString();
  };
  async function request(url, method = "GET") {
    const response = await fetch(url, {method, credentials: "same-origin", headers: {Accept: "application/json", "Content-Type": "application/json"}, cache: "no-store"});
    if (!response.ok) throw new Error(response.status === 401 ? "Sign in through the connected gateway to view your pipeline runs." : response.status === 503 ? "The pipeline service is being connected. Please try again shortly." : "Unable to update pipeline runs. Try Refresh.");
    return response.json();
  }
  function renderSlice(slice) {
    const section = node("div", "slice");
    const heading = node("div", "slice-heading");
    const target = slice.target || {};
    const coordinates = Number.isFinite(target.ra) && Number.isFinite(target.dec) ? " · RA " + target.ra.toFixed(5) + "°, Dec " + target.dec.toFixed(5) + "°" : "";
    heading.append(node("span", "slice-title", (target.id || slice.id) + coordinates), badge(slice.status));
    section.append(heading);
    const stages = node("div", "stages");
    for (const [task, state] of Object.entries(slice.steps || {})) {
      stages.append(node("span", "", task), badge(state.status || "pending"));
    }
    section.append(stages);
    if (slice.error) section.append(node("p", "error-message", slice.error));
    if (slice.artifacts?.length) section.append(node("p", "job-meta", slice.artifacts.length + " result artifacts available"));
    return section;
  }
  async function loadPage(job, force = false) {
    if (loading.has(job.id)) return;
    const cached = pages.get(job.id);
    if (!force && cached && Date.now() - cached.fetchedAt < 4000) return;
    loading.add(job.id);
    const history = offsets.get(job.id) || [0];
    offsets.set(job.id, history);
    try {
      const data = await request(base + "/" + encodeURIComponent(job.id) + "?offset=" + history[history.length - 1] + "&limit=100");
      pages.set(job.id, {data, fetchedAt: Date.now()});
      renderPage(job);
    } catch (error) {status.textContent = error.message; status.className = "error";}
    finally {loading.delete(job.id);}
  }
  function renderPage(job) {
    const slices = views.get(job.id);
    if (!slices) return;
    const data = pages.get(job.id)?.data;
    slices.replaceChildren();
    if (!data) {slices.append(node("p", "job-meta", "Loading slice details…")); return;}
    for (const slice of data.slices || []) slices.append(renderSlice(slice));
    const actions = node("div", "actions");
    const history = offsets.get(job.id) || [0];
    if (history.length > 1) {
      const previous = node("button", "secondary", "Previous slices");
      previous.addEventListener("click", () => {history.pop(); offsets.set(job.id, history); loadPage(job, true);});
      actions.append(previous);
    }
    actions.append(node("span", "job-meta", "Showing " + (data.sliceOffset + 1) + "–" + (data.sliceOffset + (data.slices?.length || 0)) + " of " + data.totalSlices));
    if (Number.isInteger(data.nextOffset)) {
      const next = node("button", "secondary", "Next slices");
      next.addEventListener("click", () => {history.push(data.nextOffset); offsets.set(job.id, history); loadPage(job, true);});
      actions.append(next);
    }
    slices.append(actions);
    if (job.status !== "completed") {
      const controls = node("div", "actions");
      const cancel = node("button", "danger", ["running", "queued"].includes(job.status) ? "Cancel remaining slices" : "Retry remote cleanup");
      cancel.type = "button";
      cancel.addEventListener("click", async () => {
        cancel.disabled = true;
        try {await request(base + "/" + encodeURIComponent(job.id), "DELETE"); await update();}
        catch (error) {status.textContent = error.message; status.className = "error";}
        finally {cancel.disabled = false;}
      });
      controls.append(cancel);
      slices.append(controls);
    }
  }
  function renderJob(job) {
    const details = node("details", "job");
    details.open = open.has(job.id);
    details.addEventListener("toggle", () => {
      if (details.open) {open.add(job.id); loadPage(job);}
      else open.delete(job.id);
    });
    const summary = node("summary");
    const info = node("div");
    info.append(node("div", "job-title", job.name || "Pipeline run"), node("div", "job-meta", date(job.createdAt)));
    const total = Object.values(job.counts || {}).reduce((sum, value) => sum + Number(value), 0);
    summary.append(info, node("span", "summary-count job-meta", (job.counts?.completed || 0) + "/" + total + " slices complete"), badge(job.status));
    details.append(summary);
    const slices = node("div", "slices");
    views.set(job.id, slices);
    details.append(slices);
    renderPage(job);
    return details;
  }
  async function update() {
    if (updating || document.hidden) return;
    updating = true;
    refresh.disabled = true;
    try {
      const data = await request(base);
      const jobs = Array.isArray(data.jobs) ? data.jobs : [];
      root.replaceChildren(...jobs.map(renderJob));
      await Promise.allSettled(jobs.filter(job => open.has(job.id)).map(job => loadPage(job)));
      status.textContent = jobs.length ? "Updated " + new Date().toLocaleTimeString() + " · " + jobs.length + " runs" : "No pipeline runs yet. Submit a declared graph through a connected client.";
      status.className = "";
    } catch (error) {status.textContent = error.message; status.className = "error";}
    finally {updating = false; refresh.disabled = false;}
  }
  refresh.addEventListener("click", update);
  document.addEventListener("visibilitychange", update);
  update();
  setInterval(update, 5000);
})();
