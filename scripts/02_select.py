#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
阶段2：从原始资讯里筛选出"羊毛"条目并结构化

硬性门槛：benefit 必须含具体数字或时长，否则丢弃。
输出：runs/<date>/freebies.json
"""

import sys
import json
import re
import datetime
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = Path(__file__).resolve().parent.parent
CFG = json.loads((ROOT / "pipeline.json").read_text(encoding="utf-8"))
sys.path.insert(0, CFG["paths"]["skill_scripts"].replace("/", "\\"))

import llm_analyzer as L   # noqa: E402


def chunk(items, size):
    for i in range(0, len(items), size):
        yield items[i:i + size]


PROMPT = """你是 AI 领域的福利信息编辑。从下面的资讯里挑出**真正的羊毛**：
免费额度、限时免费、赠送、限时折扣、免费试用、无门槛送额度。

## 判定标准（严格执行）
- ✅ 要：有具体数字或时长，例如"3 天免费不限量"、"每月 35 个赠金"、"送 100 万 tokens"、"5 折"
- ❌ 不要：只有"免费账户可用"这类没有具体额度的描述
- ❌ 不要：纯产品发布、融资、诉讼、观点文章
- ❌ 不要：需要付费订阅才能参与的（除非本身就是折扣）
- ❌ 不要：网站首页、通用"免费清单"、聚合目录页 —— 这些不是可核验的当日活动
  判断依据：链接指向首页（如 example.com、example.com/home）或描述里没有明确的活动主体

## 输出
只输出 JSON：{{"items": [
  {{
    "name": "产品/公司名，简短",
    "benefit": "能拿到什么，必须含具体数字或时长",
    "condition": "领取条件，简短；未说明写'未说明'",
    "deadline": "截止时间；长期有效写'长期'；没有写 null",
    "heat": 1到5的整数（免费+无门槛+额度大=5）,
    "confidence": "high/medium/low",
    "source_url": "对应条目的 AIHOT 链接或原文链接"
  }}
]}}
没有符合条件的返回 {{"items":[]}}。不要解释。

