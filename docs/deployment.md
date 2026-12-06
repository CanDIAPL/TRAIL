# Deployment and security

## Security design

- Metadata identifiers are bounded, ASCII, and checked against Python keywords, task attributes, and compiler-local names.
- Descriptions/defaults are encoded as Python AST/string literals; inputs cannot insert statements.
- Neither source generation nor execution accepts Python source, shell commands, import paths, pickle files, or serialized code.
- Executable adapters come from a deployment-controlled registry. The compiler's adapter ID is not a Python import path.
- Installed extensions use the candiapl.trail.adapters package entry-point group, return reviewed Adapter objects, and pass explicit signature introspection. Installing such a package is an administrator/deployment action, not a browser API.
- Generated code imports only fixed libraries and the trusted dispatch layer. The runner uses argument-array subprocess calls with shell=False.
- Job storage is private, owner-scoped, and persistent. Exact identities derive from a verified service credential plus issuer/subject; changing untrusted headers without that credential cannot access jobs.
- Remote integrations must reject callback redirects and use fixed, authenticated HTTPS endpoints. Payloads and concurrency are bounded, and artifacts reject traversal/symlink escapes.
- JSON configuration is quoted again for PEX overrides because PEX interprets override strings as literals. A real qgraph test covers the boundary.
- The service runs as an unprivileged container with a read-only root filesystem, limited resources, and a writable private state volume.

## File conversion providers

The built-in FITS/HDF5 codec supports local files and an explicitly installed remote provider. Remote integrations register a reviewed `Integration.file_converter` callback. The provider resolves an owner-authorized artifact, performs conversion where the cube is stored, and returns a new artifact reference. The graph supplies the conversion policy and declared ports; it cannot supply a worker endpoint, executable, or credential. Deploy the matching provider and codec dependencies to the science worker and the orchestration runtime.

For local execution, inputs are confined to the current slice directory and deployment-approved roots. Outputs are created in the current slice's `conversions` directory. Set `TRAIL_FILE_ROOTS` to a JSON array of absolute directory paths when a self-hosted deployment needs additional local input roots. The setting is deployment configuration, never a browser-supplied list. File resolution rejects traversal and symlinks, and conversions create a new output without replacing an existing file. Keep these roots limited to the data the service is authorized to access.

Both **In wrapper** and **Separate step per slice** run inside the slice's execution. Separate mode creates its own generated task, dataset, progress, and failure state. Provision disk space for the original and converted artifacts, and include the installed provider in deployment health and cancellation checks.

## Service deployment

The maintained container listens on port **8000** and runs as UID/GID 65532. Private state uses mode 0700 and must live on a persistent volume. Put the service behind the deployment's authenticated gateway and network access controls. Wrapper generation, graph editing, and run monitoring share the bundled single-page interface.

TRAIL does not implement standalone browser sign-in. An authenticated gateway is needed to expose private APIs to a browser. Configure `TRAIL_UI_API_PATH`, `TRAIL_UI_JOBS_PATH`, `TRAIL_UI_SESSION_PATH`, `TRAIL_UI_OUTPUT_PATH`, and `TRAIL_UI_TOOLS_PATH` as deployment-only, fixed same-origin paths matching that gateway. External origins, query strings, and traversal are rejected. With no API or jobs path configured, the page explains the gateway requirement and makes no private API requests. Service credentials stay on the server and are never inserted into the page.

The Python package is `trail`, installed from `candiapl-trail`; the command is `trail`. Service configuration uses `TRAIL_*` settings, and reviewed adapter extensions register through `candiapl.trail.adapters`. The external `pipetask` command is the installed execution backend. Optional providers are selected explicitly with `TRAIL_INTEGRATIONS`; their configuration and credentials belong to their own deployment instructions.

Job listing returns compact summaries. Detail and events endpoints accept offset/limit (default 100, maximum 200) and return totalSlices, sliceOffset, sliceLimit, and nullable nextOffset. A page may contain fewer slices when its artifacts approach the response size bound; follow nextOffset rather than assuming a fixed page size.

Terminal polling failures and step deadlines attempt authenticated cancellation of the known remote worker. The step ID and explicit remoteCleanup outcome remain visible if that cleanup cannot be confirmed. DELETE on a failed or cancelled job queues a bounded cleanup retry through the same worker pool; it never creates a new pipeline run. The job monitor offers Retry remote cleanup for these runs. A queued retry is persisted across service restarts, and an unsuccessful attempt leaves the unresolved state available for another retry.

Configure a 32+ character `TRAIL_API_TOKEN` through the deployment secret mechanism. Keep any integration-specific credentials separate from the core API credential. The `deploy/compose.yaml` template supplies resource limits and a persistent volume; `deploy/env.example` lists configuration names. Review optional settings for the providers actually enabled in your deployment. The worker coordinator must run in a single service process; slice concurrency is controlled by TRAIL_CONCURRENCY (default 2, maximum 8).

The activation health check at `/healthz` returns `status`, `version`, `build_commit`, `executor`, `pipetaskAvailable`, and readiness for explicitly enabled `integrations`. Require status `ok`, the expected source SHA, an available execution backend, and readiness for every enabled provider. A deployment with no enabled integrations has an empty readiness map. Set TRAIL_BUILD_COMMIT from the source revision during deployment. /api/build-info exposes the same revision under commit.

The repository also contains the maintained Arbutus staging runbook under `deploy/arbutus/`. Its infrastructure and gateway choices are specific to that environment; review them before operating a different deployment.
