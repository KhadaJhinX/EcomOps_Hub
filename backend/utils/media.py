"""多模态素材渲染器（离线模式）。

真正的图像/视频生成需要外部服务；在本项目默认的离线模式下，
我们用矢量渲染生成**可视化、可预览、可下载**的素材文件：
- 主图方案 → 1024×1024 SVG 视觉稿（含构图、文案、卖点角标）
- 视频任务 → 封面图 + 分镜帧接触印样（contact sheet）

这样素材库、审核、归档、版本管理都是真实可用的，
接入真实生图/生视频服务时只需替换 provider 调用（见 services/media_service.py）。
"""

from __future__ import annotations

import hashlib
import html

W = 1024
H = 1024

# 方向关键词 → 配色（背景起止、主色、强调色、文字色）
PALETTES = {
    "cool": ("#EAF3FF", "#C9E0FA", "#2F6FEB", "#0F5BD8", "#12304F"),
    "teal": ("#E6F7F4", "#BFE9E1", "#0E9384", "#12A594", "#0B3B36"),
    "warm": ("#FFF6E9", "#FFE2BE", "#D97706", "#B45309", "#4A2C07"),
    "earth": ("#F4F1EA", "#DED3C0", "#7C6A4E", "#5B4C36", "#33291B"),
    "dark": ("#F1F3F6", "#D7DDE6", "#1F2937", "#111827", "#0B1220"),
    "purple": ("#F5F0FF", "#E0D4FA", "#7C3AED", "#6D28D9", "#2E1A5E"),
    "rose": ("#FFF1F4", "#FBD5DE", "#E11D48", "#BE123C", "#4C0519"),
    "sun": ("#FFF9E6", "#FFE9A8", "#CA8A04", "#A16207", "#3F2E05"),
}

_PALETTE_HINTS = [
    ("凉感 透气 冰感 防晒 清爽 降温", "cool"),
    ("温控 安全 芯片 防护", "teal"),
    ("露营 户外 自然 轻量", "earth"),
    ("数码 科技 磁吸 黑 极简", "dark"),
    ("瑜伽 提臀 塑形 女性", "purple"),
    ("促销 大促 优惠 爆款", "rose"),
    ("对比 竞品 防守 代差", "warm"),
    ("儿童 亲子 可爱", "sun"),
]


def pick_palette(*texts: str) -> tuple[str, ...]:
    joined = " ".join(t or "" for t in texts)
    for keys, name in _PALETTE_HINTS:
        if any(k in joined for k in keys.split()):
            return PALETTES[name]
    return PALETTES["cool"]


def _hash_noise(seed: str) -> float:
    return int(hashlib.md5(seed.encode()).hexdigest()[:6], 16) / 0xFFFFFF


def _wrap(text: str, per_line: int, max_lines: int = 3) -> list[str]:
    text = (text or "").strip()
    if not text:
        return []
    lines, cur = [], ""
    for ch in text:
        cur += ch
        if len(cur) >= per_line:
            lines.append(cur)
            cur = ""
            if len(lines) >= max_lines:
                break
    if cur and len(lines) < max_lines:
        lines.append(cur)
    return lines


def _svg_open(pal: tuple[str, ...], seed: str) -> list[str]:
    bg1, bg2, main, accent, _ink = pal
    rot = 18 + _hash_noise(seed) * 40
    return [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
        "<defs>",
        f'<linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">'
        f'<stop offset="0%" stop-color="{bg1}"/><stop offset="100%" stop-color="{bg2}"/></linearGradient>',
        f'<linearGradient id="deco" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0%" stop-color="{main}" stop-opacity="0.22"/>'
        f'<stop offset="100%" stop-color="{accent}" stop-opacity="0.05"/></linearGradient>',
        "</defs>",
        f'<rect width="{W}" height="{H}" fill="url(#bg)"/>',
        f'<g transform="rotate(-{rot:.0f} {W} 240)" opacity="0.9">',
        f'<rect x="-200" y="0" width="{W + 400}" height="360" fill="url(#deco)"/>',
        "</g>",
    ]


