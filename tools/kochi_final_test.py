#!/usr/bin/env python3
"""高知ファイナル特殊集計 (2026-12-31)。

高知の最終レースだけを抽出し、同じ高知の他レースと比較する。
結果JSON (data/results_nar または data/results) から配当・人気・着順を、
予想JSONがあれば◎成績も見る。

使い方:
  python tools/kochi_final_test.py --results data/results_nar
  python tools/kochi_final_test.py --results data/results --predictions data/predictions
"""
import argparse, collections, glob, json, os, re, statistics

def amount(text):
    return int(re.sub(r"[^0-9]", "", str(text)) or 0)

def load_results(d):
    out = []
    for f in glob.glob(os.path.join(d, "**", "*.json"), recursive=True):
        try:
            r = json.load(open(f, encoding="utf-8"))
            if r.get("race_track") == "高知":
                out.append(r)
        except Exception:
            continue
    return out

def summarize(label, races):
    if not races:
        print(f"{label}: 0R"); return
    pays, fav_win, fav_top3, n = [], 0, 0, 0
    for r in races:
        p = (r.get("payouts") or {}).get("3連単", {}).get("payouts", [])
        if p:
            pays.append(amount(p[0]))
        for h in r.get("horses", r.get("results", [])):
            pop = h.get("pop", h.get("popularity"))
            rank = h.get("rank", h.get("finish"))
            try:
                pop, rank = int(pop), int(rank)
            except (TypeError, ValueError):
                continue
            if pop == 1:
                n += 1
                fav_win += rank == 1
                fav_top3 += rank <= 3
    over = sum(1 for x in pays if x >= 10000) / len(pays) if pays else 0
    print(f"{label}: {len(races)}R 3連単中央値{int(statistics.median(pays)) if pays else 0:,}円 "
          f"1万円超{over:.1%} 1人気勝率{fav_win/max(n,1):.1%} 複勝率{fav_top3/max(n,1):.1%}")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default="data/results_nar")
    ap.add_argument("--predictions", default="")
    args = ap.parse_args()
    races = load_results(args.results)
    by_day = collections.defaultdict(list)
    for r in races:
        by_day[r.get("target_date", "")].append(r)
    final, other = [], []
    for day, rs in by_day.items():
        rs.sort(key=lambda r: int(r.get("race_num", 0)))
        final.append(rs[-1]); other.extend(rs[:-1])
    print(f"高知 全{len(races)}R / {len(by_day)}日")
    summarize("ファイナル", final)
    summarize("その他    ", other)
    # レース名にファイナルを含むか
    named = [r for r in final if "ファイナル" in str(r.get("race_name", ""))]
    print(f"最終Rのうち名称にファイナル含む: {len(named)}R")
    # 頭数分布
    for label, rs in (("ファイナル", final), ("その他", other)):
        heads = [len(r.get("horses", r.get("results", []))) for r in rs]
        if heads:
            print(f"{label} 平均頭数 {statistics.mean(heads):.1f}")

if __name__ == "__main__":
    main()
