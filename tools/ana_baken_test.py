#!/usr/bin/env python3
"""注目穴馬券の探索ツール (2026-12-31)。

競輪の穴車券と同じ発想で、レースタイプ分類と☆・△の属性条件から
「的中率は低いが当たればデカい」買い目を探す。評価は回収率・的中率・
配当中央値の3点セット (平均は大配当1本に引っ張られるため)。

使い方:
  python tools/ana_baken_test.py --predictions data/predictions --results data/results
  python tools/ana_baken_test.py --from 20261001 --to 20261230
"""
import argparse, collections, glob, itertools, json, os, re, statistics

def payout_amount(text):
    return int(re.sub(r"[^0-9]", "", str(text)) or 0)

def load(predictions_dir, results_dir):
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
            horses = sorted(p["predictions"], key=lambda h: -(h.get("score") or 0))
            races.append({"date": d["target_date"], "venue": d["track_name"],
                          "horses": horses, "result": res})
    return races

def race_type(horses):
    """指数上位の広がりで分類。◎-○差と◎-6位差を見る。"""
    s = [h.get("score") or 0 for h in horses]
    if len(s) < 6:
        return "少頭数"
    gap12 = s[0] - s[1]
    gap16 = s[0] - s[5]
    if gap12 >= 4.0:
        return "1強"
    if gap16 <= 4.0:
        return "混戦"
    if gap12 >= 2.0:
        return "2強"
    return "標準"

def trifecta_payout(result):
    p = (result.get("payouts") or {}).get("3連単", {})
    pays = p.get("payouts", [])
    return payout_amount(pays[0]) if pays else 0

def winning(result, ticket):
    size = {"馬連": 2, "ワイド": 2, "馬単": 2, "3連複": 3, "3連単": 3}[ticket]
    p = (result.get("payouts") or {}).get(ticket, {})
    nums = [int(n) for n in p.get("results", []) if str(n).isdigit()]
    pays = p.get("payouts", [])
    out = {}
    for i in range(0, len(nums) - size + 1, size):
        combo = tuple(nums[i:i + size])
        key = combo if ticket in ("馬単", "3連単") else frozenset(combo)
        idx = i // size
        if idx < len(pays):
            out[key] = out.get(key, 0) + payout_amount(pays[idx])
    return out

def evaluate(races, label, ticket, combos_fn):
    n = hits = invested = returned = 0
    hit_pays = []
    for r in races:
        combos = combos_fn(r["horses"])
        if not combos:
            continue
        win = winning(r["result"], ticket)
        n += 1
        invested += len(combos) * 100
        got = 0
        for c in combos:
            key = tuple(c) if ticket in ("馬単", "3連単") else frozenset(c)
            got += win.get(key, 0)
        if got:
            hits += 1
            hit_pays.append(got)
            returned += got
    if n:
        med = int(statistics.median(hit_pays)) if hit_pays else 0
        print(f"{label:34s} {n:5d}R 的中{hits/n:6.1%} 回収{returned/invested:6.1%} "
              f"配当中央値{med:,}円")

