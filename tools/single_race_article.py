#!/usr/bin/env python3
"""単レース予想記事生成ツール (2026-12-18)

予想JSONから1レース分を取り出し、指数をもとにモンテカルロ・シミュレーション
(Plackett-Luce: score + T*Gumbel で順位付け) を回して勝率・3着内率を出し、
note向け単レース記事markdownを生成する。

買い目は全レース記事のAプラン(ワイドBOX)と衝突しないよう券種名ベース。

使い方:
  python tools/single_race_article.py --pred data/predictions/20261220_中山_predictions.json --race 11
  python tools/single_race_article.py --pred ... --race 11 --out article.md --sims 10000
"""
import argparse
import json
import math
import random
import re
import sys
from pathlib import Path

TEMPERATURE = 2.8  # 指数差3.5点で勝率比約3.5倍になる目安


def _deviations(horses):
    scores = [h.get("score", 0) for h in horses]
    if not scores:
        return {}
    mean = sum(scores) / len(scores)
    sd = (sum((x - mean) ** 2 for x in scores) / len(scores)) ** 0.5
    return {id(h): (50.0 + 10.0 * (h.get("score", 0) - mean) / sd if sd > 0 else 50.0)
            for h in horses}

def simulate(horses, sims=10000, seed=42):
    rng = random.Random(seed)
    wins = {h["horse_num"]: 0 for h in horses}
    top3 = {h["horse_num"]: 0 for h in horses}
    for _ in range(sims):
        ranked = sorted(
            horses,
            key=lambda h: h["score"] + TEMPERATURE * (-math.log(-math.log(rng.random()))),
            reverse=True,
        )
        wins[ranked[0]["horse_num"]] += 1
        for h in ranked[:3]:
            top3[h["horse_num"]] += 1
    for h in horses:
        h["_win_rate"] = wins[h["horse_num"]] / sims * 100
        h["_top3_rate"] = top3[h["horse_num"]] / sims * 100
    return sorted(horses, key=lambda h: -h["_win_rate"])


def bar(pct, width=20):
    filled = int(round(pct / 100 * width))
    return "█" * filled + "░" * (width - filled)


BRACKET_PATTERNS = {1: "□", 2: "■", 3: "▣", 4: "▤", 5: "▥", 6: "▦", 7: "▧", 8: "▨"}


def formation_lines(pace, horses):
    """想定隊列を四角柄(枠)+馬番の縦隊列で描く。"""
    form = (pace.get("scenario_c") or {}).get("formation") or {}
    if not form:
        return []
    bracket = {str(h["horse_num"]): h.get("bracket_num", "") for h in horses}
    out = ["想定隊列（ミドル想定）", ""]
    for label, key in (("逃げ", "escape"), ("先行", "leading"), ("中団", "middle"), ("後方", "rear")):
        nums = re.findall(r"(\d+)", str(form.get(key, "")))
        if not nums:
            continue
        cells = []
        for n in nums:
            try:
                pat = BRACKET_PATTERNS.get(int(bracket.get(n, 0)), "□")
            except (ValueError, TypeError):
                pat = "□"
            cells.append(f"{pat}{n}")
        for i in range(0, len(cells), 4):
            prefix = label if i == 0 else "　　"
            out.append(f"{prefix}　" + " ".join(cells[i:i + 4]))
    out.append("")
    out.append("枠柄: 1枠□ 2枠■ 3枠▣ 4枠▤ 5枠▥ 6枠▦ 7枠▧ 8枠▨")
    return out


# 指数内訳カテゴリ (全レース予想 note_prediction_formatter と同じ分類・模様)
_INDEX_CATEGORIES = [
    ("タイム", "█", ["ベース能力", "最高スピード", "接戦好走歴", "タイム指数"]),
    ("適性", "▓", ["同コース", "回り適性", "回り超得意", "外枠優位", "内枠"]),
    ("展開", "▒", ["ペース想定", "前日", "小回り", "砂被り", "包まれ", "被せられ", "バイアス"]),
    ("騎手・厩舎", "◆", ["騎手", "厩舎"]),
    ("調子・実績", "░", ["近5走", "同クラス", "レイティング", "昇級", "少出走",
                          "前走大敗", "距離変更", "実績", "好走率", "安定", "掲示板"]),
]
_INDEX_ORDER = ["タイム", "適性", "展開", "調子・実績", "騎手・厩舎"]
INDEX_BAR_LEGEND = "指数内訳バー: █タイム偏差 ▓適性 ▒展開 ░調子・実績 ◆騎手・厩舎（1文字=1点）"


def _classify_reason(reason):
    if "好調厩舎" in reason or "好調騎手" in reason:
        return "騎手・厩舎"
    for category, _pattern, keywords in _INDEX_CATEGORIES:
        if any(k in reason for k in keywords):
            return category
    return "調子・実績"


