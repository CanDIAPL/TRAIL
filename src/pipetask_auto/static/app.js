"use strict";
(() => {
  const root = document.getElementById("job-list");
  const status = document.getElementById("status");
  const refresh = document.getElementById("refresh");
  const base = "/api/pipeline-builder/jobs";
  let updating = false;
  const open = new Set();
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
    if (!response.ok) throw new Error(response.status === 401 ? "Sign in to MMP to view your pipeline runs." : response.status === 503 ? "The pipeline service is being connected. Please try again shortly." : "Unable to update pipeline runs. Try Refresh.");
    return response.json();
  }
  function renderSlice(slice) {
    const section = node("div", "slice");
    const heading = node("div", "slice-heading");
    const target = slice.target || {};
    heading.append(node("span", "slice-title", (target.id || slice.id) + " · RA " + Number(target.ra).toFixed(5) + "°, Dec " + Number(target.dec).toFixed(5) + "°"), badge(slice.status));
    section.append(heading);
    const stages = node("div", "stages");
    stages.append(node("span", "", "Cutout"), badge(slice.steps?.cutout?.status || "pending"), node("span", "", "→"), node("span", "", "AstroPhot"), badge(slice.steps?.astrophot?.status || "pending"));
    section.append(stages);
    if (slice.error) section.append(node("p", "error-message", slice.error));
    if (slice.artifacts?.length) section.append(node("p", "job-meta", slice.artifacts.length + " results available in SILKEN Jobs and viewers"));
    return section;
  }
  function renderJob(job) {
    const details = node("details", "job");
    details.open = open.has(job.id);
    details.addEventListener("toggle", () => details.open ? open.add(job.id) : open.delete(job.id));
    const summary = node("summary");
    const info = node("div");
    info.append(node("div", "job-title", job.name || "AstroPhot"), node("div", "job-meta", date(job.createdAt)));
    const total = Object.values(job.counts || {}).reduce((sum, value) => sum + Number(value), 0);
    summary.append(info, node("span", "summary-count job-meta", (job.counts?.completed || 0) + "/" + total + " slices complete"), badge(job.status));
    details.append(summary);
    const slices = node("div", "slices");
    for (const slice of job.slices || []) slices.append(renderSlice(slice));
    if (["running", "queued"].includes(job.status)) {
      const actions = node("div", "actions");
      const cancel = node("button", "danger", "Cancel remaining slices");
      cancel.type = "button";
      cancel.addEventListener("click", async () => {
        cancel.disabled = true;
        try {await request(base + "/" + encodeURIComponent(job.id), "DELETE"); await update();}
        catch (error) {status.textContent = error.message; status.className = "error";}
        finally {cancel.disabled = false;}
      });
      actions.append(cancel);
      slices.append(actions);
    }
    details.append(slices);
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
      status.textContent = jobs.length ? "Updated " + new Date().toLocaleTimeString() + " · " + jobs.length + " runs" : "No pipeline runs yet. Open SILKEN, choose AstroPhot, and select a sky region or table rows.";
      status.className = "";
    } catch (error) {status.textContent = error.message; status.className = "error";}
    finally {updating = false; refresh.disabled = false;}
  }
  refresh.addEventListener("click", update);
  document.addEventListener("visibilitychange", update);
  update();
  setInterval(update, 5000);
})();
