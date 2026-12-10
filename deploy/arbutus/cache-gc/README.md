# TRAIL staging Docker build cache cleanup

These files apply only to the dedicated `trail-staging` VM, not the MMP/SILKEN web host, Arbutus CI runners, or production. The service refuses any other host, an unverified active TRAIL release, a nonlocal Docker endpoint, a different Docker storage root, or a non-Docker builder.

The timer checks every 30 minutes. At 6 GiB or more free it does nothing. It takes the deployment's existing nonblocking flock before contacting Docker and checks space again under the lock. It asks the default BuildKit builder for only unused records last used beyond 24 hours (6 hours if the disk is already below 2 GiB), excludes package cache mounts, retains 2 GB of build cache and targets 7 GB free. Active BuildKit references are not reclaimable. It never invokes Docker system/image/volume/container prune, never removes deployed releases, and never restarts a service. If eligible cache cannot bring free space above 2 GiB, the check exits with status 2 and logs why; there is no broader fallback.

Run `bash test-cache-gc.sh` and check `systemd-analyze verify candiapl-trail-cache-gc.service candiapl-trail-cache-gc.timer` after staging the executable at `/usr/local/libexec/candiapl-trail-cache-gc`. Install the executable with mode 0755 and the unit/timer under `/etc/systemd/system` with mode 0644. On the verified staging VM only, reload systemd and enable the timer. Inspect `systemctl list-timers candiapl-trail-cache-gc.timer` and `journalctl -u candiapl-trail-cache-gc.service -n 30`. Disable with `systemctl disable --now candiapl-trail-cache-gc.timer`.

[Docker Buildx prune options and filters](https://docs.docker.com/reference/cli/docker/buildx/prune/)
