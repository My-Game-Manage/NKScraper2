#!/usr/bin/env python3
"""種牡馬の産駒成績を手元データから集計する (2026-12-20)

予想JSON (pedigree.sire 記録済み) と結果JSONを照合し、父ごとの
芝・ダート別 / 距離帯別 / 道悪の3着以内率を data/sire_stats.json に出す。

使い方:
  python tools/build_sire_stats.py
  python tools/build_sire_stats.py --until 20261130   # 指定日以前の結果だけで集計 (リーケージ防止)

evaluator はこのファイルがあれば features に記録だけ追加する。
再予想で過去を評価する時は --until で学習期間に合わせること。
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pred-dir", default="data/predictions")
    ap.add_argument("--results-dir", default="data/results")
    ap.add_argument("--out", default="data/sire_stats.json")
    ap.add_argument("--until", default=None, help="YYYYMMDD 以前の結果だけで集計")
    args = ap.parse_args()

    # 結果インデックス: race_id -> {horse_id: rank}, レース条件
    results = {}
    for f in Path(args.results_dir).rglob("*.json"):
        try:
            r = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if args.until and str(r.get("target_date", "")) > args.until:
            continue
        ranks = {}
        for h in r.get("results", []):
            if str(h.get("rank", "")).isdigit():
                ranks[h.get("horse_id")] = int(h["rank"])
        if ranks:
            results[r.get("race_id")] = ranks

    stats = collections.defaultdict(lambda: collections.Counter())
    for f in Path(args.pred_dir).rglob("*.json"):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        for race in d.get("predictions", []):
            info = race.get("race_info", {})
            ranks = results.get(info.get("race_id"))
            if not ranks:
                continue
            rtype = str(info.get("race_type", ""))
            surface = "turf" if "芝" in rtype else "dirt"
            m = re.search(r"(\d{3,4})", rtype)
            band = band_of(int(m.group(1)) if m else None)
            wet = any(k in str(info.get("condition", "")) for k in ("稍", "重", "不"))
            for h in race.get("predictions", []):
                sire = (h.get("pedigree") or {}).get("sire")
                rank = ranks.get(h.get("horse_id"))
                if not sire or not rank:
                    continue
                c = stats[sire]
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

    out = {name: dict(c) for name, c in stats.items()}
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    big = sum(1 for c in out.values() if c["n"] >= 50)
    print(f"種牡馬 {len(out)}種 (50走以上 {big}種) -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