def _product_silhouette(
    cx: int, cy: int, scale: float, pal: tuple[str, ...], kind: str = "apparel"
) -> str:
    _bg1, _bg2, main, accent, ink = pal
    if kind == "digital":
        return (
            f'<g transform="translate({cx},{cy}) scale({scale})" opacity="0.95">'
            f'<rect x="-150" y="-150" width="300" height="300" rx="46" fill="#FFFFFF" opacity="0.95"/>'
            f'<rect x="-150" y="-150" width="300" height="300" rx="46" fill="none" stroke="{ink}" stroke-opacity="0.16" stroke-width="3"/>'
            f'<circle cx="0" cy="0" r="86" fill="none" stroke="{main}" stroke-width="12"/>'
            f'<circle cx="0" cy="0" r="40" fill="{accent}" opacity="0.9"/>'
            f'<path d="M-40 -110 L40 -110" stroke="{main}" stroke-width="10" stroke-linecap="round"/>'
            "</g>"
        )
    if kind == "gear":
        return (
            f'<g transform="translate({cx},{cy}) scale({scale})">'
            f'<path d="M-190 -40 L190 -40 L150 60 L-150 60 Z" fill="#FFFFFF" opacity="0.96" stroke="{ink}" stroke-opacity="0.18" stroke-width="3"/>'
            f'<rect x="-150" y="-70" width="300" height="30" rx="8" fill="{main}" opacity="0.85"/>'
            f'<path d="M-150 60 L-186 150 M150 60 L186 150 M-70 60 L-70 150 M70 60 L70 150" stroke="{ink}" stroke-opacity="0.3" stroke-width="10" stroke-linecap="round"/>'
            "</g>"
        )
    # apparel
    return (
        f'<g transform="translate({cx},{cy}) scale({scale})">'
        f'<path d="M-140 -180 L-60 -200 L-40 -170 L40 -170 L60 -200 L140 -180 L170 20 L120 34 L112 200 L-112 200 '
        f'L-120 34 L-170 20 Z" fill="#FFFFFF" opacity="0.96" stroke="{ink}" stroke-opacity="0.14" stroke-width="3"/>'
        f'<path d="M-40 -170 Q0 -128 40 -170" fill="none" stroke="{ink}" stroke-opacity="0.22" stroke-width="6"/>'
        f'<path d="M-112 -60 L112 -60" stroke="{main}" stroke-opacity="0.28" stroke-width="4" stroke-dasharray="10 8"/>'
        f'<circle cx="0" cy="40" r="26" fill="{main}" opacity="0.16"/>'
        "</g>"
    )


