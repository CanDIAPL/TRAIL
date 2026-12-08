import {createHash} from "node:crypto";

const catalogueKeys = ["icons","banners","categories","languages","licenses","publicationKinds","packageEcosystems","accessOptions","runtimeModes","maturity","deploymentTargets","workflowSlugs"];
const object = value => value !== null && typeof value === "object" && !Array.isArray(value);
const digest = value => createHash("sha256").update(value,"utf8").digest("hex");
const count = value => Number.isSafeInteger(value) && value >= 0 && value <= 1_000_000_000;
const numeric = (value, keys) => Object.fromEntries(keys.filter(key => count(value?.[key])).map(key => [key,value[key]]));

/** Put the code-owned contract ahead of untrusted source without changing its data. */
export function prepareContext(context) {
  if (!object(context) || !Array.isArray(context.files)) throw new TypeError("Static source context is required");
  const publication = context.mode === "publication";
  if (publication && (!object(context.publication) || !Array.isArray(context.publication.fields) || !context.publication.fields.length
      || !object(context.publication.limits) || !object(context.publication.catalogue)
      || catalogueKeys.some(key => !Array.isArray(context.publication.catalogue[key]) || !context.publication.catalogue[key].length))) {
    throw new TypeError("Publication fields, limits and catalogue are required before analysis");
  }
  const {files, ...controls} = context;
  const prompt = JSON.stringify({...controls, files});
  if (Buffer.byteLength(prompt) > 1_048_576) throw new TypeError("Static source context exceeds its supported input limit");
  return {prompt, publication, sourceFiles:files.length,
    sourceBytes:files.reduce((total,file) => total + Buffer.byteLength(typeof file?.numberedContent === "string" ? file.numberedContent : typeof file?.content === "string" ? file.content : ""),0)};
}

/** Observe the real runtime boundary. Never retain source, replies, paths or SDK labels. */
export function contextObserver(prepared, model) {
  const limits = model?.capabilities?.limits;
  const advertisedLimits = {};
  for (const [target,key] of [["maxPromptTokens","max_prompt_tokens"],["maxOutputTokens","max_output_tokens"],["maxContextWindowTokens","max_context_window_tokens"]])
    if (count(limits?.[key])) advertisedLimits[target] = limits[key];
  const requestContext = {sha256:digest(prepared.prompt),bytes:Buffer.byteLength(prepared.prompt),
    sourceFiles:prepared.sourceFiles,sourceBytes:prepared.sourceBytes,publicationContractPresent:prepared.publication,
    transformedObserved:false,originalPromptMatched:false,transformedContainsOriginal:false,
    transformedBytes:null,transformedSha256:null};
  let usage = {}, contextUsage = {};
  const truncation = {events:0,tokensRemoved:0};
  return {
    transformed(input) {
      if (requestContext.originalPromptMatched) return;
      requestContext.transformedObserved = true;
      requestContext.originalPromptMatched = input?.prompt === prepared.prompt;
      if (typeof input?.transformedPrompt === "string") {
        requestContext.transformedContainsOriginal = input.transformedPrompt.includes(prepared.prompt);
        requestContext.transformedBytes = Buffer.byteLength(input.transformedPrompt);
        requestContext.transformedSha256 = digest(input.transformedPrompt);
      }
      // An observational hook must not rewrite the prompt or add permissions.
    },
    event(event) {
      if (event?.agentId) return;
      const data = event?.data;
      if (event?.type === "session.usage_info") {
        contextUsage = numeric(data,["currentTokens","tokenLimit","messagesLength","conversationTokens","systemTokens","toolDefinitionsTokens"]);
      } else if (event?.type === "assistant.usage") {
        usage = numeric(data,["inputTokens","outputTokens","maxPromptTokens","maxOutputTokens"]);
        if (["stop","length","max_tokens","max_output_tokens","tool_calls","end_turn","stop_sequence"].includes(data?.finishReason))
          usage.finishReason = data.finishReason;
      } else if (event?.type === "session.truncation") {
        truncation.events = Math.min(truncation.events + 1,1000);
        if (count(data?.tokensRemovedDuringTruncation))
          truncation.tokensRemoved = Math.min(truncation.tokensRemoved + data.tokensRemovedDuringTruncation,1_000_000_000);
      }
    },
    contextInfo(value) {
      const observed = numeric(value?.contextInfo,["systemTokens","conversationTokens","toolDefinitionsTokens","mcpToolsTokens","totalTokens","promptTokenLimit","limit","bufferTokens"]);
      contextUsage = {...contextUsage,...observed};
    },
    report() {
      return {requestContext:{...requestContext},advertisedLimits:{...advertisedLimits},usage:{...usage},
        contextUsage:{...contextUsage},truncation:{...truncation}};
    },
    intact() {
      return requestContext.transformedObserved && requestContext.originalPromptMatched
        && requestContext.transformedContainsOriginal && truncation.events === 0;
    },
  };
}
