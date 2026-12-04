<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="branding/masters/trail-full-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="branding/masters/trail-full-light.png">
    <img src="branding/masters/trail-full-light.png" alt="TRAIL — Task Routing, Automation, and Integration Layer" width="800">
  </picture>
</h1>

TRAIL takes its name from [Trail](https://publications.gc.ca/collections/collection_2013/aac-aafc/agrhist/A53-1672-1983-eng.pdf#page=11), an applecrab variety developed at the Central Experimental Farm in Ottawa, continuing CanDIAPL's Canadian apple naming tradition.

A generic **astronomy pipeline orchestrator** with a separate deterministic **automation library** for CanDIAPL. Developers declare typed inputs, outputs and connections; the system generates tool wrappers and tracks their execution.

Source repository: [CanDIAPL/TRAIL](https://github.com/CanDIAPL/TRAIL).

The MMP developer builder declares a graph using ordinary values, objects, tables and files. The automation library generates readable Python and an execution manifest without running the graph. The orchestrator manages ownership, independent slices, dependencies, cancellation and published outputs through a named execution-backend interface. Neither tool declarations nor adapters require a particular survey, instrument or science dataset format.

The first running pipeline is:

1. Submit one CanDIAPL FITS cutout slice for the selected sky coordinate.
2. Wait for that slice's outputs.
3. Submit Connor's headless AstroPhot-tool fit against that slice's images.
4. Expose model/residual FITS and numeric results to SILKEN as they become available.

Each coordinate has isolated execution state and output storage, so different sky regions never share their intermediate results. A failed cutout prevents its dependent fit from running. Other coordinate slices can finish independently.

## Automation and execution backends

Generation and orchestration are separate APIs. The generic compiler facade resolves an installed AutomationBackend; the job coordinator hands a typed ExecutionRequest to a PipelineExecutor. Requests cannot name a Python module, executable or uninstalled backend.

The first installed backend is **pipetask**, using the real LSST pipetask implementation and Butler. Its generator emits PipelineTaskConnections, PipelineTaskConfig and PipelineTask.run classes plus a pipeline document. Its executor creates a separate Butler repository per coordinate, builds a saved quantum graph and executes that graph through the pipetask CLI. There is no substitute executor or fallback that bypasses pipetask.

Engine-specific generation lives in automation/pipetask.py; Butler setup and process execution live in backends/pipetask.py and backends/pipetask_worker.py. Typed tool contracts, reviewed adapter registration, authentication, job storage and lifecycle coordination are independent of those modules. Adding another backend requires an explicit reviewed deployment change, implementing both interfaces and the associated dependency tests.

## Development

Python 3.12 or newer is required. The reproducible staging runtime uses requirements.lock, including lsst-ctrl-mpexec==30.0.12 and pinned Butler/PipelineTask dependencies.

~~~bash
python -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
.venv/bin/python -m pip install --no-deps -e .
.venv/bin/python -m unittest discover -s tests -v
~~~

The integration tests create actual Butler repositories, save real two-quantum graphs and execute them with pipetask. Their SILKEN worker is a clearly marked HTTP test double: these tests prove dependency behavior, not a real CANFAR session or a scientific fit. Staging verification must additionally exercise the real cutout, AstroPhot image, Jobs UI and viewer imports.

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

Prefixes are case-insensitive and may include a scope. After the commit, Husky updates `pyproject.toml`, `src/trail/__init__.py`, `package.json` and both root versions in `package-lock.json`, then amends that same commit. It leaves unrelated staged paths alone. The check command and CI reject mismatched versions.

An ordinary amend or reused commit message does not increment again. Set `CC_FORCE_VERSION_BUMP=1` to request an increment during an amend, `SKIP_VERSION_BUMP=1` to preserve an explicit release version, or `HUSKY=0` to disable hooks for an automated operation. `git commit --no-verify` alone does not disable Git's post-commit hook. If version files have pending edits, the hook reports the skipped bump and leaves those edits intact.

The first finished TRAIL release starts at **0.0.1**. Creating a commit does not create a release tag or deploy the service; staging activation remains a separate action.

## Compiler API

All private API routes require a server credential in Authorization: Bearer … plus x-candiapl-issuer and x-candiapl-subject. MMP and SILKEN authenticate the user and set those headers; clients never receive the service token.

| Route | Purpose |
| --- | --- |
| GET /healthz | Non-sensitive service/runtime health |
| GET /api/build-info | Version, source commit and compiler schema version |
| GET /api/adapters | Installed, approved adapters with their I/O declarations |
| POST /api/compile | Compile one declared task |
| POST /api/compile-pipeline | Validate and compile a declared DAG |
| POST /api/jobs | Execute a declared graph with independent slices, or submit the AstroPhot preset |
| GET /api/jobs | Owner-scoped runs |
| GET /api/jobs/{id} | Per-coordinate steps, artifacts and results |
| GET /api/jobs/{id}/events | Current incremental slice state |
| DELETE /api/jobs/{id} | Cancel unfinished slices and their active remote steps |

examples/astrophot-pipeline.json is the actual generic compiler request. examples/compiled-astrophot.json includes the generated source and YAML. The externalInputs list explicitly names every required input that must be ingested into Butler before a general graph executes. Unwired required inputs, cycles, incompatible types/units/cardinalities and multiply bound inputs are rejected.

The generic compiler accepts at most 16 tasks and 64 edges. The pipetask backend maps those ordinary typed ports to StructuredDataDict envelopes {"schemaVersion":1,"value":…} so primitive, array and object values retain their type when crossing Butler. The generated wrapper unwraps values before calling the installed function. Collections and file artifacts remain server-managed.

The run endpoint accepts the same declared graph as the compiler and executes it over independent slices. Each task must exactly match an installed adapter's input/output names, base types and cardinalities. The service recompiles the declaration; callers cannot upload generated source. Installing another astronomy tool requires a reviewed adapter implementation. No survey-specific ports or sky coordinates are required by the generic run API.

## Generic graph runs

POST /api/jobs accepts {schemaVersion:1, pipeline:<declared graph>, name?, slices:[{id?, parameters?, inputs?}]}. parameters maps task IDs to data-only configuration objects. inputs maps task IDs and explicit external input names to JSON values. Each required external input must be supplied for every slice, and the service checks its declared type and cardinality before ingesting it. File values are references or manifests whose access checks belong to the installed adapter; they never become import paths or shell commands.

Authenticated identity, jobId, sliceId and taskId are injected by the server and cannot be overridden by parameters. A slice's output map is keyed first by task ID and then output name. Repeated uses of the same adapter have distinct task state, idempotency keys and datasets. The request is limited to one MiB and 1–1000 slices; larger tables should be submitted as multiple jobs or referenced through an approved dataset adapter.

examples/generic-job.json shows the full two-step pipeline in this generic format. Automation and execution remain separate actions: compiling a graph does not submit a job. The generic runner ingests declared external values, executes the actual dependency graph and verifies every declared output dataset. The AstroPhot shorthand below expands to that same representation in presets/astrophot.py.

## Job request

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

Send Idempotency-Key to deduplicate submissions: the same owner/key/body returns the original job; a changed body with the same key returns HTTP 409. One request accepts 1–1000 coordinates, 1–16 source images and 1–32 scene models. Sources can be HiPS surveys, authorized FITS paths, or indexed owned datasets, with final source and scientific validation performed again by SILKEN.

Estimated calibration must be explicitly acknowledged. It is a convenience for exploratory fitting, not measured instrument calibration. Provided variance, mask and PSF artifacts should be used for calibrated science. No calibration is silently invented by this service.

## SILKEN callback boundary

The trusted adapters call the fixed TRAIL_CALLBACK_URL, never a URL from a job:

~~~text
POST   /api/trail/service/steps
GET    /api/trail/service/steps/{id}
DELETE /api/trail/service/steps/{id}
~~~

The submitted body is {adapter,target,cutout,astrophot,inputs,idempotencyKey}. The per-step key derives from the parent job, slice and adapter. A step result reports pending|queued|running|completed|failed|cancelled, and completed outputs must be exactly {"cube":{…}} or {"fit":{…}}. The cube's full target must match the fit's target. SILKEN resolves the opaque cube.step_id against its owner-scoped manifest; it does not trust caller-supplied artifact paths.

CADC credentials remain in SILKEN. The pipeline process sees the server callback token through its environment and carries only authenticated identity identifiers and data configuration into the Butler graph. Tokens are never embedded in generated Python, pipeline YAML, job JSON or browser responses.

## Security design

- Metadata identifiers are bounded, ASCII and checked against Python keywords, task attributes and compiler-local names.
- Descriptions/defaults are encoded as Python AST/string literals; inputs cannot insert statements.
- Neither source generation nor execution accepts Python source, shell commands, import paths, pickle files or serialized code.
- Executable adapters come from a deployment-controlled registry. The compiler's adapter ID is not a Python import path.
- Installed extensions use the candiapl.trail.adapters package entry-point group, return reviewed Adapter objects, and pass explicit signature introspection. Installing such a package is an administrator/deployment action, not a browser API.
- Generated code imports only fixed libraries and the trusted dispatch layer. The runner uses argument-array subprocess calls with shell=False.
- Job storage is private, owner-scoped and persistent. Exact identities derive from a verified service credential plus issuer/subject; changing untrusted headers without that credential cannot access jobs.
- Callback redirects are rejected, remote callbacks require HTTPS, payloads and concurrency are bounded, and artifacts reject traversal/symlink escapes.
- JSON configuration is quoted again for PEX overrides because PEX interprets override strings as literals. A real qgraph test covers the boundary.
- The service runs as an unprivileged container with a read-only root filesystem, limited resources and a writable private state volume.

## Staging deployment

The service listens on port **8000**, using host networking behind the existing Arbutus security group and host firewall. The process runs as UID/GID 65532 and private state uses mode 0700. The MMP proxy mounts its non-sensitive UI at /launch/trail and lists it at /tools/trail. The UI reads private job data through authenticated MMP /api/pipeline-builder/jobs routes. Compiler generation remains a separate MMP builder feature.

The Python package is `trail`, installed from `candiapl-trail`; the command is `trail`. Service configuration uses `TRAIL_*` settings, and reviewed adapter extensions register through `candiapl.trail.adapters`. The deployment uses the `trail-staging` VM, SSH alias and Compose project. The external `pipetask` command is the installed execution backend.

Job listing returns compact summaries. Detail and events endpoints accept offset/limit (default 100, maximum 200) and return totalSlices, sliceOffset, sliceLimit and nullable nextOffset. A page may contain fewer slices when its artifacts approach the response size bound; follow nextOffset rather than assuming a fixed page size.

Terminal polling failures and step deadlines attempt authenticated cancellation of the known remote worker. The step ID and explicit remoteCleanup outcome remain visible if that cleanup cannot be confirmed. DELETE on a failed or cancelled job queues a bounded cleanup retry through the same worker pool; it never creates a new science run. The job monitor offers Retry remote cleanup for these runs. A queued retry is persisted across service restarts, and an unsuccessful attempt leaves the unresolved state available for another retry.

Configure independent 32+ character TRAIL_API_TOKEN and TRAIL_CALLBACK_TOKEN values through the deployment secret mechanism. Configure the fixed SILKEN staging callback origin. deploy/env.example contains names only; deploy/compose.yaml supplies resource limits and a persistent volume. The worker coordinator must run in a single service process; slice concurrency is controlled by TRAIL_CONCURRENCY (default 2, maximum 8).

The activation health check at /healthz returns status, version, build_commit, executor, pipetaskAvailable and callbacksConfigured. A ready staging deployment has status "ok", the expected source SHA in build_commit, executor "pipetask", and both availability booleans true. Set TRAIL_BUILD_COMMIT from the source revision during deployment. /api/build-info exposes the same revision under commit.

Arbutus provisioning and staging rollout are maintained separately under deploy/arbutus/. Production is outside this project's current rollout.

## Primary references

- JJ's [pipetask-toy](https://github.com/ijiraq/pipetask-toy), demonstrating real Butler/qgraph execution.
- Rubin [PipelineTask documentation](https://pipelines.lsst.io/modules/lsst.pipe.base/creating-a-pipelinetask.html) and [pipetask CLI](https://pipelines.lsst.io/modules/lsst.ctrl.mpexec/pipetask.html).
- Connor's [AstroPhot-tool](https://github.com/CanDIAPL/AstroPhot-tool) headless FITS/JSON wrapper.
