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

The trusted gateway authenticates the user and authorizes read access to the explicitly selected repository. If an existing publication is supplied, it also checks owner/editor access and its current optimistic version. A publication suggestion can start before a draft exists, or use an unsaved repository selection; Auto-fill does not save, edit, submit, or approve a publication. The gateway resolves a branch or tag to a complete immutable commit before sending a request to TRAIL. All private endpoints require the ordinary service bearer plus verified issuer and subject headers. Autofill also requires `x-candiapl-repository` matching the registered repository; browsers cannot set these trusted headers directly.

`POST /api/autofill` retains this port-only request:

```json
{
  "schemaVersion": 1,
  "repository": "owner/repository",
  "commit": "0123456789abcdef0123456789abcdef01234567",
  "subdirectory": "optional/relative/directory"
}
```

No URL, access token, executable, import path, or provider endpoint is accepted in this JSON body. Public GitHub source is fetched anonymously. For a connected user's private repository, the authenticated gateway sends paired `X-CanDIAPL-GitHub-Token` and `X-CanDIAPL-GitHub-Repository-Id` headers with its existing service and owner headers. The gateway resolves the selected connection and validated repository server-side; browser-supplied access headers are never forwarded. The numeric repository ID must match GitHub's current identity for the bound owner/name. Each request gets a separate source reader and short-lived credential; no deployment-wide private repository allowlist or repository token grants user access. The personal Copilot credential remains separate and is never used to read repositories.

Before a cached result or an in-flight operation can be reused, the reader checks the repository's current identity, visibility, and ability to read the exact immutable commit with the supplied credential. GitHub metadata permission alone is not enough. A new or shared long analysis rechecks access before returning its result. The gateway must also recheck the connected-account generation after awaiting TRAIL, so disconnecting or replacing the account during inference blocks delivery. Revoked access fails with fixed error text; no upstream response, credential, or private path is echoed. All GitHub requests use the fixed `https://api.github.com` origin and refuse redirects. Credentials are neither persisted nor sent to Copilot.

The source reader verifies the immutable commit, its tree, and each selected Git blob. It selects static source and documentation across supported languages, without checkout, imports, package installation, hooks, or code execution. Each analysis reads at most 24 text files, 32 KiB per file, and 256 KiB total; recursive metadata responses are limited to 4 MiB. Symlinks, submodules, known credential filenames, vendored dependencies, and data trees are excluded. The response identifies bounded coverage and omissions. This is a source sample, not a claim to have inspected every repository file.

The packaged official `@github/copilot-sdk` version is locked to 1.0.14. Its native helper requires a supported Node runtime; the container supplies Node 22. A fresh temporary directory, empty SDK mode, explicit account token, disabled logged-in-user reuse, disabled tools, disabled repository instructions, and a deny-all permission callback isolate each analysis. Repository text is untrusted prompt data. The model returns only typed port suggestions, invocation mode, evidence file/line ranges, and uncertainty notes. Server validation rejects executable fields, unknown shapes, and evidence outside inspected files. Human review remains required.

The configured model is `gpt-6-luna`. The user-facing requested mode is `instant`; the actual provider effort is `none`, which must appear in the account's advertised supported efforts. Literal `instant` is not sent as an undocumented effort. There is no fallback to another model or a thinking effort. When supplied by the SDK response, `responseReasoningEffort` records the observed effort; null means it was not supplied. The current [official CLI configuration reference](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-config-dir-reference) documents `none` among the supported reasoning levels.

`GET /api/autofill/status` checks model/effort availability without generating a suggestion and caches that account check for five minutes. It returns `requestedMode`, actual `effort`, `available`, `verified`, `reviewRequired`, source mode, and cache scope. Failures are explicit; finite provider diagnostics never return raw SDK exception text, headers, tokens, or source content.

Invalid suggestions report a fixed category and structural location, such as `port_identifier at inputs[0].name` or `evidence_reference at evidence[2]`. Each failed analysis response also includes a random `requestId` and a finite `diagnostic` object. The service logs the same reference, bounded category and structural location so a failed browser attempt can be traced without repeating inference. Publication claims and configuration projection report their own specific categories, including the failing field or indexed schema member. These diagnostics never retain or log raw model output, source content or paths, credentials, request bodies, or exception text. Rejected suggestions remain uncached. Helper response failures distinguish missing text, excessive size, and invalid JSON. These diagnostics do not echo the rejected value, source path, or model response. The inference context supplies TRAIL's actual identifier pattern and reserved words. Metadata aliases must preserve the original source argument or flag in their description and evidence: `config_file` can describe the original `--config` flag without claiming that the CLI accepts a renamed flag.

