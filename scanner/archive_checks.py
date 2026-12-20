#!/usr/bin/env python3
"""2026-12-20: safe 30-day archive for data/checks_log.jsonl. NOT run automatically by CI.

Moves rows older than --days (default 30) out of data/checks_log.jsonl into data/archive/checks_log_archive.jsonl
(append-only, nothing is deleted). scanner/dashboard.py reads data/archive/*.jsonl too, so the page is unchanged.
checks_log.jsonl is committed with merge=union, so only run this when no scan workflow is running, and commit the
result together; otherwise a union merge with an older remote copy can bring archived rows back (harmless
duplicates at worst, but it undoes the slimming).

  python3 scanner/archive_checks.py            # dry run: report what would move
  python3 scanner/archive_checks.py --apply    # do it (atomic rewrite of checks_log.jsonl)
  python3 scanner/archive_checks.py --apply --slim-existing-kills   # also slim raw holder arrays in kept KILL rows
"""
import argparse, json, os, sys, tempfile
from datetime import datetime, timedelta, timezone

_HERE = os.path.dirname(os.path.realpath(__file__))
REPO = os.environ.get("FD_REPO") or os.path.dirname(_HERE)
D = os.environ.get("FD_DATA_DIR") or os.path.join(REPO, "data")
LOG = os.path.join(D, "checks_log.jsonl")
ARCHIVE = os.path.join(D, "archive", "checks_log_archive.jsonl")

def _ts(e):
    try:
        t = datetime.fromisoformat(str(e.get("timestamp")).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except Exception:
        return None

def _slim(line, e):
    m = e.get("metrics")
    if e.get("verdict") != "KILL" or not isinstance(m, dict): return line
    if not (isinstance(m.get("oc_holders"), list) or isinstance(m.get("cluster_wallets"), list)): return line
    sys.path.insert(0, _HERE)
    import filter_desk as fd
    e = dict(e); e["metrics"] = fd.slim_kill_metrics(m)
    return json.dumps(e, default=str) + "\n"

def _atomic_write_lines(path, lines):
    d = os.path.dirname(os.path.abspath(path))
    fd_, tmp = tempfile.mkstemp(prefix=f".{os.path.basename(path)}.", suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd_, "w") as f:
            f.writelines(lines); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try: os.remove(tmp)
        except OSError: pass
        raise

def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=float, default=30)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--slim-existing-kills", action="store_true")
    a = ap.parse_args(argv)
    cutoff = datetime.now(timezone.utc) - timedelta(days=a.days)
    keep, move = [], []
    slimmed = 0
    for line in open(LOG):
        if not line.strip(): continue
        if not line.endswith("\n"): line += "\n"
        try: e = json.loads(line)
        except Exception:
            keep.append(line); continue   # unparseable lines stay put
        t = _ts(e)
        if t is not None and t < cutoff:
            move.append(line); continue
        if a.slim_existing_kills:
            nl = _slim(line, e)
            if nl != line: slimmed += 1
            line = nl
        keep.append(line)
    kb = lambda ls: sum(len(x.encode()) for x in ls)
    print(json.dumps({"cutoff_utc": cutoff.isoformat(timespec="seconds"), "move_rows": len(move), "keep_rows": len(keep),
                      "move_bytes": kb(move), "keep_bytes": kb(keep), "slimmed_kill_rows": slimmed, "apply": a.apply}))
    if not a.apply: return 0
    if move:
        os.makedirs(os.path.dirname(ARCHIVE), exist_ok=True)
        with open(ARCHIVE, "a") as f:
            f.writelines(move); f.flush(); os.fsync(f.fileno())
        # verify the archive holds everything before rewriting the active log
        archived = sum(1 for _ in open(ARCHIVE))
        if archived < len(move):
            print("archive verification failed; active log left untouched", file=sys.stderr); return 1
    if move or slimmed:
        _atomic_write_lines(LOG, keep)
    return 0

if __name__ == "__main__":
    sys.exit(main())
