#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""回放 02_select 的每一步，看指定条目在哪一步被丢掉。"""

import sys
import io
import json
import importlib.util
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = Path(__file__).resolve().parent.parent
CFG = json.loads((ROOT / "pipeline.json").read_text(encoding="utf-8"))
sys.path.insert(0, CFG["paths"]["skill_scripts"].replace("/", "\\"))

spec = importlib.util.spec_from_file_location("sel", ROOT / "scripts" / "02_select.py")
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)


def trace(date, needles):
    run_dir = ROOT / "runs" / date
    raw = json.loads((run_dir / "raw.json").read_text(encoding="utf-8"))

    structured, loose = [], []
    for it in raw:
        sb = it.get("sb") if isinstance(it, dict) else None
        if isinstance(sb, dict) and sb.get("name"):
            structured.append(sb)
        else:
            loose.append(it)

    print(f"原始 {len(raw)} 条 → 结构化 {len(structured)} / 松散 {len(loose)}")

    items = S.dedupe(S.normalize(structured))
    print(f"normalize+dedupe → {len(items)}")

    items = S.collapse_free_models(items)
    print(f"collapse_free_models → {len(items)}")

    drop = CFG["thresholds"]["min_heat"]
    items = [x for x in items if x["heat"] >= drop]
    print(f"heat≥{drop} → {len(items)}")

    excl = S.apply_exclusions(items, CFG.get("exclude_patterns"))
    print(f"apply_exclusions → {len(excl)}")

    seen_url, seen_name = S.load_history(date)
    import datetime
    today = datetime.date.fromisoformat(date)
    print("\n逐条追踪：")
    for it in excl:
        if not any(n in it["name"] for n in needles):
            continue
        hits = S.history_hits(it["name"], it["source_url"], seen_url, seen_name)
        dl = S.parse_deadline(it.get("deadline"))
        exp = S.is_expired(dl, today)
        print(f"  {it['name'][:44]}")
        print(f"    heat={it['heat']} platform={it.get('platform')!r}")
        print(f"    往期={hits or '无'}  过期={dl.isoformat() if dl else '—'} expired={exp}")
        if hits:
            print(f"    → 归为 repeats，heat 降为 {max(1, it['heat'] - 1)}")
        if exp:
            print("    → 已过期，剔除")

    fresh, repeats = [], []
    for it in excl:
        hits = S.history_hits(it["name"], it["source_url"], seen_url, seen_name)
        if hits:
            repeats.append((it, hits))
        else:
            fresh.append(it)
    print(f"\n全新 {len(fresh)} / 往期 {len(repeats)}  target={CFG['thresholds']['target_items']}")
    print("往期条目（按降权后排序）：")
    pad = []
    for it, hits in repeats:
        it2 = dict(it)
        it2["heat"] = max(1, it2["heat"] - 1)
        pad.append(it2)
    for p in sorted(pad, key=lambda x: (-x["heat"], x["name"])):
        print(f"    [{p['heat']}] {p['name'][:48]}")


if __name__ == "__main__":
    trace(sys.argv[1], sys.argv[2:])