def render_main_image(plan: dict, product: dict, idx: int = 0) -> str:
    """根据主图方案渲染视觉稿。plan: {direction, layout, headline, sub_copy, badges[], visual_hint}"""
    direction = plan.get("direction") or plan.get("title") or ""
    layout = (plan.get("layout") or "主体居中").lower()
    headline = plan.get("headline") or plan.get("core_copy") or ""
    sub = plan.get("sub_copy") or ""
    badges = plan.get("badges") or plan.get("selling_points") or []
    visual = plan.get("visual_hint") or ""
    pal = pick_palette(
        direction, headline, product.get("category", ""), product.get("season", "")
    )
    _bg1, _bg2, main, accent, ink = pal

    seed = f"{product.get('id')}-{direction}-{idx}"
    out = _svg_open(pal, seed)

    cat = product.get("category", "")
    kind = (
        "digital"
        if any(k in cat for k in ("数码", "充电", "配件"))
        else ("gear" if any(k in cat for k in ("露营", "装备")) else "apparel")
    )

    split = "对比" in direction or "对比" in layout or "分屏" in layout
    scene = "场景" in layout or "满幅" in layout

    if split:
        out.append(
            f'<rect x="{W // 2 - 4}" y="120" width="8" height="{H - 320}" fill="{ink}" opacity="0.12"/>'
        )
        out.append(
            _product_silhouette(W // 4, H // 2 + 60, 0.72, PALETTES["dark"], kind)
        )
        out.append(_product_silhouette(W * 3 // 4, H // 2 + 60, 0.95, pal, kind))
        out.append(
            f'<text x="{W // 4}" y="{H // 2 + 300}" text-anchor="middle" font-family="Microsoft YaHei,PingFang SC,sans-serif" '
            f'font-size="34" fill="{ink}" opacity="0.5">普通产品</text>'
        )
        out.append(
            f'<text x="{W * 3 // 4}" y="{H // 2 + 300}" text-anchor="middle" font-family="Microsoft YaHei,PingFang SC,sans-serif" '
            f'font-size="34" fill="{main}" font-weight="700">本品</text>'
        )
    elif scene:
        out.append(
            f'<rect x="0" y="{H * 0.42:.0f}" width="{W}" height="{H * 0.58:.0f}" fill="{ink}" opacity="0.07"/>'
        )
        out.append(_product_silhouette(W // 2, int(H * 0.62), 1.05, pal, kind))
    else:
        out.append(_product_silhouette(int(W * 0.62), int(H * 0.58), 1.15, pal, kind))

    # 顶部品牌条
    out.append(
        f'<rect x="0" y="0" width="{W}" height="76" fill="#FFFFFF" opacity="0.72"/>'
    )
    out.append(
        f'<text x="48" y="50" font-family="Microsoft YaHei,PingFang SC,sans-serif" font-size="26" fill="{ink}" '
        f'opacity="0.72">{html.escape(str(product.get("brand") or "品牌"))} · {html.escape(str(product.get("season") or ""))}</text>'
    )
    out.append(
        f'<text x="{W - 48}" y="50" text-anchor="end" font-family="Microsoft YaHei,PingFang SC,sans-serif" '
        f'font-size="26" fill="{main}" font-weight="700">AI 视觉稿 {idx + 1}</text>'
    )

    if not split:
        # 左侧文案区
        lines = _wrap(headline, 7, 3)
        y = 240
        for i, ln in enumerate(lines):
            size = 92 if i == 0 else 78
            out.append(
                f'<text x="60" y="{y}" font-family="Microsoft YaHei,PingFang SC,sans-serif" font-size="{size}" '
                f'font-weight="800" fill="{ink}">{html.escape(ln)}</text>'
            )
            y += size + 12
        if sub:
            out.append(
                f'<text x="62" y="{y + 26}" font-family="Microsoft YaHei,PingFang SC,sans-serif" font-size="38" '
                f'fill="{ink}" opacity="0.66">{html.escape(sub[:22])}</text>'
            )
    else:
        out.append(
            f'<text x="{W // 2}" y="190" text-anchor="middle" font-family="Microsoft YaHei,PingFang SC,sans-serif" '
            f'font-size="76" font-weight="800" fill="{ink}">{html.escape((headline or "")[:10])}</text>'
        )

    # 卖点角标
    by = H - 210
    bx = 60
    for i, b in enumerate(list(badges)[:3]):
        text = str(b)[:12]
        w = 34 + len(text) * 30
        out.append(
            f'<g><rect x="{bx}" y="{by}" width="{w}" height="66" rx="33" fill="#FFFFFF" opacity="0.95"/>'
            f'<rect x="{bx}" y="{by}" width="{w}" height="66" rx="33" fill="none" stroke="{main}" stroke-opacity="0.35" stroke-width="2"/>'
            f'<text x="{bx + w / 2}" y="{by + 43}" text-anchor="middle" font-family="Microsoft YaHei,PingFang SC,sans-serif" '
            f'font-size="30" fill="{main}" font-weight="700">{html.escape(text)}</text></g>'
        )
        bx += w + 16

    # 价格贴
    price = product.get("sell_price") or 0
    out.append(
        f'<g transform="translate({W - 250},{H - 300})"><circle cx="100" cy="100" r="100" fill="{accent}" opacity="0.94"/>'
        f'<text x="100" y="88" text-anchor="middle" font-family="Microsoft YaHei,PingFang SC,sans-serif" font-size="34" fill="#FFFFFF" opacity="0.9">到手价</text>'
        f'<text x="100" y="146" text-anchor="middle" font-family="Microsoft YaHei,PingFang SC,sans-serif" font-size="56" font-weight="800" fill="#FFFFFF">¥{price:g}</text></g>'
    )

    if visual:
        out.append(
            f'<text x="60" y="{H - 40}" font-family="Microsoft YaHei,PingFang SC,sans-serif" font-size="24" fill="{ink}" opacity="0.45">'
            f"视觉：{html.escape(str(visual)[:48])}</text>"
        )
    out.append("</svg>")
    return "".join(out)


def render_storyboard(script: dict, product: dict, idx: int = 0) -> str:
    """渲染分镜接触印样（contact sheet）。"""
    shots = script.get("shots") or []
    cols = 3
    rows = max(1, (len(shots) + cols - 1) // cols)
    cell_w, cell_h = 340, 300
    pad = 32
    total_w = pad * 2 + cols * cell_w + (cols - 1) * 18
    total_h = 150 + rows * (cell_h + 18) + pad
    pal = pick_palette(
        script.get("title", ""), script.get("hook", ""), product.get("category", "")
    )
    bg1, _bg2, main, accent, ink = pal

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{total_w}" height="{total_h}" viewBox="0 0 {total_w} {total_h}">',
        f'<rect width="{total_w}" height="{total_h}" fill="#FFFFFF"/>',
        f'<rect width="{total_w}" height="120" fill="{bg1}"/>',
        f'<text x="{pad}" y="56" font-family="Microsoft YaHei,PingFang SC,sans-serif" font-size="34" font-weight="800" fill="{ink}">'
        f"{html.escape(str(script.get('title') or '短视频分镜脚本'))[:26]}</text>",
        f'<text x="{pad}" y="94" font-family="Microsoft YaHei,PingFang SC,sans-serif" font-size="22" fill="{ink}" opacity="0.6">'
        f"方案 {idx + 1} · 总时长 {html.escape(str(script.get('total_duration') or '-'))} · 镜头数 {len(shots)} · "
        f"钩子类型：{html.escape(str(script.get('hook_type') or '-'))}</text>",
    ]
    for i, s in enumerate(shots):
        r, c = divmod(i, cols)
        x = pad + c * (cell_w + 18)
        y = 150 + r * (cell_h + 18)
        out.append(
            f'<rect x="{x}" y="{y}" width="{cell_w}" height="{cell_h}" rx="14" fill="{bg1}" stroke="{main}" stroke-opacity="0.18"/>'
        )
        out.append(
            f'<rect x="{x}" y="{y}" width="{cell_w}" height="46" rx="14" fill="{main}" opacity="0.9"/>'
        )
        out.append(
            f'<text x="{x + 14}" y="{y + 32}" font-family="Microsoft YaHei,PingFang SC,sans-serif" font-size="22" fill="#FFFFFF" font-weight="700">'
            f"镜 {s.get('shot_no', i + 1)} · {html.escape(str(s.get('duration', '')))}</text>"
        )
        out.append(
            f'<text x="{x + cell_w - 14}" y="{y + 32}" text-anchor="end" font-family="Microsoft YaHei,PingFang SC,sans-serif" '
            f'font-size="20" fill="#FFFFFF" opacity="0.85">{html.escape(str(s.get("purpose", "")))[:8]}</text>'
        )
        # 画面描述
        desc = _wrap(str(s.get("visual", "")), 15, 4)
        ty = y + 84
        for ln in desc:
            out.append(
                f'<text x="{x + 14}" y="{ty}" font-family="Microsoft YaHei,PingFang SC,sans-serif" font-size="21" fill="{ink}" opacity="0.86">'
                f"{html.escape(ln)}</text>"
            )
            ty += 30
        # 口播
        voice = str(s.get("voiceover", ""))[:26]
        out.append(
            f'<rect x="{x + 10}" y="{y + cell_h - 66}" width="{cell_w - 20}" height="56" rx="10" fill="#FFFFFF" opacity="0.92"/>'
        )
        out.append(
            f'<text x="{x + 20}" y="{y + cell_h - 30}" font-family="Microsoft YaHei,PingFang SC,sans-serif" font-size="20" fill="{accent}">'
            f"口播：{html.escape(voice)}</text>"
        )
    out.append("</svg>")
    return "".join(out)


def render_video_poster(script: dict, product: dict, idx: int = 0) -> str:
    pal = pick_palette(
        script.get("title", ""), script.get("hook", ""), product.get("category", "")
    )
    _bg1, _bg2, _main, accent, ink = pal
    total = script.get("total_duration") or "30s"
    out = _svg_open(pal, f"poster-{product.get('id')}-{idx}")
    out.append(
        f'<rect x="{W // 2 - 150}" y="{H // 2 - 150}" width="300" height="300" rx="150" fill="#FFFFFF" opacity="0.28"/>'
    )
    out.append(
        f'<circle cx="{W // 2}" cy="{H // 2}" r="112" fill="#FFFFFF" opacity="0.95"/>'
    )
    out.append(
        f'<path d="M{W // 2 - 34} {H // 2 - 52} L{W // 2 + 56} {H // 2} L{W // 2 - 34} {H // 2 + 52} Z" fill="{accent}"/>'
    )
    lines = _wrap(str(script.get("hook") or script.get("title") or ""), 9, 2)
    y = 240
    for ln in lines:
        out.append(
            f'<text x="{W // 2}" y="{y}" text-anchor="middle" font-family="Microsoft YaHei,PingFang SC,sans-serif" '
            f'font-size="72" font-weight="800" fill="{ink}">{html.escape(ln)}</text>'
        )
        y += 90
    out.append(
        f'<text x="{W // 2}" y="{y + 20}" text-anchor="middle" font-family="Microsoft YaHei,PingFang SC,sans-serif" '
        f'font-size="34" fill="{ink}" opacity="0.62">时长 {html.escape(str(total))} · 待审核归档</text>'
    )
    out.append(
        f'<text x="60" y="{H - 50}" font-family="Microsoft YaHei,PingFang SC,sans-serif" font-size="24" fill="{ink}" opacity="0.45">'
        f"{html.escape(str(product.get('title', ''))[:40])}</text>"
    )
    out.append("</svg>")
    return "".join(out)


# ------------------------------------------------------- 合规自检

_ABSOLUTE_WORDS = [
    "最好",
    "最强",
    "第一",
    "唯一",
    "顶级",
    "极致",
    "百分之百",
    "100%",
    "永不",
    "绝对",
    "国家级",
]
_PROMISE_WORDS = [
    "根治",
    "永久",
    "彻底",
    "保证有效",
    "一次见效",
    "全网最低",
    "史上最低",
]
_RISKY_BRANDS = ["蕉下", "ohsunny", "觅橘", "Belkin", "贝尔金", "牧高笛", "Lululemon"]


def compliance_check(*texts: str) -> list[dict]:
    """对生成内容做合规红线自检，返回命中的问题列表。"""
    joined = " ".join(t for t in texts if t)
    issues: list[dict] = []
    for w in _ABSOLUTE_WORDS:
        if w in joined:
            issues.append(
                {
                    "level": "high",
                    "rule": "绝对化用语",
                    "hit": w,
                    "suggest": f"删除或替换「{w}」，改为可验证的量化表述",
                }
            )
    for w in _PROMISE_WORDS:
        if w in joined:
            issues.append(
                {
                    "level": "high",
                    "rule": "功效/价格承诺",
                    "hit": w,
                    "suggest": f"移除「{w}」，涉及功效需与商品资质一致",
                }
            )
    for w in _RISKY_BRANDS:
        if w in joined:
            issues.append(
                {
                    "level": "medium",
                    "rule": "指名竞品风险",
                    "hit": w,
                    "suggest": f"将「{w}」替换为匿名表述（如“普通同类产品”）",
                }
            )
    return issues