Inference receives a derived `numberedContent` view with explicitly labelled original 1-based lines. The source reader's verified content and the evidence validator's original line counts remain unchanged. No returned citation is rewritten to manufacture correctness; human review still checks that its actual source lines support the claim. Line-label overhead counts toward the existing 1 MiB encoded helper-request budget, which rejects oversized context before starting the SDK process.

Validated suggestions are cached by authenticated owner, canonical repository ID, repository name, visibility, immutable commit, subdirectory, schema/prompt version, and provider configuration. The durable SQLite cache holds at most 256 suggestions and omits source bodies and credentials. Matching authorized requests share one operation; cancelling a browser request does not cancel another consumer's identical operation. Cached public requests remain anonymous and avoid both source-blob downloads and inference while rechecking access, including public-to-private visibility changes. At most two analyses run concurrently, with at most eight pending keys and a five-second slot wait. Authorization reads have their own two slots and eight-request limit; cancellation retains the slot until its bounded network read finishes. Errors are not cached as suggestions. Source reads have a 45-second budget, SDK suggestion processes a 120-second bound, and status processes a 45-second bound. The gateway retains its own bounded request deadline; an expired browser request does not authorize a duplicate model call.

The current inference contract is `trail-port-autofill-strict-arrays-v3`, returned in status and results. It renews analysis once for repositories whose cached suggestions predate strict item/dtype inference; subsequent matching requests reuse the new result. The prompt chooses one documented headless CLI/API when available, identifies that interface in warnings/evidence, and never mixes its file/JSON arguments with internal native Python objects. Array items, rank, cardinality, and explicit float precision must follow inspected source declarations; untyped ndarrays, empty examples, and internal casts do not establish an input dtype. Incomplete Array ports are omitted with a review warning, while other valid suggestions and their evidence are retained. They are never persisted as bare arrays or silently changed to Any/JSON.


## Publication suggestions and actual branding

An authenticated gateway can opt into `mode: "publication"` and supply `catalogue` alongside the same immutable repository fields. The original request without these two fields keeps the original port-only prompt, validation and cache identity. Status advertises both supported modes and the separate publication inference contract, `trail-publication-autofill-observed-context-v1`.

The catalogue contains the gateway's existing permitted `icons` (`{key,label}`), `banners` (`{id,label}`), `categories`, `languages`, `licenses`, `publicationKinds`, `packageEcosystems`, `accessOptions`, `runtimeModes`, `maturity`, `deploymentTargets`, and `workflowSlugs`. Each collection and the complete request are bounded. The MMP route constructs these choices on the server; the browser cannot supply a prompt, credential, execution configuration or alternative catalogue.

Publication mode reads up to 40 repository text files, 64 KiB per file and 320 KiB total, adding manifests, license text, citation/configuration files and bounded current GitHub metadata. It still verifies Git blobs and excludes symlinks, credential paths, vendored dependencies and data trees. Linked documentation is an additional bounded sample: at most five explicit public pages, 192 KiB raw per page, 32 KiB extracted text per page and 128 KiB extracted text total, with a 25-second fetch budget. Linked GitHub README content is resolved to an immutable public commit. Documentation snapshots retain their actual source URL, retrieval time and content hashes; mutable documentation is not misrepresented as part of the selected Git commit.

External document and logo reads use anonymous HTTPS, public-address DNS checks, a connection pinned to the checked address, hostname-verified TLS, bounded bodies and revalidated redirects. They do not inherit cookies, proxy credentials or a user's repository token. Queries, credential-bearing URLs, local/private addresses and authentication paths are rejected. No repository or document text is executed or treated as instructions. The source reader can omit an unavailable page and reports the coverage limit.

Publication inference couples every proposed field with its own inspected-source evidence: `publication.name`, for example, is `{value: "Documented name", evidence: [{path, lineStart, lineEnd, confidence}]}`. A nonempty factual claim without its own valid citation is a malformed response, rather than a successful empty field. The same passage can support several fields, but its citation must be included with each claim. Only permitted icon and banner choices can use an empty evidence array. Validated API responses retain ordinary flat metadata plus field-tagged citations, uncertainty warnings and missing fields.

Facts such as license, version, documented resources and distribution endpoints require citations to actual inspected content; unsupported facts stay empty. Summaries can use linked project documentation, but a wrapper's own version, license and distribution are not silently replaced by those of its upstream dependency. A dynamic VCS version, fallback value or dependency version is not proof of the selected tool's release version. A result without a documented name and summary or description is returned as an explicitly partial suggestion and is not cached. The separate inference cache identity prevents an older publication contract from being reused; product release versions are unchanged.

A response with no cited publication facts and no scientific I/O is not a successful draft, even if it chooses an icon or banner. It gets the existing single bounded correction using the same inspected sources; a second empty response fails verification. Supported partial facts remain available for review. The helper sends the code-owned publication contract before repository text and observes the actual SDK prompt handoff. Missing, changed or truncated publication context fails verification. Server logs retain only context hashes, byte counts, finite token/limit observations and truncation counts, never source or response text. The pinned SDK/native handoff is tested against a loopback fixture with external networking disabled; this transport test does not establish real model quality.

