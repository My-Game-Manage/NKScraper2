"""開催レースと出馬表・結果の対応チェック。

使い方:
  python tools/check_coverage.py --date 20261213
  python tools/check_coverage.py --from 20261201 --to 20261213

チェック内容:
  - 会場ごとに、出馬表のレース番号に欠けがないか (1R..最大R の連続性)
  - 出馬表はあるが結果が無い / 結果はあるが出馬表が無いレース
  - 出馬表・結果の中で horse_id / jockey_id / stable_id が空の馬
開催一覧そのものは取得しないため、「会場ごと丸ごと欠け」は検知できない。
"""
import argparse, collections, glob, json, re
from datetime import date, timedelta

def load(pattern):
    out = {}
    for f in glob.glob(pattern, recursive=True):
        try:
            out[f] = json.load(open(f, encoding="utf-8"))
        except Exception as e:
            print(f"  読めないJSON: {f} ({e})")
    return out

def check(day):
    ds = day.strftime("%Y%m%d")
    shutuba = collections.defaultdict(dict)   # venue -> race_num -> horses
    empty_ids = []
    for f, d in load(f"data/shutuba/**/{ds}-*.json").items():
        m = re.search(rf"{ds}-(.+?)(\d+)R\.json$", f)
        if not m:
            continue
        venue, rn = m.group(1), int(m.group(2))
        horses = d.get("shutuba_horses", []) or []
        shutuba[venue][rn] = horses
        for h in horses:
            for k in ("horse_id", "jockey_id", "stable_id"):
                if not str(h.get(k, "")).strip():
                    empty_ids.append(f"出馬表 {venue}{rn}R {h.get('horse_name','?')} {k}空")
    results = collections.defaultdict(dict)
    for f, d in load(f"data/results/**/*.json").items():
        if str(d.get("target_date")) != ds:
            continue
        results[d.get("race_track")][int(d.get("race_num"))] = d.get("results", []) or []
        for h in results[d.get("race_track")][int(d.get("race_num"))]:
            for k in ("horse_id", "jockey_id", "stable_id"):
                if not str(h.get(k, "")).strip():
                    empty_ids.append(f"結果 {d.get('race_track')}{d.get('race_num')}R {h.get('horse_name','?')} {k}空")

    if not shutuba and not results:
        print(f"{ds}: 出馬表・結果とも無し")
        return
    print(f"{ds}: 出馬表 {sum(len(v) for v in shutuba.values())}R / 結果 {sum(len(v) for v in results.values())}R")
    for venue in sorted(set(shutuba) | set(results)):
        s, r = shutuba.get(venue, {}), results.get(venue, {})
        top = max(list(s) + list(r), default=0)
        gaps_s = [n for n in range(1, top + 1) if n not in s]
        gaps_r = [n for n in range(1, top + 1) if n not in r]
        line = f"  {venue}: 出馬表{len(s)}R 結果{len(r)}R"
        if gaps_s:
            line += f" / 出馬表欠け {gaps_s}"
        if gaps_r:
            line += f" / 結果欠け {gaps_r}"
        print(line)
    if empty_ids:
        print(f"  ID空欄 {len(empty_ids)}件:")
        for e in empty_ids[:20]:
            print(f"    {e}")
        if len(empty_ids) > 20:
            print(f"    ...他{len(empty_ids)-20}件")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date")
    ap.add_argument("--from", dest="from_date")
    ap.add_argument("--to", dest="to_date")
    args = ap.parse_args()
    if args.date:
        days = [date(int(args.date[:4]), int(args.date[4:6]), int(args.date[6:]))]
    else:
        a = date(int(args.from_date[:4]), int(args.from_date[4:6]), int(args.from_date[6:]))
        b = date(int(args.to_date[:4]), int(args.to_date[4:6]), int(args.to_date[6:]))
        days = [a + timedelta(days=i) for i in range((b - a).days + 1)]
    for d in days:
        check(d)

if __name__ == "__main__":
    main()
