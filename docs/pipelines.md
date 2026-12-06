# Pipeline composition and execution

## Automation and execution backends

Generation and orchestration are separate APIs. The generic compiler facade resolves an installed AutomationBackend; the job coordinator hands a typed ExecutionRequest to a PipelineExecutor. Requests cannot name a Python module, executable, or uninstalled backend.

The first installed backend is **pipetask**, using the real LSST pipetask implementation and Butler. Its generator emits PipelineTaskConnections, PipelineTaskConfig, and PipelineTask.run classes plus a pipeline document. Its executor creates a separate Butler repository per independent slice, builds a saved quantum graph, and executes that graph through the pipetask CLI. There is no substitute executor or fallback that bypasses pipetask.

Engine-specific generation lives in automation/pipetask.py; Butler setup and process execution live in backends/pipetask.py and backends/pipetask_worker.py. Typed tool contracts, reviewed adapter registration, authentication, job storage, and lifecycle coordination are independent of those modules. Adding another backend requires an explicit reviewed deployment change, implementing both interfaces and the associated dependency tests.

## Compiler API

All private API routes require a server credential in Authorization: Bearer … plus x-candiapl-issuer and x-candiapl-subject. An authenticated server gateway verifies the user and sets those headers; browsers never receive the service token. Each deployment supplies its trusted gateway.

| Route | Purpose |
| --- | --- |
| GET /healthz | Non-sensitive service/runtime health |
| GET /api/build-info | Version, source commit, and compiler schema version |
| GET /api/adapters | Installed, approved adapters with their I/O declarations |
| GET /api/types | Canonical port presets and compatibility rules |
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
| POST /api/jobs/{jobId}/handoffs | Issue an owner-bound opaque handoff for a selected supported completed output |

`examples/numeric-job.json` contains an independent numeric graph. Its `pipeline` object can also be sent to the graph compiler. The externalInputs list explicitly names every required input that must be ingested into Butler before a general graph executes. Unwired required inputs, cycles, unresolved type mismatches, incompatible units/cardinalities, and multiply bound inputs are rejected. An explicitly acknowledged numeric mismatch is a warning and does not block an otherwise valid graph.

The generic compiler accepts at most 16 user-declared tasks and 64 edges. Separate connection converters add their generated internal tasks after that graph is validated. The pipetask backend maps those ordinary typed ports to StructuredDataDict envelopes {"schemaVersion":1,"value":…} so primitive, array, and object values retain their type when crossing Butler. The generated wrapper reads and unwraps each distinct source dataset once per consuming task, then extracts the selected values, applies any explicit connection converters, and validates the arguments before calling the installed function. Acknowledged numeric mismatches keep their values unchanged while retaining the other contract checks. Collections and file artifacts remain server-managed.

### Concrete array item types

Every Array requires a recursive item contract. `Array[Integer]` is `{"type":"array","nestedSchema":{"type":"array","items":{"type":"integer"}}}`. Replace the item with `{"type":"string"}` for `Array[String]`, or another complete array schema for nested arrays. Missing items, empty-schema items, and `items:true` are invalid declarations. The Array… construction preset stays an incomplete draft until its items are chosen; saving, generation, and execution require a complete type. Deliberate Array[JSON]/Array[Any] uses an explicit full JSON union and marker described in [array contracts](array-contracts.md); it is never inferred as a fallback for unknown items.

`Array[Float64]` uses `{"type":"array","nestedSchema":{"type":"array","items":{"type":"number","x-trail":{"dtype":"float64"}}}}`; Float32 uses `float32`. Number without this annotation has unspecified precision. Differing numeric declarations, including Float32 to Float64, offer an explicit converter or an acknowledged yellow connection that keeps the original values. Fixed-precision validation checks exact representability of parsed JSON numbers, including every nested item. An accepted converter can round to the chosen precision before destination validation; the validator itself never casts or rounds. This describes JSON values; inspecting a referenced file's contents remains the adapter's responsibility.

An array is one argument value. `cardinality:"one"` with `Array[String]` means one list of strings; `many` adds a separate outer list of those whole arrays. Item nullability is explicit, such as `"items":{"type":["integer","null"]}`, and is independent of a nullable whole port. Empty arrays satisfy declared item constraints but provide no evidence for inferring an item type. Errors identify the first offending index or object key; Boolean values are not integers or numbers. Known object properties and required fields remain enforced inside arrays. See [array contracts](array-contracts.md) for precision boundaries and unsupported schema behavior.

