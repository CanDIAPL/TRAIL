# Pipeline composition and execution

## Automation and execution backends

Generation and orchestration are separate APIs. The generic compiler facade resolves an installed AutomationBackend; the job coordinator hands a typed ExecutionRequest to a PipelineExecutor. Requests cannot name a Python module, executable, or uninstalled backend.

The first installed backend is **pipetask**, using the real LSST pipetask implementation and Butler. Its generator emits PipelineTaskConnections, PipelineTaskConfig, and PipelineTask.run classes plus a pipeline document. Its executor creates a separate Butler repository per independent slice, builds a saved quantum graph, and executes that graph through the pipetask CLI. There is no substitute executor or fallback that bypasses pipetask.

Engine-specific generation lives in automation/pipetask.py; Butler setup and process execution live in backends/pipetask.py and backends/pipetask_worker.py. Typed tool contracts, reviewed adapter registration, authentication, job storage, and lifecycle coordination are independent of those modules. Adding another backend requires an explicit reviewed deployment change, implementing both interfaces and the associated dependency tests.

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

Every Array requires a recursive item contract. `Array[Integer]` is `{"type":"array","nestedSchema":{"type":"array","items":{"type":"integer"}}}`. Replace the item with `{"type":"string"}` for `Array[String]`, or another complete array schema for nested arrays. Missing items, empty-schema items, and `items:true` are invalid declarations. The Array… construction preset stays an incomplete draft until its items are chosen; saving, generation, and execution require a complete type. Deliberate Array[JSON]/Array[Any] uses an explicit full JSON union and marker described in [array contracts](array-contracts.md); it is never inferred as a fallback for unknown items.

`Array[Float64]` uses `{"type":"array","nestedSchema":{"type":"array","items":{"type":"number","x-trail":{"dtype":"float64"}}}}`; Float32 uses `float32`. Number without this annotation has unspecified precision. Float32 can flow to Float64, but Float64 cannot flow to Float32 and a generic Number or Integer cannot promise a fixed float precision. No value is cast or rounded. Validation checks exact representability of parsed JSON numbers, including every nested item, before ingest, adapter input, output publication, and generated output wrapping. This describes JSON values; it never claims to inspect the numeric dtype inside a FITS file or another file reference.

An array is one argument value. `cardinality:"one"` with `Array[String]` means one list of strings; `many` adds a separate outer list of those whole arrays. Item nullability is explicit, such as `"items":{"type":["integer","null"]}`, and is independent of a nullable whole port. Empty arrays satisfy declared item constraints but provide no evidence for inferring an item type. Errors identify the first offending index or object key; Boolean values are not integers or numbers. Known object properties and required fields remain enforced inside arrays. See [array contracts](array-contracts.md) for precision boundaries and unsupported schema behavior.

### Nested output connections

Keep the output's main dot to connect its entire value, or expand its fields and connect any nested object, array, element, or leaf. Several outgoing wires may select the whole output and different descendants simultaneously, including several inputs on one destination task. The wrapper selects each value automatically; adapters receive their declared arguments, without having to parse the root manifest.

~~~json
{"from":{"task":"astrophot","output":"fit","path":["artifacts","images",0,"path"]},"to":{"task":"imageTool","input":"image"}}
~~~

`from.path` is a literal JSON token array relative to the named output. A string is an own object key, and an integer is an array index. For example `["a.b","a/b","~","","0",0]` preserves every key exactly; it is neither a dotted expression nor executable code. Omit `path`, or use `[]`, to retain the old whole-output connection. An input still accepts one connection, while a source accepts independent outgoing connections up to the graph's existing edge limit.

Known fields use their declared `nestedSchema`. An unknown or dynamic path requires an explicit `from.projection` declaration, for example `{"type":"number"}`. The supported constraints are `type`, `cardinality`, `required`, `nullable`, `units`, `semanticType`, `mediaType`, and `nestedSchema`; a declaration cannot contradict a known field. The wrapper checks the selected value and destination type before invoking the installed adapter. Selecting a missing property or array element fails with the source and path, even for an optional destination. Present `false`, `0`, `null`, `[]`, and `{}` are preserved. JSON null requires a `json`/`any` destination or `nullable:true`; it is distinct from absence and optionality.

Paths support up to 128 tokens and 32 KiB of serialized selector data. JSON values and nested schemas permit structural depth 320 within existing request/port byte limits. Schema traversal supports `properties`, `items`, `prefixItems`, and a single type plus `null`; unresolved references, complex unions, and unspecified additional properties remain unknown and require a declaration. No external schema is fetched. A schema node can annotate a physical string/object with `"x-trail":{"type":"file","semanticType":"image","mediaType":"application/fits"}` so a file path or descriptor connects to the appropriate file port without pretending its JSON representation is another primitive. Only the selected node's annotations apply; parent units and astronomy labels do not leak into descendants.

