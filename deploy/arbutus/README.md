# Dedicated TRAIL staging service

This directory provisions and deploys the generic pipeline service on its own
Arbutus instance. The orchestration service runs independently of
workload-specific workers and front-end applications. The canonical public
route is `/launch/trail/` on the staging portal.

The instructions below describe that managed staging environment. For another
deployment, start with the [generic deployment guide](../../docs/deployment.md)
and configure only the adapters and providers it needs.

The VM, SSH alias, and protected operator directory use `trail-staging`. Runtime data lives under `/opt/trail-staging/state`; the container mounts it at `/var/lib/trail`. GitHub source lives at `CanDIAPL/TRAIL`.

## Infrastructure

`provision.py` validates the reviewed OpenStack project, quotas, image, flavor,
network, and existing application security group before creating resources. It
journals resource ownership, refuses ambiguous creates, and never adopts an
unowned same-name resource. The VM has four CPUs, 15 GiB RAM, a 40 GiB `rbd1` boot
volume, and 2 GiB swap. The application group is reused unchanged. UFW admits SSH
and port 8000 only from the existing edge; host networking preserves that filter.

Run the provisioner with `--preflight` first, then without it, supplying a
protected application-credential JSON and the existing pinned `mmp-jump` SSH
configuration. The dedicated configuration directory must end in
`trail-staging`. Host keys are pinned from authenticated OpenStack console
output. No account secret enters cloud-init or Git.

```text
python deploy/arbutus/provision.py --credentials <protected-file> --jump-ssh-config <existing-config> --preflight
python deploy/arbutus/provision.py --credentials <protected-file> --jump-ssh-config <existing-config>
```

## Runtime credentials and activation

`install-runtime.py` creates separate random API and callback tokens in the
protected operator directory, then installs only the documented `TRAIL_`
settings on this VM and MMP staging. Existing different tokens are never silently
rotated. Secrets cross SSH stdin and are written as root-owned 0600 files; values
are not logged. Integration-specific user credentials remain with the services
that authorize access to the underlying data.

```text
python deploy/arbutus/install-runtime.py --config-directory <trail-staging-directory> --mmp-ssh-config <existing-staging-config>
python deploy/arbutus/deploy.py --ssh-config <trail-staging-directory>/ssh-config --revision <full-commit>
```

The deployer requires a clean committed tree, transfers a Git archive, verifies
its SHA256, checks the dedicated hostname, and serializes activation. It builds
an image with staging and source-revision labels, pins its image ID in Compose,
and requires health to confirm the exact commit, available execution backend,
and configured integration readiness. This managed-staging helper additionally
requires the compatibility field `callbacksConfigured` to be `true`; that gate
is specific to the configured staging environment. A failed activation restores
the previous release when one exists. State is a persistent 0700 bind mount owned by UID/GID 65532. The
container has a read-only root, dropped capabilities, and bounded resources.

Autofill additionally uses the dedicated `TRAIL_COPILOT_TOKEN` GitHub repository
secret. Before activating this Compose revision, materialize its value through
the protected staging operator at `/opt/trail-staging/secrets/copilot-token`,
owned by UID/GID 65532 with mode 0400. The Compose bind requires that existing
regular file and mounts it read-only at `/run/secrets/trail-copilot-token`.
`install-runtime.py` manages only the API/callback credentials; it does not read,
rotate, or recreate the Copilot credential. Never pass the token to a Docker build
or credential-bearing PR job. The official SDK dependencies are locked in
`src/trail/copilot/package-lock.json`; the container builds them without account
credentials. The model is `gpt-6-luna`, requested mode `instant`, actual advertised
provider effort `none`. Verify authenticated `/api/autofill/status` after
activation, then a bounded human-reviewed suggestion; ordinary health does not
claim that model inference succeeded.

The SPA uses fixed gateway paths for API, job, session, and output operations:
`/api/pipeline-builder`, `/api/pipeline-builder/jobs`, `/api/session`, and
`/workspace`. MMP binds repository authorization on autofill and supplies verified
user identity; a browser never sees TRAIL or Copilot service credentials.

Use the existing authenticated MMP `register-vm` and `register-launch` helpers to
register the owned instance and staging route. The launch payload is:

```json
{"environment":"staging","slug":"trail","upstream":"<private-ip>:8000"}
```

Authenticated gateways call the fixed HTTPS launch prefix through the shared edge.
Authorization and verified owner headers are preserved; redirects are forbidden.
No extra security group or broad inbound rule is needed. The MMP staging catalog
seed is maintained in the MMP repository and runs after this service is healthy.

The MMP gateway receives `TRAIL_UPSTREAM` and the API token. Worker endpoints,
integration credentials, and receiver-specific output conventions are maintained
with the relevant provider. Job submissions cannot choose those endpoints or
supply service credentials.

## Staging release-image cleanup

The normal deploy runs a bounded staging-only tag sweep under the deployment
lock. It does not prune BuildKit cache, parent images, volumes, or containers.
The current release, three verified rollback image IDs, immediate previous
release, and all referenced image IDs remain protected.

An uncertain removal leaves an exact receipt in the systemd state directory.
A validated receipt quarantines its tag **and** immutable image ID on future
deploys; both remain excluded even if another alias appears. Valid unrelated
old tags can still be collected. The old `pending.json` receipt remains
supported and is never cleared by this workflow. New removals use per-tag
`pending-<revision>.json` receipts. A completed removal only clears its own
receipt after exact tag absence and unchanged protected images have been
verified. Malformed or changed receipts, reassigned quarantined tags, and
unverified protection still stop the sweep. Do not retry an uncertain removal.
