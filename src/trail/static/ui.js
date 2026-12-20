const NS = "http://www.w3.org/2000/svg";
const paths = {
  save: ["M4 3h13l4 4v14H3V3z", "M7 3v6h10V3M7 21v-8h10v8"],
  folder: ["M3 6h7l2 2h9v12H3z"],
  globe: ["M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0", "M3 12h18M12 3c5 5 5 13 0 18-5-5-5-13 0-18"],
  lock: ["M5 10h14v11H5z", "M8 10V7a4 4 0 0 1 8 0v3"],
  database: ["M3 6c0-5 18-5 18 0s-18 5-18 0v12c0 5 18 5 18 0V6", "M3 12c0 5 18 5 18 0"],
  flask: ["M9 3h6M10 3v7L4 20h16L14 10V3", "M8 15h8"],
  workflow: ["M4 5h5v5H4z", "M15 14h5v5h-5z", "M9 7.5h5a3.5 3.5 0 0 1 3.5 3.5v3", "M4 17h6", "M7 14v6"],
  code: ["m8 6-6 6 6 6", "m16 6 6 6-6 6", "m14 3-4 18"],
  activity: ["M3 12h4l3-8 4 16 3-8h4"],
  undo: ["M9 4 4 9l5 5", "M4 9h9a7 7 0 0 1 0 14"],
  redo: ["m15 4 5 5-5 5", "M20 9h-9a7 7 0 0 0 0 14"],
  upload: ["M12 16V3", "m7 8 5-5 5 5", "M4 15v5h16v-5"],
  download: ["M12 3v13", "m7 11 5 5 5-5", "M4 16v5h16v-5"],
  layout: ["M3 4h7v6H3z", "M14 14h7v6h-7z", "M14 7h7", "M17.5 4v6", "M3 17h7"],
  play: ["m8 4 12 8-12 8z"],
  search: ["M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0", "m15 15 6 6"],
  grip: ["M8 5v.01M16 5v.01M8 12v.01M16 12v.01M8 19v.01M16 19v.01"],
  more: ["M5 12h.01M12 12h.01M19 12h.01"],
  "arrow-right": ["M3 12h17", "m14 6 6 6-6 6"],
  input: ["M21 4v16", "M3 12h13", "m10 6 6 6-6 6"],
  output: ["M3 4v16", "M8 12h13", "m15 6 6 6-6 6"],
  sliders: ["M5 3v7m0 4v7M12 3v12m0 4v2M19 3v3m0 4v11", "M2 10h6m1 5h6m1-9h6"],
  check: ["m4 12 5 5L20 6"],
  plus: ["M12 4v16M4 12h16"],
  trash: ["M3 6h18M9 6V3h6v3", "m5 6 1 15h12l1-15M10 10v7m4-7v7"],
  close: ["m5 5 14 14M19 5 5 19"],
  refresh: ["M20 11a8 8 0 0 0-14-5L3 9", "M3 3v6h6", "M4 13a8 8 0 0 0 14 5l3-3", "M21 21v-6h-6"],
  copy: ["M8 8h12v13H8z", "M16 8V3H3v13h5"],
  chevron: ["m6 9 6 6 6-6"],
  eye: ["M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12", "M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0"],
  box: ["m12 3 9 5v9l-9 5-9-5V8z", "m3 8 9 5 9-5M12 13v9M7.5 5.5l9 5"],
  link: ["m10 14 4-4", "M8 16l-2 2a4 4 0 0 1-6-6l5-5a4 4 0 0 1 6 0", "m16 8 2-2a4 4 0 0 1 6 6l-5 5a4 4 0 0 1-6 0"],
};

export function element(tag, className, text, doc = document) {
  const node = doc.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = String(text);
  return node;
}

export function svg(tag, attributes = {}, doc = document) {
  const node = doc.createElementNS(NS, tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, String(value));
  return node;
}

export function icon(name, doc = document) {
  const node = svg("svg", {viewBox: "0 0 24 24", "aria-hidden": "true", class: "icon"}, doc);
  for (const d of paths[name] || paths.box) node.append(svg("path", {d}, doc));
  return node;
}

