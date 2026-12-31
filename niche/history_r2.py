#!/usr/bin/env python3
"""Copy price history to Cloudflare R2 as changes only, and prove it (decision 21.12.2026).

For each niche: every day in the git history (history/<niche>/<day>.csv.gz) that R2 does
not have yet is stored as hist/<niche>/base/<day>.csv.gz (full copy: first stored day of
a month, after a gap, or when the columns change) or hist/<niche>/delta/<day>.csv.gz
(changes since the previous git day). Then the last --verify days are rebuilt from R2
alone and compared row by row with the git files. Nothing in git is changed or deleted here.

Switch 31.12.2026 (Eduard: «Оба», after 8 clean daily checks 23-30.12): with --primary r2
R2 is the main copy of the price history and git is a copy. The collector still writes the
day to git first (archive control, gates and letters read it there); this job then has to
get every git day into R2: a day missing in R2 is an error, not a note. Days are rebuilt
from R2 alone with tools/hist_restore.py. --prefix keeps a region in its own R2 folder
(Americas: us/ -> us/hist/<niche>/...).

    python niche/history_r2.py --history data/history --niches "tea choco" \
        --out data/status/history-r2.md [--verify 7] [--dry] [--primary r2] [--prefix us/]

R2 goes through niche/r2.sh (keys R2_ACCESS_KEY_ID / R2_SECRET_ACCESS_KEY). Uploads stop
while R2 would pass 8 GB (free plan 10 GB).
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import history_delta as hd  # noqa: E402

DAY = re.compile(r"^(\d{4}-\d{2}-\d{2})\.csv\.gz$")
KEY = re.compile(r"hist/([^/]+)/(base|delta)/(\d{4}-\d{2}-\d{2})\.csv\.gz$")
PREFIX = ""   # R2 folder of a region ("" = Europe, "us/" = Americas); set from --prefix
R2 = os.environ.get("HIST_R2_SH") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "r2.sh")
LIMIT = 8_000_000_000


def r2(*args, capture=False):
    res = subprocess.run(["bash", R2, *args], capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"r2 {args[0]} failed: {(res.stderr or res.stdout).strip()[-300:]}")
    return res.stdout if capture else None


def stored(niche):
    """-> {day: (kind, size)} already in R2 for this niche"""
    out = {}
    res = subprocess.run(["bash", R2, "ls", f"{PREFIX}hist/{niche}/"], capture_output=True, text=True)
    err = "\n".join(l for l in res.stderr.splitlines() if not l.startswith("R2 http"))  # endpoint probe notes
    if res.returncode != 0 and (res.stdout.strip() or err.strip()):
        raise RuntimeError(f"r2 ls failed: {(err or res.stdout).strip()[-300:]}")
    # aws s3 ls exits 1 with no output when nothing is stored under the prefix yet
    for line in res.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 4:
            m = KEY.search(parts[-1])
            if m and m.group(1) == niche and parts[-1].startswith(f"{PREFIX}hist/"):
                out[m.group(3)] = (m.group(2), int(parts[2]))
    return out


def content_sha(path):
    """sha256 of the unpacked file: the same text gives the same sum, whatever gzip wrote"""
    h = hashlib.sha256()
    with gzip.open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def count_rows(path):
    with gzip.open(path, "rb") as f:
        return max(0, sum(1 for _ in f) - 1)


def load_manifest(niche, tmp):
    """hist/<niche>/manifest.json: one entry per stored day (kind, bytes, sha256, rows)"""
    local = os.path.join(tmp, f"{niche}-manifest.json")
    res = subprocess.run(["bash", R2, "get", f"{PREFIX}hist/{niche}/manifest.json", local], capture_output=True, text=True)
    if res.returncode != 0 or not os.path.exists(local):
        return {"niche": niche, "days": {}}
    with open(local, encoding="utf-8") as f:
        return json.load(f)


def git_days(folder):
    return sorted(m.group(1) for f in os.listdir(folder) if (m := DAY.match(f)))


def git_day_changed(entry, kind, src):
    """Was the git file of an already stored day rewritten since it was stored?
    Newer manifest entries keep the sum of the git file (src_sha256); older ones only the
    sum of what was stored (equal to the git file for a base copy) and the row count."""
    if not entry:
        return False
    if entry.get("src_sha256"):
        return entry["src_sha256"] != content_sha(src)
    if kind == "base" and entry.get("sha256"):
        return entry["sha256"] != content_sha(src)
    return entry.get("rows") is not None and entry["rows"] != count_rows(src)


def plan_kind(day, prev_git, prev_stored):
    """base or delta for a day that is not in R2 yet"""
    if prev_git is None or prev_stored != prev_git:
        return "base"          # first day, or the chain has a hole
    if day[:7] != prev_git[:7]:
        return "base"          # new month: fresh full copy
    return "delta"


def sync_niche(niche, folder, verify, dry, total, tmp, manifests, primary="git"):
    days = git_days(folder)
    have = stored(niche)
    man = {"niche": niche, "days": {}} if dry else load_manifest(niche, tmp)
    mdays = man["days"]
    new, notes = 0, []
    last_stored = None
    for i, day in enumerate(days):
        prev_git = days[i - 1] if i else None
        src = os.path.join(folder, f"{day}.csv.gz")
        if day in have:
            if not git_day_changed(mdays.get(day), have[day][0], src):
                last_stored = day
                continue
            # the git file of a stored day was rewritten (21.12.2026: an automatic retry re-collected
            # a saved day): store it again under the same key, so the chain matches git again
            kind = have[day][0]
            if kind == "delta" and (prev_git is None or last_stored != prev_git):
                kind = "base"
            notes.append(f"{day}: git file changed after storing, stored again ({kind})")
        else:
            kind = plan_kind(day, prev_git, last_stored)
        out = src
        if kind == "delta":
            out = os.path.join(tmp, f"{niche}-{day}.delta.csv.gz")
            try:
                hd.make(os.path.join(folder, f"{prev_git}.csv.gz"), src, out)
            except (hd.ColumnsChanged, hd.SameShopTwice) as exc:
                kind, out = "base", src
                notes.append(f"{day}: full copy ({type(exc).__name__})")
        else:
            try:
                hd.read(src)
            except hd.SameShopTwice:
                notes.append(f"{day}: shop with two snapshot times, rebuild check will show it")
        size = os.path.getsize(out)
        if total[0] + size > LIMIT:
            notes.append(f"R2 LIMIT: {day} and later not stored")
            break
        if not dry:
            r2("put", out, f"{PREFIX}hist/{niche}/{kind}/{day}.csv.gz")
        mdays[day] = dict(kind=kind, bytes=size, sha256=content_sha(out), rows=count_rows(src),
                          src_sha256=content_sha(src),
                          stored_at=dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"))
        have[day] = (kind, size)
        total[0] += size
        last_stored = day
        new += 1
    # rebuild from R2 alone and compare with git, walking each month chain once
    # days stored before the manifest existed: describe them once
    for d, (kind, size) in sorted(have.items()):
        if d not in mdays and not dry:
            local = os.path.join(tmp, f"{niche}-{d}.m.csv.gz")
            r2("get", f"{PREFIX}hist/{niche}/{kind}/{d}.csv.gz", local)
            src = os.path.join(folder, f"{d}.csv.gz")
            mdays[d] = dict(kind=kind, bytes=size, sha256=content_sha(local),
                            rows=count_rows(src) if os.path.exists(src) else None, stored_at=None)
            os.remove(local)
    checked, bad = 0, []
    window = [d for d in days if d in have][-verify:] if verify else []
    if window and not dry:
        chain_days = [d for d in sorted(have) if d <= window[-1]]
        start = max(i for i, d in enumerate(chain_days) if have[d][0] == "base" and d <= window[0])
        header = rows = times = None
        for d in chain_days[start:]:
            local = os.path.join(tmp, f"{niche}-{d}.r2.csv.gz")
            r2("get", f"{PREFIX}hist/{niche}/{have[d][0]}/{d}.csv.gz", local)
            if mdays.get(d, {}).get("sha256") not in (None, content_sha(local)):
                bad.append(f"{d} (sum differs from manifest)")
            try:
                if have[d][0] == "base":
                    header, rows, times = hd.read(local)
                else:
                    rows, times = hd.apply(header, rows, local)
                if d in window:
                    ok = (header, rows, times) == hd.read(os.path.join(folder, f"{d}.csv.gz"))
                    checked += 1
                    if not ok:
                        bad.append(d)
            except (hd.ColumnsChanged, hd.SameShopTwice, SystemExit) as exc:
                bad.append(f"{d} ({exc})")
            os.remove(local)
    missing_days = [d for d in days if d not in mdays]
    if not dry:
        mpath = os.path.join(tmp, f"{niche}-manifest.json")
        with open(mpath, "w", encoding="utf-8") as f:
            json.dump(man, f, ensure_ascii=False, indent=1, sort_keys=True)
        r2("put", mpath, f"{PREFIX}hist/{niche}/manifest.json")
    manifests[niche] = man
    if missing_days:
        txt = f"нет в R2: {', '.join(missing_days[:5])}{' …' if len(missing_days) > 5 else ''}"
        notes.append(txt)
        if primary == "r2" and not dry:
            bad.append(txt)   # R2 is the main copy: a day that did not get there is a failure
    size_r2 = sum(s for _, s in have.values())
    return dict(niche=niche, git=len(days), r2=len(have), new=new, checked=checked, bad=bad,
                bases=sum(1 for k, _ in have.values() if k == "base"), r2_bytes=size_r2,
                git_bytes=sum(os.path.getsize(os.path.join(folder, f"{d}.csv.gz")) for d in days),
                notes=notes)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--history", required=True)
    ap.add_argument("--niches", required=True, help='space separated ids, or "all"')
    ap.add_argument("--out", required=True)
    ap.add_argument("--verify", type=int, default=7, help="check the last N stored days (0 = none)")
    ap.add_argument("--dry", action="store_true", help="plan only, no R2 calls")
    ap.add_argument("--manifest-out", default="", help="combined manifest copy (json) for the private repo")
    ap.add_argument("--primary", choices=["git", "r2"], default="git", help="which copy is the main one (r2 from 31.12.2026)")
    ap.add_argument("--prefix", default="", help='R2 folder of a region, e.g. "us/"')
    a = ap.parse_args(argv)
    global PREFIX
    PREFIX = a.prefix
    names = (sorted(n for n in os.listdir(a.history) if os.path.isdir(os.path.join(a.history, n)))
             if a.niches.strip() == "all" else a.niches.split())
    total = [0 if a.dry else int(r2("total", capture=True).strip() or 0)]
    res, manifests = [], {}
    with tempfile.TemporaryDirectory() as tmp:
        for n in names:
            folder = os.path.join(a.history, n)
            if not os.path.isdir(folder):
                res.append(dict(niche=n, error="no history folder"))
                continue
            try:
                res.append(sync_niche(n, folder, a.verify, a.dry, total, tmp, manifests, a.primary))
            except Exception as exc:  # one niche must not stop the others
                res.append(dict(niche=n, error=f"{type(exc).__name__}: {str(exc)[:200]}"))
    today = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [f"# История цен в R2 (только изменения) — проверка {today}", "",
             ("R2 — основная копия истории, git — копия (переключение 31.12.2026); день, не попавший в R2, — ошибка."
              if a.primary == "r2" else "Git остаётся основной копией.")
             + " «Совпало» = день, собранный только из R2, равен файлу в git строка в строку.", "",
             "| Ниша | Дней в git | Дней в R2 | Новых | Проверено | Совпало | Расхождения | Git, МБ | R2, МБ | Сжатие |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    clean = True
    for r in res:
        if "error" in r:
            clean = False
            lines.append(f"| {r['niche']} | ОШИБКА: {r['error']} |  |  |  |  |  |  |  |  |")
            continue
        ok = r["checked"] - len(r["bad"])
        clean &= not r["bad"]
        ratio = f"{r['git_bytes'] / r['r2_bytes']:.1f}x" if r["r2_bytes"] else ""
        lines.append(f"| {r['niche']} | {r['git']} | {r['r2']} | {r['new']} | {r['checked']} | {ok} | "
                     f"{', '.join(r['bad']) or '—'} | {r['git_bytes'] / 1e6:.1f} | {r['r2_bytes'] / 1e6:.1f} | {ratio} |")
        for note in r["notes"]:
            lines.append(f"|  | {note} |  |  |  |  |  |  |  |  |")
    lines += ["", f"Итог: {'ВСЁ СОВПАЛО' if clean else 'ЕСТЬ РАСХОЖДЕНИЯ ИЛИ ОШИБКИ'}. "
              f"R2 всего: {total[0] / 1e9:.2f} ГБ из 10 (порог 8)."]
    if a.manifest_out:
        os.makedirs(os.path.dirname(a.manifest_out) or ".", exist_ok=True)
        old = {}
        if os.path.exists(a.manifest_out):
            with open(a.manifest_out, encoding="utf-8") as f:
                old = json.load(f)
        old.update(manifests)
        with open(a.manifest_out, "w", encoding="utf-8") as f:
            json.dump(old, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0 if clean else 1


if __name__ == "__main__":
    sys.exit(main())