### Conversions on connections

A supported type change appears as a circular dot on the connection. Hover or focus the dot to show its ring, and click it to open compact conversion details. The editor offers **Add converter** or **Keep unchanged** when an output is connected to a different supported input type. Accepted converters are green. Explicitly retained numeric mismatches are yellow; incompatible declared contracts remain red. These decisions use the declared ports, without inspecting actual tool data.

The graph stores an explicit cast as `"conversion":{"kind":"cast","version":1}` on its connection. Casts from Number-valued leaves to Integer leaves additionally require `"rounding":"truncate"` inside that descriptor and truncate toward zero. An acknowledged numeric mismatch uses `"allowNumericMismatch":true` instead; the two fields are mutually exclusive. Source and destination declarations determine the types, including recursive array leaves. Units, semantics, cardinality, and nullability constraints still apply.

Each converter accepts `"execution":"inline"` or `"execution":"per-slice"`. Inline execution runs in the generated consumer wrapper. Per-slice execution generates a separate conversion task, wrapper, and dataset between producer and consumer inside every independent slice. Both preserve the producer's value for other outgoing connections. The compact dot remains the editor representation for either mode.

FITS/HDF5 image conversion uses `"kind":"file-format"` and defaults to per-slice execution; casts default to inline execution for compatibility with existing graphs. A declared File port's MIME type determines the source or target format. HDF5-to-FITS conversion additionally accepts an optional `hdf5Dataset` selector when an independent file contains multiple datasets. File conversions change the declared media type while retaining the other required contract constraints.

For a batch of cubes, submit one cube per slice. The conversion runs within that slice, rather than processing the entire collection before slicing. Invalid input causes an ordinary conversion failure before the receiving tool runs. See [type conversions](type-conversions.md) for supported formats, metadata preservation, examples, precision policies, and editor behavior.

### Nested output connections

Keep the output's main dot to connect its entire value, or expand its fields and connect any nested object, array, element, or leaf. Several outgoing wires may select the whole output and different descendants simultaneously, including several inputs on one destination task. The wrapper selects each value automatically; adapters receive their declared arguments, without having to parse the root manifest.

~~~json
{"from":{"task":"producer","output":"result","path":["records",0,"value"]},"to":{"task":"consumer","input":"value"}}
~~~