## 资讯（JSON）
{payload}"""


def extract_batch(batch, idx, total):
    payload = json.dumps(
        [{"i": it.get("title"), "u": it.get("url"), "m": it.get("meta"),
          "b": (it.get("body") or "")[:500], "s": it.get("source")} for it in batch],
        ensure_ascii=False, indent=1)
    print(f"  批次 {idx}/{total}（{len(batch)} 条）...")
    out = L.call_llm(
        [{"role": "user", "content": [{"type": "text", "text": PROMPT.format(payload=payload)}]}],
        max_tokens=20000)
    data = L.extract_json(out) or {}
    items = data.get("items") or []
    print(f"    → {len(items)} 条候选")
    return items


HOMEPAGE_HINTS = ("/home", "/index", "/", "/pricing", "/features")


def is_homepage_or_listing(url, name, benefit):
    """首页/通用清单不可核验，剔除"""
    if not url:
        return True
    low = url.lower().split("?")[0].rstrip("/")
    # 只剩域名 = 首页
    parts = low.split("/")
    if len(parts) <= 3:
        return True
    # 描述里出现"清单/列表/合集/directory/list"且没有具体活动主体
    for w in ("清单", "列表", "合集", "directory", "list of", "curated"):
        if w in (name + benefit).lower():
            return True
    return False


def has_concrete(benefit):
    """benefit 必须含数字或时长，否则视为不合格"""
    import re
    if not benefit or not isinstance(benefit, str):
        return False
    return bool(re.search(r"\d", benefit)) or any(
        w in benefit for w in ("长期", "永久", "不限量", "无限"))


def normalize(items):
    out = []
    for it in items:
        if not isinstance(it, dict):
            continue
        name = (it.get("name") or "").strip()
        benefit = (it.get("benefit") or "").strip()
        # 人工线索由用户提供、已核过链接与页面标题，不受“必须有数字”和
        # “官网根 URL 不可核验”两条自动规则限制——像 WorkBuddy 国际版
        # “开放免费 DeepSeek”这种官方没写额度的真实福利， otherwise 会被误杀。
        manual = bool(it.get("manual"))
        if not name or (not manual and not has_concrete(benefit)):
            continue
        if not manual and is_homepage_or_listing(it.get("source_url") or "", name, benefit):
            print(f"    ✗ 剔除（首页/清单）: {name[:24]}")
            continue
        try:
            heat = int(it.get("heat") or 3)
        except (TypeError, ValueError):
            heat = 3
        out.append({
            "name": name,
            "platform": (it.get("platform") or "").strip(),
            "benefit": benefit,
            "condition": (it.get("condition") or "未说明").strip(),
            "deadline": it.get("deadline"),
            "heat": max(1, min(5, heat)),
            "confidence": (it.get("confidence") or "medium").strip(),
            "source_url": (it.get("source_url") or "").strip(),
            "manual": manual,
        })
    return out


def dedupe(items):
    seen = set()
    out = []
    for it in items:
        key = it["name"].lower().replace(" ", "")[:20]
        if key in seen:
            continue
        seen.add(key)
        out.append(it)
    return out


def apply_exclusions(items, patterns):
    """按 pipeline.json 的 exclude_patterns 剔除条目。

    有些条目技术上算福利（有数字、有折扣），但实质是硬件带货，放进日报
    像广告，会拉低整期的可信度。这类主观判断不该写死在脚本里，
    放在配置里，随时能加能撤。
    """
    if not patterns:
        return items
    regs = []
    for p in patterns:
        try:
            regs.append(re.compile(p, re.I))
        except re.error as e:
            print(f"    ⚠ 排除规则无效「{p}」: {e}")
    kept = []
    for it in items:
        hay = f"{it.get('name','')} {it.get('platform','')} {it.get('benefit','')}"
        hit = next((r.pattern for r in regs if r.search(hay)), None)
        if hit:
            print(f"    ✗ 排除（命中「{hit}」）: {it['name'][:28]}")
            continue
        kept.append(it)
    return kept


# ---------------------------------------------------------------- 历史去重
# 之前 dedupe() 只在当天这一批里去重，完全不看往期。结果是同一个促销天天复发：
# Higgsfield 的折扣连报 4 天、Voloshow 连报 4 天，观众看到的是同一批东西。
# 这里把往期 runs/<date>/freebies.json 读进来，按 URL 和归一化名称比对，
# 把报过的剔掉，只留今天第一次出现的。

_NAME_JUNK = re.compile(
    r"[\s\-_—–()（）\[\]【】{}:：·.,，。!！?？/\\|+＋&＆\"'`~￥$]+")


def norm_name(s):
    return _NAME_JUNK.sub("", (s or "").lower())


def load_history(today):
    """往期已报过的羊毛 → (URL→日期列表, 归一化名称→日期列表)"""
    seen_url, seen_name = {}, {}
    runs = ROOT / "runs"
    if not runs.is_dir():
        return seen_url, seen_name
    for d in sorted(runs.iterdir()):
        if not d.is_dir() or d.name == today:
            continue
        f = d / "freebies.json"
        if not f.exists():
            continue
        try:
            items = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(items, list):
            continue
        for it in items:
            u = (it.get("source_url") or "").strip()
            if u:
                seen_url.setdefault(u, []).append(d.name)
            n = norm_name(it.get("name"))
            if n:
                seen_name.setdefault(n, []).append(d.name)
    return seen_url, seen_name


def history_hits(name, url, seen_url, seen_name):
    """这条羊毛往期报过吗？返回出现过的日期列表（空列表=全新的）"""
    hits = set(seen_url.get(url, ())) if url else set()
    n = norm_name(name)
    if n:
        if n in seen_name:
            hits |= set(seen_name[n])
        else:
            # 名称会变形："Higgsfield（Claude Fable 5.2）" vs "Higgsfield 订阅"
            # vs "Higgsfield AI年度最大折扣"。取前缀包含关系判同一个主体。
            for hn, dates in seen_name.items():
                if len(hn) < 3 or len(n) < 3:
                    continue
                short, long = (n, hn) if len(n) <= len(hn) else (hn, n)
                if long.startswith(short):
                    hits |= set(dates)
    return sorted(hits)


_DEADLINE_PATTERNS = (
    re.compile(r"(20\d{2})[-/年](\d{1,2})[-/月](\d{1,2})"),
    re.compile(r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]"),
    # 没写年份的 11-30 / 12/01：源站 expires 里很常见，旧版不认，
    # 导致「至 11-30 限时免费」过期一天了还在榜上。
    re.compile(r"(?<!\d)(\d{1,2})[-/](\d{1,2})(?!\d)"),
)


def parse_deadline(text):
    """取文本里最后一个合法日期。

    『2026-12-01』『1月7日』『11-30』都认；区间「10-24 至 12-31」取结束日，
    不能取到开始日就把整个活动误判为已过期。
    """
    if not text:
        return None
    t = str(text)
    found = []
    for pat in _DEADLINE_PATTERNS:
        for m in pat.finditer(t):
            g = m.groups()
            if len(g) == 3:
                year, month, day = int(g[0]), int(g[1]), int(g[2])
            else:
                year, month, day = datetime.date.today().year, int(g[0]), int(g[1])
            try:
                found.append(datetime.date(year, month, day))
            except ValueError:
                continue
    return max(found) if found else None


# 只认「最近刚过期」的。像「1月7日」这种没写年份的，默认填当前年份会算成去年 1 月，
# 差三百多天——那更可能是跨年的活动（赛事周期横跨 11 月到次年 1 月），不是真过期，
# 交给人工判断，不要自动剔除。
# 下界是 1 不是 0：今天截止的促销今天仍然能领，日报就是当天发的，不能自己枪掉。
EXPIRE_WINDOW_DAYS = 90


def is_expired(dl, today):
    if not dl:
        return False
    delta = (today - dl).days
    return 1 <= delta <= EXPIRE_WINDOW_DAYS


def collapse_free_models(items):
    """同一平台的一批免费模型折成一条。

    OpenRouter 的目录里通常一次能捞出五六款免费模型，逐条列出来会把视频
    撑成"免费模型 / 免费模型 / 免费模型"三张同质卡片。折成一条并列出型号，
    既保住信息量，也让卡片继续讲不同的事。
    名称里带型号清单，所以第二天有新模型上架时算新条目，不会被历史去重误杀。
    """
    groups = {}
    rest = []
    for it in items:
        # 只折 OpenRouter 目录里单独拉出来的模型条目。saibodan 源里那条
        # 「OpenRouter 免费模型与免费档限速」是概述页，折进来会被新名字
        # 带走、绕过历史去重，等于把昨天报过的再报一遍。
        if (it.get("platform") or "") == "OpenRouter" \
                and (it.get("source_url") or "").startswith("https://openrouter.ai/"):
            groups.setdefault(it["platform"], []).append(it)
        else:
            rest.append(it)
    for platform, grp in groups.items():
        if len(grp) == 1:
            rest.append(grp[0])
            continue
        names = [g["name"].replace(f"（{platform} 免费档）", "") for g in grp]
        best = max(grp, key=lambda g: g["heat"])
        short = "、".join(n.split(":")[-1].strip() for n in names[:3])
        more = f"等 {len(names)} 款" if len(names) > 3 else ""
        ctxs = [int(m.group(1)) for g in grp
                if (m := re.search(r"(\d+)K", g["benefit"]))]
        ctx_txt = f"，最高 {max(ctxs)}K 上下文" if ctxs else ""
        rest.append({
            "name": f"{platform} 免费档：{short}{more}",
            "platform": platform,
            "benefit": f"{len(names)} 款模型 API 免费调用（输入输出均 $0）{ctx_txt}",
            "condition": best["condition"],
            "deadline": best["deadline"],
            "heat": best["heat"],
            "confidence": "high",
            "source_url": best["source_url"],
        })
    return rest


def main():
    date = sys.argv[1] if len(sys.argv) > 1 else datetime.date.today().isoformat()
    run_dir = ROOT / "runs" / date
    raw = json.loads((run_dir / "raw.json").read_text(encoding="utf-8"))
    print(f"筛选 {len(raw)} 条原始资讯")

    # 已结构化的条目（saibodan.com 福利库、OpenRouter 免费模型目录）直接采用，不过 LLM
    structured = []
    loose = []
    for it in raw:
        sb = it.get("sb") if isinstance(it, dict) else None
        if isinstance(sb, dict) and sb.get("name"):
            structured.append(sb)
        else:
            loose.append(it)
    if structured:
        print(f"  · 结构化条目 {len(structured)} 条，直接采用")

    drop = CFG["thresholds"]["min_heat"]
    all_items = list(structured)
    batches = list(chunk(loose, 25))
    for i, b in enumerate(batches, 1):
        try:
            all_items.extend(extract_batch(b, i, len(batches)))
        except Exception as e:
            print(f"    ⚠ 批次 {i} 失败: {e}")

    items = dedupe(normalize(all_items))
    items = collapse_free_models(items)
    items = [x for x in items if x["heat"] >= drop]
    items.sort(key=lambda x: (-x["heat"], x["name"]))

    # 往期报过的、以及已经过期的，都不算"今天能领的羊毛"
    use_history = CFG["thresholds"].get("history_dedup", True)
    seen_url, seen_name = load_history(date) if use_history else ({}, {})
    today_date = datetime.date.fromisoformat(date)

    fresh, repeats, expired = [], [], []
    for it in items:
        # 有的源把日期写在 benefit 里（“免费用到 11-30”），deadline 字段反而写
        # “官方未写截止”。两边都解析，取不到 deadline 才看 benefit。
        dl = parse_deadline(it.get("deadline")) or parse_deadline(it.get("benefit"))
        if is_expired(dl, today_date):
            expired.append((it, dl))
            continue
        # 人工线索是用户当天特意提供的，永远保留，不吃历史去重
        hits = (history_hits(it["name"], it["source_url"], seen_url, seen_name)
                if use_history and not it.get("manual") else [])
        if hits:
            repeats.append((it, hits))
        else:
            fresh.append(it)

    # 往期报过的不直接丢弃——天天剔除会让期数越做越薄（11-28 只剩 7 条）。
    # 但也不能平起平坐：降 1 分、排到全新的后面，只有全新条目不够 target 时才补上来。
    # 这样既保证"今天有什么新羊毛"在前，又能凑满一期。
    target = int(CFG["thresholds"].get("target_items", 10))
    if len(fresh) < target and repeats:
        pad = []
        for it, hits in repeats:
            it = dict(it)
            it["heat"] = max(1, it["heat"] - 1)
            it["repeat_of"] = hits
            pad.append(it)
        pad.sort(key=lambda x: (-x["heat"], x["name"]))
        fresh.extend(pad[:target - len(fresh)])
    fresh.sort(key=lambda x: (-x["heat"], x["name"]))

    items = fresh
    items = apply_exclusions(items, CFG.get("exclude_patterns"))
    path = run_dir / "freebies.json"
    path.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")

    n_new = sum(1 for x in items if not x.get("repeat_of"))
    print(f"\n合格羊毛 {len(items)} 条（门槛 heat≥{drop}；全新 {n_new} / 回补 {len(items) - n_new}）")
    for it in items:
        tag = "↩" if it.get("repeat_of") else " "
        print(f"  {tag}[{it['heat']}] {it['name']}: {it['benefit'][:42]}")
    if len(items) < target:
        print(f"\n  ⚠ 只有 {len(items)} 条，够不到目标 {target} 条")
    if expired:
        print(f"\n  ⏰ {len(expired)} 条已过期，已跳过：")
        for it, dl in expired:
            print(f"    - {it['name'][:26]}（截止 {dl.isoformat()}）")
    if not items and (repeats or expired):
        print("\n今天没有新的合格羊毛——上面的都是复发或过期的。不出片。")
    return 0 if len(items) >= CFG["thresholds"]["min_items_for_video"] else 3


if __name__ == "__main__":
    sys.exit(main())