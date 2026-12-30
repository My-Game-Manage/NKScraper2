"""特徴量採用テスト: 学習期間/検証期間を分けて、特徴量グループ追加の効果を測る。

使い方 (再予想済み predictions と results がある前提):
  python tools/feature_test.py --predictions data/predictions_repred --results data/results \
      --train-from 20261001 --train-to 20261130 --eval-from 20261201 --eval-to 20261230

ベースライン (現行KEYS) と、各グループ追加版を同じ条件で学習し、
検証期間の固定指標 (◎勝率/複勝率、1番人気一致率、取りこぼし率) を比較する。
スコアは evaluator.apply_blend_model と同じ式: blended=(1-alpha)*score+alpha*(62+5*回帰評価)
"""
import argparse, glob, json, math, os, statistics

BASE_KEYS = ["base_index","place_rate_5","avg_rank_5","peak_rating","recent_rating",
        "bracket","weight_diff","prev_rank","jockey_fukusho_rate",
        "stable_fukusho_rate","early_ratio","front_rate","closing_3f",
        "distance_diff_avg","distance_diff_prev",
        "prev_is_central","central_rate_5","central_best_rank","is_transfer_first",
        "is_exchange","is_graded","local_rate_5","exchange_local","bias_days_ago"]
GROUPS = {
    "closing": ["closing_top3_rate_5","closing_rank_avg_3","closing_rank_runs"],
    "sire": ["sire_top3_rate","sire_surface_rate","sire_band_rate"],
    "downgrade_transfer": ["is_downgrade","transfer_rate_in_race"],
    "sex_age": ["age","is_female","is_gelding"],
    "horse_num": ["is_odd_num","gate_wait"],
}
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
            pops = {int(h["horse_num"]): int(h["popularity"]) for h in res["results"]
                    if str(h.get("popularity", "")).isdigit()}
            horses = [{**h, "result_rank": ranks[int(h["horse_num"])],
                       "popularity": pops.get(int(h["horse_num"]), 99)}
                      for h in p["predictions"] if int(h["horse_num"]) in ranks]
            if horses:
                races.append({"date": d["target_date"], "horses": horses})
    return races

def train(races, keys):
    med = {k: statistics.median([fv(h, k) for r in races for h in r["horses"]
                                  if fv(h, k) is not None] or [0]) for k in keys}
    def vec(h):
        return [fv(h, k) if fv(h, k) is not None else med[k] for k in keys]
    mu = [statistics.mean(vec(h)[j] for r in races for h in r["horses"]) for j in range(len(keys))]
    sd = [statistics.pstdev([vec(h)[j] for r in races for h in r["horses"]]) or 1 for j in range(len(keys))]
    def z(h):
        return [(vec(h)[j] - mu[j]) / sd[j] for j in range(len(keys))]
    X = [z(h) for r in races for h in r["horses"]]
    y = [1 if h["result_rank"] <= 3 else 0 for r in races for h in r["horses"]]
    w = [0.0] * len(keys); b = -1.0
    for _ in range(400):
        gw = [0.0] * len(keys); gb = 0.0
        for xi, yi in zip(X, y):
            p = 1 / (1 + math.exp(-(b + sum(a * c for a, c in zip(w, xi)))))
            e = p - yi
            for j in range(len(keys)):
                gw[j] += e * xi[j]
            gb += e
        n = len(X)
        for j in range(len(keys)):
            w[j] -= 0.5 * (gw[j] / n + 0.01 * w[j])
        b -= 0.5 * gb / n
    return {"keys": keys, "weights": w, "bias": b, "median": med, "mean": mu, "sd": sd}

def evaluate(races, model, alpha=0.5):
    keys, w, b = model["keys"], model["weights"], model["bias"]
    med, mu, sd = model["median"], model["mean"], model["sd"]
    n = win = place = agree = miss = 0
    for r in races:
        scored = []
        for h in r["horses"]:
            vec = [fv(h, k) if fv(h, k) is not None else med[k] for k in keys]
            z = [(vec[j] - mu[j]) / sd[j] for j in range(len(keys))]
            reg = b + sum(a * c for a, c in zip(w, z))
            base = h.get("original_score") or h.get("score") or 62.0
            scored.append(((1 - alpha) * base + alpha * (62 + 5 * reg), h))
        scored.sort(key=lambda x: -x[0])
        top = scored[0][1]
        fav = min(r["horses"], key=lambda h: h["popularity"])
        n += 1
        win += top["result_rank"] == 1
        place += top["result_rank"] <= 3
        agree += top["horse_num"] == fav["horse_num"]
        # 取りこぼし: 1〜3着が印上位3頭に入っていない
        top3 = {h["horse_num"] for _, h in scored[:3]}
        miss += not any(h["result_rank"] <= 3 and h["horse_num"] in top3 for h in r["horses"])
    return {"n": n, "win": win / n, "place": place / n, "agree": agree / n, "miss": miss / n}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--predictions", default="data/predictions")
    ap.add_argument("--results", default="data/results")
    ap.add_argument("--train-from", default="20261001")
    ap.add_argument("--train-to", default="20261130")
    ap.add_argument("--eval-from", default="20261201")
    ap.add_argument("--eval-to", default="20261230")
    ap.add_argument("--alpha", type=float, default=0.5)
    args = ap.parse_args()
    races = load_races(args.predictions, args.results)
    train_r = [r for r in races if args.train_from <= r["date"] <= args.train_to]
    eval_r = [r for r in races if args.eval_from <= r["date"] <= args.eval_to]
    print(f"学習 {len(train_r)}R / 検証 {len(eval_r)}R")
    if races:
        ds = sorted(r["date"] for r in races)
        print(f"照合できた予想: {len(races)}R ({ds[0]}〜{ds[-1]})")
    else:
        print("照合できた予想が0Rです。--predictions のパスと、予想JSONの target_date / track_name、"
              "結果JSONの target_date / race_track が合っているか確認してください。")
        return
    if not train_r or not eval_r:
        print("学習/検証期間にレースがありません。--train-from 等の日付指定を確認してください。")
        return
    # 記録率チェック
    for g, ks in GROUPS.items():
        for k in ks:
            tot = sum(1 for r in train_r + eval_r for h in r["horses"])
            have = sum(1 for r in train_r + eval_r for h in r["horses"] if fv(h, k) is not None)
            print(f"  記録率 {k}: {have/tot:.1%}" if tot else f"  記録率 {k}: -")
    variants = {"baseline": BASE_KEYS}
    for g, ks in GROUPS.items():
        variants[f"+{g}"] = BASE_KEYS + ks
    variants["+all"] = BASE_KEYS + [k for ks in GROUPS.values() for k in ks]
    for name, keys in variants.items():
        model = train(train_r, keys)
        m = evaluate(eval_r, model, args.alpha)
        print(f"{name:22s} ◎勝率{m['win']:.1%} 複勝率{m['place']:.1%} "
              f"1人気一致{m['agree']:.1%} 取りこぼし{m['miss']:.1%}")
        if name != "baseline":
            extra = {k: round(w, 3) for k, w in zip(keys, model["weights"]) if k not in BASE_KEYS}
            print(f"    追加重み: {extra}")

if __name__ == "__main__":
    main()
