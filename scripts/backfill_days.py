#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
backfill_days.py · 从 content/episodes.json + content/deals.json 补齐 data/<YYYY-MM-DD>/ 缺失日期
不覆盖已有日期目录；补齐后自动交给 scripts/07_site.py --no-sync 生成完整静态站。
"""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONTENT = ROOT / "content"
DATA = ROOT / "data"


def rank_to_heat(rank, idx):
    if isinstance(rank, (int, float)) and rank > 0:
        if rank <= 8:
            return 5
        if rank <= 25:
            return 4
        if rank <= 60:
            return 3
        return 2
    return 5 if idx == 0 else (4 if idx <= 2 else 3)


def clean_headline(h, dt):
    if not h:
        return f"{dt} AI 福利与优惠"
    h = re.sub(r"【[^】]*】", "", h).strip()
    return h or f"{dt} AI 福利与优惠"


def main():
    deals_data = json.loads((CONTENT / "deals.json").read_text(encoding="utf-8")).get("deals") or []
    ep_data = json.loads((CONTENT / "episodes.json").read_text(encoding="utf-8")).get("episodes") or []

    deals_by_id = {d.get("id"): d for d in deals_data if d.get("id")}
    deals_by_name = {d.get("name"): d for d in deals_data if d.get("name")}

    existing = {p.name for p in DATA.iterdir() if p.is_dir()} if DATA.is_dir() else set()
    added_days = []

    for ep in ep_data:
        dt = ep.get("date")
        if not dt or dt in existing:
            continue

        freebies = []
        raw_deals = ep.get("deals") or []
        picks = ep.get("picks") or []

        for idx, item in enumerate(raw_deals):
            raw_name = re.sub(r"^\d+\.\s*", "", (item.get("name") or "").strip())
            fields = item.get("fields") or {}
            ref = deals_by_name.get(raw_name) or {}

            benefit = (
                fields.get("value")
                or fields.get("上屏文案")
                or ref.get("value")
                or ref.get("summary")
                or raw_name
            )
            cond = fields.get("condition") or ref.get("condition") or ref.get("elig") or "见详情"
            deadline = fields.get("deadline") or ref.get("deadline") or ref.get("expires") or None
            src = fields.get("source_url") or ref.get("source_url") or ref.get("url") or ep.get("url") or ""

            freebies.append({
                "name": raw_name,
                "platform": ref.get("platform") or "",
                "benefit": benefit,
                "condition": cond,
                "deadline": deadline,
                "heat": rank_to_heat(ref.get("rank"), idx),
                "confidence": "high",
                "source_url": src,
            })

        # Fallback to picks if episode page had no detailed deal blocks
        if not freebies and picks:
            for idx, p in enumerate(picks):
                slug = (p.get("url") or "").rstrip("/").split("/")[-1]
                ref = deals_by_id.get(slug) or {}
                name = (p.get("name") or ref.get("name") or "").strip()
                if not name:
                    continue
                freebies.append({
                    "name": name,
                    "platform": ref.get("platform") or "",
                    "benefit": ref.get("value") or ref.get("summary") or name,
                    "condition": ref.get("condition") or ref.get("elig") or "见详情",
                    "deadline": ref.get("deadline") or ref.get("expires") or None,
                    "heat": rank_to_heat(ref.get("rank"), idx),
                    "confidence": "high",
                    "source_url": ref.get("source_url") or ep.get("url") or "",
                })

        if not freebies:
            continue

        day_dir = DATA / dt
        day_dir.mkdir(parents=True, exist_ok=True)
        (day_dir / "freebies.json").write_text(
            json.dumps(freebies, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        (day_dir / "content.json").write_text(
            json.dumps({
                "meta": {"volume": dt},
                "overview": {"big_stat": {"label": clean_headline(ep.get("headline"), dt)}},
            }, ensure_ascii=False, indent=1),
            encoding="utf-8",
        )
        (day_dir / "stats.json").write_text(
            json.dumps({
                "date": dt,
                "qualified": len(freebies),
            }, ensure_ascii=False, indent=1),
            encoding="utf-8",
        )
        added_days.append((dt, len(freebies)))

    print(f"✓ 补齐 {len(added_days)} 个缺失日期：")
    for dt, cnt in sorted(added_days):
        print(f"  + {dt} ({cnt} 条)")


if __name__ == "__main__":
    main()
