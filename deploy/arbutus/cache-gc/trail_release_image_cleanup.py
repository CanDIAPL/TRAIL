#!/usr/bin/env python3
"""Bounded staging deployment image retention. Never prunes build cache."""
import argparse, fcntl, importlib.util, pathlib, socket, subprocess, time
import os, stat, json, re
from enum import Enum

class HoldReason(Enum):
    PREFLIGHT_OR_OUTCOME = "preflight-or-outcome-unconfirmed"
    PENDING_RECEIPT = "pending-receipt"
    MANAGED_STATE = "managed-state-untrusted"
    RECEIPT_CUSTODY = "receipt-custody-unconfirmed"
    REMOVAL_UNCONFIRMED = "removal-unconfirmed"
    TAG_ABSENCE_UNCONFIRMED = "tag-absence-unconfirmed"
    PROTECTION_UNCONFIRMED = "protection-unconfirmed"

class Hold(RuntimeError):
    def __init__(self, message, reason=HoldReason.PREFLIGHT_OR_OUTCOME):
        super().__init__(message)
        self.reason = reason

def hold_report(error):
    reason = error.reason if isinstance(error, Hold) else None
    if not isinstance(reason, HoldReason):
        reason = HoldReason.PREFLIGHT_OR_OUTCOME
    return {
        "state": "hold",
        "reason": reason.value,
        "message": "Cleanup stopped safely; do not replay uncertain attempts",
    }

class Interlock:
    legacy_name = "pending.json"
    name_pattern = re.compile(r"pending-([0-9a-f]{40})\.json")
    tag_pattern = re.compile(r"local/candiapl-trail:sha-([0-9a-f]{40})")
    image_pattern = re.compile(r"sha256:[0-9a-f]{64}")
    max_bytes = 512
    max_receipts = 100
    def __init__(self, directory):
        self.directory = os.fspath(directory)
        self.parent = self.stamp = None
    def __enter__(self):
        p=os.open(self.directory, os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        s=os.fstat(p)
        if s.st_uid!=os.geteuid() or stat.S_IMODE(s.st_mode)!=0o700:
            os.close(p); raise Hold("Untrusted state directory", HoldReason.MANAGED_STATE)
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
            raise Hold("State directory changed", HoldReason.MANAGED_STATE)
    def pending_names(self):
        self.check_directory()
        names = sorted(x for x in os.listdir(self.parent) if x.startswith("pending"))
        if len(names) > self.max_receipts or any(n != self.legacy_name and not self.name_pattern.fullmatch(n) for n in names):
            raise Hold("Untrusted pending receipt inventory", HoldReason.RECEIPT_CUSTODY)
        return names

    def read_receipt(self, name):
        self.check_directory()
        fd = os.open(name, os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK, dir_fd=self.parent)
        with os.fdopen(fd, "rb") as f:
            st = os.fstat(f.fileno())
            if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid()
                or stat.S_IMODE(st.st_mode) != 0o600 or st.st_nlink != 1 or st.st_size > self.max_bytes):
                raise Hold("Pending receipt custody changed", HoldReason.RECEIPT_CUSTODY)
            raw = f.read(self.max_bytes + 1)
        g = os.stat(name, dir_fd=self.parent, follow_symlinks=False)
        stamp = (st.st_dev, st.st_ino)
        if (g.st_dev, g.st_ino, g.st_size, g.st_mtime_ns, g.st_mode, g.st_uid, g.st_nlink) != (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_mode, st.st_uid, st.st_nlink) or len(raw) != st.st_size:
            raise Hold("Pending receipt replaced", HoldReason.RECEIPT_CUSTODY)
        return stamp, raw

    def quarantined(self):
        quarantined = {}
        names = self.pending_names()
        for name in names:
            stamp, raw = self.read_receipt(name)
            try:
                data = json.loads(raw)
                if set(data) != {"schema","tag","image"} or type(data["schema"]) is not int or data["schema"] != 1:
                    raise ValueError("Unexpected receipt")
                tag, image = data["tag"], data["image"]
                candidate = self.tag_pattern.fullmatch(tag)
                if not candidate or not self.image_pattern.fullmatch(image):
                    raise ValueError("Unverified receipt key")
                if name != self.legacy_name and self.name_pattern.fullmatch(name)[1] != candidate[1]:
                    raise ValueError("Receipt filename disagrees")
                if tag in quarantined:
                    raise ValueError("Duplicate receipts for one tag")
            except (ValueError, TypeError, KeyError) as exc:
                raise Hold("Unknown pending receipt", HoldReason.RECEIPT_CUSTODY) from exc
            quarantined[tag] = (image, stamp, raw)
        if self.pending_names() != names:
            raise Hold("Pending receipt inventory changed", HoldReason.RECEIPT_CUSTODY)
        return quarantined

    def before(self, name):
        self.check_directory()
        try: os.stat(name,dir_fd=self.parent,follow_symlinks=False)
        except FileNotFoundError: return
        raise Hold("A previous exact tag attempt remains quarantined", HoldReason.PENDING_RECEIPT)

    def arm(self, tag, image):
        key = self.tag_pattern.fullmatch(tag)
        if not key or not self.image_pattern.fullmatch(image):
            raise Hold("Not an exact staging receipt")
        name = "pending-" + key[1] + ".json"
        self.before(name)
        raw=(json.dumps({"schema":1,"tag":tag,"image":image},sort_keys=True)+"\n").encode()
        fd=os.open(name,os.O_WRONLY|os.O_NOFOLLOW|os.O_CREAT|os.O_EXCL,0o600,dir_fd=self.parent)
        with os.fdopen(fd,"wb") as f:
            f.write(raw); f.flush(); os.fsync(f.fileno())
            st=os.fstat(f.fileno()); stamp=(st.st_dev,st.st_ino)
        os.fsync(self.parent)
        self.check_directory()
        return name,stamp,raw

    def finish(self, receipt, *, postconditions_verified):
        if postconditions_verified is not True:
            raise Hold("Receipt stays armed until protected state and absence are verified")
        name,stamp,raw=receipt
        if not self.name_pattern.fullmatch(name) or self.read_receipt(name) != (stamp,raw):
            raise Hold("Pending receipt custody changed", HoldReason.RECEIPT_CUSTODY)
        os.unlink(name,dir_fd=self.parent)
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


