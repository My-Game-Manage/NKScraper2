"""ブレンドモデル学習ツール。

予想JSON (features付き) と結果JSONからロジスティック回帰の重みを推定し、
data/blend_model.json に保存する。予想時は evaluator がこの重みを読み、
現行スコアと半々でブレンドする。

使い方:
  python tools/train_blend_model.py
  python tools/train_blend_model.py --predictions data/predictions --results data/results
  # 学習期間を区切る場合 (検証期間を学習に混ぜないため)
  python tools/train_blend_model.py --from 20261101 --to 20261130 --out data/blend_model_nov.json
結果が増えるたびに回し直すことで重みが自動更新される。
"""
import argparse, glob, json, math, os, statistics

KEYS = ["base_index","place_rate_5","avg_rank_5","peak_rating","recent_rating",
        "bracket","weight_diff","prev_rank","jockey_fukusho_rate",
        "stable_fukusho_rate","early_ratio","front_rate","closing_3f",
        "distance_diff_avg","distance_diff_prev",
        "prev_is_central","central_rate_5","central_best_rank","is_transfer_first",
        "is_exchange","is_graded","local_rate_5","exchange_local","bias_days_ago",
        "age","is_female","is_gelding",
        "sire_top3_rate","sire_surface_rate","sire_band_rate"]
STYLE_KEYS = ("early_ratio", "front_rate", "closing_3f")

def fv(h, k):
    src = h.get("style_features") if k in STYLE_KEYS else h.get("features")
    v = (src or {}).get(k)
    return float(v) if isinstance(v, (int, float)) else None

def load_races(predictions_dir, results_dir):
    results = {}
    for f in glob.glob(os.path.join(results_dir, "**", "*.json"), recursive=True):
        try:
            d = json.load(open(f, encoding="utf-8"))
            results[(d["target_date"], d["race_track"], int(d["race_num"]))] = d
        except Exception:
            continue
    races = []
    for f in sorted(glob.glob(os.path.join(predictions_dir, "**", "*_predictions.json"), recursive=True)):
        if "#U" in f:
            continue
        d = json.load(open(f, encoding="utf-8"))
        for p in d.get("predictions", []):
            res = results.get((d["target_date"], d["track_name"], int(p["race_info"]["race_num"])))
            if not res:
                continue
            ranks = {int(h["horse_num"]): int(h["rank"]) for h in res["results"]
                     if str(h.get("rank", "")).isdigit()}
            horses = [{**h, "result_rank": ranks[int(h["horse_num"])]}
                      for h in p["predictions"] if int(h["horse_num"]) in ranks]
            if horses:
                races.append({"date": d["target_date"], "horses": horses})
    return races

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--predictions", default="data/predictions")
    ap.add_argument("--results", default="data/results")
    ap.add_argument("--out", default="data/blend_model.json")
    ap.add_argument("--alpha", type=float, default=0.5, help="回帰側のブレンド比率")
    ap.add_argument("--from", dest="date_from", default="",
                    help="学習対象の開始日 YYYYMMDD (省略時は制限なし)")
    ap.add_argument("--to", dest="date_to", default="99999999",
                    help="学習対象の終了日 YYYYMMDD (省略時は制限なし)")
    args = ap.parse_args()

    races = [r for r in load_races(args.predictions, args.results)
             if args.date_from <= r["date"] <= args.date_to]
    if len(races) < 100:
        print(f"照合レースが少なすぎます: {len(races)}R")
        return
    med = {k: statistics.median([fv(h, k) for r in races for h in r["horses"]
                                  if fv(h, k) is not None] or [0]) for k in KEYS}
    def vec(h):
        return [fv(h, k) if fv(h, k) is not None else med[k] for k in KEYS]
    mu = [statistics.mean(vec(h)[j] for r in races for h in r["horses"]) for j in range(len(KEYS))]
    sd = [statistics.pstdev([vec(h)[j] for r in races for h in r["horses"]]) or 1 for j in range(len(KEYS))]
    def z(h):
        return [(vec(h)[j] - mu[j]) / sd[j] for j in range(len(KEYS))]
    X = [z(h) for r in races for h in r["horses"]]
    y = [1 if h["result_rank"] <= 3 else 0 for r in races for h in r["horses"]]
    w = [0.0] * len(KEYS); b = -1.0
    for _ in range(400):
        gw = [0.0] * len(KEYS); gb = 0.0
        for xi, yi in zip(X, y):
            p = 1 / (1 + math.exp(-(b + sum(a * c for a, c in zip(w, xi)))))
            e = p - yi
            for j in range(len(KEYS)):
                gw[j] += e * xi[j]
            gb += e
        n = len(X)
        for j in range(len(KEYS)):
            w[j] -= 0.5 * (gw[j] / n + 0.01 * w[j])
        b -= 0.5 * gb / n
    model = {"keys": KEYS, "weights": w, "bias": b, "median": med,
             "mean": mu, "sd": sd, "alpha": args.alpha,
             "trained_races": len(races),
             "trained_from": min(r["date"] for r in races),
             "trained_until": max(r["date"] for r in races)}
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(model, fh, ensure_ascii=False, indent=1)
    print(f"学習 {len(races)}R ({model['trained_from']}〜{model['trained_until']}) -> {args.out}")
    for k, wi in sorted(zip(KEYS, w), key=lambda x: -abs(x[1])):
        print(f"  {k}: {wi:.3f}")

if __name__ == "__main__":
    main()