Source-documented author and affiliation names can appear in bounded `creditSuggestions` for manual review, with their inspected citations and safe public links. They remain separate from the draft payload. No account matching, profile creation, publication membership, maintainer role, permission grant or consent is inferred. Execution and authentication configuration remain manual.

The publication prompt selects an explicit data interface. For a documented CLI accepting a structured JSON configuration, `dataInterface.kind: "json-configuration"` identifies one cited Object input and the other source-established transport inputs. The server projects its documented root properties into individual data ports while preserving their nested schemas, required flags, defaults and actual source citations. A single array argument retains cardinality `one`; it is not coerced into an outer collection. The configuration-file envelope and output-location controls remain transport details. Unsafe cross-field root constraints, unsupported field types, conflicting names or missing port citations are rejected. This projection describes review metadata and does not install an executable adapter.

Independent serialized values or files use `dataInterface.kind: "direct"`; an unknown interface must have empty ports and an explicit review warning. The prompt distinguishes JSON result objects and meaningful scientific file products while keeping native Python objects distinct from JSON and files. Every retained publication port needs inspected source evidence.

Logo selection refers only to a server-discovered candidate from the actual repository or linked project documentation. Badges and arbitrary model URLs are not accepted. A repository asset is read through the current authorized Git blob path; a public documentation asset is fetched anonymously. PNG, JPEG and WebP bytes are bounded to 2 MiB and accompanied by their actual SHA-256, size and source. The MMP gateway checks the envelope and passes the bytes through its existing managed-logo validator, which decodes the image, enforces format/pixel/dimension/page limits, strips metadata and stores a private owner-bound WebP upload. Auto-fill returns that managed URL when successful, otherwise a permitted icon and a review warning. SVG is not imported.

Publication caches additionally bind the catalogue and expire after one hour because linked documentation and repository metadata can change. Source and image bytes are not stored in the suggestion cache. Cached results still recheck current repository authorization; the selected logo bytes are fetched under current access on each response. MMP rechecks the originating session, GitHub connection generation and existing publication version after inference and image import. The only possible write during a suggestion is its private managed logo upload; the author's later Save/Submit controls publication changes.

### Bounded publication correction and scientific review

The publication context exposes the validator's global response, citation and warning limits, and the complete code-owned configuration-projection restrictions. A selected configuration with an incomplete nested Array reports `publication_configuration_array_items` before its parent port can be omitted and produce a misleading binding error.

A publication request has one 150-second monotonic deadline covering authorization, source collection, inference, final authorization and logo import. Model work preserves a 20-second finalization reserve. After an allowlisted structural or citation validation failure, the service may request exactly one corrected response if at least 15 seconds of model budget remain. The correction uses the same source snapshot, catalogue, model, effort, pending key and concurrency slot. The prior response is explicitly untrusted data; only a finite category, indexed location and code-owned rule supply correction instructions. Both responses pass the same strict validators. A correction cannot relabel a failed JSON-configuration interface as direct. If the corrected result honestly reports unknown I/O, supported metadata remains reviewable and the partial result is not cached. Authentication, network and provider failures do not trigger correction. Invalid responses are never cached; successful corrected responses record their attempt count and finite initial diagnostic without retaining the rejected candidate. Expired callers cannot release a source-read slot while its bounded background read is still running.

The cited `headless` boolean describes an established noninteractive scientific interface. An omitted value means that capability was not established. It does not create an execution binding, supply an image or grant publication/execution permissions. Scientific data inputs and outputs are distinguished from HTTP/UI plumbing and transport flags.

For a headless draft, Auto-fill searches the inspected sources for units on every numeric scalar, array item, nested property and declared binary numeric payload. The canonical dimensionless spelling is `1`, used only when supported. Homogeneous array items may inherit declared array/port units; object properties do not. Unknown units remain omitted with a field-specific review warning. These missing details do not discard otherwise valid draft metadata; the publication boundary checks completeness before submission.

FITS and HDF5 content declarations use a separate `fileSchema` object. `nestedSchema` continues to describe the JSON value or file reference. A nested file value may declare `fileSchema` directly or under `x-trail.fileSchema`; unequal duplicates are invalid. Source-supported declarations retain HDUs, headers, columns, dimensions, dtypes, units, required constants/enums, or HDF5 dataset/group paths and attributes. The descriptor is bounded to 32 KiB, 64 members and 32 axes. A filename extension does not establish these properties, and the descriptor alone does not certify the bytes of a user file. Missing file structure remains an actionable review gap.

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
