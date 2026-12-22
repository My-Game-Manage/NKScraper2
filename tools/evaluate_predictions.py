#!/usr/bin/env python3
"""固定指標で予想ロジックを評価するツール。

予想JSON (data/predictions/) と結果JSON (data/results/) を照合し、
ロジックバージョン単位で以下の固定指標を集計する。
買い目や見せ方の変更に影響されないよう、評価用の買い目は固定ルール。

固定指標:
  - ◎勝率 / ◎複勝率
  - 1番人気との一致率 (1番人気が◎の割合)
  - 取りこぼし率 (1番人気で3着以内なのに△以下)
  - 固定買い目ROI: ◎単勝 / ◎複勝 / ワイド◎-○▲☆ / 馬連◎-○▲☆ / 3連複◎○▲
    (各100円。☆は最上位の1頭)

使い方:
  python tools/evaluate_predictions.py \
      --predictions data/predictions --results data/results \
      [--from 20261201] [--to 20261231] [--by-venue] [--out report.md]
"""
import argparse
import collections
import glob
import json
import os
import re
import sys


def load_results(results_dir):
    out = {}
    for f in glob.glob(os.path.join(results_dir, "**", "*.json"), recursive=True):
        try:
            with open(f, encoding="utf-8") as fh:
                d = json.load(fh)
            out[(d["target_date"], d["race_track"], int(d["race_num"]))] = d
        except Exception:
            continue
    return out


def payout_amount(text):
    return int(re.sub(r"[^0-9]", "", str(text)) or 0)