def num(h):
    return int(h["horse_num"])

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--predictions", default="data/predictions")
    ap.add_argument("--results", default="data/results")
    ap.add_argument("--from", dest="date_from", default="")
    ap.add_argument("--to", dest="date_to", default="99999999")
    args = ap.parse_args()
    races = [r for r in load(args.predictions, args.results)
             if args.date_from <= r["date"] <= args.date_to]
    print(f"対象 {len(races)}R")
    for r in races:
        r["type"] = race_type(r["horses"])

    print("\n== レースタイプ別 3連単配当分布 ==")
    for t in ("1強", "2強", "標準", "混戦", "少頭数"):
        sub = [r for r in races if r["type"] == t]
        if not sub:
            continue
        pays = [trifecta_payout(r["result"]) for r in sub]
        over = sum(1 for x in pays if x >= 10000) / len(pays)
        print(f"{t:6s} {len(sub):5d}R 中央値{int(statistics.median(pays)):,}円 "
              f"1万円超{over:.1%} 平均{int(statistics.mean(pays)):,}円")

    print("\n== 穴買い目候補 (全体) ==")
    def star_head(hs):
        if len(hs) < 6: return []
        star, top = num(hs[4]), [num(h) for h in hs[:3]]
        return [(star, a, b) for a in top for b in top + [num(hs[3])] if a != b]
    def delta_second(hs):
        if len(hs) < 4: return []
        top, delta = [num(h) for h in hs[:3]], num(hs[3])
        return [(a, delta, b) for a in top for b in top + [delta] if a != b]
    def star_third(hs):
        if len(hs) < 5: return []
        top, star = [num(h) for h in hs[:2]], num(hs[4])
        return [(a, b, star) for a in top for b in [num(h) for h in hs[:4]] if a != b]
    evaluate(races, "☆頭フォーメーション9点", "3連単", star_head)
    evaluate(races, "△2着フォーメーション6点", "3連単", delta_second)
    evaluate(races, "◎○頭-☆3着6点", "3連単", star_third)

    print("\n== タイプ別 ☆頭 / △2着 ==")
    for t in ("1強", "2強", "標準", "混戦"):
        sub = [r for r in races if r["type"] == t]
        evaluate(sub, f"{t} ☆頭9点", "3連単", star_head)
        evaluate(sub, f"{t} △2着6点", "3連単", delta_second)

    print("\n== ☆属性条件 (☆頭9点 / ◎○頭-☆3着6点) ==")
    def feat(h, k):
        v = (h.get("features") or {}).get(k)
        return v if isinstance(v, (int, float)) else None
    def star_of(r):
        return r["horses"][4] if len(r["horses"]) >= 5 else None
    conds = {
        "☆転入初戦": lambda r: feat(star_of(r), "is_transfer_first") == 1,
        "☆降級": lambda r: feat(star_of(r), "is_downgrade") == 1,
        "☆距離短縮": lambda r: (feat(star_of(r), "distance_diff_prev") or 0) < 0,
        "☆距離延長": lambda r: (feat(star_of(r), "distance_diff_prev") or 0) > 0,
        "☆牝馬": lambda r: feat(star_of(r), "is_female") == 1,
        "☆若馬(3歳以下)": lambda r: (feat(star_of(r), "age") or 99) <= 3,
        "◎-☆差3pt以内": lambda r: (r["horses"][0].get("score") or 0) - (star_of(r).get("score") or 0) <= 3,
        "◎-☆差5pt以内": lambda r: (r["horses"][0].get("score") or 0) - (star_of(r).get("score") or 0) <= 5,
        "混戦かつ◎-☆差5pt以内": lambda r: r["type"] == "混戦" and (r["horses"][0].get("score") or 0) - (star_of(r).get("score") or 0) <= 5,
    }
    for label, fn in conds.items():
        sub = [r for r in races if star_of(r) and fn(r)]
        evaluate(sub, f"{label} ☆頭9点", "3連単", star_head)
        evaluate(sub, f"{label} ◎○-☆3着6点", "3連単", star_third)

    print("\n== 中央/地方・会場別 ==")
    CENTRAL = {"東京", "中山", "京都", "阪神", "中京", "小倉", "福島", "新潟", "札幌", "函館"}
    for label, sub in (("中央", [r for r in races if r["venue"] in CENTRAL]),
                       ("地方", [r for r in races if r["venue"] not in CENTRAL])):
        evaluate(sub, f"{label} ☆頭9点", "3連単", star_head)
        evaluate(sub, f"{label} ◎○-☆3着6点", "3連単", star_third)
        evaluate([r for r in sub if r["type"] == "混戦"], f"{label}混戦 ☆頭9点", "3連単", star_head)
    venues = collections.Counter(r["venue"] for r in races)
    for v, cnt in venues.most_common():
        if cnt < 100:
            continue
        sub = [r for r in races if r["venue"] == v]
        evaluate(sub, f"{v} ◎○-☆3着6点", "3連単", star_third)

    print("\n== 前半/後半分割 (日付順) ==")
    races_sorted = sorted(races, key=lambda r: r["date"])
    half = len(races_sorted) // 2
    for label, sub in (("前半", races_sorted[:half]), ("後半", races_sorted[half:])):
        evaluate(sub, f"{label} ☆頭9点", "3連単", star_head)
        evaluate(sub, f"{label} ◎○頭-☆3着6点", "3連単", star_third)
        evaluate([r for r in sub if r["type"] == "1強"], f"{label} 1強☆頭9点", "3連単", star_head)
        evaluate([r for r in sub if r["type"] == "混戦"], f"{label} 混戦☆頭9点", "3連単", star_head)
    print("\n== 候補条件の分割確認 (地方限定) ==")
    CENTRAL = {"東京", "中山", "京都", "阪神", "中京", "小倉", "福島", "新潟", "札幌", "函館"}
    def feat2(h, k):
        v = (h.get("features") or {}).get(k)
        return v if isinstance(v, (int, float)) else None
    local = [r for r in races_sorted if r["venue"] not in CENTRAL]
    cand = {
        "地方◎-☆差5pt以内": [r for r in local if len(r["horses"]) >= 5 and
            (r["horses"][0].get("score") or 0) - (r["horses"][4].get("score") or 0) <= 5],
        "地方☆距離延長": [r for r in local if len(r["horses"]) >= 5 and
            (feat2(r["horses"][4], "distance_diff_prev") or 0) > 0],
    }
    for label, sub in cand.items():
        evaluate(sub, f"{label} ◎○-☆3着6点", "3連単", star_third)
        h = len(sub) // 2
        evaluate(sub[:h], f"{label} 前半", "3連単", star_third)
        evaluate(sub[h:], f"{label} 後半", "3連単", star_third)

    print("\n== 閾値スキャン (地方◎-☆差) ==")
    days = len({r["date"] for r in local})
    for th in (2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0):
        sub = [r for r in local if len(r["horses"]) >= 5 and
               (r["horses"][0].get("score") or 0) - (r["horses"][4].get("score") or 0) <= th]
        print(f"差{th}pt以内: {len(sub)}R (1日平均{len(sub)/max(days,1):.1f}R)", end="  ")
        evaluate(sub, "◎○-☆3着6点", "3連単", star_third)

if __name__ == "__main__":
    main()
