#!/usr/bin/env python3
"""単レース記事サムネイル生成 (2026-12-18)

予想JSONから1レース分を取り出し、note用サムネイルPNG (1280x670) を作る。
既存の全レース予想サムネイルと同じ配色。

使い方:
  python tools/make_single_race_thumbnail.py --pred data/predictions/20261218_川崎_predictions.json --race 11
  python tools/make_single_race_thumbnail.py --pred ... --race 11 --out thumb.png
"""
import argparse
import json
import math
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H = 1280, 670
BG = (15, 30, 46)
WHITE = (245, 248, 250)
MUTED = (168, 186, 201)
ORANGE = (245, 158, 11)
TEAL = (45, 212, 191)
CARD = (28, 48, 68)


def _find_font(bold):
    candidates = [
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc" if bold else "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc" if bold else "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        # Windows標準フォント (font-noto-cjk が無い環境向け)
        "C:/Windows/Fonts/YuGothB.ttc" if bold else "C:/Windows/Fonts/YuGothM.ttc",
        "C:/Windows/Fonts/meiryob.ttc" if bold else "C:/Windows/Fonts/meiryo.ttc",
        "C:/Windows/Fonts/msgothic.ttc",
        "C:/Windows/Fonts/msmincho.ttc",
    ]
    for c in candidates:
        if Path(c).exists():
            return c
    for p in Path("/usr/share/fonts").rglob("*CJK*"):
        if p.suffix.lower() in (".ttc", ".otf", ".ttf"):
            return str(p)
    raise SystemExit("日本語フォントが見つかりません。Lubuntuなら sudo apt install fonts-noto-cjk、Windowsなら游ゴシック/メイリオが入っているか確認してください")


FONT_BOLD = _find_font(True)
FONT_REG = _find_font(False)


def font(size, bold=True):
    return ImageFont.truetype(FONT_BOLD if bold else FONT_REG, size)


def simulate(horses, sims=10000, seed=42, temperature=2.8):
    rng = random.Random(seed)
    wins = {h["horse_num"]: 0 for h in horses}
    top3 = {h["horse_num"]: 0 for h in horses}
    for _ in range(sims):
        ranked = sorted(horses, key=lambda h: h["score"] + temperature * (-math.log(-math.log(rng.random()))), reverse=True)
        wins[ranked[0]["horse_num"]] += 1
        for h in ranked[:3]:
            top3[h["horse_num"]] += 1
    for h in horses:
        h["_win"] = wins[h["horse_num"]] / sims * 100
        h["_top3"] = top3[h["horse_num"]] / sims * 100
    return sorted(horses, key=lambda h: -h["_win"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pred", required=True)
    ap.add_argument("--race", required=True)
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    data = json.loads(Path(args.pred).read_text(encoding="utf-8"))
    race = None
    for r in data.get("predictions", []):
        if str(r.get("race_info", {}).get("race_num", "")).lstrip("0") == str(args.race).lstrip("0"):
            race = r
            break
    if race is None:
        raise SystemExit(f"レース {args.race}R が見つかりません")
    info = race.get("race_info", {})
    horses = [dict(h) for h in race.get("predictions", [])]
    ranked = simulate(horses)
    diag = race.get("race_diagnosis", {}) or {}
    venue = data.get("track_name") or info.get("race_track", "")
    date = str(data.get("target_date", ""))
    date_str = f"{int(date[4:6])}/{int(date[6:8])}" if len(date) == 8 else date
    honmei = next((h for h in horses if h.get("mark") == "◎"), ranked[0])

    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, 18, H], fill=ORANGE)
    d.text((70, 44), f"{date_str} {venue}{info.get('race_num','')}R", font=font(64), fill=WHITE)
    name = str(info.get("race_name", ""))
    d.text((70, 128), name[:18], font=font(46), fill=TEAL)
    cond = info.get("condition", "")
    d.text((70, 196), f"データ予想＆シミュレーション1万回｜馬場 {cond}｜{len(horses)}頭",
           font=font(30, bold=False), fill=MUTED)
    # ◎カード
    d.rounded_rectangle([70, 256, 760, 396], radius=16, fill=CARD)
    d.text((100, 276), f"◎ {honmei['horse_num']} {honmei['horse_name']}", font=font(52), fill=WHITE)
    d.text((100, 344), f"指数{honmei['score']:.1f}｜勝率{honmei['_win']:.1f}%｜3着内率{honmei['_top3']:.1f}%",
           font=font(32, bold=False), fill=ORANGE)
    # 軸信頼度
    axis = str(diag.get("axis_confidence", ""))
    d.rounded_rectangle([790, 256, 1210, 396], radius=16, fill=CARD)
    d.text((820, 276), "軸信頼度", font=font(32), fill=MUTED)
    d.text((820, 322), axis.replace("【", "").replace("】", "").split(" (")[0][:10], font=font(40), fill=TEAL)
    # 勝率上位3頭バー
    y = 424
    d.text((70, y), "シミュレーション勝率 上位3頭", font=font(32), fill=ORANGE)
    y += 54
    for h in ranked[:3]:
        d.text((70, y), f"{h['horse_num']} {h['horse_name'][:8]}", font=font(30), fill=WHITE)
        bx = 430
        d.rounded_rectangle([bx, y + 4, bx + 560, y + 30], radius=8, fill=(40, 62, 84))
        fill_w = int(560 * min(h["_win"], 60) / 60)
        if fill_w > 0:
            d.rounded_rectangle([bx, y + 4, bx + fill_w, y + 30], radius=8, fill=TEAL)
        d.text((bx + 580, y), f"{h['_win']:.1f}%", font=font(30), fill=WHITE)
        y += 44
    d.text((70, H - 52), "全頭評価・隊列予想・推奨買い目は記事で｜nagikeiba", font=font(28, bold=False), fill=MUTED)
    out = args.out or f"thumb_{date}_{venue}{info.get('race_num','')}R.png"
    img.save(out)
    print(out)


if __name__ == "__main__":
    main()
