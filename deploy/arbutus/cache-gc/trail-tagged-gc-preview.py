#!/usr/bin/env python3
"""Bounded TRAIL staging image cleanup. Standalone; dry run unless --apply."""
import argparse, datetime, fcntl, json, os, pathlib, re, socket, stat, subprocess, time
ROOT = pathlib.Path("/opt/trail-staging")
DOCKER_ROOT = pathlib.Path("/var/lib/docker")
LOCK = "/var/lock/candiapl-trail-staging.lock"
TAG = "local/candiapl-trail:sha-"
REV = re.compile(r"[0-9a-f]{40}\Z")
IMAGE = re.compile(r"sha256:[0-9a-f]{64}\Z")
CONTAINER = re.compile(r"[0-9a-f]{12,64}\Z")
FLOOR = 6 * 1024**3
MIN_AGE = 12 * 3600
MAX_TAGS = 4
CRITICAL = 2 * 1024**3
COMMAND_CAP = 12
SNAPSHOT_COMMANDS = 6
POST_RESERVE = (2 + SNAPSHOT_COMMANDS) * COMMAND_CAP + 10

class Hold(RuntimeError): pass

def require(condition, message):
    if not condition:
        raise Hold(message)

def docker_for(seconds_left):
  def invoke(*args):
    available = seconds_left()
    require(available >= 1, "Run time budget exhausted before Docker command")
    p = subprocess.run(["/usr/bin/docker", "--context", "default", *args],
        env={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin", "LANG":"C", "HOME":"/root"},
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        encoding="utf-8", timeout=min(COMMAND_CAP, available), check=False)
    if p.returncode != 0:
        raise Hold("Docker query or exact operation not confirmed")
    return p.stdout.strip()
  return invoke

def read_plain(path, limit):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        s = os.fstat(f.fileno())
        require(stat.S_ISREG(s.st_mode) and s.st_uid == 0 and not (s.st_mode & 0o022) and s.st_size <= limit,
                "Invalid release receipt custody")
        raw = f.read(limit + 1)
        require(len(raw) <= limit, "Receipt too large")
        return raw, s.st_mtime

def healthy(root, rev):
    path = root / "releases" / rev
    if path.is_symlink() or not path.is_dir():
        return None
    try:
        source, _ = read_plain(path / ".source-complete", 100)
        if source.decode().strip() != rev:
            return None
        raw, when = read_plain(path / "health.json", 30000)
        data = json.loads(raw)
        if (data["build_commit"] == rev and data["status"] == "ok"
                and data["pipetaskAvailable"] is True and data["callbacksConfigured"] is True):
            return when
    except (OSError, ValueError, KeyError, TypeError, Hold):
        return None
    return None

def snapshot(docker):
    require(os.geteuid() == 0 and socket.gethostname().split(".")[0] == "trail-staging", "Wrong staging host")
    require(docker("context","inspect","default","--format","{{.Endpoints.docker.Host}}")
          in ("unix:///var/run/docker.sock","unix:///run/docker.sock"), "Wrong Docker socket")
    require(docker("info","--format","{{.DockerRootDir}}") == str(DOCKER_ROOT), "Wrong Docker storage")
    link = ROOT / "current"
    require(link.is_symlink(), "Current release link unavailable")
    current = link.resolve(strict=True)
    require(current.parent == ROOT/"releases" and REV.fullmatch(current.name), "Unexpected current release")
    container_ids = docker("ps","-aq").splitlines()
    require(0 < len(container_ids) <= 100 and all(CONTAINER.fullmatch(x) for x in container_ids), "Unexpected container inventory")
    containers = json.loads(docker("inspect","--type","container",*container_ids))
    require(len(containers) == len(container_ids), "Incomplete container inventory")
    refs = {x["Image"] for x in containers}
    require(all(IMAGE.fullmatch(x) for x in refs), "Unverified container image reference")
    succinct = docker("image","ls","local/candiapl-trail","--format","{{.Tag}}").splitlines()
    tags = sorted({TAG+t[4:] for t in succinct if t.startswith("sha-") and REV.fullmatch(t[4:])})
    require(3 <= len(tags) <= 100, "Unexpected staging image inventory")
    # Inspect by exact tag; one engine object may have multiple aliases.
    found = json.loads(docker("image","inspect",*tags))
    records = {}
    observed = {}
    unique = {x["Id"]:x for x in found}
    now = datetime.datetime.now(datetime.timezone.utc).timestamp()
    for image in unique.values():
        ident = image["Id"]
        require(IMAGE.fullmatch(ident), "Unexpected image ID")
        aliases = image.get("RepoTags") or []
        labels = image.get("Config",{}).get("Labels") or {}
        for tag in aliases:
            if tag not in tags:
                continue
            require(tag not in observed, "Duplicate engine tag")
            observed[tag] = ident
            rev = tag[len(TAG):]
            if labels.get("org.opencontainers.image.revision") != rev or labels.get("org.opencontainers.image.source") != "https://github.com/CanDIAPL/TRAIL" or labels.get("ca.candiapl.environment") != "staging":
                continue
            when = healthy(ROOT, rev)
            if when is None or not 0 < when <= now:
                continue
            require(tag not in records, "Duplicated staging tag")
            records[tag] = {"id":ident, "only_tag":aliases==[tag], "when":when, "age":now-when}
    require(set(observed) == set(tags), "Incomplete exact engine tags")
    current_tag = TAG + current.name
    require(current_tag in records and records[current_tag]["id"] in refs, "No verified current image")
    ordered = sorted(records,key=lambda t:(records[t]["when"],t),reverse=True)
    keep = set()
    for tag in ordered:
        if records[tag]["id"] == records[current_tag]["id"]:
            continue
        keep.add(records[tag]["id"])
        if len(keep) == 3:
            break
    require(len(keep)==3, "Three verified distinct rollback images required")
    keep.add(records[current_tag]["id"])
    require(link.resolve(strict=True) == current, "Current release changed while reading")
    s = os.statvfs(DOCKER_ROOT)
    return {"current":current_tag,"active":records[current_tag]["id"],"keep":keep,"refs":refs,
            "records":records,"observed":observed,"free":s.f_bavail*s.f_frsize}

def eligible(s,tag):
    p=s["records"].get(tag)
    return p and p["only_tag"] and p["age"]>=MIN_AGE and p["id"] not in s["keep"]|s["refs"]

def cleanup(scan, cli, lock_valid, apply=False, seconds_left=lambda: float("inf"), journal=lambda _:None):
    require(lock_valid(), "Deployment lock custody lost")
    before=scan()
    if before["free"]<CRITICAL:
        return {"state":"critical-hold","planned":[],"removed":[]}
    if before["free"]>=FLOOR:
        return {"state":"enough-space","planned":[],"removed":[]}
    ordered=sorted((tag for tag in before["records"] if eligible(before,tag)),
                   key=lambda t:(before["records"][t]["when"],t))
    plan=ordered[:MAX_TAGS]
    removed=[]
    if not apply:
        return {"state":"dry-run","planned":plan,"removed":removed}
    for tag in plan:
        require(lock_valid(), "Deployment lock custody lost")
        prior=scan()
        require((prior["current"],prior["active"],prior["keep"])==(before["current"],before["active"],before["keep"]),
                "Protected release set changed")
        if prior["free"]>=FLOOR:
            break
        if prior["free"]<CRITICAL:
            return {"state":"critical-hold","planned":plan,"removed":removed}
        require(eligible(prior,tag) and prior["records"][tag]["id"]==before["records"][tag]["id"], "Candidate changed")
        require(lock_valid(), "Deployment lock custody lost just before operation")
        if seconds_left()<POST_RESERVE:
            return {"state":"time-hold","planned":plan,"removed":removed}
        # No wildcard, digest removal, broad prune, force, retry, or untagged parent cleanup.
        journal({"state":"attempt","tag":tag})
        try:
            cli("image","rm","--no-prune",tag)
            require(not cli("image","ls","--filter","reference="+tag,"--format","{{.Repository}}:{{.Tag}}"),
                    "Removal not confirmed; do not replay")
            require(lock_valid(), "Deployment lock custody lost")
            after=scan()
            require((after["current"],after["active"],after["keep"])==(before["current"],before["active"],before["keep"]),
                    "Protected release set changed after operation")
        except Exception:
            journal({"state":"uncertain","tag":tag,"doNotReplay":True})
            raise
        removed.append(tag)
        journal({"state":"verified","tag":tag})
    return {"state":"complete","planned":plan,"removed":removed}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply",action="store_true")
    args=parser.parse_args()
    require(not args.apply, "Automatic removal is disabled in the staging preview")
    deadline=time.monotonic()+(210 if args.apply else 24)
    seconds_left=lambda:deadline-time.monotonic()
    cli=docker_for(seconds_left)
    require(os.geteuid()==0 and socket.gethostname().split(".")[0]=="trail-staging","Wrong staging host")
    fd=os.open(LOCK,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    try:
        st=os.fstat(fd)
        require(stat.S_ISREG(st.st_mode) and st.st_uid==0 and not(st.st_mode&0o022),"Invalid deployment lock")
        try:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            print(json.dumps({"state":"busy","removed":[]}))
            return
        def same_lock():
            n=os.stat(LOCK,follow_symlinks=False)
            return stat.S_ISREG(n.st_mode) and (n.st_dev,n.st_ino,n.st_uid)==(st.st_dev,st.st_ino,0)
        print(json.dumps(cleanup(lambda:snapshot(cli),cli,same_lock,args.apply,seconds_left,
              lambda row:print(json.dumps(row,sort_keys=True),flush=True)),sort_keys=True),flush=True)
    finally:
        os.close(fd)

if __name__=="__main__":
    try:
        main()
    except (OSError,ValueError,KeyError,TypeError,Hold,subprocess.TimeoutExpired) as e:
        print(json.dumps({"state":"hold","reason":str(e) if isinstance(e,Hold) else "Precheck or operation not confirmed; do not replay"}))
        raise SystemExit(2)
