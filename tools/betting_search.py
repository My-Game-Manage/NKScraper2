#!/usr/bin/env python3
"""会場別・買い方探索ツール。

予想JSON (data/predictions/) と結果JSON (data/results/) を照合し、
券種×フォーメーションの買い方ごとに会場別回収率を集計する。
最適マトリクス推奨の拡張版。設計は
keiba_review/betting_search_design_20261228.md 参照。

使い方:
  python tools/betting_search.py \
      --predictions data/predictions --results data/results \
      [--from 20261201] [--to 20261231] [--min-races 30] \
      [--top 5] [--out report.md] [--csv report.csv]
"""
import argparse
import collections
import csv
import glob
import itertools
import json
import os
import re

TICKET_SIZE = {"単勝": 1, "複勝": 1, "枠連": 2, "馬連": 2, "ワイド": 2,
               "馬単": 2, "3連複": 3, "3連単": 3}
ORDERED = {"馬単", "3連単"}


def payout_amount(text):
    return int(re.sub(r"[^0-9]", "", str(text)) or 0)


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


def winning_combos(payouts, ticket):
    """券種の的中組み合わせ -> 払戻金額 の辞書を返す。"""
    p = payouts.get(ticket, {})
    nums = [int(n) for n in p.get("results", []) if str(n).isdigit()]
    pays = p.get("payouts", [])
    size = TICKET_SIZE[ticket]
    out = {}
    for i in range(0, len(nums) - size + 1, size):
        combo = tuple(nums[i:i + size])
        key = combo if ticket in ORDERED else frozenset(combo)
        idx = i // size
        if idx < len(pays):
            out[key] = out.get(key, 0) + payout_amount(pays[idx])
    return out


def bet_definitions(ranked, marks):
    """買い方の定義。ranked: 指数順の馬番リスト、marks: 印->馬番リスト。
    戻り値: {ラベル: (券種, [買い目組み合わせ])}"""
    if not ranked:
        return {}
    honmei = ranked[0]
    others = [h for h in ranked[1:] if h != honmei]
    star = marks.get("☆", [])
    delta = marks.get("△", [])
    axis_partners = [h for h in ranked[1:9]]  # ○▲☆△相当を最大8頭
    defs = {}

    def add(label, ticket, combos):
        combos = [tuple(c) for c in combos if len(set(c)) == len(c)]
        if combos:
            defs[label] = (ticket, combos)

    add("単勝◎", "単勝", [(honmei,)])
    if len(ranked) >= 2:
        add("単勝◎○", "単勝", [(ranked[0],), (ranked[1],)])
    add("複勝◎", "複勝", [(honmei,)])

    for ticket in ("ワイド", "馬連"):
        add(f"{ticket}◎軸流し", ticket,
            [(honmei, o) for o in axis_partners])
        for n in (3, 4, 5):
            if len(ranked) >= n:
                add(f"{ticket}上位{n}頭BOX", ticket,
                    itertools.combinations(ranked[:n], 2))

    add("馬単◎頭固定", "馬単", [(honmei, o) for o in axis_partners])
    add("馬単◎マルチ", "馬単",
        [(honmei, o) for o in axis_partners]
        + [(o, honmei) for o in axis_partners])
    if len(ranked) >= 3:
        add("馬単上位3頭BOX", "馬単",
            itertools.permutations(ranked[:3], 2))

    for n in (3, 4, 5, 6):
        if len(ranked) >= n:
            add(f"3連複上位{n}頭BOX", "3連複",
                itertools.combinations(ranked[:n], 3))
    if len(ranked) >= 4:
        second = ranked[1:3]
        third = ranked[1:9]
        add("3連複◎軸フォーメーション", "3連複",
            [(honmei, a, b) for a in second for b in third if a != b])

    if len(ranked) >= 3:
        second = ranked[1:6]
        third = ranked[1:9]
        add("3連単◎頭固定", "3連単",
            [(honmei, a, b) for a in second for b in third if a != b])
        add("3連単◎1着マルチ", "3連単",
            [(honmei, a, b) for a in second for b in third if a != b]
            + [(a, honmei, b) for a in second for b in third if a != b]
            + [(a, b, honmei) for a in second for b in third if a != b])
        add("3連単◎2着付け", "3連単",
            [(a, honmei, b) for a in second for b in third if a != b])
    if len(ranked) >= 4:
        add("3連単上位4頭BOX", "3連単",
            itertools.permutations(ranked[:4], 3))
    return defs


