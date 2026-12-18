# Deployment and security

## Security design

- Metadata identifiers are bounded, ASCII, and checked against Python keywords, task attributes, and compiler-local names.
- Descriptions/defaults are encoded as Python AST/string literals; inputs cannot insert statements.
- Browser graphs cannot supply Python source, shell commands, import paths, pickle files, or serialized code. A published container's literal command is reviewed catalogue metadata and runs only inside that headless image.
- Executable adapters come from installed extensions or approved headless definitions read from a deployment-selected catalogue. The compiler's adapter ID is not a Python import path.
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

The CanDIAPL staging gateway uses the read-only MMP endpoint
/api/pipeline-builder/session (no directory membership, profile, or job call).
Install that MMP route before configuring TRAIL to use it; the ordinary
portal session route is unchanged. This tells the canvas whether it has a
verified session, not whether CANFAR runs are allowed.

Optional TRAIL_UI_LOGIN_PATH must be a fixed same-origin sign-in path and needs
a session endpoint. Its icon and label appear only after a verified signed-out
response that says sign-in is configured. The link explicitly returns to this
mounted canvas, never to a supplied URL or private workflow draft. Without
this option a standalone or existing gateway retains its previous behavior.

The Python package is `trail`, installed from `candiapl-trail`; the command is `trail`. Service configuration uses `TRAIL_*` settings, and reviewed adapter extensions register through `candiapl.trail.adapters`. The external `pipetask` command is the installed execution backend. Optional providers are selected explicitly with `TRAIL_INTEGRATIONS`; their configuration and credentials belong to their own deployment instructions.

Job listing returns compact summaries. Detail and events endpoints accept offset/limit (default 100, maximum 200) and return totalSlices, sliceOffset, sliceLimit, and nullable nextOffset. A page may contain fewer slices when its artifacts approach the response size bound; follow nextOffset rather than assuming a fixed page size.

Terminal polling failures and step deadlines attempt authenticated cancellation of the known remote worker. The step ID and explicit remoteCleanup outcome remain visible if that cleanup cannot be confirmed. DELETE on a failed or cancelled job queues a bounded cleanup retry through the same worker pool; it never creates a new pipeline run. The job monitor offers Retry remote cleanup for these runs. A queued retry is persisted across service restarts, and an unsuccessful attempt leaves the unresolved state available for another retry.

Configure a 32+ character `TRAIL_API_TOKEN` through the deployment secret mechanism. Keep any integration-specific credentials separate from the core API credential. The `deploy/compose.yaml` template supplies resource limits and a persistent volume; `deploy/env.example` lists configuration names. Review optional settings for the providers actually enabled in your deployment. The worker coordinator must run in a single service process; slice concurrency is controlled by TRAIL_CONCURRENCY (default 2, maximum 8).

The activation health check at `/healthz` returns `status`, `version`, `build_commit`, `executor`, `pipetaskAvailable`, and readiness for explicitly enabled `integrations`. Require status `ok`, the expected source SHA, an available execution backend, and readiness for every enabled provider. A deployment with no enabled integrations has an empty readiness map. Set TRAIL_BUILD_COMMIT from the source revision during deployment. /api/build-info exposes the same revision under commit.

The repository also contains the maintained Arbutus staging runbook under `deploy/arbutus/`. Its infrastructure and gateway choices are specific to that environment; review them before operating a different deployment.

## Published headless containers

Enable the installed `published` integration alongside the other providers required by your deployment, and set `TRAIL_PUBLISHED_REGISTRY_URL` to the fixed HTTPS endpoint that serves approved tools. The MMP endpoint is `/api/pipeline-builder/registry`. The endpoint contains public execution metadata and canonical ports; it never contains registry credentials. Redirects, credential-bearing URLs, oversized responses, and malformed records are rejected.

The editor may reuse discovery reads for five seconds. Validation, submission, and task dispatch refresh the approved catalogue. Each adapter ID identifies the publication and its approved revision, and remote submission also carries the catalogue's contract hash. The execution service and science worker independently resolve that reference before creating a new run. A browser-supplied image, command, or runnable flag cannot authorize execution. An unavailable catalogue removes its tools from new execution decisions while installed tools and existing-job cleanup remain usable.

Use the fixed, owner-authenticated callback service configured by `TRAIL_CALLBACK_URL` and `TRAIL_CALLBACK_TOKEN`. Registry credentials are retrieved from the user's protected connection for the image's exact registry host. They belong only in the provider's image-pull authentication, never in graph parameters, environment variables, commands, public metadata, or task artifacts. The provider's trusted-registry policy still applies to public images and private images.

Each tool runs in an owned work directory. Input manifests, wrapper control files, and completion receipts remain outside that directory; declared output paths and globs are confined to it. The remote lifecycle retains its original owner, image, approved snapshot, idempotency key, and provider ID. A repeated submission resolves the same existing job, and cancellation remains available after the tool is withdrawn. An ambiguous submission is kept unresolved until an owner-scoped lookup or cancellation confirms its outcome; it is never replaced automatically under a new key.

See [Publish a headless tool](published-tools.md) for the developer form and binding contract.

## Staging gateway and owner hold activation

Ship the independently reviewed MMP pipeline session and run-access gateway
before switching the staging Compose UI to those endpoints. Keep the legacy
session path until that gateway has an actual signed-out/owner readback. This
is not a production override.

The ordinary TRAIL command does not inject a QA authority. A separately
approved operator factory may supply the existing isolated SILKEN source
authority to `create_app(source_stage_authority=..., root=..., start_workers=False)`.
It must establish the exact QA issuer/subject, independent mount custody, and
operator evidence before issuing a real held readback. The optional service
refuses background workers, limits itself to the reserved owner, refuses
other mutations, and always reports held rather than approving a start. It
has no production mount, environment flag, signing path, or provider wiring.
