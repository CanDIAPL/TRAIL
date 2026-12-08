import test from "node:test";
import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {createServer} from "node:http";
import {mkdtemp, readFile, readdir, rm} from "node:fs/promises";
import {networkInterfaces, tmpdir} from "node:os";
import {join} from "node:path";
import {runCopilot} from "../src/trail/copilot/helper.mjs";
import {prepareContext} from "../src/trail/copilot/context.mjs";

const sdkRoot = new URL("../src/trail/copilot/node_modules/@github/copilot-sdk/", import.meta.url);
const digest = value => createHash("sha256").update(value, "utf8").digest("hex");
const MAX_HTTP_BYTES = 2 * 1024 * 1024;
const model = "gpt-6-luna";
const limits = {max_prompt_tokens:262144, max_output_tokens:8192, max_context_window_tokens:270336};
const fixtureReply = {transportFixture:true, inferencePerformed:false};

function sourceContext() {
  const files = Array.from({length:8}, (_, file) => {
    const lines = Array.from({length:600}, (_, index) => (
      (index + 1) + "|# Synthetic module " + file + ": scientific sample " + index
        + "; if value < 5 & label > 0; UTF-8 µ."
    ));
    lines[0] = "1|# BEGIN_SOURCE_" + file + ": local transport fixture, never executed.";
    lines[lines.length - 1] = lines.length + "|# END_SOURCE_" + file + ": all original citation lines must survive.";
    const numberedContent = lines.join("\n");
    return {path:"module_" + file + ".py", sha256:digest(numberedContent),
      lineNumbering:"original-1-based-prefix-before-first-pipe",
      lineCount:lines.length, numberedContent};
  });
  // Preserve the historical files-before-publication insertion order.
  // prepareContext changes serialization order, never the parsed data.
  return {
    schemaVersion:1,
    promptVersion:"native-loopback-transport-fixture",
    revision:{owner:"fixture", repository:"source", commit:"1".repeat(40)},
    types:[{id:"number", label:"Number"}, {id:"file", label:"File"}],
    files,
    portNames:{pattern:"^[A-Za-z][A-Za-z0-9_]{0,63}$", reserved:["configuration"]},
    mode:"publication",
    publication:{
      fields:["name", "fullName", "shortName", "summary", "headless", "inputs", "outputs"],
      textLimits:{name:80, fullName:160, shortName:32, summary:240},
      limits:{responseBytes:131072, portsPerDirection:32, portEvidence:64,
        publicationEvidence:96, citationsPerClaim:8, warnings:16, warningCharacters:512},
      projection:{scientificDataOnly:true, configurationBindingRequired:true},
      numericUnits:{dimensionless:"1", unknown:"omit-with-review-warning"},
      catalogue:{
        icons:[{key:"package", label:"Package"}, {key:"image", label:"Image"}],
        banners:[{id:"fixture-stars", label:"Fixture star field"}],
        categories:["Analysis & modelling"], languages:["Python"], licenses:["MIT"],
        publicationKinds:["installable-package"], packageEcosystems:["pypi"],
        accessOptions:["public"], runtimeModes:["headless"], maturity:["stable"],
        deploymentTargets:["canfar"], workflowSlugs:["photometry"],
      },
    },
    brandingCandidates:[],
  };
}

async function requireIsolatedRuntime() {
  assert.equal(process.platform, "linux",
    "Run the native handoff target in a Linux container with --network none.");
  assert.deepEqual(Object.keys(networkInterfaces()).sort(), ["lo"],
    "The native fixture requires a network namespace containing only loopback.");
  assert.deepEqual((await readdir("/sys/class/net")).sort(), ["lo"],
    "Do not run the real SDK fixture with an external network interface.");
  for (const key of ["GITHUB_TOKEN", "GH_TOKEN", "GH_ENTERPRISE_TOKEN",
    "COPILOT_GITHUB_TOKEN", "TRAIL_COPILOT_TOKEN", "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY", "AZURE_OPENAI_API_KEY", "NODE_AUTH_TOKEN"]) {
    assert.ok(!process.env[key], "Do not pass " + key + " into the isolated fixture container.");
  }
  let metadata;
  try {
    metadata = JSON.parse(await readFile(new URL("package.json", sdkRoot), "utf8"));
  } catch {
    assert.fail("The pinned SDK dependency is missing; build the native handoff Docker target first.");
  }
  assert.equal(metadata.version, "1.0.14", "The fixture must exercise the production-pinned SDK.");
  try {
    return await import(new URL("dist/index.js", sdkRoot).href);
  } catch {
    assert.fail("The pinned SDK/native dependency could not load; this integration test must not be skipped.");
  }
}

