import {button, element, icon, pipelineSizeLabel} from "./ui.js";
import {sameData} from "./scientific-contracts.js";
const safeId = value => typeof value === "string" && /^[a-zA-Z0-9_-]{8,128}$/.test(value);

const savedUUID = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/;
export function savedRevisionFromRun(job, expectedJob = job?.id) {
  const source = job?.pipelineLibrary;
  if (typeof expectedJob !== "string" || !savedUUID.test(expectedJob) || job?.id !== expectedJob
      || typeof source?.id !== "string" || !savedUUID.test(source.id)
      || !Number.isSafeInteger(source.revision) || source.revision < 1 || source.revision > 2_147_483_647
      || typeof source.contentHash !== "string" || !/^[a-f0-9]{64}$/.test(source.contentHash)
      || !["private", "candiapl", "community"].includes(source.collection)) return null;
  const {id, revision, contentHash, collection} = source;
  return {id, revision, contentHash, collection};
}

/** A run may change only the inputs declared by its immutable saved revision. */
export function matchingLibraryOrigin(record, pipeline, slices) {
  if (!record?.document || !safeId(record.id) || !Number.isSafeInteger(record.revision) || record.revision < 1 || !/^[a-f0-9]{64}$/.test(record.contentHash || "") || !["private", "candiapl", "community"].includes(record.collection) || !sameData(record.document.pipeline, pipeline) || !Array.isArray(slices) || !slices.length) return null;
  const copy = value => JSON.parse(JSON.stringify(value)), object = value => value && typeof value === "object" && !Array.isArray(value);
  const remove = (value, path) => {let parent = value; for (const key of path.slice(0, -1)) {if (!object(parent) || !Object.hasOwn(parent, key)) return; parent = parent[key];} if (object(parent)) delete parent[path.at(-1)];};
  const compact = value => Object.fromEntries(Object.entries(value).filter(([, child]) => !(object(child) && !Object.keys(child).length)));
  for (const slice of slices) {
    const expected = copy(record.document.configuration || {parameters: {}, inputs: {}}), actual = copy({parameters: slice.parameters || {}, inputs: slice.inputs || {}});
    expected.parameters ||= {}; expected.inputs ||= {};
    for (const descriptor of record.inputs || []) {
      const binding = descriptor.binding; let path;
      if (binding?.kind === "source") path = ["parameters", binding.taskId, "sourceId"];
      else if (binding?.kind === "external") path = ["inputs", binding.taskId, binding.input];
      else if (binding?.kind === "configuration" && Array.isArray(binding.parameterPath)) path = ["parameters", binding.taskId, ...binding.parameterPath];
      else return null;
      remove(actual, path); remove(expected, path);
    }
    if (!sameData({parameters: compact(actual.parameters), inputs: compact(actual.inputs)}, {parameters: compact(expected.parameters), inputs: compact(expected.inputs)})) return null;
  }
  return {id: record.id, revision: record.revision, contentHash: record.contentHash, collection: record.collection};
}