def fixed_bets(marks, payouts):
    """固定買い目の (投資, 回収) を券種ごとに返す。marks: 印->馬番リスト"""
    res = {}
    honmei = marks.get("◎", [None])[0]
    if honmei is None:
        return res
    others = [marks[m][0] for m in ("○", "▲", "☆") if marks.get(m)]

    def single(ticket, horse):
        p = payouts.get(ticket, {})
        inv, ret = 100, 0
        for num, pay in zip(p.get("results", []), p.get("payouts", [])):
            if int(num) == horse:
                ret += payout_amount(pay)
        return inv, ret

    res["◎単勝"] = single("単勝", honmei)
    res["◎複勝"] = single("複勝", honmei)

    for ticket, label in (("ワイド", "ワイド◎-○▲☆"), ("馬連", "馬連◎-○▲☆")):
        p = payouts.get(ticket, {})
        pairs = []
        nums = p.get("results", [])
        for i in range(0, len(nums) - 1, 2):
            pairs.append((frozenset((int(nums[i]), int(nums[i + 1]))),
                          payout_amount(p["payouts"][i // 2])))
        inv = 100 * len(others)
        ret = sum(pay for pair, pay in pairs
                  if any(pair == frozenset((honmei, o)) for o in others))
        res[label] = (inv, ret)

    trio = [marks[m][0] for m in ("◎", "○", "▲") if marks.get(m)]
    if len(trio) == 3:
        p = payouts.get("3連複", {})
        inv, ret = 100, 0
        nums = [int(n) for n in p.get("results", [])]
        if set(nums) == set(trio) and p.get("payouts"):
            ret = payout_amount(p["payouts"][0])
        res["3連複◎○▲"] = (inv, ret)
    return res


class Stats:
    def __init__(self):
        self.races = 0
        self.honmei_win = 0
        self.honmei_place = 0
        self.fav_total = 0
        self.fav_honmei = 0
        self.fav_place = 0
        self.fav_missed = 0
        self.bets = collections.defaultdict(lambda: [0, 0])

    def add(self, horses, result):
        self.races += 1
        res = {int(x["horse_num"]): x for x in result["results"]
               if str(x.get("horse_num", "")).isdigit()}
        marks = collections.defaultdict(list)
        for h in sorted(horses, key=lambda h: -h.get("score", 0)):
            marks[h.get("mark")].append(int(h["horse_num"]))
        honmei = marks.get("◎", [None])[0]
        if honmei in res and str(res[honmei].get("rank", "")).isdigit():
            rank = int(res[honmei]["rank"])
            self.honmei_win += rank == 1
            self.honmei_place += rank <= 3
        for h in horses:
            x = res.get(int(h["horse_num"]))
            if not x or str(x.get("popularity")) != "1":
                continue
            self.fav_total += 1
            self.fav_honmei += h.get("mark") == "◎"
            if str(x.get("rank", "")).isdigit() and int(x["rank"]) <= 3:
                self.fav_place += 1
                self.fav_missed += h.get("mark") in ("△", "−", "✕")
        for label, (inv, ret) in fixed_bets(marks, result.get("payouts", {})).items():
            self.bets[label][0] += inv
            self.bets[label][1] += ret

    def report(self, title):
        def pct(a, b):
            return f"{a / b * 100:.1f}%" if b else "-"
        lines = [f"### {title}（{self.races}R）", "",
                 f"- ◎勝率 {pct(self.honmei_win, self.races)} / "
                 f"◎複勝率 {pct(self.honmei_place, self.races)}",
                 f"- 1番人気との一致率 {pct(self.fav_honmei, self.fav_total)}"
                 f"（{self.fav_honmei}/{self.fav_total}）",
                 f"- 取りこぼし率 {pct(self.fav_missed, self.fav_place)}"
                 f"（1人気3着以内 {self.fav_place}頭中 {self.fav_missed}頭が△以下）",
                 "- 固定買い目ROI:"]
        for label in ("◎単勝", "◎複勝", "ワイド◎-○▲☆", "馬連◎-○▲☆", "3連複◎○▲"):
            inv, ret = self.bets.get(label, [0, 0])
            lines.append(f"  - {label}: {pct(ret, inv)}（投資{inv:,}円 回収{ret:,}円）")
        return lines


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--predictions", default="data/predictions")
    ap.add_argument("--results", default="data/results")
    ap.add_argument("--from", dest="date_from", default="")
    ap.add_argument("--to", dest="date_to", default="99999999")
    ap.add_argument("--by-venue", action="store_true")
    ap.add_argument("--exchange-only", action="store_true",
                    help="交流・重賞 (is_exchange/is_graded) のレースだけ集計")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    results = load_results(args.results)
    by_version = collections.defaultdict(Stats)
    by_venue = collections.defaultdict(Stats)
    overall = Stats()
    files = [f for f in glob.glob(os.path.join(args.predictions, "**", "*_predictions.json"),
                                  recursive=True) if "#U" not in f]
    for f in sorted(files):
        with open(f, encoding="utf-8") as fh:
            d = json.load(fh)
        date = d.get("target_date", "")
        if not (args.date_from <= date <= args.date_to):
            continue
        version = d.get("logic_version", "legacy")
        snap = d.get("protocol_snapshot") or {}
        if snap.get("config_hash"):
            version = f"{version}+proto:{snap['config_hash']}"
        for p in d.get("predictions", []):
            rn = int(p["race_info"]["race_num"])
            result = results.get((date, d["track_name"], rn))
            if not result:
                continue
            if args.exchange_only:
                feats = [h.get("features") or {} for h in p.get("predictions", [])]
                # 旧JSONではJpn1〜3がis_gradedに入っていないため、
                # レース名・クラス・グレードからも判定して対象を揃える。
                import unicodedata
                info = p.get("race_info") or {}
                text = " ".join(str(info.get(k, "")) for k in
                                ("race_name", "race_class", "race_grade"))
                norm = unicodedata.normalize("NFKC", text).upper()
                for roman, digit in (("Ⅰ", "1"), ("Ⅱ", "2"), ("Ⅲ", "3"),
                                     ("III", "3"), ("II", "2")):
                    norm = norm.replace(roman, digit)
                is_target = ("交流" in text or "重賞" in text
                             or re.search(r"(JPN|G|S)[123](?!\d)", norm))
                if not (is_target or any(f.get("is_exchange") or f.get("is_graded")
                                         for f in feats)):
                    continue
            for stats in (overall, by_version[version], by_venue[d["track_name"]]):
                stats.add(p["predictions"], result)

    lines = ["# 固定指標レポート", ""]
    lines += overall.report("全体")
    for version in sorted(by_version):
        lines += [""] + by_version[version].report(f"ロジック {version}")
    if args.by_venue:
        for venue in sorted(by_venue):
            if by_venue[venue].races >= 20:
                lines += [""] + by_venue[venue].report(venue)
    text = "\n".join(lines) + "\n"
    print(text)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text)


if __name__ == "__main__":
    sys.exit(main())
