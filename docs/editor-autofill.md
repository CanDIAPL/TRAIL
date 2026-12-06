# Typed editor, static-source autofill, and output handoffs

The schema remains version 1. TRAIL keeps generation separate from execution: installed adapters are the only executable tools, and the service recompiles every submitted graph. A registered tool can supply typed metadata for composition and review; it needs a deliberately installed adapter before it can run.

## Port catalogue and authoritative graph validation

`GET /api/types` returns the installed port catalogue, including general values, explicit float precisions, and named domain-specific presets. Each preset contains `id`, `label`, `category`, `baseType`, and a `port` object to copy into a declaration. A name and preset are sufficient for ordinary input/output registration; Array… additionally carries `requiresItems` and remains an incomplete draft until its recursive items are chosen. No bare Array can be saved or executed. Units, semantic type, and media type remain optional constraints. See [array contracts](array-contracts.md) for concrete item types, deliberate JSON/Any items, and precision.

General base types are string, integer, number, boolean, object, array, argv, file, directory, table, json, and any. A named preset can add units, semantic labels, media types, or nested structure to a base type. These are data descriptions; selecting one does not install a decoder or execution adapter. An argv port contains a list of arguments as data; it does not grant shell execution.

Connections run from outputs to inputs and use the developers' declared contracts. Matching types connect directly; existing directed compatibility such as argv to array remains available. A constrained input requires the output to guarantee its semantic type, media type, units, and nested structure. Homogeneous array items compare recursively; object and tuple constraints remain conservative. Unknown cardinality remains invalid; an optional output cannot satisfy a required nonoptional input. The browser can color a wire immediately, but the server is authoritative.

When a supported type conversion is available, releasing a new connection opens a small prompt with **Add converter** and **Keep unchanged**. An accepted converter appears as a circular dot on the line and makes it green. Hover or focus the dot to show its ring; click it, or press Enter or Space on its connection, to open compact conversion details. Explicitly keeping a differing numeric declaration makes the line yellow, including Integer to Number and Float32 to Float64. Other type mismatches remain red without their required converter. Escape dismisses the prompt without accepting either choice.

The **Run** choice selects **In wrapper** or **Separate step per slice**. Scalar and array casts default to the receiving wrapper. FITS/HDF5 file converters default to a separately generated pipeline task for each slice. The canvas keeps the same compact dot in both cases. HDF5-to-FITS conversion has an optional **Dataset** selector for files containing several datasets.

No implicit cast occurs, and the editor does not inspect actual tool data to choose a color. Conversion applies during execution; invalid values produce ordinary runtime errors. FITS/HDF5 image conversion is built in. Other file formats, unit conversion, and structural transformations require their own declared tools. See [type conversions](type-conversions.md) for supported pairs, scientific metadata, execution choices, and saved graph fields.

`POST /api/validate-pipeline` receives the same graph as `POST /api/compile-pipeline` and returns:

```json
{
  "schemaVersion": 1,
  "valid": false,
  "runnable": false,
  "connections": [{"index": 0, "compatible": false, "errors": [{"code": "type_mismatch", "message": "A diagnostic for this connection"}]}],
  "errors": [],
  "warnings": []
}
```

Every submitted connection retains its index, including duplicate bindings and cycles. `valid` means that the real compiler accepts the graph; `runnable` additionally requires every task to match an installed adapter's full contract. Neither validation nor generation executes a task. The editor retains invalid connections for correction and blocks generation or submission until current authoritative validation permits the action. An acknowledged yellow numeric mismatch is a warning and does not block an otherwise valid graph. The job endpoint independently repeats the checks.

## Copilot autofill

The trusted gateway must authenticate the user, authorize owner/editor access to the persisted tool registration, and bind its repository. It resolves a branch or tag to a complete immutable commit before sending a request to TRAIL. All private endpoints require the ordinary service bearer plus verified issuer and subject headers. Autofill also requires `x-candiapl-repository` matching the registered repository; browsers cannot set these trusted headers directly.

