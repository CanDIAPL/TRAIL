#!/usr/bin/env python3
"""Bounded staging deployment image retention. Never prunes build cache."""
import argparse, fcntl, importlib.util, pathlib, socket, subprocess, time
import os, pathlib, stat, tempfile, json, re

class Hold(RuntimeError): pass

class Interlock:
    name = "pending.json"
    max_bytes = 512
    def __init__(self, directory):
        self.directory = os.fspath(directory)
        self.parent = self.stamp = None
    def __enter__(self):
        p=os.open(self.directory, os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        s=os.fstat(p)
        if s.st_uid!=os.geteuid() or stat.S_IMODE(s.st_mode)!=0o700:
            os.close(p); raise Hold("Untrusted state directory")
        self.parent=p
        self.stamp=(s.st_dev,s.st_ino,s.st_uid)
        try:self.check_directory()
        except BaseException:
            os.close(p);raise
        return self
    def __exit__(self,*exc):os.close(self.parent)
    def check_directory(self):
        s=os.stat(self.directory,follow_symlinks=False)
        if not stat.S_ISDIR(s.st_mode) or stat.S_IMODE(s.st_mode)!=0o700 or (s.st_dev,s.st_ino,s.st_uid)!=self.stamp:
            raise Hold("State directory changed")
    def before(self):
        self.check_directory()
        try:os.stat(self.name,dir_fd=self.parent,follow_symlinks=False)
        except FileNotFoundError:return
        raise Hold("A previous attempt must be reconciled manually")
    def arm(self, tag, image):
        if not re.fullmatch(r"local/candiapl-trail:sha-[0-9a-f]{40}",tag) or not re.fullmatch(r"sha256:[0-9a-f]{64}",image):
            raise Hold("Not an exact staging receipt")
        self.before()
        raw=(json.dumps({"schema":1,"tag":tag,"image":image},sort_keys=True)+"\n").encode()
        fd=os.open(self.name,os.O_WRONLY|os.O_NOFOLLOW|os.O_CREAT|os.O_EXCL,0o600,dir_fd=self.parent)
        with os.fdopen(fd,"wb") as f:
            f.write(raw); f.flush(); os.fsync(f.fileno())
            st=os.fstat(f.fileno()); stamp=(st.st_dev,st.st_ino)
        os.fsync(self.parent)
        self.check_directory()
        return stamp,raw
    def finish(self, receipt, *, postconditions_verified):
        if postconditions_verified is not True:
            raise Hold("Receipt stays armed until protected state and absence are verified")
        self.check_directory()
        stamp,raw=receipt
        fd=os.open(self.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=self.parent)
        with os.fdopen(fd,"rb") as f:
            st=os.fstat(f.fileno())
            if (not stat.S_ISREG(st.st_mode) or st.st_uid!=os.geteuid() or stat.S_IMODE(st.st_mode)!=0o600
                or st.st_nlink!=1 or (st.st_dev,st.st_ino)!=stamp or f.read(self.max_bytes+1)!=raw):
                raise Hold("Pending receipt custody changed")
        st=os.stat(self.name,dir_fd=self.parent,follow_symlinks=False)
        if (st.st_dev,st.st_ino)!=stamp:raise Hold("Pending receipt replaced")
        os.unlink(self.name,dir_fd=self.parent)
        os.fsync(self.parent)


STAGING_STATE = "/var/lib/candiapl-trail-tagged-gc"
REMOVE_SECONDS = 45

def reserved_seconds(g):
    return REMOVE_SECONDS + (g.SNAPSHOT_COMMANDS + 1) * g.COMMAND_CAP + 10

def release_docker(g, seconds_left):
    query = g.docker_for(seconds_left)
    def invoke(*argv):
        if argv[:2] != ("image", "rm"):
            return query(*argv)
        valid = (len(argv) == 4 and argv[2] == "--no-prune" and argv[3].startswith(g.TAG)
                 and g.REV.fullmatch(argv[3][len(g.TAG):]))
        require(valid and seconds_left() >= reserved_seconds(g), "Exact image operation or reserve changed")
        out = subprocess.run(["/usr/bin/docker", "--context", "default", *argv],
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C", "HOME": "/root"},
                             encoding="utf-8", timeout=REMOVE_SECONDS, check=False)
        require(out.returncode == 0, "Exact image operation outcome not confirmed")
        return out.stdout.strip()
    return invoke


def require(valid, reason):
    if not valid:
        raise Hold(reason)

def run_cleanup(g, scan, cli, valid_lock, seconds_left, interlock, current, previous):
    """Protect current, three verified rollback IDs, and the immediate previous release."""
    require(valid_lock(), "Deployment lock unavailable")
    interlock.before()
    def protection(s):
        require(s["current"] == current and s["active"] in s["keep"] and s["active"] in s["refs"] and len(s["keep"]) == 4,
                "Current release or verified rollback set changed")
        keep = set(s["keep"])
        if previous and previous != current:
            record = s["records"].get(previous)
            require(record is not None, "Immediate previous release not verified")
            keep.add(record["id"])
        return (s["current"], s["active"], frozenset(keep))
    original = scan()
    baseline = protection(original)
    if original["free"] < g.CRITICAL:
        return {"state": "critical-hold", "removed": []}
    selected = sorted((tag for tag in original["records"]
                       if g.eligible(original, tag) and original["records"][tag]["id"] not in baseline[2]),
                      key=lambda tag: (original["records"][tag]["when"], tag))[:g.MAX_TAGS]
    removed = []
    verified_after_uncertain_exit = []
    def result(state):
        return {"state": state, "plannedCount": len(selected), "removed": removed,
                "verifiedAfterUncertainExit": verified_after_uncertain_exit}
    for tag in selected:
        require(valid_lock(), "Deployment lock custody lost")
        if seconds_left() < reserved_seconds(g):
            return result("budget-hold")
        prior = scan()
        require(protection(prior) == baseline, "Protected release set changed")
        if prior["free"] < g.CRITICAL:
            return result("critical-hold")
        old_id = original["records"][tag]["id"]
        require(g.eligible(prior, tag) and old_id not in baseline[2] and prior["records"][tag]["id"] == old_id,
                "Candidate changed")
        require(valid_lock(), "Deployment lock changed before intent")
        if seconds_left() < reserved_seconds(g):
            return result("budget-hold")
        receipt = interlock.arm(tag, old_id)
        require(valid_lock() and seconds_left() >= reserved_seconds(g),
                "Budget or lock changed after attempt receipt; no automatic replay")
        # 'image rm --no-prune <exact tag>' never prunes build cache, parent images, volumes or containers.
        incomplete = False
        try:
            cli("image", "rm", "--no-prune", tag)
        except (Hold, subprocess.TimeoutExpired):
            # This command is never retried. If its effect is visible, a
            # read-only exact verification can still resolve the receipt.
            incomplete = True
            require(valid_lock() and seconds_left() >= (g.SNAPSHOT_COMMANDS + 1) * g.COMMAND_CAP + 5,
                    "Exact outcome not confirmed; pending receipt retained")
        require(not cli("image", "ls", "--filter", "reference=" + tag, "--format", "{{.Repository}}:{{.Tag}}"),
                "Exact absence not confirmed")
        require(valid_lock(), "Deployment lock changed after tag operation")
        after = scan()
        require(protection(after) == baseline and tag not in after["records"], "Post-operation evidence disagrees")
        interlock.finish(receipt, postconditions_verified=True)
        removed.append(tag)
        if incomplete:
            verified_after_uncertain_exit.append(tag)
    return result("complete")

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--current", required=True)
    parser.add_argument("--previous", default="")
    args = parser.parse_args()
    require(os.geteuid() == 0 and socket.gethostname().split(".")[0] == "trail-staging",
            "Wrong staging host")
    require(os.environ.get("STATE_DIRECTORY") == STAGING_STATE, "Managed persistent state unavailable")
    require(re.fullmatch(r"[0-9a-f]{40}", args.current) and (not args.previous or re.fullmatch(r"[0-9a-f]{40}", args.previous)),
            "Expected exact release IDs")
    base = pathlib.Path("/opt/trail-staging/releases") / args.current
    here = pathlib.Path(__file__)
    require(here.resolve(strict=True) == base / "deploy/arbutus/cache-gc/trail_release_image_cleanup.py",
            "Cleanup is not attached to the activated release")
    sibling = here.with_name("trail-tagged-gc-preview.py")
    s = sibling.lstat()
    require(stat.S_ISREG(s.st_mode) and s.st_uid == 0 and not (s.st_mode & 0o022), "Snapshot helper custody changed")
    spec = importlib.util.spec_from_file_location("_pinned_release_gc_snapshot", sibling)
    g = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(g)
    time_limit = time.monotonic() + 210
    fd = os.open(g.LOCK, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    def lock():
        a, b = os.fstat(fd), os.stat(g.LOCK, follow_symlinks=False)
        return (stat.S_ISREG(a.st_mode) and a.st_uid == 0 and not a.st_mode & 0o022
                and (a.st_dev, a.st_ino, a.st_mode) == (b.st_dev, b.st_ino, b.st_mode))
    def left():
        return time_limit - time.monotonic()
    try:
        require(lock(), "Untrusted staging lock")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(json.dumps({"state": "busy", "removed": []}), flush=True)
            return
        docker = release_docker(g, left)
        with Interlock(STAGING_STATE) as interlock:
            result = run_cleanup(g, lambda: g.snapshot(docker), docker, lock, left, interlock,
                                 g.TAG + args.current, g.TAG + args.previous if args.previous else "")
        print(json.dumps(result, sort_keys=True), flush=True)
    finally:
        os.close(fd)

if __name__ == "__main__":
    try:
        main()
    except (Hold, OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        print(json.dumps({"state": "hold", "reason": "Cleanup preflight or exact outcome not confirmed; do not replay uncertain attempts"}), flush=True)
        raise SystemExit(2)
