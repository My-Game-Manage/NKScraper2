#!/usr/bin/env python3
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
ORANGE = (245, 158, 11)
TEAL = (45, 212, 191)

def font(size, bold=True):
    return ImageFont.truetype(FONT_BOLD if bold else FONT_REG, size)

def parse(text):
    m = re.search(r"(.+?)競馬場\s*(前半|後半)レース予想（(\d+)R〜(\d+)R）】（(\d+)年(\d+)月(\d+)日・天候:\s*(.+?)\s*/\s*馬場:\s*(.+?)）", text)
    if not m:
        raise SystemExit("title not found")
    venue, half, r1, r2, _y, mo, day, weather, track = m.groups()
    venue = venue.strip("#【 ")
    targets = re.findall(r"-\s*\*\*(\d+)R[^*]*\*\*.*?軸信頼度\s*【([A-Z])ランク】", text)
    free = re.search(r"無料公開分：(\d+)R〜(\d+)R", text)
    return {
        "venue": venue, "half": half, "r1": r1, "r2": r2,
        "date": f"{int(mo)}/{int(day)}", "weather": weather, "track": track,
        "targets": targets[:3],
        "free": f"{free.group(1)}R〜{free.group(2)}R" if free else "",
    }

def draw(md_path, out_path):
    info = parse(Path(md_path).read_text(encoding="utf-8"))
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, 18, H], fill=ORANGE)
    d.text((70, 52), f"{info['date']} {info['venue']}競馬", font=font(72), fill=WHITE)
    d.text((70, 148), f"{info['half']}レース予想 {info['r1']}R〜{info['r2']}R", font=font(54), fill=TEAL)
    d.text((70, 224), f"天候 {info['weather']}／馬場 {info['track']}｜AIシミュレーション全レース予想", font=font(30, bold=False), fill=MUTED)
    y = 310
    d.text((70, y), "本日の狙い目（軸信頼度）", font=font(34), fill=ORANGE)
    y += 62
    for race, rank in info["targets"]:
        d.rounded_rectangle([70, y, 300, y + 64], radius=12, fill=(28, 48, 68))
        d.text((92, y + 8), f"{int(race)}R", font=font(38), fill=WHITE)
        d.text((330, y + 10), f"{rank}ランク", font=font(36), fill=TEAL if rank in "SA" else MUTED)
        y += 82
    footer = f"冒頭{info['free']}無料公開｜nagikeiba" if info["free"] else "nagikeiba"
    d.text((70, H - 62), footer, font=font(30, bold=False), fill=MUTED)
    img.save(out_path)
    print(out_path)

if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("使い方: python3 make_prediction_thumbnail.py <予想markdown or フォルダ> [出力PNG or 出力フォルダ]")
    src = Path(sys.argv[1])
    if src.is_dir():
        out_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else src / "thumbs"
        out_dir.mkdir(parents=True, exist_ok=True)
        targets = sorted(src.rglob("*_note.md"))
        if not targets:
            raise SystemExit(f"{src} の中に *_note.md が見つかりませんでした")
        ok = ng = 0
        for md in targets:
            try:
                draw(md, out_dir / (md.stem + "_thumb.png"))
                ok += 1
            except SystemExit as e:
                print(f"スキップ: {md.name} ({e})")
                ng += 1
        print(f"完了: {ok}枚生成 / {ng}件スキップ -> {out_dir}")
    else:
        out = sys.argv[2] if len(sys.argv) > 2 else str(src.with_suffix("")) + "_thumb.png"
        draw(src, out)
