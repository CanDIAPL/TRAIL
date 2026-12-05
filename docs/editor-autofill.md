# Typed editor, static-source autofill and output handoffs

The schema remains version 1. TRAIL 0.0.1 keeps generation separate from execution: installed adapters are the only executable tools, and the service recompiles every submitted graph. The initial astronomy runtime uses the existing Cutout and AstroPhot adapters. Other registered tools can supply typed metadata for composition and review; they need a deliberately installed adapter before they can run.

## Port catalogue and authoritative graph validation

`GET /api/types` returns 31 presets: 12 general values and 19 astronomy formats or concepts. Each preset contains `id`, `label`, `category`, `baseType` and a `port` object to copy into a declaration. A name and preset are sufficient for ordinary input/output registration. Units, semantic type, media type and nested schema are optional advanced constraints.

General base types are string, integer, number, boolean, object, array, argv, file, directory, table, json and any. Astronomy presets cover FITS images, cubes, spectra and catalogues; CSV, VOTable, Parquet and JSON catalogues; light curves, sky coordinates, regions, MOCs, fit results, time series, quantities, WCS, masks and PSFs. These are data descriptions. An argv port contains a list of arguments as data; it does not grant shell execution.

Connections run from outputs to inputs. Equal base types work; the catalogue also exposes directed widening such as integer to number and argv to array. A constrained input requires the output to guarantee the same semantic type, media type, units and nested schema. There is no implicit file conversion or unit conversion. Nested schemas currently require exact equality. Unknown cardinality remains invalid; an optional output cannot satisfy a required nonoptional input. The browser can color a wire immediately, but the server is authoritative.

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

Every submitted connection retains its index, including duplicate bindings and cycles. `valid` means that the real compiler accepts the graph; `runnable` additionally requires every task to match an installed adapter's full contract. Neither validation nor generation executes a task. The editor retains invalid connections for correction and blocks generation or submission until current authoritative validation permits the action. The job endpoint independently repeats the checks.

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

No URL, access token, executable, import path or provider endpoint is accepted. Public GitHub source is fetched anonymously. Private source requires both a deployment allowlist in `TRAIL_AUTOFILL_PRIVATE_REPOSITORIES` and a separate `TRAIL_AUTOFILL_REPOSITORY_TOKEN_FILE` credential. The personal Copilot credential is never used as a general repository-read credential.

The source reader verifies the immutable commit, its tree and each selected Git blob. It selects static source and documentation across supported languages, without checkout, imports, package installation, hooks or code execution. Each analysis reads at most 24 text files, 32 KiB per file and 256 KiB total; recursive metadata responses are limited to 4 MiB. Symlinks, submodules, known credential filenames, vendored dependencies and data trees are excluded. The response identifies bounded coverage and omissions. This is a source sample, not a claim to have inspected every repository file.

The packaged official `@github/copilot-sdk` version is locked to 1.0.14. Its native helper requires a supported Node runtime; the container supplies Node 22. A fresh temporary directory, empty SDK mode, explicit account token, disabled logged-in-user reuse, disabled tools, disabled repository instructions and a deny-all permission callback isolate each analysis. Repository text is untrusted prompt data. The model returns only typed port suggestions, invocation mode, evidence file/line ranges and uncertainty notes. Server validation rejects executable fields, unknown shapes and evidence outside inspected files. Human review remains required.

The configured model is `gpt-6-luna`. The user-facing requested mode is `instant`; the actual provider effort is `none`, which must appear in the account's advertised supported efforts. Literal `instant` is not sent as an undocumented effort. There is no fallback to another model or a thinking effort. When supplied by the SDK response, `responseReasoningEffort` records the observed effort; null means it was not supplied. The current [official CLI configuration reference](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-config-dir-reference) documents `none` among the supported reasoning levels.

`GET /api/autofill/status` checks model/effort availability without generating a suggestion and caches that account check for five minutes. It returns `requestedMode`, actual `effort`, `available`, `verified`, `reviewRequired`, source mode and cache scope. Failures are explicit; finite provider diagnostics never return raw SDK exception text, headers, tokens or source content.

Validated suggestions are cached by authenticated owner, repository, immutable commit, subdirectory, schema/prompt version and provider configuration. The durable SQLite cache holds at most 256 suggestions and omits source bodies and credentials. Matching requests share one operation; cancelling a browser request does not cancel another consumer's identical operation. At most two analyses run concurrently, with at most eight pending keys and a five-second slot wait. Errors are not cached as suggestions. Source reads have a 45-second budget, SDK suggestion processes a 120-second bound, and status processes a 45-second bound. The gateway should allow 180 seconds for an analysis request while retaining its own abort handling.

## Completed outputs and SILKEN

Each job detail slice exposes `outputOptions` containing server-selected `taskId`, `outputName`, `artifactId`, label, kind, availability and an unavailable reason. These options contain no artifact paths. A completed task can expose outputs even when a downstream task or its parent job failed. Running or failed tasks cannot issue output handoffs. Historical cutout records without a verified shared file path remain unavailable until a trusted runtime refresh supplies the actual path.

The browser selects an offered output using:

```text
POST /api/jobs/{jobId}/handoffs
```

```json
{"schemaVersion":1,"sliceId":"slice-00000","taskId":"fit","outputName":"fit","artifactId":"<64 lowercase hex characters from outputOptions>"}
```

The response is `201` with `{schemaVersion:1,id,expiresAt,kind}`. The ID is random, opaque and owner-bound; expiry is 900 seconds. Multiple file outputs require explicit artifact selection. The service reads only trusted completed records and accepts no browser-provided path or URL. Supported plottable kinds are image and table; multidimensional FITS data follows SILKEN's cube-review flow. Opaque fit-result JSON is not itself treated as a file.

The receiving SILKEN gateway resolves `GET /api/handoffs/silken/{id}` using its service bearer and the same authenticated issuer/subject. Resolution rechecks task completion and descriptor identity and can be retried until expiry. The response contains the selected server-side ARC path and bounded metadata. SILKEN independently validates the authenticated owner's filesystem access and imports the file through its existing storage API before attaching it to the current workspace. The browser navigates only to the fixed `/workspace/app/index.html?trail_import=<id>` receiver; it cannot redirect the receiver to another URL or choose an arbitrary file path.

## Runtime credential configuration

The dedicated GitHub repository secret is named `TRAIL_COPILOT_TOKEN`. Credential materialization is an explicit deployment action through the protected staging operator; PR/test workflows never receive it. The Arbutus Compose file mounts `/opt/trail-staging/secrets/copilot-token` read-only as `/run/secrets/trail-copilot-token`. The host file must exist, contain the dedicated token, and be readable only by the runtime UID/GID 65532 (for example mode 0400). `TRAIL_COPILOT_TOKEN_FILE` points at that mount. Never pass this credential as a Docker build argument or bake it into source, image layers or generated wrappers.

Local deployments may omit Copilot configuration and still compile/run installed tools. If they enable it, they must install the locked helper dependencies and mount their own runtime secret. The generic Compose example does not automatically mount a personal credential. Private repository reading is a separate, explicitly scoped configuration and is disabled by default.