export function button(label, symbol, className = "", doc = document) {
  const node = element("button", className, undefined, doc);
  node.type = "button";
  if (symbol) node.append(icon(symbol, doc));
  if (label) node.append(element("span", "", label, doc));
  return node;
}

export function fixedPath(value) {
  return typeof value === "string" && /^\/[A-Za-z0-9_-]+(?:\/[A-Za-z0-9_-]+)*$/.test(value) ? value : "";
}

export function pipelineSizeLabel(graph) {
  const tools = graph?.tasks?.length || 0, connections = graph?.connections?.length || 0;
  return `${tools} ${tools === 1 ? "tool" : "tools"} · ${connections} ${connections === 1 ? "connection" : "connections"}`;
}

const stageRolloutDrainingCode = "staging_rollout_draining";
const errors = {
  pipeline_revision_conflict: "This pipeline changed. Reload its latest revision before saving. Your draft is still open.",
  pipeline_origin_mismatch: "This run does not match its saved revision. Open it again from Pipelines and review the revision and inputs.",
  pipeline_fork_attempt_conflict: "This save attempt already belongs to a different copy. Check My pipelines before retrying.",
  authentication_required: "Sign in through CanDIAPL to continue.",
  stable_identity_required: "Sign in again to continue.",
  pipeline_service_unavailable: "TRAIL is temporarily unavailable. Try again.",
  pipeline_definition_rejected: "Check the graph and its port definitions.",
  pipeline_job_request_rejected: "Check the run settings and required inputs.",
  invalid_pipeline_conversion: "This converter was rejected. Check its settings and the connected ports.",
  invalid_pipeline_destination_path: "This input field was rejected. Reopen the input and reconnect the field.",
  pipeline_response_too_large: "The response is too large. Use a smaller selection.",
  forbidden: "This action is not available to your account.",
};

export async function requestJson(url, {method = "GET", body, signal, idempotencyKey, fetcher = fetch} = {}) {
  if (!/^\/[A-Za-z0-9_/-]+(?:\?[A-Za-z0-9_=&-]+)?$/.test(url) || url.startsWith("//")) throw new Error("This deployment has no authenticated gateway for that action.");
  const headers = {Accept: "application/json", "Content-Type": "application/json"};
  if (idempotencyKey) headers["Idempotency-Key"] = idempotencyKey;
  const response = await fetcher(url, {method, credentials: "same-origin", headers, cache: "no-store", redirect: "error", signal, ...(body === undefined ? {} : {body: JSON.stringify(body)})});
  let data;
  try {data = await response.json();} catch {data = {};}
  if (!response.ok) {
    // Only the exact staging job gateway can attest that this request
    // was refused before dispatch. Other 503s may follow a successful POST.
    if (url === "/api/pipeline-builder/jobs" && method === "POST" && response.status === 503 &&
        data?.error === stageRolloutDrainingCode && Object.keys(data).length === 1 &&
        response.headers?.get?.("retry-after") === "30") {
      throw Object.assign(new Error("New runs are paused for a staging update."), {
        status: response.status, code: stageRolloutDrainingCode,
      });
    }
    const code = data?.error || data?.detail;
    const error = new Error(response.status === 401 ? errors.authentication_required : errors[code] || (typeof code === "string" && !code.includes("_") ? code.slice(0, 240) : response.status === 503 ? errors.pipeline_service_unavailable : "Unable to complete this request. Try again."));
    error.status = response.status;
    if ((response.status === 400 && code === "pipeline_origin_mismatch") ||
        (response.status === 409 && code === "pipeline_revision_conflict")) error.code = code;
    if (response.status === 409 && data?.error === "staging_run_held" &&
        Object.keys(data).length === 1) error.code = "staging_run_held";
    throw error;
  }
  return data;
}

export function stagingRolloutDraining(error) {
  return error?.status === 503 && error.code === stageRolloutDrainingCode;
}

export function runSubmissionError(error) {
  return error.code === "pipeline_origin_mismatch" ? error.message + " Your selections are still here." :
      error.message + " Retry keeps the same submission key.";
}

export function download(filename, content, type) {
  const url = URL.createObjectURL(new Blob([content], {type}));
  const link = element("a");
  link.href = url; link.download = filename;
  document.body.append(link); link.click(); link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