class BetStats:
    def __init__(self):
        self.races = 0
        self.hits = 0
        self.invested = 0
        self.returned = 0
        self.max_payout = 0

    def add(self, combos, wins, ordered):
        self.races += 1
        self.invested += 100 * len(combos)
        race_return = 0
        for combo in combos:
            key = combo if ordered else frozenset(combo)
            pay = wins.get(key, 0)
            race_return += pay
            self.max_payout = max(self.max_payout, pay)
        if race_return:
            self.hits += 1
        self.returned += race_return

    @property
    def roi(self):
        return self.returned / self.invested * 100 if self.invested else 0.0

    @property
    def hit_rate(self):
        return self.hits / self.races * 100 if self.races else 0.0

    @property
    def avg_payout(self):
        return self.returned / self.hits if self.hits else 0.0


def collect(predictions_dir, results, date_from, date_to):
    """会場 -> 買い方ラベル -> BetStats と、期間前半/後半の分割を返す。"""
    races = []
    for f in glob.glob(os.path.join(predictions_dir, "**", "*.json"),
                       recursive=True):
        try:
            with open(f, encoding="utf-8") as fh:
                d = json.load(fh)
        except Exception:
            continue
        for race in d.get("predictions", []):
            info = race.get("race_info", {})
            date = info.get("target_date") or d.get("target_date", "")
            venue = info.get("race_track") or d.get("track_name", "")
            try:
                num = int(info.get("race_num", 0))
            except (TypeError, ValueError):
                continue
            if date_from and date < date_from:
                continue
            if date_to and date > date_to:
                continue
            result = results.get((date, venue, num))
            if not result:
                continue
            horses = sorted(race.get("predictions", []),
                            key=lambda h: -h.get("score", 0))
            ranked = [int(h["horse_num"]) for h in horses
                      if str(h.get("horse_num", "")).isdigit()]
            marks = collections.defaultdict(list)
            for h in horses:
                if str(h.get("horse_num", "")).isdigit():
                    marks[h.get("mark")].append(int(h["horse_num"]))
            races.append((date, venue, ranked, marks,
                          result.get("payouts", {})))
    races.sort(key=lambda r: r[0])
    return races


def aggregate(races):
    by_venue = collections.defaultdict(
        lambda: collections.defaultdict(BetStats))
    for date, venue, ranked, marks, payouts in races:
        wins_cache = {}
        for label, (ticket, combos) in bet_definitions(ranked, marks).items():
            if ticket not in wins_cache:
                wins_cache[ticket] = winning_combos(payouts, ticket)
            for scope in (venue, "全体"):
                by_venue[scope][label].add(
                    combos, wins_cache[ticket], ticket in ORDERED)
    return by_venue