def require(valid, message, reason=HoldReason.PREFLIGHT_OR_OUTCOME):
    if not valid:
        raise Hold(message, reason)

def verify_pending_mapping(snapshot, pending):
    for tag, (image, _stamp, _raw) in pending.items():
        if tag in snapshot["observed"] and snapshot["observed"][tag] != image:
            raise Hold("A quarantined tag was reassigned", HoldReason.RECEIPT_CUSTODY)


def choose_tags(g, snapshot, protected, pending):
    # A legacy or per-tag unresolved receipt authorizes no removal, even if
    # its tag disappears or becomes an alias. Protect its immutable ID as well.
    blocked = set(protected) | {receipt[0] for receipt in pending.values()}
    return sorted((tag for tag in snapshot["records"]
                   if tag not in pending and g.eligible(snapshot, tag)
                   and snapshot["records"][tag]["id"] not in blocked),
                  key=lambda tag: (snapshot["records"][tag]["when"], tag))[:g.MAX_TAGS]


def run_cleanup(g, scan, cli, valid_lock, seconds_left, interlock, current, previous):
    """Protect current, three verified rollback IDs, and the immediate previous release."""
    require(valid_lock(), "Deployment lock unavailable")
    quarantined = interlock.quarantined()
    def verify_quarantine(s):
        if interlock.quarantined() != quarantined:
            raise Hold("Pending receipt inventory changed", HoldReason.RECEIPT_CUSTODY)
        verify_pending_mapping(s, quarantined)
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
    verify_quarantine(original)
    baseline = protection(original)
    if original["free"] < g.CRITICAL:
        return {"state": "critical-hold", "removed": []}
    selected = choose_tags(g, original, baseline[2], quarantined)
    removed = []
    verified_after_uncertain_exit = []
    def result(state):
        return {"state": state, "plannedCount": len(selected), "quarantinedCount":len(quarantined), "removed": removed,
                "verifiedAfterUncertainExit": verified_after_uncertain_exit}
    for tag in selected:
        require(valid_lock(), "Deployment lock custody lost")
        if seconds_left() < reserved_seconds(g):
            return result("budget-hold")
        prior = scan()
        verify_quarantine(prior)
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
                    "Exact outcome not confirmed; pending receipt retained", HoldReason.REMOVAL_UNCONFIRMED)
        require(not cli("image", "ls", "--filter", "reference=" + tag, "--format", "{{.Repository}}:{{.Tag}}"),
                "Exact absence not confirmed", HoldReason.TAG_ABSENCE_UNCONFIRMED)
        require(valid_lock(), "Deployment lock changed after tag operation")
        after = scan()
        require(protection(after) == baseline and tag not in after["observed"], "Post-operation evidence disagrees", HoldReason.PROTECTION_UNCONFIRMED)
        interlock.finish(receipt, postconditions_verified=True)
        verify_quarantine(after)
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
    except (Hold, OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        print(json.dumps(hold_report(error), sort_keys=True), flush=True)
        raise SystemExit(2)
