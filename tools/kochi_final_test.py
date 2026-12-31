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
    files = glob.glob(os.path.join(d, "**", "*.json"), recursive=True)
    print(f"対象ファイル {len(files)}件を読み込み中...", flush=True)
    for i, f in enumerate(files):
        if i % 10000 == 0 and i:
            print(f"  {i}/{len(files)}", flush=True)
        try:
            with open(f, encoding="utf-8") as fh:
                head = fh.read(2000)
            if "高知" not in head:
                continue
            r = json.loads(open(f, encoding="utf-8").read())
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
    attr_report(final, other)
    print("\n== ファイナル名称の内訳 ==")
    names = collections.Counter(r.get("race_name","") for r in final)
    for n, c in names.most_common(15):
        print(f"  {c}R {n}")
    if args.predictions:
        pred_report(args.predictions, final, other)

def pred_report(pred_dir, final, other):
    """予想JSONの◎成績をファイナル/その他で比較。"""
    final_keys = {(r.get("target_date"), int(r.get("race_num",0))) for r in final}
    result_map = {}
    for r in final + other:
        result_map[(r.get("target_date"), int(r.get("race_num",0)))] = {
            str(h.get("horse_num")).zfill(2): h.get("rank") for h in r.get("results", [])}
    stats = {"ファイナル": [0,0,0], "その他": [0,0,0]}
    for f in glob.glob(os.path.join(pred_dir, "**", "*_predictions.json"), recursive=True):
        if "#U" in f: continue
        try:
            d = json.load(open(f, encoding="utf-8"))
        except Exception:
            continue
        if d.get("track_name") != "高知":
            continue
        for p in d.get("predictions", []):
            rn = int(p["race_info"]["race_num"])
            key = (d["target_date"], rn)
            if key not in result_map:
                continue
            honmei = next((h for h in p["predictions"] if h.get("mark") == "◎"), None)
            if not honmei:
                continue
            rank = result_map[key].get(str(honmei["horse_num"]).zfill(2))
            try: rank = int(rank)
            except (TypeError, ValueError): continue
            s = stats["ファイナル" if key in final_keys else "その他"]
            s[0] += 1; s[1] += rank == 1; s[2] += rank <= 3
    print("\n== ◎成績 (予想JSON) ==")
    for label, (n, w, t) in stats.items():
        if n:
            print(f"{label}: {n}R ◎勝率{w/n:.1%} 複勝率{t/n:.1%}")
    # 印別・指数順位別 3着内率
    mark_stats = {"ファイナル": collections.defaultdict(lambda: [0,0]),
                  "その他": collections.defaultdict(lambda: [0,0])}
    rank_stats = {"ファイナル": collections.defaultdict(lambda: [0,0]),
                  "その他": collections.defaultdict(lambda: [0,0])}
    for f in glob.glob(os.path.join(pred_dir, "**", "*_predictions.json"), recursive=True):
        if "#U" in f: continue
        try: d = json.load(open(f, encoding="utf-8"))
        except Exception: continue
        if d.get("track_name") != "高知": continue
        for p in d.get("predictions", []):
            key = (d["target_date"], int(p["race_info"]["race_num"]))
            if key not in result_map: continue
            label = "ファイナル" if key in final_keys else "その他"
            horses = sorted(p["predictions"], key=lambda h: -(h.get("score") or 0))
            for i, h in enumerate(horses, 1):
                rank = result_map[key].get(str(h["horse_num"]).zfill(2))
                try: rank = int(rank)
                except (TypeError, ValueError): continue
                for store, k in ((mark_stats[label], h.get("mark","−")),
                                 (rank_stats[label], i if i <= 8 else "9位以下")):
                    store[k][0] += 1; store[k][1] += rank <= 3
    for label in ("ファイナル", "その他"):
        print(f"\n-- {label} 印別3着内率")
        for k in ("◎","○","▲","☆","△","−"):
            n, t = mark_stats[label].get(k, [0,0])
            if n: print(f"  {k}: {t/n:.1%} ({n})")
        print(f"-- {label} 指数順位別3着内率")
        for k in (1,2,3,4,5,6,7,8,"9位以下"):
            n, t = rank_stats[label].get(k, [0,0])
            if n: print(f"  {k}: {t/n:.1%} ({n})")

def attr_report(final, other):
    print("\n== 属性別 3着内率 (ファイナル vs その他) ==")
    def rate(races, key_fn):
        tot = collections.Counter(); hit = collections.Counter()
        for r in races:
            for h in r.get("results", []):
                k = key_fn(h)
                if k is None: continue
                tot[k] += 1
                try:
                    if int(h.get("rank") or 99) <= 3: hit[k] += 1
                except ValueError: pass
        return {k: (hit[k]/tot[k], tot[k]) for k in tot if tot[k] >= 100}
    def show(label, key_fn):
        f, o = rate(final, key_fn), rate(other, key_fn)
        print(f"-- {label}")
        for k in sorted(set(f) | set(o), key=str):
            fv = f"{f[k][0]:.1%}({f[k][1]})" if k in f else "-"
            ov = f"{o[k][0]:.1%}({o[k][1]})" if k in o else "-"
            print(f"  {k}: ファイナル{fv} / その他{ov}")
    show("人気", lambda h: (int(h["popularity"]) if str(h.get("popularity","")).isdigit() else None)
         if not str(h.get("popularity","")).isdigit() or int(h["popularity"]) <= 5 else "6人気以下")
    show("性別", lambda h: (h.get("horse_age") or "")[:1] or None)
    show("年齢", lambda h: (h.get("horse_age") or "")[1:] or None)
    show("厩舎所属", lambda h: h.get("stable_affiliation") or None)
    show("騎手所属", lambda h: h.get("jockey_affiliation") or None)
    show("馬番", lambda h: h.get("horse_num") or None)
    def style(h):
        po = str(h.get("passing_order") or "")
        nums = [int(x) for x in po.replace("-", " ").split() if x.isdigit()]
        if not nums: return None
        first = nums[0]
        return "逃げ(1番手)" if first == 1 else ("先行(2-3)" if first <= 3 else
               ("中団(4-6)" if first <= 6 else "後方(7-)"))
    show("脚質(通過順)", style)
    # 騎手別 (ファイナル騎乗50回以上)
    print("-- 騎手別3着内率 (ファイナル50回以上)")
    jf, jo = rate(final, lambda h: h.get("jockey") or None), rate(other, lambda h: h.get("jockey") or None)
    # rate()は100回以上のみなので騎手は別集計
    def jockey_rate(races):
        tot = collections.Counter(); hit = collections.Counter()
        for r in races:
            for h in r.get("results", []):
                j = h.get("jockey")
                if not j: continue
                tot[j] += 1
                try:
                    if int(h.get("rank") or 99) <= 3: hit[j] += 1
                except ValueError: pass
        return {j: (hit[j]/tot[j], tot[j]) for j in tot if tot[j] >= 50}
    jf, jo = jockey_rate(final), jockey_rate(other)
    for j in sorted(jf, key=lambda j: -jf[j][0]):
        ov = f"{jo[j][0]:.1%}({jo[j][1]})" if j in jo else "-"
        print(f"  {j}: ファイナル{jf[j][0]:.1%}({jf[j][1]}) / その他{ov}")
    print("\n== クラス別 (ファイナル) ==")
    by_class = collections.defaultdict(list)
    for r in final:
        by_class[r.get("race_class","")].append(r)
    for c, rs in sorted(by_class.items(), key=lambda x: -len(x[1]))[:10]:
        summarize(f"  {c}", rs)

if __name__ == "__main__":
    main()