def report(by_venue, first_half, second_half, min_races, top):
    lines = ["# 会場別・買い方探索レポート", ""]
    venues = sorted(v for v in by_venue if v != "全体")
    for venue in ["全体"] + venues:
        stats = by_venue[venue]
        race_count = max((s.races for s in stats.values()), default=0)
        lines.append(f"## {venue}（{race_count}R）")
        lines.append("")
        ranked_labels = sorted(stats, key=lambda l: -stats[l].roi)
        shown = 0
        for label in ranked_labels:
            s = stats[label]
            if s.races < min_races:
                continue
            repro = ""
            f = first_half.get(venue, {}).get(label)
            b = second_half.get(venue, {}).get(label)
            if f and b and f.races >= 10 and b.races >= 10:
                repro = f" 前半{f.roi:.1f}%/後半{b.roi:.1f}%"
            lines.append(
                f"- {label}: 回収率{s.roi:.1f}% 的中率{s.hit_rate:.1f}% "
                f"（{s.races}R 投資{s.invested:,}円 回収{s.returned:,}円 "
                f"平均払戻{s.avg_payout:,.0f}円 最大{s.max_payout:,}円）{repro}")
            shown += 1
            if shown >= top:
                break
        if not shown:
            lines.append(f"- {min_races}R以上の買い方なし（参考扱い）")
        lines.append("")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--predictions", default="data/predictions")
    ap.add_argument("--results", default="data/results")
    ap.add_argument("--from", dest="date_from", default="")
    ap.add_argument("--to", dest="date_to", default="")
    ap.add_argument("--min-races", type=int, default=30)
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--out", default="")
    ap.add_argument("--csv", default="")
    ap.add_argument("--article", action="store_true",
                    help="記事用: 会場別TOP5と歪み除外後TOP3")
    args = ap.parse_args()

    results = load_results(args.results)
    races = collect(args.predictions, results, args.date_from, args.date_to)
    if not races:
        print("照合できるレースがありません")
        return
    mid = len(races) // 2
    by_venue = aggregate(races)
    first_half = aggregate(races[:mid])
    second_half = aggregate(races[mid:])

    if args.article:
        text = article_report(by_venue, first_half, second_half,
                              args.min_races)
    else:
        text = report(by_venue, first_half, second_half,
                      args.min_races, args.top)
    print(text)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text)
    if args.csv:
        with open(args.csv, "w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["venue", "bet", "races", "hit_rate", "roi",
                        "invested", "returned", "avg_payout", "max_payout"])
            for venue in sorted(by_venue):
                for label, s in sorted(by_venue[venue].items()):
                    w.writerow([venue, label, s.races,
                                f"{s.hit_rate:.1f}", f"{s.roi:.1f}",
                                s.invested, s.returned,
                                f"{s.avg_payout:.0f}", s.max_payout])




def is_distorted(stats, first, second):
    """歪み判定: 低的中率 / 最大払戻の寄与率 / 前後半の再現性。"""
    if stats.hit_rate < 10.0:
        return True
    if stats.returned and stats.max_payout / stats.returned > 0.30:
        return True
    for half in (first, second):
        if half and half.races >= 10 and half.roi < 50.0:
            return True
    return False


def article_report(by_venue, first_half, second_half, min_races):
    lines = ["# 会場別・買い方検証", ""]
    venues = sorted(v for v in by_venue if v != "全体")
    for venue in ["全体"] + venues:
        stats = by_venue[venue]
        race_count = max((s.races for s in stats.values()), default=0)
        if race_count < min_races:
            continue
        lines.append(f"## {venue}（{race_count}R）")
        lines.append("")
        lines.append("### 回収率TOP5")
        ranked = sorted((l for l in stats if stats[l].races >= min_races),
                        key=lambda l: -stats[l].roi)
        for label in ranked[:5]:
            s = stats[label]
            lines.append(f"- {label}: 回収率{s.roi:.1f}% "
                         f"的中率{s.hit_rate:.1f}%（{s.races}R）")
        lines.append("")
        lines.append("### 歪み除外後TOP3")
        clean = [l for l in ranked
                 if not is_distorted(
                     stats[l],
                     first_half.get(venue, {}).get(l),
                     second_half.get(venue, {}).get(l))]
        if clean:
            for label in clean[:3]:
                s = stats[label]
                lines.append(f"- {label}: 回収率{s.roi:.1f}% "
                             f"的中率{s.hit_rate:.1f}%（{s.races}R）")
        else:
            lines.append("- 該当なし")
        lines.append("")
    return "\n".join(lines)

if __name__ == "__main__":
    main()