`POST /api/autofill` accepts only:

```json
{
  "schemaVersion": 1,
  "repository": "owner/repository",
  "commit": "0123456789abcdef0123456789abcdef01234567",
  "subdirectory": "optional/relative/directory"
}
```

No URL, access token, executable, import path, or provider endpoint is accepted in this JSON body. Public GitHub source is fetched anonymously. For a connected user's private repository, the authenticated gateway sends paired `X-CanDIAPL-GitHub-Token` and `X-CanDIAPL-GitHub-Repository-Id` headers with its existing service and owner headers. The gateway resolves the persisted connection and registered repository server-side; browser-supplied access headers are never forwarded. The numeric repository ID must match GitHub's current identity for the bound owner/name. Each request gets a separate source reader and short-lived credential; no deployment-wide private repository allowlist or repository token grants user access. The personal Copilot credential remains separate and is never used to read repositories.

Before a cached result or an in-flight operation can be reused, the reader checks the repository's current identity, visibility, and ability to read the exact immutable commit with the supplied credential. GitHub metadata permission alone is not enough. A new or shared long analysis rechecks access before returning its result. The gateway must also recheck the connected-account generation after awaiting TRAIL, so disconnecting or replacing the account during inference blocks delivery. Revoked access fails with fixed error text; no upstream response, credential, or private path is echoed. All GitHub requests use the fixed `https://api.github.com` origin and refuse redirects. Credentials are neither persisted nor sent to Copilot.

The source reader verifies the immutable commit, its tree, and each selected Git blob. It selects static source and documentation across supported languages, without checkout, imports, package installation, hooks, or code execution. Each analysis reads at most 24 text files, 32 KiB per file, and 256 KiB total; recursive metadata responses are limited to 4 MiB. Symlinks, submodules, known credential filenames, vendored dependencies, and data trees are excluded. The response identifies bounded coverage and omissions. This is a source sample, not a claim to have inspected every repository file.

The packaged official `@github/copilot-sdk` version is locked to 1.0.14. Its native helper requires a supported Node runtime; the container supplies Node 22. A fresh temporary directory, empty SDK mode, explicit account token, disabled logged-in-user reuse, disabled tools, disabled repository instructions, and a deny-all permission callback isolate each analysis. Repository text is untrusted prompt data. The model returns only typed port suggestions, invocation mode, evidence file/line ranges, and uncertainty notes. Server validation rejects executable fields, unknown shapes, and evidence outside inspected files. Human review remains required.

The configured model is `gpt-6-luna`. The user-facing requested mode is `instant`; the actual provider effort is `none`, which must appear in the account's advertised supported efforts. Literal `instant` is not sent as an undocumented effort. There is no fallback to another model or a thinking effort. When supplied by the SDK response, `responseReasoningEffort` records the observed effort; null means it was not supplied. The current [official CLI configuration reference](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-config-dir-reference) documents `none` among the supported reasoning levels.

`GET /api/autofill/status` checks model/effort availability without generating a suggestion and caches that account check for five minutes. It returns `requestedMode`, actual `effort`, `available`, `verified`, `reviewRequired`, source mode, and cache scope. Failures are explicit; finite provider diagnostics never return raw SDK exception text, headers, tokens, or source content.

Invalid suggestions report a fixed category and structural location, such as `port_identifier at inputs[0].name` or `evidence_reference at evidence[2]`. Helper response failures distinguish missing text, excessive size, and invalid JSON. These diagnostics do not echo the rejected value, source path, or model response. The inference context supplies TRAIL's actual identifier pattern and reserved words. Metadata aliases must preserve the original source argument or flag in their description and evidence: `config_file` can describe the original `--config` flag without claiming that the CLI accepts a renamed flag.

Inference receives a derived `numberedContent` view with explicitly labelled original 1-based lines. The source reader's verified content and the evidence validator's original line counts remain unchanged. No returned citation is rewritten to manufacture correctness; human review still checks that its actual source lines support the claim. Line-label overhead counts toward the existing 1 MiB encoded helper-request budget, which rejects oversized context before starting the SDK process.

