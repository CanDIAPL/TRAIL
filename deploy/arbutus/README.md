# Dedicated TRAIL staging service

This directory provisions and deploys the generic pipeline service on its own
Arbutus instance. It is separate from SILKEN's science workers and MMP's web
application. The canonical public route is `/launch/trail/` on the staging portal.

The existing VM, SSH alias, configuration directory, state mount and Compose
project keep their `pipetask-staging` identifiers. The project rename does not
move private state, rotate credentials, recreate resources or weaken ownership
checks. GitHub source now lives at `CanDIAPL/TRAIL`.

## Infrastructure

`provision.py` validates the reviewed OpenStack project, quotas, image, flavor,
network and existing application security group before creating resources. It
journals resource ownership, refuses ambiguous creates and never adopts an
unowned same-name resource. The VM has four CPUs, 15 GiB RAM, a 40 GiB `rbd1` boot
volume and 2 GiB swap. The application group is reused unchanged. UFW admits SSH
and port 8000 only from the existing edge; host networking preserves that filter.

Run the provisioner with `--preflight` first, then without it, supplying a
protected application-credential JSON and the existing pinned `mmp-jump` SSH
configuration. The dedicated configuration directory must end in
`pipetask-staging`. Host keys are pinned from authenticated OpenStack console
output. No account secret enters cloud-init or Git.

```text
python deploy/arbutus/provision.py --credentials <protected-file> --jump-ssh-config <existing-config> --preflight
python deploy/arbutus/provision.py --credentials <protected-file> --jump-ssh-config <existing-config>
```

## Runtime credentials and activation

`install-runtime.py` creates separate random API and callback tokens in the
protected operator directory, then installs only the documented `PIPETASK_`
settings on this VM and MMP staging. Existing different tokens are never silently
rotated. Secrets cross SSH stdin and are written as root-owned 0600 files; values
are not logged. CADC credentials are held by SILKEN, not this service.

```text
python deploy/arbutus/install-runtime.py --config-directory <pipetask-staging-directory> --mmp-ssh-config <existing-staging-config>
python deploy/arbutus/deploy.py --ssh-config <pipetask-staging-directory>/ssh-config --revision <full-commit>
```

The deployer requires a clean committed tree, transfers a Git archive, verifies
its SHA256, checks the dedicated hostname, and serializes activation. It builds
an image with staging and source-revision labels, pins its image ID in Compose,
and requires health to confirm the exact commit, available execution backend
and configured callback. A failed activation restores the previous release when
one exists. State is a persistent 0700 bind mount owned by UID/GID 65532. The
container has a read-only root, dropped capabilities and bounded resources.

Use the existing authenticated MMP `register-vm` and `register-launch` helpers to
register the owned instance and staging route. The launch payload is:

```json
{"environment":"staging","slug":"trail","upstream":"<private-ip>:8000"}
```

MMP and SILKEN call the fixed HTTPS launch prefix through the shared edge.
Authorization and verified owner headers are preserved; redirects are forbidden.
No extra security group or broad inbound rule is needed. The MMP staging catalog
seed is maintained in the MMP repository and runs after this service is healthy.

During the coordinated rename, MMP retains `/launch/pipetask/...` as an internal
compatibility route to `/launch/trail/...`. It must preserve methods, bodies,
query strings and owner/authentication headers without an HTTP redirect. Do not
register the same upstream twice; use the managed migration/compatibility route.
Install the edge alias before switching canonical upstream defaults. The service
accepts both recognized launch prefixes for its landing page and static assets.

MMP receives `PIPETASK_UPSTREAM` and the API token. SILKEN receives
`PIPETASK_BASE_URL`, the API token and the separate callback token. The service's
fixed callback base is `https://staging.portal.candiapl.ca/workspace`.
