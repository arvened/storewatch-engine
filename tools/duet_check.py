#!/usr/bin/env python3
"""Schema gate for Claude Duet's proposals (Eduard's gate checklist, «Все пять», 23.12.2026).

Duet never writes raw data or publishes (rule 23.12.2026). It puts a proposal as a JSON file in
proposals/<day>-<niche>-<kind>.json on a branch of the private data repository and opens a pull request;
the check below must pass before anyone merges it, and only a pipeline step (never Duet) applies it.

    python tools/duet_check.py FILE [FILE ...]      exit 1 if any file breaks the format

Format (fixed; anything else is rejected):
{
  "kind":   "sku_match" | "shop_diagnosis" | "price_anomaly",
  "niche":  "cosmetics-de",                 # registry code: a-z 0-9 - _
  "day":    "2026-12-23",                   # the verified history day the proposal is based on
  "author": "duet",
  "items":  [ ... 1 to 200 items ... ]      # the per-task limit (checklist: no endless lists)
}
sku_match item:      {"a": REF, "b": REF, "decision": "same"|"different"|"unsure",
                      "confidence": 0..1, "evidence": text}
shop_diagnosis item: {"store_url": url, "symptom": one of SYMPTOMS, "cause": text, "fix": text,
                      "files": [repo paths]}
price_anomaly item:  {"ref": REF, "old": number > 0, "new": number >= 0,
                      "decision": "real"|"error"|"unsure", "evidence": text}
REF = {"store_url": url, "handle": text, "variant_title": text}
text = string of 1..300 characters. No other keys anywhere. Standard library only.
"""
from __future__ import annotations

import json
import re
import sys

KINDS = {"sku_match", "shop_diagnosis", "price_anomaly"}
SYMPTOMS = {"not_read", "empty", "collapse", "zero_prices", "stale", "layout_changed", "blocked", "captcha",
            "shipping_price", "other"}
MAX_ITEMS = 200
NICHE = re.compile(r"^[a-z0-9_-]{1,40}$")
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
URL = re.compile(r"^https?://[^\s/]+\.[^\s/]+")


def _keys(obj, allowed, where, errs):
    if not isinstance(obj, dict):
        errs.append(f"{where}: must be an object")
        return False
    extra, missing = set(obj) - set(allowed), set(allowed) - set(obj)
    if extra:
        errs.append(f"{where}: unknown keys {sorted(extra)}")
    if missing:
        errs.append(f"{where}: missing keys {sorted(missing)}")
    return not extra and not missing


def _text(v, where, errs, max_len=300):
    if not isinstance(v, str) or not v.strip() or len(v) > max_len:
        errs.append(f"{where}: text of 1..{max_len} characters expected")


def _url(v, where, errs):
    if not isinstance(v, str) or not URL.match(v):
        errs.append(f"{where}: shop address (https://...) expected")


def _num(v, where, errs, low, high=None, low_ok=True):
    ok = isinstance(v, (int, float)) and not isinstance(v, bool) and (v >= low if low_ok else v > low) \
        and (high is None or v <= high)
    if not ok:
        errs.append(f"{where}: number {'>=' if low_ok else '>'} {low}{'' if high is None else f' and <= {high}'} expected")


def _ref(v, where, errs):
    if _keys(v, ("store_url", "handle", "variant_title"), where, errs):
        _url(v["store_url"], f"{where}.store_url", errs)
        _text(v["handle"], f"{where}.handle", errs, 500)
        if not isinstance(v["variant_title"], str) or len(v["variant_title"]) > 300:
            errs.append(f"{where}.variant_title: text up to 300 characters expected")


def check(doc) -> list[str]:
    errs: list[str] = []
    if not _keys(doc, ("kind", "niche", "day", "author", "items"), "proposal", errs):
        return errs
    if doc["kind"] not in KINDS:
        errs.append(f"kind: one of {sorted(KINDS)} expected")
    if not isinstance(doc["niche"], str) or not NICHE.match(doc["niche"]):
        errs.append("niche: registry code expected")
    if not isinstance(doc["day"], str) or not DAY.match(doc["day"]):
        errs.append("day: YYYY-MM-DD expected")
    if doc["author"] != "duet":
        errs.append('author: "duet" expected')
    items = doc["items"]
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_ITEMS:
        errs.append(f"items: list of 1..{MAX_ITEMS} expected")
        return errs
    for i, it in enumerate(items):
        w = f"items[{i}]"
        if doc["kind"] == "sku_match":
            if _keys(it, ("a", "b", "decision", "confidence", "evidence"), w, errs):
                _ref(it["a"], f"{w}.a", errs)
                _ref(it["b"], f"{w}.b", errs)
                if it["decision"] not in ("same", "different", "unsure"):
                    errs.append(f"{w}.decision: same / different / unsure expected")
                _num(it["confidence"], f"{w}.confidence", errs, 0, 1)
                _text(it["evidence"], f"{w}.evidence", errs)
        elif doc["kind"] == "shop_diagnosis":
            if _keys(it, ("store_url", "symptom", "cause", "fix", "files"), w, errs):
                _url(it["store_url"], f"{w}.store_url", errs)
                if it["symptom"] not in SYMPTOMS:
                    errs.append(f"{w}.symptom: one of {sorted(SYMPTOMS)} expected")
                _text(it["cause"], f"{w}.cause", errs)
                _text(it["fix"], f"{w}.fix", errs)
                files = it["files"]
                if not isinstance(files, list) or len(files) > 10 or not all(
                        isinstance(f, str) and f and not f.startswith("/") and ".." not in f for f in files):
                    errs.append(f"{w}.files: up to 10 repository paths expected")
        elif doc["kind"] == "price_anomaly":
            if _keys(it, ("ref", "old", "new", "decision", "evidence"), w, errs):
                _ref(it["ref"], f"{w}.ref", errs)
                _num(it["old"], f"{w}.old", errs, 0, low_ok=False)
                _num(it["new"], f"{w}.new", errs, 0)
                if it["decision"] not in ("real", "error", "unsure"):
                    errs.append(f"{w}.decision: real / error / unsure expected")
                _text(it["evidence"], f"{w}.evidence", errs)
        if len(errs) > 50:
            errs.append("... stopped after 50 problems")
            break
    return errs


def main(argv=None):
    paths = (argv if argv is not None else sys.argv[1:])
    bad = 0
    for p in paths:
        try:
            with open(p, encoding="utf-8") as f:
                doc = json.load(f)
        except (OSError, ValueError) as e:
            print(f"FAIL {p}: not readable JSON ({type(e).__name__})")
            bad += 1
            continue
        errs = check(doc)
        if errs:
            bad += 1
            print(f"FAIL {p}:")
            for e in errs:
                print(f"  - {e}")
        else:
            print(f"ok   {p}: {doc['kind']}, {len(doc['items'])} item(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
