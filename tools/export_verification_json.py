"""予想・結果JSONから検証JSONを生成する（過去分の埋め戻し・任意期間集計用）。

配置先: tools/export_verification_json.py
使い方:
  python tools/export_verification_json.py --date 20261214
  python tools/export_verification_json.py --from 20261207 --to 20261213 --weekly
  python tools/export_verification_json.py --from 20261101 --to 20261214 --daily   # 日次を一括生成
出力: data/verification/daily_YYYYMMDD.json / weekly_YYYYMMDD_YYYYMMDD.json + index.json
"""
import argparse, glob, json, os, sys
from datetime import date, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from src.core.verification.prediction_verifier import NkPredictionVerifier
from src.core.verification import verification_export as ve

def collect(from_date, to_date):
    results = {}
    for f in glob.glob("data/results/**/*.json", recursive=True):
        try:
            d = json.load(open(f, encoding="utf-8"))
            results[(str(d["target_date"]), d["race_track"], int(d["race_num"]))] = d
        except Exception:
            pass
    v = NkPredictionVerifier(); records = []
    for f in sorted(glob.glob("data/predictions/**/*_predictions.json", recursive=True)):
        try: d = json.load(open(f, encoding="utf-8"))
        except Exception: continue
        td = str(d.get("target_date", ""))
        if not (from_date <= td <= to_date): continue
        venue = d.get("track_name", "")
        for p in d.get("predictions", []):
            res = results.get((td, venue, int(p["race_info"]["race_num"])))
            if not res: continue
            diag = p.get("race_diagnosis") or {}
            records.append(ve.record_from_verify(
                td, venue, v.verify_race(p, res),
                logic_version=p.get("logic_version") or d.get("logic_version"),
                axis_rank=diag.get("axis_confidence")))
    return records

def missing(from_date, to_date, records):
    have = {r["date"] for r in records}; out = []
    d = date(int(from_date[:4]), int(from_date[4:6]), int(from_date[6:]))
    end = date(int(to_date[:4]), int(to_date[4:6]), int(to_date[6:]))
    while d <= end:
        if d.strftime("%Y%m%d") not in have: out.append(d.strftime("%Y%m%d"))
        d += timedelta(days=1)
    return out

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date"); ap.add_argument("--from", dest="from_date"); ap.add_argument("--to", dest="to_date")
    ap.add_argument("--weekly", action="store_true"); ap.add_argument("--daily", action="store_true")
    ap.add_argument("--out-dir", default="data/verification")
    a = ap.parse_args()
    if a.date: a.from_date = a.to_date = a.date
    if not (a.from_date and a.to_date): ap.error("--date か --from/--to を指定してください")
    records = collect(a.from_date, a.to_date)
    if a.daily:
        for td in sorted({r["date"] for r in records}):
            day = [r for r in records if r["date"] == td]
            p = ve.write_and_index(a.out_dir, f"daily_{td}.json", ve.build("daily", td, td, day))
            print(f"出力: {p}（{len(day)}R）")
    else:
        kind = "weekly" if a.weekly else ("daily" if a.from_date == a.to_date else "range")
        name = f"daily_{a.from_date}.json" if kind == "daily" else f"{kind}_{a.from_date}_{a.to_date}.json"
        data = ve.build(kind, a.from_date, a.to_date, records, missing(a.from_date, a.to_date, records))
        p = ve.write_and_index(a.out_dir, name, data)
        print(f"出力: {p}（{len(records)}R、集計外 {data['conditions']['missing_dates']}）")

if __name__ == "__main__":
    main()
