"""週次検証サマリー生成ツール。

使い方:
  python tools/weekly_verification.py --from 20261206 --to 20261212
  python tools/weekly_verification.py --from 20261206 --to 20261212 --out weekly.md

data/predictions/ と data/results/ を照合し、Aプラン固定で集計する。
"""
import argparse, collections, glob, json, os, sys
from datetime import date, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from src.core.verification.prediction_verifier import NkPredictionVerifier
from src.core.verification import verification_export as ve

CENTRAL = {"東京","中山","京都","阪神","中京","新潟","福島","小倉","札幌","函館"}

def bar(pct, width=20, cap=100.0):
    filled = max(0, min(width, round(min(pct, cap) / cap * width)))
    return "｜" + "█" * filled + "░" * (width - filled) + "｜"

def agg():
    return {"races":0,"bet":0.0,"ret":0.0,"hits":0,"honmei":0,"hw":0,"hp":0}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="from_date", required=True)
    ap.add_argument("--to", dest="to_date", required=True)
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    results = {}
    for f in glob.glob("data/results/**/*.json", recursive=True):
        try:
            d = json.load(open(f, encoding="utf-8"))
            results[(str(d["target_date"]), d["race_track"], int(d["race_num"]))] = d
        except Exception:
            pass

    total, bycat, byvenue = agg(), {"地方": agg(), "中央": agg()}, collections.defaultdict(agg)
    records = []
    matched_dates = set()
    v = NkPredictionVerifier()
    for f in sorted(glob.glob("data/predictions/**/*_predictions.json", recursive=True)):
        try:
            d = json.load(open(f, encoding="utf-8"))
        except Exception:
            continue
        if not (args.from_date <= str(d.get("target_date","")) <= args.to_date):
            continue
        venue = d.get("track_name","")
        for p in d.get("predictions", []):
            res = results.get((str(d["target_date"]), venue, int(p["race_info"]["race_num"])))
            if not res:
                continue
            matched_dates.add(str(d["target_date"]))
            r = v.verify_race(p, res)
            records.append(ve.record_from_verify(str(d["target_date"]), venue, r,
                logic_version=p.get("logic_version") or d.get("logic_version"),
                axis_rank=(p.get("race_diagnosis") or {}).get("axis_confidence")))
            b = sum(x["bet"] for x in r["bet_summary"].values())
            ret = sum(x["return"] for x in r["bet_summary"].values())
            hon = [m for m in r["mark_verification"] if m["mark"] == "◎"]
            for s in [total, bycat["中央" if venue in CENTRAL else "地方"], byvenue[venue]]:
                s["races"] += 1; s["bet"] += b; s["ret"] += ret; s["hits"] += ret > 0
                if hon:
                    s["honmei"] += 1; s["hw"] += hon[0]["is_1st"]; s["hp"] += hon[0]["is_top3"]

    def rates(s):
        hw = s["hw"]/s["honmei"]*100 if s["honmei"] else 0
        hp = s["hp"]/s["honmei"]*100 if s["honmei"] else 0
        roi = s["ret"]/s["bet"]*100 if s["bet"] else 0
        return hw, hp, roi

    hw, hp, roi = rates(total)
    lines = [
        f"### 【週次検証】{args.from_date[4:6]}月{args.from_date[6:]}日〜{args.to_date[4:6]}月{args.to_date[6:]}日 予想実績まとめ", "",
        "今週も全レースの予想結果を、外れも含めて公開します。",
        "推奨買い目はAプラン（手軽・少額プラン）を買った前提で集計しています。", "",
        f"## 📊 今週の全体成績（{total['races']}レース）", "",
        f"*   **◎勝率 {hw:.1f}% / ◎複勝率 {hp:.1f}%**",
        f"    複勝率 {bar(hp)} {hp:.1f}%",
        f"*   **Aプラン回収率 {roi:.1f}%**（投資 {total['bet']:,.0f}円 → 回収 {total['ret']:,.0f}円）",
        f"    回収率 {bar(roi, cap=200.0)} {roi:.1f}%（バーは200%上限）",
        f"*   レース的中率 {total['hits']/total['races']*100:.1f}%（{total['hits']} / {total['races']}R）" if total["races"] else "",
        "", "## 🏟️ 地方・中央別", "",
    ]
    for name in ["地方", "中央"]:
        s = bycat[name]; hw, hp, roi = rates(s)
        lines += [f"*   **{name}（{s['races']}R）**：◎勝率 **{hw:.1f}%** / 複勝率 **{hp:.1f}%** / 回収率 {roi:.1f}%",
                  f"    複勝率 {bar(hp)} {hp:.1f}%"]
    lines += ["", "## 🏆 会場別成績", ""]
    ranked = sorted(byvenue.items(), key=lambda x: -rates(x[1])[1])
    for venue, s in ranked:
        hw, hp, roi = rates(s)
        lines.append(f"*   **{venue}（{s['races']}R）**：◎勝率 {hw:.1f}% / 複勝率 **{hp:.1f}%** / 回収率 {roi:.1f}%")
    # 欠損日の注記
    a = date(int(args.from_date[:4]), int(args.from_date[4:6]), int(args.from_date[6:]))
    b = date(int(args.to_date[:4]), int(args.to_date[4:6]), int(args.to_date[6:]))
    missing = []
    d = a
    while d <= b:
        if d.strftime("%Y%m%d") not in matched_dates:
            missing.append(f"{d.month}月{d.day}日")
        d += timedelta(days=1)
    if missing:
        lines += ["", f"※{'・'.join(missing)}分はデータが揃っていないため集計対象外です。"]
    lines += ["", "来週も地方競馬を中心に、全レース予想を毎日公開します。"]
    # 実績ページ用JSONを並行出力（失敗しても記事生成は止めない）
    try:
        miss = []
        dd = a
        while dd <= b:
            if dd.strftime("%Y%m%d") not in matched_dates: miss.append(dd.strftime("%Y%m%d"))
            dd += timedelta(days=1)
        jp = ve.write_and_index("data/verification", f"weekly_{args.from_date}_{args.to_date}.json",
                                ve.build("weekly", args.from_date, args.to_date, records, miss))
        print(f"検証JSON出力: {jp}")
    except Exception as e:
        print(f"検証JSON出力失敗（記事生成は継続）: {e}")
    text = "\n".join(lines)
    if args.out:
        open(args.out, "w", encoding="utf-8").write(text)
        print(f"出力: {args.out}")
    print(text)

if __name__ == "__main__":
    main()
