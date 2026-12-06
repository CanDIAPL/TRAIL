# Deployment and security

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