function textContent(content) {
  if (typeof content === "string") return content;
  if (!Array.isArray(content)) return "";
  return content.filter(part => part?.type === "text").map(part => part.text || "").join("\n");
}

function completion(response, body) {
  const content = JSON.stringify(fixtureReply);
  const common = {id:"loopback-transport-only", created:0, model:body.model};
  // These are deliberate fixture counters, not measured inference quality.
  const usage = {prompt_tokens:12345, completion_tokens:17, total_tokens:12362};
  if (body.stream) {
    response.writeHead(200, {"content-type":"text/event-stream", "cache-control":"no-cache"});
    for (const chunk of [
      {...common, object:"chat.completion.chunk", choices:[{index:0, delta:{role:"assistant", content}, finish_reason:null}]},
      {...common, object:"chat.completion.chunk", choices:[{index:0, delta:{}, finish_reason:"stop"}], usage},
    ]) response.write("data: " + JSON.stringify(chunk) + "\n\n");
    response.end("data: [DONE]\n\n");
  } else {
    response.writeHead(200, {"content-type":"application/json"});
    response.end(JSON.stringify({...common, object:"chat.completion",
      choices:[{index:0, message:{role:"assistant", content}, finish_reason:"stop"}], usage}));
  }
}

test("real pinned native SDK preserves large publication context through its transformed hook and loopback HTTP", {timeout:120000}, async () => {
  const {CopilotClient:RealCopilotClient} = await requireIsolatedRuntime();
  const context = sourceContext();
  const prepared = prepareContext(context);
  assert.ok(prepared.sourceBytes >= 400000 && prepared.sourceBytes < 600000,
    "The fixture must exercise a realistic large source snapshot.");
  assert.deepEqual(JSON.parse(prepared.prompt), context, "Serialization must preserve every source and control value.");
  assert.ok(prepared.prompt.indexOf('"publication":') < prepared.prompt.indexOf('"files":'));
  const directory = await mkdtemp(join(tmpdir(), "trail-native-handoff-"));
  let received = 0, receivedContextDigest = null, originalPromptSeen = false;
  let nativeSessionCreated = false, fixtureError = null;
  const server = createServer(async (request, response) => {
    try {
      assert.equal(request.method, "POST", "The fixture accepts only a local completion request.");
      assert.equal(request.url, "/v1/chat/completions", "Unexpected loopback provider route.");
      // SDK 1.0.14 sends a bare scheme for its optional, omitted local API key.
      assert.ok(request.headers.authorization === undefined || request.headers.authorization === "Bearer",
        "The fixture must not forward any nonempty GitHub/provider credential.");
      const chunks = [];
      let size = 0;
      for await (const chunk of request) {
        size += chunk.length;
        assert.ok(size <= MAX_HTTP_BYTES, "The fixture request exceeded its bounded capture limit.");
        chunks.push(chunk);
      }
      const body = JSON.parse(Buffer.concat(chunks).toString("utf8"));
      received++;
      assert.equal(received, 1, "No additional model/compaction call is expected in this fixture.");
      assert.equal(body.model, "loopback-transport-fixture");
      assert.ok(Array.isArray(body.messages), "The real native client must send chat messages.");
      const userText = body.messages.filter(message => message.role === "user")
        .map(message => textContent(message.content)).join("\n");
      originalPromptSeen = userText.includes(prepared.prompt);
      assert.ok(originalPromptSeen, "The actual HTTP payload must contain the complete original serialized context.");
      const at = userText.indexOf(prepared.prompt);
      const delivered = JSON.parse(userText.slice(at, at + prepared.prompt.length));
      receivedContextDigest = digest(JSON.stringify(delivered));
      assert.deepEqual(delivered.publication, context.publication,
        "All twelve catalogue arrays, projection constraints and limits must reach the model transport.");
      assert.equal(delivered.files.length, context.files.length);
      for (let i = 0; i < context.files.length; i++) {
        assert.equal(digest(delivered.files[i].numberedContent), digest(context.files[i].numberedContent),
          "Source " + i + " must retain every numbered UTF-8 citation line.");
        assert.equal(delivered.files[i].lineCount, 600);
      }
      assert.ok(!body.tools || body.tools.length === 0, "The native request must not offer tools.");
      completion(response, body);
    } catch (error) {
      fixtureError = error;
      response.writeHead(400, {"content-type":"application/json"});
      response.end(JSON.stringify({error:{message:"Local transport assertion failed", type:"invalid_request_error"}}));
    }
  });
  server.requestTimeout = 10000;
  server.headersTimeout = 10000;
  server.keepAliveTimeout = 100;
  try {
    await new Promise((resolve, reject) => {
      server.once("error", reject);
      server.listen(0, "127.0.0.1", resolve);
    });
    const address = server.address();
    const provider = {type:"openai", wireApi:"completions",
      baseUrl:"http://127.0.0.1:" + address.port + "/v1",
      modelId:model, wireModel:"loopback-transport-fixture",
      maxPromptTokens:limits.max_prompt_tokens, maxOutputTokens:limits.max_output_tokens};
    class LoopbackCopilotClient extends RealCopilotClient {
      constructor(options) {
        const {gitHubToken, ...safeOptions} = options;
        assert.equal(gitHubToken, "isolated-loopback-placeholder");
        super({...safeOptions, useLoggedInUser:false,
          onListModels:() => [{id:model, name:"Isolated transport fixture",
            policy:{state:"enabled"}, supportedReasoningEfforts:["none"],
            capabilities:{supports:{vision:false, reasoningEffort:true}, limits}}]});
      }
      async createSession(options) {
        assert.deepEqual(options.availableTools, []);
        assert.deepEqual(options.excludedTools, ["builtin:*", "mcp:*", "custom:*"]);
        assert.equal(typeof options.hooks?.onUserPromptTransformed, "function");
        const session = await super.createSession({...options, provider});
        nativeSessionCreated = true;
        return session;
      }
    }
    const runtimeEnvironment = Object.fromEntries(["PATH", "LANG", "LC_ALL"]
      .filter(key => typeof process.env[key] === "string").map(key => [key, process.env[key]]));
    let result, helperError;
    try {
      result = await runCopilot({mode:"suggest", model, effort:"none", context}, {
        CopilotClient:LoopbackCopilotClient, token:"isolated-loopback-placeholder",
        directory, runtimeEnvironment,
      });
    } catch (error) { helperError = error; }
    if (fixtureError) throw fixtureError;
    if (helperError) throw helperError;
    assert.ok(nativeSessionCreated && originalPromptSeen);
    assert.equal(received, 1);
    assert.equal(receivedContextDigest, digest(prepared.prompt));
    assert.deepEqual(result.suggestion, fixtureReply, "The fixture proves transport, not AI quality.");
    const observed = result.observation;
    assert.deepEqual(observed.requestContext, {
      sha256:digest(prepared.prompt), bytes:Buffer.byteLength(prepared.prompt),
      sourceFiles:context.files.length, sourceBytes:prepared.sourceBytes,
      publicationContractPresent:true, transformedObserved:true,
      originalPromptMatched:true, transformedContainsOriginal:true,
      transformedBytes:observed.requestContext.transformedBytes,
      transformedSha256:observed.requestContext.transformedSha256,
    });
    assert.ok(observed.requestContext.transformedBytes >= observed.requestContext.bytes);
    assert.match(observed.requestContext.transformedSha256, /^[a-f0-9]{64}$/);
    assert.deepEqual(observed.advertisedLimits, {
      maxPromptTokens:limits.max_prompt_tokens, maxOutputTokens:limits.max_output_tokens,
      maxContextWindowTokens:limits.max_context_window_tokens,
    });
    assert.deepEqual(observed.truncation, {events:0, tokensRemoved:0});
    assert.equal(observed.usage.inputTokens, 12345);
    assert.equal(observed.usage.outputTokens, 17);
    assert.equal(observed.usage.finishReason, "stop");
    const serialized = JSON.stringify(observed);
    assert.ok(serialized.length < 4096, "Native diagnostics must remain bounded.");
    assert.ok(!serialized.includes("BEGIN_SOURCE_") && !serialized.includes("numberedContent")
      && !serialized.includes(directory) && !serialized.includes("isolated-loopback-placeholder"),
    "Diagnostics must not retain source, private paths, or credentials.");
  } finally {
    server.closeAllConnections();
    await new Promise(resolve => server.close(resolve));
    await rm(directory, {recursive:true, force:true});
  }
});
