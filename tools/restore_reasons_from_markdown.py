#!/usr/bin/env python3
"""旧予想markdownから理由付き予想JSONを復元するツール。

markdown経由でJSON化された過去分は、パーサーの列ずれで reasons が
予測タイム文字列に化けている。本ツールは修正版パーサーで再パースし、
「個別評価詳細」セクションの全理由も取り込んで、会場ごとの
*_predictions.json 形式で出力する。

使い方:
  python tools/restore_reasons_from_markdown.py \
      --markdown-dir data/predictions_md --out-dir data/predictions_restored
"""
import argparse
import collections
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from src.core.verification.prediction_verifier import NkPredictionVerifier


def parse_detail_reasons(md):
    """「個別評価詳細」セクションから 馬番 -> 理由リスト を取る。"""
    out = {}
    current = None
    for line in md.splitlines():
        m = re.match(r"^###\s+\S+\s+[^:：]+[:：]\s*(\d+)番\s+", line)
        if m:
            current = int(m.group(1))
            out[current] = []
            continue
        if line.startswith("## "):
            current = None
        if current is not None and line.strip().startswith("*"):
            text = line.strip().lstrip("*").strip()
            if text:
                out[current].append(text)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--markdown-dir", required=True)
    ap.add_argument("--out-dir", required=True)
    args = ap.parse_args()

    verifier = NkPredictionVerifier.__new__(NkPredictionVerifier)
    grouped = collections.defaultdict(list)
    count = 0
    for f in sorted(glob.glob(os.path.join(args.markdown_dir, "**", "*_prediction.md"),
                              recursive=True)):
        m = re.search(r"(2026\d{4})-(.+?)(\d{2})R_prediction\.md$", os.path.basename(f))
        if not m:
            continue
        date, track, race_num = m.group(1), m.group(2), int(m.group(3))
        md = open(f, encoding="utf-8").read()
        parsed = verifier.parse_prediction_markdown(md)
        detail = parse_detail_reasons(md)
        horses = []
        for p in parsed["predictions"]:
            num = int(p["horse_num"])
            reasons = detail.get(num) or [r.strip() for r in
                                          str(p["reasons"]).split("/") if r.strip()]
            horses.append({**p, "reasons": reasons})
        grouped[(date, track)].append({
            "race_info": {"target_date": date, "race_track": track,
                          "race_num": str(race_num)},
            "predictions": horses,
            "recommended_bets": parsed.get("recommended_bets", {}),
        })
        count += 1

    for (date, track), races in sorted(grouped.items()):
        races.sort(key=lambda r: int(r["race_info"]["race_num"]))
        out_dir = os.path.join(args.out_dir, date)
        os.makedirs(out_dir, exist_ok=True)
        data = {"target_date": date, "track_name": track,
                "race_count": len(races), "logic_version": "legacy-restored",
                "predictions": races}
        with open(os.path.join(out_dir, f"{track}_predictions.json"), "w",
                  encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
    print(f"restored {count} races / {len(grouped)} track-days -> {args.out_dir}")


if __name__ == "__main__":
    main()