def make_index_bar(h):
    """指数内訳を偏差積み上げバー1本で表現する (全レース予想と同じ)。"""
    totals = {cat: 0.0 for cat in _INDEX_ORDER}
    for r in h.get("reasons", []) or []:
        if "ベース能力" in r:
            m = re.search(r"指数:\s*([0-9.]+)", r) or re.search(r"([0-9.]+)点", r)
            if m:
                totals["タイム"] += float(m.group(1))
            continue
        m = re.search(r"([+-][0-9.]+)pt", r)
        if m:
            totals[_classify_reason(r)] += float(m.group(1))
    patterns = {cat: pat for cat, pat, _ in _INDEX_CATEGORIES}
    bar_chars = []
    for cat in _INDEX_ORDER:
        pts = totals[cat] - (50.0 if cat == "タイム" else 0.0)
        if pts > 0:
            bar_chars.append(patterns[cat] * max(1, int(round(pts))))
    return "｜" + "".join(bar_chars) + "｜"

def find_race(data, race_num):
    for r in data.get("predictions", []):
        info = r.get("race_info", {})
        num = str(info.get("race_num", "")).lstrip("0")
        if num == str(race_num).lstrip("0"):
            return r
    return None


def build_article(data, race, sims=10000):
    info = race.get("race_info", {})
    horses = [dict(h) for h in race.get("predictions", [])]
    if not horses:
        raise ValueError("予想データに馬がありません")
    ranked = simulate(horses, sims=sims)
    by_mark = {}
    for h in horses:
        by_mark.setdefault(h.get("mark", "−"), []).append(h)
    for v in by_mark.values():
        v.sort(key=lambda h: -h["score"])
    diag = race.get("race_diagnosis", {}) or {}
    pace = race.get("pace_result", {}) or {}
    date = str(data.get("target_date", ""))
    date_str = f"{date[:4]}年{int(date[4:6])}月{int(date[6:8])}日" if len(date) == 8 else date
    venue = data.get("track_name") or info.get("race_track", "")
    lines = []
    lines.append("### データ予想＆シミュレーション")
    lines.append("")
    cond = f"・{info.get('condition','')}" if info.get("condition") else ""
    distance = str(info.get("race_distance", "")).strip()
    if distance and not distance.endswith("m"):
        distance += "m"
    lines.append(f"{date_str} {venue}{info.get('race_num','')}R {info.get('race_name','')} "
                 f"{distance}{cond} {len(horses)}頭")
    lines.append("")
    sim_map = {h["horse_num"]: h for h in ranked}
    # ---- 無料部分: サマリー -> 印3頭の簡単な評価 -> 隊列予想 ----
    lines.append("全レース予想とは別に、このレースだけをデータで深掘りした個別記事です。")
    lines.append("")
    lines.append("## 📋 レースサマリー")
    lines.append("")
    if info.get("condition"):
        lines.append(f"* **馬場**：{info.get('condition','')}")
    if diag:
        lines.append(f"* **レース傾向**：{diag.get('chaos_type','')}（混戦度{diag.get('chaos_stars','')}）")
        lines.append(f"* **軸信頼度**：{diag.get('axis_confidence','')}")
        if diag.get("short_summary"):
            lines.append(f"* **概要**：{diag['short_summary'].split('[')[0].strip()}")
    if pace:
        probs = " / ".join(
            f"{pace[k].get('name','').split('（')[0]}{pace[k].get('probability','')}%"
            for k in ("scenario_a", "scenario_b", "scenario_c") if pace.get(k))
        if probs:
            lines.append(f"* **展開予想**：{probs}")
    lines.append("")
    lines.append("## 🎯 印上位3頭")
    lines.append("")
    for mark in ("◎", "○", "▲"):
        for h in by_mark.get(mark, []):
            sm = sim_map[h["horse_num"]]
            lines.append(f"* **{mark} {h['horse_num']} {h['horse_name']}**（指数{h['score']:.1f} / 偏差値{_deviations(horses)[id(h)]:.1f} / 勝率{sm['_win_rate']:.1f}%）")
            reasons = [r for r in h.get("reasons", []) if "ベース能力" not in r][:3]
            if reasons:
                lines.append("　" + "、".join(reasons) + "。")
    lines.append("")
    lines.append("☆以下全頭の評価・シミュレーション全頭分・推奨買い目は有料部分で公開しています。")
    lines.append("")
    if pace:
        lines.append("## 🏇 展開シナリオと隊列予想")
        lines.append("")
        for key in ("scenario_a", "scenario_b", "scenario_c"):
            sc = pace.get(key)
            if sc:
                lines.append(f"* **{sc.get('name','')}（{sc.get('probability','')}%）**：{sc.get('insight','')}")
        fl = formation_lines(pace, horses)
        if fl:
            lines.append("")
            lines.extend(fl)
        lines.append("")
    # ---- 有料部分: 印サマリー -> 全頭評価バー -> MC全頭 -> 買い目 -> 注意点 ----
    lines.append("🔑 **ここから先は有料エリアです。印・推奨買い目・根拠を掲載しています。**")
    lines.append("")
    lines.append("## 🎯 印サマリー")
    lines.append("")
    for mark in ("◎", "○", "▲", "☆"):
        for h in by_mark.get(mark, []):
            lines.append(f"* **{mark} {h['horse_num']} {h['horse_name']}**（指数{h['score']:.1f} / 偏差値{_deviations(horses)[id(h)]:.1f}）")
    deltas = by_mark.get("△", [])
    if deltas:
        lines.append("* **△ " + "・".join(str(h["horse_num"]) for h in deltas) + "**")
    lines.append("")
    lines.append("## 📈 全頭評価（指数バー）")
    lines.append("")
    lines.append(INDEX_BAR_LEGEND + "／偏差値はレース内平均50・標準偏差10")
    lines.append("")
    for h in sorted(horses, key=lambda x: -x["score"]):
        lines.append(f"* {h.get('mark','−')} **{h['horse_num']} {h['horse_name']}** 指数{h['score']:.1f} 偏差値{_deviations(horses)[id(h)]:.1f}")
        lines.append(f"　{make_index_bar(h)}")
        extra = []
        sf = h.get("style_features") or {}
        if sf.get("early_ratio") is not None:
            extra.append(f"序盤位置{sf['early_ratio']:.2f}")
        if sf.get("closing_3f") is not None:
            extra.append(f"上がり平均{sf['closing_3f']:.1f}秒")
        feat = h.get("features") or {}
        if feat.get("is_transfer_first"):
            extra.append("転厩初戦")
        if feat.get("closing_top3_rate_5") is not None:
            extra.append(f"上り3位内率{feat['closing_top3_rate_5']*100:.0f}%")
        if feat.get("age") is not None:
            sex = "牝" if feat.get("is_female") else ("セン" if feat.get("is_gelding") else "牡")
            extra.append(f"{sex}{feat['age']}歳")
        if extra:
            lines.append("　" + " / ".join(extra))
        reasons = [r for r in h.get("reasons", []) if "ベース能力" not in r]
        if reasons:
            lines.append("　" + "、".join(reasons) + "。")
    lines.append("")
    lines.append(f"## 📊 モンテカルロ・シミュレーション全頭（{sims:,}回）")
    lines.append("")
    for h in ranked:
        lines.append(f"* **{h['horse_num']} {h['horse_name']}**：勝率 **{h['_win_rate']:.1f}%** / 3着内率 **{h['_top3_rate']:.1f}%**")
        lines.append(f"勝率 ｜{bar(h['_win_rate'])}｜ {h['_win_rate']:.1f}%")
    lines.append("")
    lines.append("## 💰 推奨買い目")
    lines.append("")
    honmei = by_mark.get("◎", [ranked[0]])[0]
    partners = [h for m in ("○", "▲", "☆") for h in by_mark.get(m, [])][:3]
    if partners:
        pnums = "・".join(str(h["horse_num"]) for h in partners)
        lines.append(f"* **単勝**：{honmei['horse_num']}（1点）")
        lines.append(f"* **ワイド**：{honmei['horse_num']}−{pnums}（{len(partners)}点）")
        lines.append(f"* **馬連**：{honmei['horse_num']}−{pnums}（{len(partners)}点）")
    lines.append("")
    danger = []
    for h in sorted(horses, key=lambda x: -x["score"])[:6]:
        neg = [r for r in h.get("reasons", []) if "リスク" in r]
        if neg:
            danger.append(f"* {h['horse_num']}{h['horse_name']}：{'、'.join(neg)}")
    if danger:
        lines.append("## ⚠️ 懸念事項・注意点")
        lines.append("")
        lines.extend(danger)
        lines.append("")
    lines.append("全レースの予想はマガジンで公開しています。週次検証記事では全レースの実績を外れも含めて公開中です。")
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pred", required=True, help="予想JSONのパス")
    ap.add_argument("--race", required=True, help="レース番号")
    ap.add_argument("--out", default="", help="出力markdown (省略時は標準出力)")
    ap.add_argument("--sims", type=int, default=10000)
    args = ap.parse_args()
    data = json.loads(Path(args.pred).read_text(encoding="utf-8"))
    race = find_race(data, args.race)
    if race is None:
        print(f"レース {args.race}R が見つかりません", file=sys.stderr)
        return 1
    article = build_article(data, race, sims=args.sims)
    if args.out:
        Path(args.out).write_text(article, encoding="utf-8")
        print(f"出力: {args.out}")
    else:
        print(article)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
