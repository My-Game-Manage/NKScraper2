#!/usr/bin/env python3
"""検証markdownの会場別サマリーから、noteサムネイル用の棒グラフ画像を作る。

使い方:
  python3 make_venue_chart.py <検証markdown> [出力PNG]
出力PNGを省略すると、markdownと同じ場所に <名前>_venue_chart.png を作る。
"""
import math
import re
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def _find_font(bold):
    candidates = [
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc" if bold else "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc" if bold else "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc" if bold else "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
        "C:/Windows/Fonts/YuGothB.ttc" if bold else "C:/Windows/Fonts/YuGothM.ttc",
        "C:/Windows/Fonts/meiryob.ttc" if bold else "C:/Windows/Fonts/meiryo.ttc",
        "C:/Windows/Fonts/msgothic.ttc",
        "C:/Windows/Fonts/msmincho.ttc",
    ]
    for c in candidates:
        if Path(c).exists():
            return c
    # 最後の手段: /usr/share/fonts 以下から CJK フォントを探す
    for p in Path("/usr/share/fonts").rglob("*CJK*"):
        if p.suffix.lower() in (".ttc", ".otf", ".ttf"):
            return str(p)
    raise SystemExit("日本語フォントが見つかりません。Lubuntuなら sudo apt install fonts-noto-cjk、Windowsなら游ゴシック/メイリオが入っているか確認してください")

FONT_BOLD = _find_font(True)
FONT_REG = _find_font(False)

W, H = 1280, 670
BG = (15, 30, 46)
WHITE = (245, 248, 250)
MUTED = (168, 186, 201)
GRID = (52, 74, 94)
ORANGE = (245, 158, 11)
TEAL = (45, 212, 191)
RED = (248, 113, 113)


def font(size, bold=True):
    return ImageFont.truetype(FONT_BOLD if bold else FONT_REG, size)


def parse(text):
    m = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日", text)
    date = f"{int(m.group(2))}/{int(m.group(3))}" if m else ""
    m = re.search(r"対象レース数\D*(\d+)\s*レース", text)
    total_r = m.group(1) if m else ""
    m = re.search(r"総合回収率\D*([\d.]+)%", text)
    total_rec = m.group(1) if m else ""
    m = re.search(r"◎（本命）.*?複勝率:\s*\*\*([\d.]+)%\*\*", text, re.S)
    honmei_fuku = m.group(1) if m else ""

    venues = []
    pat = re.compile(
        r"\*\*(.+?)\s*\((\d+)R\)\*\*\s*:\s*的中\s*(\d+)R.*?収支\s*([＋+\-−]?[\d,]+)円\s*/\s*回収率\s*\*\*([\d.]+)%\*\*.*?◎複勝率\s*\*\*([\d.]+)%\*\*"
    )
    for name, races, hits, balance, rec, fuku in pat.findall(text):
        venues.append({
            "name": name.strip(),
            "races": int(races),
            "hits": int(hits),
            "balance": balance.replace("＋", "+").replace("−", "-"),
            "rec": float(rec),
            "fuku": float(fuku),
        })
    if not venues:
        raise SystemExit("会場別サマリーが見つかりませんでした")
    return date, total_r, total_rec, honmei_fuku, venues


def draw(md_path, out_path):
    text = Path(md_path).read_text(encoding="utf-8")
    date, total_r, total_rec, honmei_fuku, venues = parse(text)

    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)

    # タイトル
    d.text((56, 36), f"{date} 地方競馬 検証結果", font=font(46), fill=WHITE)
    names = "・".join(v["name"] for v in venues)
    sub = f"{names} 全{total_r}R｜総合回収率 {total_rec}%｜◎複勝率 {honmei_fuku}%"
    d.text((56, 98), sub, font=font(27, bold=False), fill=MUTED)

    # 凡例
    lx = 56
    for color, label in [(ORANGE, "回収率"), (TEAL, "◎複勝率")]:
        d.rounded_rectangle([lx, 148, lx + 34, 172], radius=5, fill=color)
        d.text((lx + 44, 144), label, font=font(26), fill=WHITE)
        lx += 44 + d.textlength(label, font=font(26)) + 48
    d.text((lx, 144), "┄ 100%ライン", font=font(26, bold=False), fill=RED)

    # グラフ領域
    top, base = 215, 535
    max_val = max(max(v["rec"], v["fuku"]) for v in venues)
    scale_max = max(140, math.ceil(max_val / 20) * 20)
    px = (base - top) / scale_max  # 1%あたりのピクセル

    for gv in range(0, scale_max + 1, 50):
        y = base - gv * px
        if gv == 100:
            for x in range(56, W - 56, 26):
                d.line([x, y, x + 15, y], fill=RED, width=3)
        else:
            d.line([56, y, W - 56, y], fill=GRID, width=2)
        label = f"{gv}%"
        d.text((W - 56 - d.textlength(label, font=font(22, bold=False)), y - 30),
               label, font=font(22, bold=False), fill=MUTED)

    n = len(venues)
    slot = (W - 112) / n
    bar_w = min(112, slot * 0.30)
    gap = 16
    for i, v in enumerate(venues):
        cx = 56 + slot * (i + 0.5)
        for j, (key, color) in enumerate([("rec", ORANGE), ("fuku", TEAL)]):
            val = v[key]
            x0 = cx - bar_w - gap / 2 if j == 0 else cx + gap / 2
            y0 = base - val * px
            d.rounded_rectangle([x0, y0, x0 + bar_w, base], radius=8, fill=color)
            d.rectangle([x0, base - 10, x0 + bar_w, base], fill=color)
            label = f"{val:.1f}%"
            tw = d.textlength(label, font=font(31))
            d.text((x0 + (bar_w - tw) / 2, y0 - 44), label, font=font(31), fill=WHITE)
        label = f"{v['name']} {v['races']}R"
        tw = d.textlength(label, font=font(32))
        d.text((cx - tw / 2, base + 14), label, font=font(32), fill=WHITE)
        sub = f"的中{v['hits']}R｜収支{v['balance']}円"
        tw = d.textlength(sub, font=font(24, bold=False))
        d.text((cx - tw / 2, base + 60), sub, font=font(24, bold=False), fill=MUTED)

    img.save(out_path)
    print(out_path)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("使い方: python3 make_venue_chart.py <検証markdown or フォルダ> [出力PNG or 出力フォルダ]")
    src = Path(sys.argv[1])
    if src.is_dir():
        out_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else src / "thumbs"
        out_dir.mkdir(parents=True, exist_ok=True)
        targets = sorted(src.rglob("*verification*.md"))
        if not targets:
            raise SystemExit(f"{src} の中に *verification*.md が見つかりませんでした")
        ok = ng = 0
        for md in targets:
            try:
                draw(md, out_dir / (md.stem + "_venue_chart.png"))
                ok += 1
            except SystemExit as e:
                print(f"スキップ: {md.name} ({e})")
                ng += 1
        print(f"完了: {ok}枚生成 / {ng}件スキップ -> {out_dir}")
    else:
        out = sys.argv[2] if len(sys.argv) > 2 else str(src.with_suffix("")) + "_venue_chart.png"
        draw(src, out)
