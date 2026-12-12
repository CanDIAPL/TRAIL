# Staging tagged-image cleanup preview

This preview measures what the dedicated TRAIL staging VM could safely reclaim when its regular build-cache cleanup is not enough. It does not remove images. Its command line explicitly rejects `--apply`, and neither the existing service nor the timer is changed by these source files.

Run the fixture on Linux with `python3 -B test-trail-tagged-gc-preview.py`. The fixture uses fake snapshots and a fake Docker driver. On the dedicated staging VM, run the helper through the existing administrative operator path without arguments. It takes the existing deployment lock, retains the active release and at least three distinct verified rollback images, excludes images referenced by any container or bearing extra aliases, and reports at most four exact eligible tags. It makes no changes and limits preview execution to 24 seconds.

The current cache unit's critical-pressure failure remains a hard hold. An eventual removal rollout needs its own verified manager deadline, a per-operation verification reserve, and a durable way to hold after an uncertain attempt. Never bypass the existing lock, use forced or broad pruning, or run this preview on production.

## Deployment-time release-image retention

After a successful staging activation and health receipt, the deployment invokes
a separate bounded task. It takes the same deployment lock again, verifies the
activated image, retains the immediate previous image plus at least three
verified distinct rollback images, and acts on at most four eligible old,
single-tagged local staging images. It does not prune build cache, containers,
volumes, parent images, or registry images. It leaves the existing cache timer
and its read-only preview unchanged.

The task keeps a durable attempt receipt in the staging state directory before
issuing any exact tag removal. An uncertain outcome holds later cleanup runs
until the operator independently verifies the tag, protected references, and
health. A cleanup hold is logged separately; it does not undo the verified
activation. A low-space critical hold and the existing deployment admission
rules remain in effect.