The SILKEN integration retains the original fit summary (`step_id`, `stepId`, `target`, `converged`, `message`, `chi2_ndf`, `provenance`) and adds `fit.artifacts.images` and `fit.artifacts.tables` from the same authenticated completed-step response. Each entry preserves the actual descriptor and ARC path. Image paths are FITS files; table paths are CSV catalogues. These groups do not run science, read files, or invent model parameters. Fitted parameter rows remain in the real CSV and any existing table descriptor. Historical stored fits can lack these additive groups; selecting a missing historical path reports that absence. Existing whole-fit graphs remain valid when they omit the newly documented output schema, and run validation fills that schema only from the installed adapter's explicitly compatible declaration.

See [nested output wiring](nested-output-wiring.md) for the serialized contract, runtime guarantees, and examples.

The `/launch/trail` single-page workspace contains wrapper, pipeline, and run tabs. Its graph editor keeps incompatible wires visible for correction, while the authoritative compiler and run endpoint reject invalid graphs. Registered metadata remains distinct from an installed execution adapter; a descriptive tool card does not grant permission to execute repository code. See [the editor, autofill, and handoff contract](editor-autofill.md) for port rules, gateway authentication, source-reading limits, and the completed-output flow.

The run endpoint accepts the same declared graph as the compiler and executes it over independent slices. Each task must exactly match an installed adapter's input/output names, base types, and cardinalities. The service recompiles the declaration; callers cannot upload generated source. Installing another astronomy tool requires a reviewed adapter implementation. No survey-specific ports or sky coordinates are required by the generic run API.

## Generic graph runs

`POST /api/jobs` accepts `{schemaVersion:1, pipeline:<declared graph>, name?, slices:[{id?, parameters?, inputs?}]}`. parameters maps task IDs to data-only configuration objects. inputs maps task IDs and explicit external input names to JSON values. Each required external input must be supplied for every slice, and the service checks its declared type and cardinality before ingesting it. File values are references or manifests whose access checks belong to the installed adapter; they never become import paths or shell commands.

Authenticated identity, jobId, sliceId, and taskId are injected by the server and cannot be overridden by parameters. A slice's output map is keyed first by task ID and then output name. Repeated uses of the same adapter have distinct task state, idempotency keys, and datasets. The request is limited to one MiB and 1–1000 slices; larger tables should be submitted as multiple jobs or referenced through an approved dataset adapter.

`examples/numeric-job.json` connects two uses of `example.numeric.scale.v1`. The first task multiplies each external number by two; the second multiplies that output by three. Its two slices produce 18 and 24. Install the example adapter from `examples/adapters/numeric` to enable it; it is not bundled into the production container. No coordinates, survey inputs, SILKEN callbacks, or external astronomy service are involved.

Automation and execution remain separate actions: compiling a graph does not submit a job. The generic runner ingests declared external values, executes the actual dependency graph, and verifies every declared output dataset. Send `Idempotency-Key` to deduplicate submissions: the same owner, key, and body return the original job; a changed body with the same key returns HTTP 409.

## Installed adapters and optional integrations

New tools register typed inputs, outputs, and an ordinary Python callable through the `candiapl.trail.adapters` package entry-point group. The callable accepts `parameters` plus the declared input names and returns exactly the declared output names. `examples/adapters/numeric` is a complete installable example. Installing a reviewed adapter package extends the registry without changing TRAIL's compiler, scheduler, or API. Requests cannot install code or provide an import path.

An adapter that creates a remote step can also register `cancel(*, state, identity)`. The core calls that handler only for an existing step ID and preserves the explicit `confirmed`, `requested`, or `unconfirmed` cleanup result. The handler owns the remote service's protocol and credentials. A stored remote ID with no enabled cleanup handler remains visibly unconfirmed; the core never silently assumes that worker stopped. Local callables need no remote cleanup handler.

An integration groups adapters, optional shorthand presets, and a readiness function using an installed `candiapl.trail.integrations` entry point. Its provider returns `trail.registry.Integration`; each preset expands data into the same graph-and-slices representation. Deployment administrators explicitly select provider IDs with `TRAIL_INTEGRATIONS`; the default is empty. Installing a provider alone does not enable it, and browser requests cannot select providers. The core does not import disabled integrations.

The bundled `silken` provider lives entirely in `src/trail/integrations/silken`. It registers the existing cutout and AstroPhot adapters, their callback cleanup handler, and the `astrophot` shorthand preset. Its public adapter IDs and existing request/job state formats stay unchanged. A separate integration can add its own tools, presets, and readiness checks without editing this module or the core.

## Primary references

- JJ's [pipetask-toy](https://github.com/ijiraq/pipetask-toy), demonstrating real Butler/qgraph execution.
- Rubin [PipelineTask documentation](https://pipelines.lsst.io/modules/lsst.pipe.base/creating-a-pipelinetask.html) and [pipetask CLI](https://pipelines.lsst.io/modules/lsst.ctrl.mpexec/pipetask.html).
- Connor's [AstroPhot-tool](https://github.com/CanDIAPL/AstroPhot-tool) headless FITS/JSON wrapper.