/** The service owns access, revisions and curation. The browser only edits copies. */
export function createPipelineLibrary({document: doc = document, apiPath, request, getDocument, onOpen, onStatus = () => {}, onActiveChange = () => {}, isAuthenticated = () => true}) {
  const el = (tag, cls, text) => element(tag, cls, text, doc), btn = (text, name, cls) => button(text, name, cls, doc);
  let active = null, pendingFork = null, publicationDraft = null, collection = "mine", epoch = 0, busy = false, capabilities = {}, nextOffset = null, listingRequest = 0, listed = 0;
  function setActive(next) {active = next; onActiveChange();}
  const dialog = el("dialog", "pipeline-library-dialog"), heading = el("div", "dialog-heading"), title = el("h2", "", "Pipelines"), close = btn("", "close", "icon-button"); title.id = "pipeline-library-heading"; dialog.setAttribute("aria-labelledby", title.id); close.setAttribute("aria-label", "Close pipelines"); close.addEventListener("click", () => dialog.close()); heading.append(title, close);
  const tabs = el("div", "library-tabs"), status = el("p", "inline-status"), list = el("div", "pipeline-library-list"); status.setAttribute("role", "status");
  for (const [id, label, symbol] of [["mine", "My pipelines", "lock"], ["candiapl", "CanDIAPL", "check"], ["community", "Community", "globe"]]) {const control = btn(label, symbol); control.dataset.collection = id; control.addEventListener("click", () => {collection = id; refresh();}); tabs.append(control);}
  const more = btn("Load more", "chevron", "ghost"); more.hidden = true; more.addEventListener("click", () => {if (nextOffset !== null) refresh(nextOffset);});
  dialog.append(heading, tabs, status, list, more); doc.body.append(dialog);
  const publication = el("dialog", "pipeline-publish-dialog"), publishHeading = el("div", "dialog-heading"), publishTitle = el("h2", "", "Publish pipeline"), publishClose = btn("", "close", "icon-button"); publishTitle.id = "pipeline-publish-heading"; publication.setAttribute("aria-labelledby", publishTitle.id); publishClose.setAttribute("aria-label", "Close publication preview"); publishClose.addEventListener("click", () => publication.close()); publishHeading.append(publishTitle, publishClose);
  const preview = el("div", "pipeline-publication-preview"), publishStatus = el("p", "inline-status"), publishActions = el("div", "form-actions"), publishButton = btn("Publish", "globe", "primary"), destination = el("select"); destination.setAttribute("aria-label", "Public pipeline collection"); publishActions.append(destination, publishButton); publication.append(publishHeading, preview, publishStatus, publishActions); doc.body.append(publication);
  const nameLabel = el("label", "", "Pipeline name"), name = el("input"), descriptionLabel = el("label", "", "Description · optional"), description = el("input");
  name.maxLength = 120; name.setAttribute("aria-label", "Published pipeline name"); description.maxLength = 2048; description.setAttribute("aria-label", "Published pipeline description"); nameLabel.append(name); descriptionLabel.append(description);
  const record = result => result.pipeline || result;
  function validRecord(value) {if (!safeId(value?.id) || !Number.isSafeInteger(value.revision) || value.revision < 1) throw new Error("The pipeline service returned an invalid revision."); return value;}
  function checkSession() {if (!isAuthenticated()) throw new Error("Sign in through CanDIAPL to save pipelines.");}
  async function refresh(offset = 0) {
    checkSession(); const started = epoch, requestId = ++listingRequest, scope = collection; status.textContent = "Loading pipelines…"; more.disabled = true; if (!offset) {list.replaceChildren(); listed = 0; more.hidden = true;}
    for (const tab of tabs.children) tab.setAttribute("aria-pressed", String(tab.dataset.collection === collection));
    try {
      const result = await request(`${apiPath}/pipelines?collection=${scope}&offset=${offset}&limit=50`); if (started !== epoch || requestId !== listingRequest || collection !== scope) return; capabilities = result.capabilities || {};
      const items = Array.isArray(result.pipelines) ? result.pipelines : [];
      listed += items.length; nextOffset = Number.isSafeInteger(result.nextOffset) && result.nextOffset > offset && result.nextOffset <= 100000 ? result.nextOffset : null; more.hidden = nextOffset === null; more.disabled = false;
      status.textContent = listed ? `${listed} ${listed === 1 ? "pipeline" : "pipelines"}` : scope === "mine" ? "Save a build to keep it privately in your account." : "No published pipelines yet.";
      for (const item of items) {
        validRecord(item); const card = el("article", "pipeline-library-card"), info = el("div"), badge = el("span", `pipeline-badge ${collection}`, collection === "mine" ? "Private" : collection === "candiapl" ? "CanDIAPL" : "Community");
        const row = el("div", "pipeline-card-heading"); row.append(icon(collection === "mine" ? "lock" : collection === "candiapl" ? "check" : "globe", doc), el("h3", "", item.name), badge); info.append(row);
        if (item.description) info.append(el("p", "muted", item.description));
        info.append(el("small", "muted", `${item.authorLabel || (collection === "candiapl" ? "CanDIAPL" : "")}${item.authorLabel ? " · " : ""}Revision ${item.revision} · ${(item.inputs || []).length} data ${(item.inputs || []).length === 1 ? "input" : "inputs"}`));
        const actions = el("div", "library-card-actions"), open = btn("Open", "workflow"); open.addEventListener("click", async () => {
          const started = ++epoch, listedAt = ++listingRequest;
          const stillChoosing = () => started === epoch && collection === scope && dialog.open;
          const current = () => stillChoosing() && listingRequest === listedAt;
          busy = false; publicationDraft = null; open.disabled = true;
          try {
            // Keep the owner-bound private head read: a historical read may
            // intentionally return a deleted revision when reviewing a job.
            const path = apiPath + "/pipelines/" + (scope === "mine" ? item.id : "public/" + item.id + "/revisions/" + item.revision);
            const loaded = validRecord(record(await request(path)));
            if (!current()) return;
            if (loaded.id !== item.id || (item.collection && loaded.collection !== item.collection) || (scope === "mine" && loaded.owned === false))
              throw Error("The pipeline service returned a different pipeline.");
            if (loaded.revision !== item.revision || (item.contentHash && loaded.contentHash !== item.contentHash)) {
              if (scope !== "mine") throw Error("The template no longer matches the listed revision.");
              const refreshAt = listingRequest + 1;
              if (await refresh() && stillChoosing() && listingRequest === refreshAt)
                status.textContent = "This pipeline changed since the list was loaded. Review and open the refreshed revision.";
              return;
            }
            onOpen(loaded.document); pendingFork = null; setActive({...loaded, openedPublic: scope !== "mine"}); dialog.close();
            onStatus(scope === "mine" ? "Private pipeline opened." : "Public template opened. Saving creates your own private copy.");
          } catch (error) {if (current()) status.textContent = error.message;}
          finally {open.disabled = false;}
        }); actions.append(open);
        if (collection === "mine") {
          if (item.publication) {
            const unpublish = btn("Unpublish", "globe", "ghost");
            unpublish.addEventListener("click", async () => {
              if (unpublish.disabled) return;
              const started = epoch;
              unpublish.disabled = true;
              unpublish.setAttribute("aria-busy", "true");
              try {
                const result = validRecord(record(await request(`${apiPath}/pipelines/${item.id}/unpublish`, {method: "POST", body: {expectedRevision: item.revision}})));
                if (started !== epoch) return;
                if (result.id !== item.id || result.revision !== item.revision + 1) throw new Error("The pipeline service returned an invalid revision.");
                if (active?.id === item.id) setActive({...result, openedPublic: false});
                await refresh();
                if (started === epoch) onStatus("Removed from the public pipeline list. Existing runs retain their revision.");
              } catch (error) {
                if (started === epoch) status.textContent = error.message;
              } finally {
                unpublish.disabled = false;
                unpublish.removeAttribute("aria-busy");
              }
            });
            actions.append(unpublish);
          }
          const remove = btn("", "trash", "icon-button ghost"); remove.setAttribute("aria-label", `Delete private pipeline ${item.name}`); remove.addEventListener("click", () => {
          if (remove.dataset.confirmed !== "yes") {remove.dataset.confirmed = "yes"; remove.replaceChildren(icon("trash", doc), el("span", "", "Confirm delete")); return;}
          const started = epoch; request(`${apiPath}/pipelines/${item.id}`, {method: "DELETE", body: {expectedRevision: item.revision}}).then(() => {if (started !== epoch) return; if (active?.id === item.id) setActive(null); refresh();}).catch(error => {if (started === epoch) status.textContent = error.message;});
        }); actions.append(remove);}
        card.append(info, actions); list.append(card);
      }
      return true;
    } catch (error) {if (started === epoch && requestId === listingRequest) {status.textContent = error.message; more.disabled = false;}}
  }
  async function save() {
    checkSession(); if (busy) return null; const started = epoch, document = getDocument(); busy = true;
    onStatus("Saving private pipeline…");
    try {
      let response;
      if (active?.openedPublic) {
        const path = `${apiPath}/pipelines/public/${active.id}/revisions/${active.revision}/fork`;
        const snapshot = JSON.parse(JSON.stringify(document));
        const attempt = pendingFork ??= {path, body: {document: snapshot, saveAttemptId: crypto.randomUUID()}};
        let fork;
        try {fork = validRecord(record(await request(attempt.path, {method: "POST", body: attempt.body})));}
        catch (error) {
          if (started === epoch && [400, 401, 403, 404, 413, 422].includes(error.status)) pendingFork = null;
          throw error;
        }
        if (started !== epoch) return null;
        pendingFork = null;
        setActive({...fork, openedPublic: false});
        if (sameData(attempt.body.document, snapshot)) response = fork;
        else {
          // Acknowledge the original save before writing edits made since then.
          response = await request(`${apiPath}/pipelines/${fork.id}`, {method: "PUT", body: {name: fork.name || document.pipeline.id, description: fork.description || "", document: snapshot, expectedRevision: fork.revision}});
        }
      } else {
        const body = {name: active?.name || document.pipeline.id, description: active?.description || document.pipeline.description || "", document, ...(active ? {expectedRevision: active.revision} : {})};
        response = await request(active ? `${apiPath}/pipelines/${active.id}` : `${apiPath}/pipelines`, {method: active ? "PUT" : "POST", body});
      }
      const saved = validRecord(record(response));
      if (started !== epoch) return null; setActive({...saved, openedPublic: false}); onStatus(`Saved privately · revision ${saved.revision}`); return saved;
    } catch (error) {if (started === epoch) onStatus(error.message, true); throw error;} finally {if (started === epoch) busy = false;}
  }
  async function publish() {
    const saved = await save(); if (!saved) return; const started = epoch;
    const result = await request(`${apiPath}/pipelines/${saved.id}/export`, {method: "POST", body: {expectedRevision: saved.revision}}); if (started !== epoch) return;
    const listing = await request(`${apiPath}/pipelines?collection=mine`); if (started !== epoch) return; capabilities = listing.capabilities || capabilities;
    publicationDraft = saved; name.value = saved.name; description.value = saved.description || "";
    preview.replaceChildren(nameLabel, descriptionLabel, el("p", "", "Everyone can open and fork this template. They attach their own data before running it."));
    const sanitized = result.document || result.pipeline?.document;
    if (sanitized) preview.append(el("p", "muted", pipelineSizeLabel(sanitized.pipeline)));
    const warnings = result.reviewWarnings || []; if (warnings.length) {const items = el("ul", "issue-list"); for (const warning of warnings) items.append(el("li", "", typeof warning === "string" ? warning : warning.message)); preview.append(items);}
    preview.append(el("p", "muted", "Private source bindings, sample data and credentials are excluded."));
    destination.replaceChildren(); for (const [value, label] of [["community", "Community"], ...(capabilities.canPublishCanDIAPL ? [["candiapl", "CanDIAPL curated"]] : [])]) {const option = el("option", "", label); option.value = value; destination.append(option);} publishStatus.textContent = ""; publishButton.disabled = false; publication.showModal();
  }
  publishButton.addEventListener("click", async () => {
    if (!active || active.openedPublic || !publicationDraft || publishButton.disabled) return; const started = epoch; publishButton.disabled = true; publishStatus.textContent = "Publishing reviewed template…";
    try {
      if (active.id !== publicationDraft.id || active.revision !== publicationDraft.revision) throw new Error("The saved build changed. Reopen its publication preview.");
      const title = name.value.trim(), summary = description.value.trim(); if (!title) throw new Error("Give this pipeline a name.");
      if (title !== publicationDraft.name || summary !== (publicationDraft.description || "")) {
        const saved = validRecord(record(await request(`${apiPath}/pipelines/${active.id}`, {method: "PUT", body: {name: title, description: summary, expectedRevision: active.revision, document: publicationDraft.document, ...(publicationDraft.inputs ? {inputs: publicationDraft.inputs} : {})}})));
        if (started !== epoch) return; setActive({...saved, openedPublic: false}); publicationDraft = saved;
      }
      const response = await request(`${apiPath}/pipelines/${active.id}/publish`, {method: "POST", body: {expectedRevision: active.revision, collection: destination.value}}); const result = record(response); if (started !== epoch) return; active.revision = response.privateRevision || result.privateRevision || result.revision; active.publication = {id: result.id, revision: result.revision, collection: destination.value, contentHash: result.contentHash}; onActiveChange(); publication.close(); onStatus(`Published to ${destination.value === "candiapl" ? "CanDIAPL" : "Community"} · revision ${result.revision}`);
    }
    catch (error) {if (started === epoch) publishStatus.textContent = error.message;} finally {if (started === epoch) publishButton.disabled = false;}
  });

  // Runs review deliberately uses a separate read-only modal: the ordinary
  // Library still opens its current head, and never supplies a fallback here.
  const historical = el("dialog", "pipeline-library-dialog historical-run-revision-dialog");
  const historyHeading = el("div", "dialog-heading"), historyTitle = el("h2", "", "Saved run revision");
  const historyClose = btn("", "close", "icon-button"), historySummary = el("p", "muted");
  const historyStatus = el("p", "inline-status"), historyActions = el("div", "form-actions");
  const historyOpen = btn("Open exact revision", "workflow", "primary");
  const historyRetry = btn("Retry revision lookup", "refresh", "ghost");
  historyTitle.id = "historical-run-revision-heading";
  historyStatus.id = "historical-run-revision-status";
  historical.setAttribute("aria-labelledby", historyTitle.id);
  historyClose.setAttribute("aria-label", "Close saved run review");
  historyStatus.setAttribute("role", "status");
  historyHeading.append(historyTitle, historyClose); historyActions.append(historyRetry, historyOpen);
  historical.append(historyHeading, historySummary, historyStatus, historyActions); doc.body.append(historical);
  let historicIntent = null;
  function closeHistorical() {
    historicIntent = null;
    if (historical.open) historical.close();
  }
  historyClose.addEventListener("click", closeHistorical);
  historical.addEventListener("close", () => { if (!historical.open) historicIntent = null; });
  function historicalIsMounted(intent) {
    return historicIntent === intent && historical.open && intent.epoch === epoch && isAuthenticated();
  }
  function historicalStillOwned(intent) {
    if (!historicalIsMounted(intent)) return false;
    if (intent.runCurrent()) return true;
    historyOpen.disabled = true; historyRetry.hidden = true;
    historyStatus.textContent = "This run or account changed. Close this review and choose the run again.";
    return false;
  }
  async function loadHistorical(intent) {
    if (!intent || intent.reading || !historicalStillOwned(intent)) return;
    intent.reading = true; intent.verified = null; historyOpen.disabled = true; historyRetry.hidden = true;
    historyStatus.textContent = "Checking this run's exact saved revision.";
    try {
      const job = await request(intent.jobsBase + "/" + intent.jobId + "?offset=0&limit=1", {method: "GET"});
      if (!historicalStillOwned(intent)) return;
      if (!sameData(savedRevisionFromRun(job, intent.jobId), intent.origin) ||
          job.sliceOffset !== 0 || !Array.isArray(job.slices) || job.slices.length > 1 ||
          typeof job.pipeline !== "string" || !job.pipeline) {
        historyStatus.textContent = "The owned job no longer matches this saved revision."; return;
      }
      const {id, revision, collection} = intent.origin;
      const privateRead = collection === "private";
      const reply = await request(apiPath + "/pipelines/" + (privateRead ? "" : "public/") + id + "/revisions/" + revision, {method: "GET"});
      if (!historicalStillOwned(intent)) return;
      const loaded = reply?.pipeline;
      if (!sameData(savedRevisionFromRun({id: intent.jobId, pipelineLibrary: loaded}, intent.jobId), intent.origin)
          || (privateRead && loaded.owned !== true) || loaded.document?.pipeline?.id !== job.pipeline) {
        historyStatus.textContent = "The returned saved revision did not match this run."; return;
      }
      intent.verified = loaded;
      historyStatus.textContent = "Opening replaces the current canvas. Prior run overrides will not be applied.";
      historyOpen.disabled = false;
    } catch (error) {
      if (!historicalStillOwned(intent)) return;
      if ([401, 403, 404, 410].includes(error?.status))
        historyStatus.textContent = "This exact saved revision is not accessible to the current account.";
      else {
        historyStatus.textContent = "Could not check this exact revision. Retry the same lookup.";
        historyRetry.hidden = false;
      }
    } finally { intent.reading = false; }
  }
  historyRetry.addEventListener("click", () => loadHistorical(historicIntent));
  historyOpen.addEventListener("click", () => {
    const intent = historicIntent;
    if (!intent?.verified || historyOpen.disabled || !historicalStillOwned(intent)) return;
    if (!sameData(getDocument(), intent.canvas)) {
      historyStatus.textContent = "The canvas changed while reviewing. Close this review and choose the run again.";
      historyOpen.disabled = true; return;
    }
    const loaded = intent.verified;
    try {
      historyOpen.disabled = true;
      onOpen(loaded.document);
      setActive({...loaded, openedPublic: intent.origin.collection !== "private"});
      pendingFork = null; publicationDraft = null;
      closeHistorical();
      onStatus("Opened saved revision " + intent.origin.revision + ". Prior run overrides were not applied.");
    } catch {historyStatus.textContent = "Could not open the exact saved document. The run was not changed.";}
  });
  function reviewJobRevision(jobId, origin, jobsBase, runCurrent) {
    const expected = savedRevisionFromRun({id: jobId, pipelineLibrary: origin}, jobId);
    if (!expected || jobsBase !== apiPath + "/jobs" || !isAuthenticated() || !runCurrent?.()) return;
    if (dialog.open) dialog.close();
    const intent = {jobId, origin: expected, jobsBase, runCurrent, epoch, canvas: JSON.parse(JSON.stringify(getDocument()))};
    historicIntent = intent;
    historySummary.textContent = "Revision " + expected.revision + " as originally saved.";
    if (!historical.open) historical.showModal();
    void loadHistorical(intent);
  }
  return {open: async () => {checkSession(); closeHistorical(); if (!dialog.open) dialog.showModal(); await refresh();}, reviewJobRevision, save, publish, origin: (pipeline, slices) => matchingLibraryOrigin(active, pipeline, slices), newDocument: () => {epoch++; closeHistorical(); listingRequest++; busy = false; setActive(null); pendingFork = null; publicationDraft = null; if (dialog.open) dialog.close(); if (publication.open) publication.close();}, reset: () => {epoch++; closeHistorical(); listingRequest++; setActive(null); pendingFork = null; publicationDraft = null; busy = false; capabilities = {}; nextOffset = null; listed = 0; more.hidden = true; list.replaceChildren(); preview.replaceChildren(); if (dialog.open) dialog.close(); if (publication.open) publication.close();}, active: () => active};
}
