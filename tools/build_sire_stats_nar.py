#!/usr/bin/env python3
"""公式地方月次CSV変換データ (data/results_nar) から種牡馬統計を作る。

既存 tools/build_sire_stats.py は予想JSON経由で、距離帯が記録されなかった
(race_type に距離が入っていないため)。こちらは結果JSONの sire / race_distance /
condition を直接集計するので、2020年からの全期間が使え、距離帯も入る。
出力形式は既存と同じ data/sire_stats.json (evaluator.sire_features が読む)。

使い方:
  python tools/build_sire_stats_nar.py
  python tools/build_sire_stats_nar.py --until 20261130   # リーケージ防止
  python tools/build_sire_stats_nar.py --damsire          # 母父版も出す
"""
import argparse
import collections
import json
import re
from pathlib import Path


def band_of(dist):
    if dist is None:
        return None
    return "short" if dist <= 1400 else ("mile" if dist <= 1800 else "long")


def build(results_dir, until, key):
    stats = collections.defaultdict(lambda: collections.Counter())
    races = 0
    for f in Path(results_dir).rglob("*.json"):
        try:
            r = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if until and str(r.get("target_date", "")) > until:
            continue
        surface = "turf" if "芝" in str(r.get("race_type", "")) else "dirt"
        m = re.search(r"(\d{3,4})", str(r.get("race_distance", "")))
        band = band_of(int(m.group(1)) if m else None)
        wet = any(k in str(r.get("condition", "")) for k in ("稍", "重", "不"))
        races += 1
        for h in r.get("results", []):
            name = (h.get(key) or "").strip()
            if not name or not str(h.get("rank", "")).isdigit():
                continue
            rank = int(h["rank"])
            c = stats[name]
            c["n"] += 1
            c["top3"] += rank <= 3
            c[f"{surface}_n"] += 1
            c[f"{surface}_top3"] += rank <= 3
            if band:
                c[f"{band}_n"] += 1
                c[f"{band}_top3"] += rank <= 3
            if wet:
                c["wet_n"] += 1
                c["wet_top3"] += rank <= 3
    return {name: dict(c) for name, c in stats.items()}, races


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results-dir", default="data/results_nar")
    ap.add_argument("--out", default="data/sire_stats.json")
    ap.add_argument("--until", default=None, help="YYYYMMDD 以前の結果だけで集計")
    ap.add_argument("--damsire", action="store_true", help="母父版 data/damsire_stats.json も出す")
    args = ap.parse_args()

    out, races = build(args.results_dir, args.until, "sire")
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    big = sum(1 for c in out.values() if c["n"] >= 50)
    print(f"{races}R から種牡馬 {len(out)}種 (50走以上 {big}種) -> {args.out}")

    if args.damsire:
        dout, _ = build(args.results_dir, args.until, "damsire")
        dpath = "data/damsire_stats.json"
        Path(dpath).write_text(json.dumps(dout, ensure_ascii=False, indent=1), encoding="utf-8")
        dbig = sum(1 for c in dout.values() if c["n"] >= 50)
        print(f"母父 {len(dout)}種 (50走以上 {dbig}種) -> {dpath}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
