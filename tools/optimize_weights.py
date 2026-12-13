"""配点の自動探索ツール。

予想JSONの理由テキストから加点要素をカテゴリ別に分解し、
カテゴリごとの倍率 (0 / 0.5 / 1.0 / 1.5 / 2.0) を座標上昇法で探索する。
学習期間で探索し、検証期間で効果を確認する (過学習対策)。

使い方:
    python tools/optimize_weights.py \
        --predictions data/predictions --results data/results \
        --train-to 20261130

出力: カテゴリ別倍率と、学習/検証それぞれの◎勝率・◎複勝率。
倍率を実際に反映する場合は、対応する config.py の配点に倍率を掛けて
LOGIC_VERSION を上げること (このツール自体はコードを変更しない)。
"""

import argparse
import collections
import glob
import json
import os
import re

CATEGORIES = [
    ("base", r"ベース能力"),
    ("place_rate", r"好走率|複勝率\d|安定"),
    ("close_finish", r"接戦|最高スピード|着差"),
    ("course_apt", r"同コース|コース適性|距離適性|同距離"),
    ("turn_apt", r"回り|右回り|左回り"),
    ("bracket", r"外枠|内枠|枠"),
    ("prev_race", r"前走"),
    ("class", r"重賞|上位クラス|格上|クラス|レイティング|ポテンシャル"),
    ("jockey", r"騎手"),
    ("stable", r"厩舎"),
    ("bias", r"バイアス|前日"),
    ("pace", r"ペース想定|展開"),
    ("penalty", r"負け要因|リスク|不振"),
    ("other", r"."),
]


def categorize(reason: str) -> str:
    for name, pat in CATEGORIES:
        if re.search(pat, reason):
            return name
    return "other"


def parse_components(reasons):
    """理由テキスト -> {カテゴリ: 点数}。ベース能力は絶対値、その他は加減点。"""
    comp = collections.defaultdict(float)
    for r in reasons or []:
        m = re.search(r"ベース能力\(.*?\): ([\d.]+)点", r)
        if m:
            comp["base"] += float(m.group(1))
            continue
        m = re.search(r"([+-][\d.]+)pt", r)
        if m:
            comp[categorize(r)] += float(m.group(1))
    return dict(comp)


def load(predictions_dir, results_dir):
    results = {}
    for f in glob.glob(os.path.join(results_dir, "**", "*.json"), recursive=True):
        try:
            d = json.load(open(f, encoding="utf-8"))
            results[(d["target_date"], d["race_track"], int(d["race_num"]))] = d
        except Exception:
            continue
    races = []
    for f in sorted(glob.glob(os.path.join(predictions_dir, "**", "*_predictions.json"),
                               recursive=True)):
        if "#U" in f:
            continue
        d = json.load(open(f, encoding="utf-8"))
        for p in d.get("predictions", []):
            rn = int(p["race_info"]["race_num"])
            res = results.get((d["target_date"], d["track_name"], rn))
            if not res:
                continue
            ranks = {int(x["horse_num"]): int(x["rank"])
                     for x in res["results"]
                     if str(x["horse_num"]).isdigit() and str(x["rank"]).isdigit()}
            horses = []
            for h in p["predictions"]:
                num = int(h["horse_num"])
                if num not in ranks:
                    continue
                horses.append({
                    "num": num, "rank": ranks[num],
                    "comp": h.get("score_components") or parse_components(h.get("reasons")),
                    "score": h["score"],
                })
            if horses:
                races.append({"date": d["target_date"], "horses": horses})
    return races


def evaluate(races, weights):
    win = place = n = 0
    for race in races:
        def total(h):
            return sum(weights.get(k, 1.0) * v for k, v in h["comp"].items()) \
                if h["comp"] else h["score"]
        top = max(race["horses"], key=total)
        n += 1
        win += top["rank"] == 1
        place += top["rank"] <= 3
    if not n:
        return 0.0, 0.0, 0
    return win / n * 100, place / n * 100, n


def main():
    ap = argparse.ArgumentParser(description="配点の自動探索")
    ap.add_argument("--predictions", default="data/predictions")
    ap.add_argument("--results", default="data/results")
    ap.add_argument("--train-to", default="20261130",
                    help="この日までを学習、それ以降を検証に使う")
    args = ap.parse_args()

    races = load(args.predictions, args.results)
    train = [r for r in races if r["date"] <= args.train_to]
    valid = [r for r in races if r["date"] > args.train_to]
    print(f"照合 {len(races)}R (学習 {len(train)}R / 検証 {len(valid)}R)")

    cats = [c for c, _ in CATEGORIES if c != "base"]
    weights = {c: 1.0 for c in cats}
    weights["base"] = 1.0

    def objective(w):
        win, place, _ = evaluate(train, w)
        return win + place  # ◎勝率+複勝率

    print("初期 学習 ◎勝率/複勝率:", [round(x, 1) for x in evaluate(train, weights)[:2]],
          "検証:", [round(x, 1) for x in evaluate(valid, weights)[:2]])

    # 座標上昇法: カテゴリごとに倍率を振って最良を採用、2周
    for _ in range(2):
        improved = False
        for cat in cats:
            best_w, best_obj = weights[cat], objective(weights)
            for cand in (0.0, 0.5, 1.0, 1.5, 2.0):
                trial = dict(weights, **{cat: cand})
                obj = objective(trial)
                if obj > best_obj + 0.01:
                    best_w, best_obj = cand, obj
            if best_w != weights[cat]:
                weights[cat] = best_w
                improved = True
        if not improved:
            break

    print("\n探索結果 (カテゴリ: 倍率)")
    for cat in cats:
        if weights[cat] != 1.0:
            print(f"  {cat}: x{weights[cat]}")
    print("変更なしのカテゴリは省略")
    print("探索後 学習 ◎勝率/複勝率:", [round(x, 1) for x in evaluate(train, weights)[:2]],
          "検証:", [round(x, 1) for x in evaluate(valid, weights)[:2]])
    print("\n※ 検証期間でも改善している場合のみ、config.py の配点へ反映し")
    print("   LOGIC_VERSION を上げて再予想で確認すること。")


if __name__ == "__main__":
    main()
