<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="branding/masters/trail-full-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="branding/masters/trail-full-light.png">
    <img src="branding/masters/trail-full-light.png" alt="TRAIL — Task Routing, Automation, and Integration Layer" width="800">
  </picture>
</h1>

TRAIL takes its name from [Trail](https://publications.gc.ca/collections/collection_2013/aac-aafc/agrhist/A53-1672-1983-eng.pdf#page=11), an applecrab variety developed at the Central Experimental Farm in Ottawa, continuing CanDIAPL's Canadian apple naming tradition.

A generic **astronomy pipeline orchestrator** with a separate deterministic **automation library** for CanDIAPL. Developers declare typed inputs, outputs, and connections; the system generates tool wrappers and tracks their execution.

Source repository: [CanDIAPL/TRAIL](https://github.com/CanDIAPL/TRAIL).

Developers describe a graph using ordinary values, objects, tables, and files. The automation library generates readable Python and an execution manifest without running the graph. The orchestrator manages ownership, independent slices, dependencies, cancellation, and published outputs through a named execution-backend interface. Tool declarations do not require a particular survey, instrument, dataset format, or user interface.

TRAIL, MMP, and SILKEN are separate tools. MMP can provide a developer interface and authenticated gateway; SILKEN can provide astronomy data, execution adapters, and viewers. Either is an optional integration. TRAIL's core can run an independently installed tool without either application or any SILKEN callback configuration.

## Automation and execution backends

Generation and orchestration are separate APIs. The generic compiler facade resolves an installed AutomationBackend; the job coordinator hands a typed ExecutionRequest to a PipelineExecutor. Requests cannot name a Python module, executable, or uninstalled backend.

The first installed backend is **pipetask**, using the real LSST pipetask implementation and Butler. Its generator emits PipelineTaskConnections, PipelineTaskConfig, and PipelineTask.run classes plus a pipeline document. Its executor creates a separate Butler repository per independent slice, builds a saved quantum graph, and executes that graph through the pipetask CLI. There is no substitute executor or fallback that bypasses pipetask.

Engine-specific generation lives in automation/pipetask.py; Butler setup and process execution live in backends/pipetask.py and backends/pipetask_worker.py. Typed tool contracts, reviewed adapter registration, authentication, job storage, and lifecycle coordination are independent of those modules. Adding another backend requires an explicit reviewed deployment change, implementing both interfaces and the associated dependency tests.

## Development

Python 3.12 or newer is required. The reproducible staging runtime uses requirements.lock, including lsst-ctrl-mpexec==30.0.12 and pinned Butler/PipelineTask dependencies.

~~~bash
python -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
.venv/bin/python -m pip install --no-deps -e . ./examples/adapters/numeric
.venv/bin/python -m unittest discover -s tests -v
~~~

The integration tests create actual Butler repositories, save real two-quantum graphs, and execute them with pipetask. A separately installed numeric adapter runs a two-step graph over two slices with no enabled SILKEN integration or callback settings. Additional tests explicitly enable SILKEN and use a clearly marked HTTP science-worker double to prove cutout dependency and cleanup behavior. Those tests do not claim a real CANFAR session or scientific fit; staging verification additionally exercises the real tools and their user interfaces.

### Commit versions

TRAIL uses the same Husky commit-prefix convention as SILKEN and MMP. Install the developer hooks once with Node.js 18 or newer:

~~~bash
npm ci
npm run check:version
npm run test:version
~~~

The private npm package supplies developer hooks. The application is installed and executed as a Python package.

| Commit subject | Version change |
| --- | --- |
| `patch: Fix a defect` | `0.0.1` → `0.0.2` |
| `minor(science): Add a capability` | `0.0.1` → `0.1.0` |
| `major: Change a contract` | `0.0.1` → `1.0.0` |
| Other prefixes | Keep the current version |

Prefixes are case-insensitive and may include a scope. After the commit, Husky updates `pyproject.toml`, `src/trail/__init__.py`, `package.json`, and both root versions in `package-lock.json`, then amends that same commit. It leaves unrelated staged paths alone. The check command and CI reject mismatched versions.

An ordinary amend or reused commit message does not increment again. Set `CC_FORCE_VERSION_BUMP=1` to request an increment during an amend, `SKIP_VERSION_BUMP=1` to preserve an explicit release version, or `HUSKY=0` to disable hooks for an automated operation. `git commit --no-verify` alone does not disable Git's post-commit hook. If version files have pending edits, the hook reports the skipped bump and leaves those edits intact.

The initial release was **0.0.1**. The current **0.0.3** source brings the visual pipeline workspace, nested output selection, recursively typed arrays, typed AstroPhot artifact paths, and repository Auto-fill with request-scoped connected-GitHub access together. Creating a commit does not create a release tag or deploy the service; staging activation remains a separate action.

## Compiler API

All private API routes require a server credential in Authorization: Bearer … plus x-candiapl-issuer and x-candiapl-subject. An authenticated server gateway verifies the user and sets those headers; browsers never receive the service token. The staging integration uses MMP and SILKEN as gateways, while other deployments may supply their own trusted gateway.

| Route | Purpose |
| --- | --- |
| GET /healthz | Non-sensitive service/runtime health |
| GET /api/build-info | Version, source commit, and compiler schema version |
| GET /api/adapters | Installed, approved adapters with their I/O declarations |
| GET /api/types | Canonical general and astronomy port presets and compatibility rules |
| POST /api/validate-pipeline | Diagnose every submitted connection and report execution readiness |
| GET /api/autofill/status | Verify the configured Copilot model and effort without inference |
| POST /api/autofill | Suggest reviewed I/O metadata from an authorized immutable repository revision |
| POST /api/compile | Compile one declared task |
| POST /api/compile-pipeline | Validate and compile a declared DAG |
| POST /api/jobs | Execute a declared graph with independent slices, or an enabled integration preset |
| GET /api/jobs | Owner-scoped runs |
| GET /api/jobs/{id} | Per-slice steps, artifacts, and results |
| GET /api/jobs/{id}/events | Current incremental slice state |
| DELETE /api/jobs/{id} | Cancel unfinished slices and their active remote steps |
| POST /api/jobs/{id}/handoffs | Issue an owner-bound opaque handoff for a selected completed output |
| GET /api/handoffs/silken/{id} | Resolve that handoff for an authenticated receiving gateway |

`examples/numeric-job.json` contains an independent numeric graph. Its `pipeline` object can also be sent to the graph compiler. The optional SILKEN example is in `examples/astrophot-pipeline.json`, with generated source and YAML in `examples/compiled-astrophot.json`. The externalInputs list explicitly names every required input that must be ingested into Butler before a general graph executes. Unwired required inputs, cycles, incompatible types/units/cardinalities, and multiply bound inputs are rejected.

The generic compiler accepts at most 16 tasks and 64 edges. The pipetask backend maps those ordinary typed ports to StructuredDataDict envelopes {"schemaVersion":1,"value":…} so primitive, array, and object values retain their type when crossing Butler. The generated wrapper reads and unwraps each distinct source dataset once per consuming task, then extracts and validates the selected values before calling the installed function. Collections and file artifacts remain server-managed.

### Concrete array item types

Every Array requires a recursive item contract. `Array[Integer]` is `{"type":"array","nestedSchema":{"type":"array","items":{"type":"integer"}}}`. Replace the item with `{"type":"string"}` for `Array[String]`, or another complete array schema for nested arrays. Missing items, empty-schema items, and `items:true` are invalid declarations. The Array… construction preset stays an incomplete draft until its items are chosen; saving, generation, and execution require a complete type. Deliberate Array[JSON]/Array[Any] uses an explicit full JSON union and marker described in [array contracts](docs/array-contracts.md); it is never inferred as a fallback for unknown items.

`Array[Float64]` uses `{"type":"array","nestedSchema":{"type":"array","items":{"type":"number","x-trail":{"dtype":"float64"}}}}`; Float32 uses `float32`. Number without this annotation has unspecified precision. Float32 can flow to Float64, but Float64 cannot flow to Float32 and a generic Number or Integer cannot promise a fixed float precision. No value is cast or rounded. Validation checks exact representability of parsed JSON numbers, including every nested item, before ingest, adapter input, output publication, and generated output wrapping. This describes JSON values; it never claims to inspect the numeric dtype inside a FITS file or another file reference.

An array is one argument value. `cardinality:"one"` with `Array[String]` means one list of strings; `many` adds a separate outer list of those whole arrays. Item nullability is explicit, such as `"items":{"type":["integer","null"]}`, and is independent of a nullable whole port. Empty arrays satisfy declared item constraints but provide no evidence for inferring an item type. Errors identify the first offending index or object key; Boolean values are not integers or numbers. Known object properties and required fields remain enforced inside arrays. See [array contracts](docs/array-contracts.md) for precision boundaries and unsupported schema behavior.

### Nested output connections

Keep the output's main dot to connect its entire value, or expand its fields and connect any nested object, array, element, or leaf. Several outgoing wires may select the whole output and different descendants simultaneously, including several inputs on one destination task. The wrapper selects each value automatically; adapters receive their declared arguments, without having to parse the root manifest.

~~~json
{"from":{"task":"astrophot","output":"fit","path":["artifacts","images",0,"path"]},"to":{"task":"imageTool","input":"image"}}
~~~

`from.path` is a literal JSON token array relative to the named output. A string is an own object key, and an integer is an array index. For example `["a.b","a/b","~","","0",0]` preserves every key exactly; it is neither a dotted expression nor executable code. Omit `path`, or use `[]`, to retain the old whole-output connection. An input still accepts one connection, while a source accepts independent outgoing connections up to the graph's existing edge limit.

Known fields use their declared `nestedSchema`. An unknown or dynamic path requires an explicit `from.projection` declaration, for example `{"type":"number"}`. The supported constraints are `type`, `cardinality`, `required`, `nullable`, `units`, `semanticType`, `mediaType`, and `nestedSchema`; a declaration cannot contradict a known field. The wrapper checks the selected value and destination type before invoking the installed adapter. Selecting a missing property or array element fails with the source and path, even for an optional destination. Present `false`, `0`, `null`, `[]`, and `{}` are preserved. JSON null requires a `json`/`any` destination or `nullable:true`; it is distinct from absence and optionality.

Paths support up to 128 tokens and 32 KiB of serialized selector data. JSON values and nested schemas permit structural depth 320 within existing request/port byte limits. Schema traversal supports `properties`, `items`, `prefixItems`, and a single type plus `null`; unresolved references, complex unions, and unspecified additional properties remain unknown and require a declaration. No external schema is fetched. A schema node can annotate a physical string/object with `"x-trail":{"type":"file","semanticType":"image","mediaType":"application/fits"}` so a file path or descriptor connects to the appropriate file port without pretending its JSON representation is another primitive. Only the selected node's annotations apply; parent units and astronomy labels do not leak into descendants.

The SILKEN integration retains the original fit summary (`step_id`, `stepId`, `target`, `converged`, `message`, `chi2_ndf`, `provenance`) and adds `fit.artifacts.images` and `fit.artifacts.tables` from the same authenticated completed-step response. Each entry preserves the actual descriptor and ARC path. Image paths are FITS files; table paths are CSV catalogues. These groups do not run science, read files, or invent model parameters. Fitted parameter rows remain in the real CSV and any existing table descriptor. Historical stored fits can lack these additive groups; selecting a missing historical path reports that absence. Existing whole-fit graphs remain valid when they omit the newly documented output schema, and run validation fills that schema only from the installed adapter's explicitly compatible declaration.

See [nested output wiring](docs/nested-output-wiring.md) for the serialized contract, runtime guarantees, and examples.

The `/launch/trail` single-page workspace contains wrapper, pipeline, and run tabs. Its graph editor keeps incompatible wires visible for correction, while the authoritative compiler and run endpoint reject invalid graphs. Registered metadata remains distinct from an installed execution adapter; a descriptive tool card does not grant permission to execute repository code. See [the editor, autofill, and handoff contract](docs/editor-autofill.md) for port rules, gateway authentication, source-reading limits, and the completed-output flow.

The run endpoint accepts the same declared graph as the compiler and executes it over independent slices. Each task must exactly match an installed adapter's input/output names, base types, and cardinalities. The service recompiles the declaration; callers cannot upload generated source. Installing another astronomy tool requires a reviewed adapter implementation. No survey-specific ports or sky coordinates are required by the generic run API.

## Generic graph runs

POST /api/jobs accepts {schemaVersion:1, pipeline:<declared graph>, name?, slices:[{id?, parameters?, inputs?}]}. parameters maps task IDs to data-only configuration objects. inputs maps task IDs and explicit external input names to JSON values. Each required external input must be supplied for every slice, and the service checks its declared type and cardinality before ingesting it. File values are references or manifests whose access checks belong to the installed adapter; they never become import paths or shell commands.

Authenticated identity, jobId, sliceId, and taskId are injected by the server and cannot be overridden by parameters. A slice's output map is keyed first by task ID and then output name. Repeated uses of the same adapter have distinct task state, idempotency keys, and datasets. The request is limited to one MiB and 1–1000 slices; larger tables should be submitted as multiple jobs or referenced through an approved dataset adapter.

`examples/numeric-job.json` connects two uses of `example.numeric.scale.v1`. The first task multiplies each external number by two; the second multiplies that output by three. Its two slices produce 18 and 24. Install the example adapter from `examples/adapters/numeric` to enable it; it is not bundled into the production container. No coordinates, survey inputs, SILKEN callbacks, or external astronomy service are involved.

Automation and execution remain separate actions: compiling a graph does not submit a job. The generic runner ingests declared external values, executes the actual dependency graph, and verifies every declared output dataset. Send `Idempotency-Key` to deduplicate submissions: the same owner, key, and body return the original job; a changed body with the same key returns HTTP 409.

## Installed adapters and optional integrations

New tools register typed inputs, outputs, and an ordinary Python callable through the `candiapl.trail.adapters` package entry-point group. The callable accepts `parameters` plus the declared input names and returns exactly the declared output names. `examples/adapters/numeric` is a complete installable example. Installing a reviewed adapter package extends the registry without changing TRAIL's compiler, scheduler, or API. Requests cannot install code or provide an import path.

An adapter that creates a remote step can also register `cancel(*, state, identity)`. The core calls that handler only for an existing step ID and preserves the explicit `confirmed`, `requested`, or `unconfirmed` cleanup result. The handler owns the remote service's protocol and credentials. A stored remote ID with no enabled cleanup handler remains visibly unconfirmed; the core never silently assumes that worker stopped. Local callables need no remote cleanup handler.

An integration groups adapters, optional shorthand presets, and a readiness function using an installed `candiapl.trail.integrations` entry point. Its provider returns `trail.registry.Integration`; each preset expands data into the same graph-and-slices representation. Deployment administrators explicitly select provider IDs with `TRAIL_INTEGRATIONS`; the default is empty. Installing a provider alone does not enable it, and browser requests cannot select providers. The core does not import disabled integrations.

The bundled `silken` provider lives entirely in `src/trail/integrations/silken`. It registers the existing cutout and AstroPhot adapters, their callback cleanup handler, and the `astrophot` shorthand preset. Its public adapter IDs and existing request/job state formats stay unchanged. A separate integration can add its own tools, presets, and readiness checks without editing this module or the core.

## Optional SILKEN integration: first astronomy test case

Enable `TRAIL_INTEGRATIONS=silken` and configure the fixed callback URL and token to use this integration. AstroPhot is the first end-to-end test case, rather than a required TRAIL dependency:

1. Submit one CanDIAPL FITS cutout slice for the selected sky coordinate.
2. Wait for that slice's outputs.
3. Submit Connor's headless AstroPhot-tool fit against that slice's images.
4. Expose model/residual FITS and numeric results to SILKEN as they become available.

Each coordinate has isolated state and output storage. A failed cutout prevents its dependent fit from running; other slices can finish independently. `examples/generic-job.json` expresses this pipeline as a generic graph. The shorthand below expands to the same representation inside `integrations/silken/preset.py`.

### AstroPhot preset request

~~~json
{
  "schemaVersion": 1,
  "pipeline": "astrophot",
  "name": "Selected galaxies",
  "targets": [
    {"id": "row-1", "ra": 202.4696, "dec": 47.1952, "width_arcsec": 60, "height_arcsec": 40}
  ],
  "cutout": {
    "images": [{"type": "hips", "hips_id": "CDS/P/PanSTARRS/DR1/g"}],
    "pixels": 256
  },
  "astrophot": {
    "models": [{"name": "galaxy", "type": "sersic galaxy model"}],
    "calibration": {"mode": "estimated", "acknowledged": true, "psf_fwhm_arcsec": 1.2}
  }
}
~~~

One AstroPhot preset request accepts 1–1000 coordinates, 1–16 source images, and 1–32 scene models. Sources can be HiPS surveys, authorized FITS paths, or indexed owned datasets, with final source and scientific validation performed again by SILKEN.

Estimated calibration must be explicitly acknowledged. It is a convenience for exploratory fitting, not measured instrument calibration. Provided variance, mask, and PSF artifacts should be used for calibrated science. No calibration is silently invented by this service.

### SILKEN callback boundary

The trusted adapters call the fixed TRAIL_CALLBACK_URL, never a URL from a job:

~~~text
POST   /api/trail/service/steps
GET    /api/trail/service/steps/{id}
DELETE /api/trail/service/steps/{id}
~~~

The submitted body is {adapter,target,cutout,astrophot,inputs,idempotencyKey}. The per-step key derives from the parent job, slice, task, and adapter. A step result reports pending|queued|running|completed|failed|cancelled, and completed outputs must be exactly {"cube":{…}} or {"fit":{…}}. The cube's full target must match the fit's target. SILKEN resolves the opaque cube.step_id against its owner-scoped manifest; it does not trust caller-supplied artifact paths.

CADC credentials remain in SILKEN. The pipeline process sees the server callback token through its environment and carries only authenticated identity identifiers and data configuration into the Butler graph. Tokens are never embedded in generated Python, pipeline YAML, job JSON, or browser responses.

## Security design

- Metadata identifiers are bounded, ASCII, and checked against Python keywords, task attributes, and compiler-local names.
- Descriptions/defaults are encoded as Python AST/string literals; inputs cannot insert statements.
- Neither source generation nor execution accepts Python source, shell commands, import paths, pickle files, or serialized code.
- Executable adapters come from a deployment-controlled registry. The compiler's adapter ID is not a Python import path.
- Installed extensions use the candiapl.trail.adapters package entry-point group, return reviewed Adapter objects, and pass explicit signature introspection. Installing such a package is an administrator/deployment action, not a browser API.
- Generated code imports only fixed libraries and the trusted dispatch layer. The runner uses argument-array subprocess calls with shell=False.
- Job storage is private, owner-scoped, and persistent. Exact identities derive from a verified service credential plus issuer/subject; changing untrusted headers without that credential cannot access jobs.
- Callback redirects are rejected, remote callbacks require HTTPS, payloads and concurrency are bounded, and artifacts reject traversal/symlink escapes.
- JSON configuration is quoted again for PEX overrides because PEX interprets override strings as literals. A real qgraph test covers the boundary.
- The service runs as an unprivileged container with a read-only root filesystem, limited resources, and a writable private state volume.

## Staging deployment

The service listens on port **8000**, using host networking behind the existing Arbutus security group and host firewall. The process runs as UID/GID 65532 and private state uses mode 0700. The current staging deployment explicitly enables the SILKEN integration. MMP mounts TRAIL's non-sensitive single-page UI at `/launch/trail` and lists it at `/tools/trail`; wrapper generation, graph editing, and run monitoring share that page.

TRAIL does not implement standalone browser sign-in. An authenticated gateway is needed to expose private APIs to a browser. Configure `TRAIL_UI_API_PATH`, `TRAIL_UI_JOBS_PATH`, `TRAIL_UI_SESSION_PATH`, `TRAIL_UI_OUTPUT_PATH`, and `TRAIL_UI_TOOLS_PATH` as deployment-only, fixed same-origin paths. Staging uses `/api/pipeline-builder`, `/api/pipeline-builder/jobs`, `/api/session`, `/workspace`, and `/tools`, respectively. External origins, query strings, and traversal are rejected. With no API or jobs path configured, the page explains the gateway requirement and makes no private API requests. Service credentials stay on the server and are never inserted into the page.

The Python package is `trail`, installed from `candiapl-trail`; the command is `trail`. Service configuration uses `TRAIL_*` settings, and reviewed adapter extensions register through `candiapl.trail.adapters`. The deployment uses the `trail-staging` VM, SSH alias, and Compose project. The external `pipetask` command is the installed execution backend.

Job listing returns compact summaries. Detail and events endpoints accept offset/limit (default 100, maximum 200) and return totalSlices, sliceOffset, sliceLimit, and nullable nextOffset. A page may contain fewer slices when its artifacts approach the response size bound; follow nextOffset rather than assuming a fixed page size.

Terminal polling failures and step deadlines attempt authenticated cancellation of the known remote worker. The step ID and explicit remoteCleanup outcome remain visible if that cleanup cannot be confirmed. DELETE on a failed or cancelled job queues a bounded cleanup retry through the same worker pool; it never creates a new science run. The job monitor offers Retry remote cleanup for these runs. A queued retry is persisted across service restarts, and an unsuccessful attempt leaves the unresolved state available for another retry.

Configure a 32+ character `TRAIL_API_TOKEN` through the deployment secret mechanism. The optional SILKEN integration additionally needs its own independent `TRAIL_CALLBACK_TOKEN` and fixed `TRAIL_CALLBACK_URL`; neither is needed for an independent local adapter. deploy/env.example contains names only; deploy/compose.yaml supplies resource limits and a persistent volume. The worker coordinator must run in a single service process; slice concurrency is controlled by TRAIL_CONCURRENCY (default 2, maximum 8).

The activation health check at `/healthz` returns `status`, `version`, `build_commit`, `executor`, `pipetaskAvailable`, and readiness for explicitly enabled `integrations`. The SILKEN provider also supplies the existing `callbacksConfigured` field for staging compatibility. A ready staging deployment has status `ok`, the expected source SHA, executor `pipetask`, and both backend and SILKEN readiness true. A generic deployment with no enabled integrations has an empty readiness map and no SILKEN callback requirement. Set TRAIL_BUILD_COMMIT from the source revision during deployment. /api/build-info exposes the same revision under commit.

Arbutus provisioning and staging rollout are maintained separately under deploy/arbutus/. Production is outside this project's current rollout.

## Primary references

- JJ's [pipetask-toy](https://github.com/ijiraq/pipetask-toy), demonstrating real Butler/qgraph execution.
- Rubin [PipelineTask documentation](https://pipelines.lsst.io/modules/lsst.pipe.base/creating-a-pipelinetask.html) and [pipetask CLI](https://pipelines.lsst.io/modules/lsst.ctrl.mpexec/pipetask.html).
- Connor's [AstroPhot-tool](https://github.com/CanDIAPL/AstroPhot-tool) headless FITS/JSON wrapper.