This illustrative producer declares a `result` object containing an array of
records with numeric `value` fields. The complete sample value and schema are in
the [nested output guide](nested-output-wiring.md#worked-object-selection).
Execution still requires installed adapters matching both task declarations.

`from.path` is a literal JSON token array relative to the named output. A string is an own object key, and an integer is an array index. For example `["a.b","a/b","~","","0",0]` preserves every key exactly; it is neither a dotted expression nor executable code. Omit `path`, or use `[]`, to retain the old whole-output connection. An input still accepts one connection, while a source accepts independent outgoing connections up to the graph's existing edge limit.

Known fields use their declared `nestedSchema`. An unknown or dynamic path requires an explicit `from.projection` declaration, for example `{"type":"number"}`. The supported constraints are `type`, `cardinality`, `required`, `nullable`, `units`, `semanticType`, `mediaType`, and `nestedSchema`; a declaration cannot contradict a known field. The wrapper checks the selected value and applies the connection's conversion or numeric acknowledgement before checking the destination contract and invoking the installed adapter. Selecting a missing property or array element fails with the source and path, even for an optional destination. Present `false`, `0`, `null`, `[]`, and `{}` are preserved. JSON null requires a `json`/`any` destination or `nullable:true`; it is distinct from absence and optionality.

Paths support up to 128 tokens and 32 KiB of serialized selector data. JSON values and nested schemas permit structural depth 320 within existing request/port byte limits. Schema traversal supports `properties`, `items`, `prefixItems`, and a single type plus `null`; unresolved references, complex unions, and unspecified additional properties remain unknown and require a declaration. No external schema is fetched. A schema node can annotate a physical string/object with `"x-trail":{"type":"file","mediaType":"text/csv"}` so a file path or descriptor connects to the appropriate file port without pretending its JSON representation is another primitive. Only the selected node's annotations apply; parent units and semantic labels do not leak into descendants.

See [nested output wiring](nested-output-wiring.md) for the serialized contract, runtime guarantees, and examples.

The bundled single-page workspace contains wrapper, pipeline, and run tabs. Its graph editor keeps incompatible wires visible for correction, while the authoritative compiler and run endpoint reject invalid graphs. Registered metadata remains distinct from an installed execution adapter; a descriptive tool card does not grant permission to execute repository code. See [the editor, autofill, and handoff contract](editor-autofill.md) for port rules, gateway authentication, source-reading limits, and the completed-output flow.

The run endpoint accepts the same declared graph as the compiler and executes it over independent slices. Each task must exactly match an installed adapter's input/output names, base types, and cardinalities. The service recompiles the declaration; callers cannot upload generated source. Installing another tool requires a reviewed adapter implementation. Each graph declares the data its own tools need.

## Generic graph runs

`POST /api/jobs` accepts `{schemaVersion:1, pipeline:<declared graph>, name?, slices:[{id?, parameters?, inputs?}]}`. parameters maps task IDs to data-only configuration objects. inputs maps task IDs and explicit external input names to JSON values. Each required external input must be supplied for every slice, and the service checks its declared type and cardinality before ingesting it. File values are references or manifests whose access checks belong to the installed adapter; they never become import paths or shell commands.

Authenticated identity, jobId, sliceId, and taskId are injected by the server and cannot be overridden by parameters. A slice's output map is keyed first by task ID and then output name. Repeated uses of the same adapter have distinct task state, idempotency keys, and datasets. The request is limited to one MiB and 1–1000 slices; larger tables should be submitted as multiple jobs or referenced through an approved dataset adapter.

`examples/numeric-job.json` connects two uses of `example.numeric.scale.v1`. The first task multiplies each external number by two; the second multiplies that output by three. Its two slices produce 18 and 24. Install the example adapter from `examples/adapters/numeric` to enable it; it is not bundled into the production container. The adapter computes its outputs locally without a remote service.

Automation and execution remain separate actions: compiling a graph does not submit a job. The generic runner ingests declared external values, executes the actual dependency graph, and verifies every declared output dataset. Send `Idempotency-Key` to deduplicate submissions: the same owner, key, and body return the original job; a changed body with the same key returns HTTP 409.

## Installed adapters and optional integrations

New tools register typed inputs, outputs, and an ordinary Python callable through the `candiapl.trail.adapters` package entry-point group. The callable accepts `parameters` plus the declared input names and returns exactly the declared output names. `examples/adapters/numeric` is a complete installable example. Installing a reviewed adapter package extends the registry without changing TRAIL's compiler, scheduler, or API. Requests cannot install code or provide an import path.

An adapter that creates a remote step can also register `cancel(*, state, identity)`. The core calls that handler only for an existing step ID and preserves the explicit `confirmed`, `requested`, or `unconfirmed` cleanup result. The handler owns the remote service's protocol and credentials. A stored remote ID with no enabled cleanup handler remains visibly unconfirmed; the core never silently assumes that worker stopped. Local callables need no remote cleanup handler.

An integration groups adapters, optional shorthand presets, and a readiness function using an installed `candiapl.trail.integrations` entry point. Its provider returns `trail.registry.Integration`; each preset expands data into the same graph-and-slices representation. Deployment administrators explicitly select provider IDs with `TRAIL_INTEGRATIONS`; the default is empty. Installing a provider alone does not enable it, and browser requests cannot select providers. The core does not import disabled integrations.

Each integration owns its tool-specific presets, worker protocol, credentials, and output conventions. Those details belong in the integration's own documentation. The TRAIL interfaces above let a reviewed provider add its tools and readiness checks without changing the compiler or coordinator.

## Primary references

- JJ's [pipetask-toy](https://github.com/ijiraq/pipetask-toy), demonstrating real Butler/qgraph execution.
- Rubin [PipelineTask documentation](https://pipelines.lsst.io/modules/lsst.pipe.base/creating-a-pipelinetask.html) and [pipetask CLI](https://pipelines.lsst.io/modules/lsst.ctrl.mpexec/pipetask.html).