Validated suggestions are cached by authenticated owner, canonical repository ID, repository name, visibility, immutable commit, subdirectory, schema/prompt version, and provider configuration. The durable SQLite cache holds at most 256 suggestions and omits source bodies and credentials. Matching authorized requests share one operation; cancelling a browser request does not cancel another consumer's identical operation. Cached public requests remain anonymous and avoid both source-blob downloads and inference while rechecking access, including public-to-private visibility changes. At most two analyses run concurrently, with at most eight pending keys and a five-second slot wait. Authorization reads have their own two slots and eight-request limit; cancellation retains the slot until its bounded network read finishes. Errors are not cached as suggestions. Source reads have a 45-second budget, SDK suggestion processes a 120-second bound, and status processes a 45-second bound. The gateway retains its own bounded request deadline; an expired browser request does not authorize a duplicate model call.

The current inference contract is `trail-port-autofill-strict-arrays-v3`, returned in status and results. It renews analysis once for repositories whose cached suggestions predate strict item/dtype inference; subsequent matching requests reuse the new result. The prompt chooses one documented headless CLI/API when available, identifies that interface in warnings/evidence, and never mixes its file/JSON arguments with internal native Python objects. Array items, rank, cardinality, and explicit float precision must follow inspected source declarations; untyped ndarrays, empty examples, and internal casts do not establish an input dtype. Incomplete Array ports are omitted with a review warning, while other valid suggestions and their evidence are retained. They are never persisted as bare arrays or silently changed to Any/JSON.

## Completed outputs and viewer handoffs

Job details retain each task's state and declared outputs. A completed task can expose its outputs even when a downstream task or its parent job failed. This lets a user inspect intermediate results without rerunning completed work.

The run monitor can also show `outputOptions` containing server-selected `taskId`, `outputName`, `artifactId`, label, kind, availability, and an unavailable reason. These options contain no artifact paths. A viewer action requires a supported file descriptor from a trusted completed record and a configured receiving application. A valid JSON output, file reference, or completed task alone does not guarantee that a viewer action is available.

The authenticated gateway requests a handoff with:

```text
POST /api/jobs/{jobId}/handoffs
```

The request body contains these fields, selected from the current owned job and its offered outputs:

| Field | Value |
| --- | --- |
| `schemaVersion` | `1` |
| `sliceId` | The completed slice's identifier |
| `taskId` | The offered output's task identifier |
| `outputName` | The offered output's declared port name |
| `artifactId` | The opaque artifact identifier supplied in `outputOptions` |

When several artifacts are offered, selection must identify one explicitly. The service returns HTTP `201` with `{schemaVersion:1,id,expiresAt,kind}`. The handoff expires after 900 seconds. Running or failed tasks cannot issue handoffs, and an output marked unavailable cannot be made available by inventing an identifier or supplying a path.

Where that integration is configured, handoff identifiers are short-lived, opaque, and owner-bound. The service rechecks task completion and the selected descriptor, and the receiving application must independently authorize file access. Browser requests cannot supply an arbitrary artifact path or destination URL. Receiver-specific routes, storage conventions, and accepted file formats belong in that integration's documentation.

## Runtime credential configuration

Auto-fill uses a dedicated Copilot credential supplied at runtime. `TRAIL_COPILOT_TOKEN_FILE` points to a read-only secret mount; the file must exist and be readable only by the runtime account, such as UID/GID 65532 in the maintained container. Credential materialization is a deployment action, and PR/test workflows do not receive the credential. Never pass it as a Docker build argument or bake it into source, image layers, or generated wrappers.

Local deployments may omit Copilot configuration and still compile/run installed tools. If they enable it, they must install the locked helper dependencies and mount their own runtime secret. The generic Compose example does not automatically mount a personal credential. Private repository reading requires the user's connected GitHub account and the trusted gateway headers described above; it has no global repository-credential fallback.
