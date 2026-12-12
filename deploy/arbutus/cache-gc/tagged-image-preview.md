# Staging tagged-image cleanup preview

This preview measures what the dedicated TRAIL staging VM could safely reclaim when its regular build-cache cleanup is not enough. It does not remove images. Its command line explicitly rejects `--apply`, and neither the existing service nor the timer is changed by these source files.

Run the fixture on Linux with `python3 -B test-trail-tagged-gc-preview.py`. The fixture uses fake snapshots and a fake Docker driver. On the dedicated staging VM, run the helper through the existing administrative operator path without arguments. It takes the existing deployment lock, retains the active release and at least three distinct verified rollback images, excludes images referenced by any container or bearing extra aliases, and reports at most four exact eligible tags. It makes no changes and limits preview execution to 24 seconds.

The current cache unit's critical-pressure failure remains a hard hold. An eventual removal rollout needs its own verified manager deadline, a per-operation verification reserve, and a durable way to hold after an uncertain attempt. Never bypass the existing lock, use forced or broad pruning, or run this preview on production.
