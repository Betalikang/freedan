#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
把赛博鸡蛋的攻略页抓下来，洗成我们自己站的 guides.json 条目。

洗的是三样东西：
  1. 群号、公众号、鱼塘群这类外部引流——我们站不放别人的群。
  2. "我精力有限、简单问题不一对一答疑、售后卡壳再找我"这类作者口吻的
     免责话术——这是对方的运营声明，不是攻略内容。
  3. 页面导航、目录、面包屑、分享按钮等布局残留。

正文结构（h2/h3/p/list）原样保留，因为攻略的价值就在步骤细节里。

用法：
    python scripts/09_import_guides.py            # 抓默认三篇
    python scripts/09_import_guides.py --dry-run  # 只看解析结果，不写文件
"""

import re
import sys
import json
import datetime
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = Path(__file__).resolve().parent.parent
CFG = json.loads((ROOT / "pipeline.json").read_text(encoding="utf-8"))

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

# slug → (tag, 展示名, 一句导语, 三个要点)
GUIDES = {
    "google-black-friday": (
        "省钱",
        "Google AI Pro 黑五 5 折年付",
        "官方年付最高五折，带 5TB 云盘和高阶 Gemini，不用第三方认证",
        ["日区最便宜，付款资料只留「日本 (JP)」",
         "老号 11/20 起抢先，新号黑五当天开",
         "要过 Stripe，得有一张能扣外币的卡"],
        "价格与选区 · 老号新号区别 · 改日区付款资料 · 绑卡下单 · 开完要做的事",
    ),
    "gpt-team-trial": (
        "白嫖",
        "ChatGPT 免费 1 个月团队车位",
        "老号可能刷出首月 0 美元的 Business 团队空间，拉人分摊席位",
        ["先拿当前没会员的老号去促销页试，不同号结果不一样",
         "只免前 5 个标准席位，高阶席位不免费",
         "点订阅变原价多半是跳转丢了促销参数"],
        "机制是什么 · 查资格 · 绑卡支付 · 变原价的排查 · 开完拉人与退订",
    ),
    "roogoo-card": (
        "工具",
        "国际虚拟卡自办 + 币安入金",
        "从零办一张能扣外币的虚拟卡，海外 AI 订阅都用得上",
        ["注册虚拟卡平台，日常 AI 订阅选「乐享Ⅱ卡」",
         "币安买 USDT，再充进卡平台",
         "办一次能长期用，不只是付这一次"],
        "适合谁 · 注册卡平台 · 币安买币 · 充进平台开卡 · 订阅与用卡规则",
    ),
}

# 外部引流与作者免责话术。整段命中就丢掉，不做局部修补——
# 那些句子夹在正文里读起来很别扭，不如整段拿掉。
DROP_PATTERNS = [
    re.compile(p) for p in (
        r"QQ\s*交流?群", r"鱼塘", r"公众号", r"加群", r"进群", r"群号",
        r"我精力有限", r"不一对一答疑", r"售后卡壳",
        r"基础操作请先按教程自己研究",
        r"复制去电脑浏览器", r"本页目录", r"主站\s*/",
        # 作者署名块：B 站号、个人微信、"赛博鸡蛋 · 炙心个人折腾备忘"
        r"赛博鸡蛋", r"@炙心", r"个人微信", r"B站官方视频", r"扫码交流",
        r"每天准时更新", r"个人折腾备忘",
    )
]

BOILERPLATE_TAGS = ("nav", "header", "footer", "aside", "script", "style",
                    "form", "button", "svg")


def fetch(url):
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", errors="replace")


def text_of(html_frag):
    """去标签、归一空白。保留行内 <code> 的原文。"""
    s = re.sub(r"<br\s*/?>", "\n", html_frag, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    s = s.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<")
    s = s.replace("&gt;", ">").replace("&quot;", '"').replace("&#39;", "'")
    return " ".join(s.split())


def is_junk(text):
    if not text or len(text) < 8:
        return True
    return any(p.search(text) for p in DROP_PATTERNS)


def parse_blocks(html):
    """按 DOM 顺序抽 h2/h3/p/li，聚成 blocks"""
    body = re.search(r"<(?:main|article)\b[^>]*>(.*?)</(?:main|article)>", html, re.S)
    if not body:
        body = re.search(r"<body\b[^>]*>(.*?)</body>", html, re.S)
    src = body.group(1) if body else html

    # 先去脚本、导航、页脚
    for t in BOILERPLATE_TAGS:
        src = re.sub(rf"<{t}\b.*?</{t}>", " ", src, flags=re.S | re.I)

    blocks = []
    pending_list = []

    def flush_list():
        if pending_list:
            blocks.append({"t": "list", "items": list(pending_list)})
            pending_list.clear()

    for m in re.finditer(r"<(h2|h3|p|li)\b[^>]*>(.*?)</\1>", src, re.S):
        tag, inner = m.group(1), m.group(2)
        # li 里嵌了列表就别再往里钻
        txt = text_of(inner)
        if tag == "li":
            if not is_junk(txt):
                pending_list.append(txt)
            continue
        flush_list()
        if is_junk(txt):
            continue
        blocks.append({"t": tag, "text": txt})
    flush_list()

    # 合并连续 p：把被 <br> 或短段落切碎的同一段接回去，读起来才连贯
    merged = []
    for b in blocks:
        if (b["t"] == "p" and merged and merged[-1]["t"] == "p"
                and len(merged[-1]["text"]) < 40):
            merged[-1]["text"] += b["text"]
        else:
            merged.append(b)

    # 标题下没内容就删掉：署名块被过滤后，常留下一个只剩标题的「交流探讨与找到我」
    cleaned = []
    for i, b in enumerate(merged):
        if b["t"] in ("h2", "h3"):
            nxt = merged[i + 1] if i + 1 < len(merged) else None
            if nxt is None or nxt["t"] in ("h2", "h3"):
                continue
        cleaned.append(b)
    return cleaned


def build_entry(slug, no):
    tag, name, lead, points, chapters = GUIDES[slug]
    url = f"https://docs.saibodan.com/{slug}/"
    html = fetch(url)
    blocks = parse_blocks(html)
    if len(blocks) < 5:
        raise RuntimeError(f"{slug} 只解析出 {len(blocks)} 块，页面结构可能变了")
    # 首块通常是标题重复，去掉
    if blocks and blocks[0]["t"] in ("h2", "h3") and blocks[0]["text"][:12] in name:
        blocks.pop(0)
    return {
        "no": no,
        "tag": tag,
        "name": name,
        "lead": lead,
        "points": points,
        "chapters": chapters,
        "url": url,
        "doc": {"title": name, "blocks": blocks},
    }


def main():
    dry = "--dry-run" in sys.argv
    path = ROOT / "content" / "guides.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    existing = {g.get("name"): g for g in data["guides"]}

    for i, slug in enumerate(GUIDES, 1):
        try:
            entry = build_entry(slug, f"{len(existing) + i:02d}")
        except Exception as e:
            print(f"  ✗ {slug}: {e}")
            continue
        n_blocks = len(entry["doc"]["blocks"])
        n_chars = sum(len(b.get("text") or "".join(b.get("items") or []))
                      for b in entry["doc"]["blocks"])
        print(f"  ✓ {entry['tag']:4s} {entry['name']}  {n_blocks} 块 / {n_chars} 字")
        if dry:
            for b in entry["doc"]["blocks"][:6]:
                label = b["t"]
                body = b.get("text") or " / ".join(b.get("items", []))
                print(f"      [{label}] {body[:80]}")
            print()
            continue
        existing[entry["name"]] = entry

    if dry:
        print("--dry-run：未写文件")
        return 0

    merged = []
    for name, g in existing.items():
        merged.append(g)
    merged.sort(key=lambda g: g.get("no") or "99")
    for i, g in enumerate(merged, 1):
        g["no"] = f"{i:02d}"
    data["guides"] = merged
    data["count"] = len(merged)
    data["imported_at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n✓ guides.json 现有 {len(merged)} 篇")
    return 0


if __name__ == "__main__":
    sys.exit(main())