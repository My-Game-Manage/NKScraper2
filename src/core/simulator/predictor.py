"""
src/core/simulator/predictor.py
印打ち・最適買い目選出・Note投稿用Markdownレポート生成モジュール
"""

import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from .evaluator import RaceEvaluator
from .monte_carlo import MonteCarloRaceSimulator

try:
    from src.core.pace_analyzer import NkPaceSimulator, format_pace_simulation_markdown
except ImportError:
    try:
        from .pace_analyzer import NkPaceSimulator, format_pace_simulation_markdown
    except ImportError:
        NkPaceSimulator = None
        format_pace_simulation_markdown = None

logger = logging.getLogger(__name__)


class RacePredictor:
    """レース評価結果から勝負度判定・印打ち・買い目生成・Note原稿Markdown作成を行うクラス"""

    def __init__(self, evaluator: RaceEvaluator):
        self.evaluator = evaluator

    def predict_race(
        self,
        race_json: Dict[str, Any],
        horse_master_dict: Dict[str, Dict[str, Any]],
        mc_trials: int = 0,
    ) -> Dict[str, Any]:
        evaluated = self.evaluator.evaluate_race(race_json, horse_master_dict)
        if not evaluated:
            return {}

        top_score = evaluated[0]["score"] if evaluated else 60.0
        second_score = evaluated[1]["score"] if len(evaluated) >= 2 else (top_score - 5.0)
        fifth_score = evaluated[4]["score"] if len(evaluated) >= 5 else (top_score - 10.0)

        score_gap_5 = top_score - fifth_score
        score_gap_2 = top_score - second_score

        if score_gap_5 >= 10.0:
            chaos_type = "堅調レース (1強・上位抗争)"
            chaos_stars = "★☆☆☆☆ (低)"
            max_delta = 2
        elif score_gap_5 >= 5.0:
            chaos_type = "標準レース (平穏〜中波乱)"
            chaos_stars = "★★★☆☆ (中)"
            max_delta = 3
        else:
            chaos_type = "大混戦レース (波乱警戒・ヒモ荒れ)"
            chaos_stars = "★★★★★ (高)"
            max_delta = 4

        if top_score >= 75.0 and score_gap_2 >= 4.0:
            axis_confidence = "【Sランク】鉄板軸 (圧倒的一強)"
        elif top_score >= 65.0 or score_gap_2 >= 2.5:
            axis_confidence = "【Aランク】有力軸 (上位堅実)"
        elif top_score >= 55.0 and score_gap_2 >= 1.0:
            axis_confidence = "【Bランク】標準軸 (展開次第)"
        else:
            axis_confidence = "【Cランク】混戦軸 (軸崩れ警戒)"

        if score_gap_5 >= 10.0:
            bet_style = "【本線勝負】少点数・馬連/馬単絞り買い推奨"
            short_summary = "上位人気の実力馬が拮抗しており堅実な展開が予想されます。本線を中心に少点数で手堅く狙うのが有効です。"
        elif score_gap_5 >= 5.0:
            bet_style = "【バランス重視】馬連・ワイド軸流し（紐穴警戒）"
            short_summary = "標準的な混戦模様です。軸馬からの相手選びで穴馬の飛び込みにも配慮した資金配分が推奨されます。"
        else:
            bet_style = "【高配当狙い】手広く3連複/3連単フォーメーション軸流し"
            short_summary = "全頭のスコア差が小さく非常に難解な大混戦模様。特定展開・バイアスによる紐荒れ・高配当跳ねに警戒が必要です。"

        delta_count = 0
        predictions = []

        for idx, h in enumerate(evaluated):
            score_diff = top_score - h["score"]
            reasons = " ".join(h.get("reasons", []))
            jockey = str(h.get("jockey", ""))

            if idx == 0:
                mark = "◎"
            elif idx == 1:
                mark = "○"
            elif idx == 2:
                mark = "▲"
            elif 3 <= idx <= 5 and (
                "バイアス" in reasons
                or "好調" in reasons
                or h["score"] >= 40.0
                or any(yj in jockey for yj in ["☆", "△", "▲", "◇", "★"])
            ):
                mark = "☆"
            else:
                if (
                    score_diff >= 20.0
                    or h["score"] < 20.0
                    or (
                        "前走10着以下大敗" in reasons
                        and "バイアス" not in reasons
                        and "好調" not in reasons
                    )
                ):
                    mark = "✕"
                elif delta_count < max_delta and score_diff <= 15.0:
                    mark = "△"
                    delta_count += 1
                else:
                    mark = "−"

            h["mark"] = mark
            predictions.append(h)

        honmei = predictions[0] if len(predictions) > 0 else None
        taikou = predictions[1] if len(predictions) > 1 else None
        tanana = predictions[2] if len(predictions) > 2 else None

        himo_candidates = [
            h for h in predictions[1:] if h.get("mark") in ["○", "▲", "☆", "△"]
        ]
        himo_list = himo_candidates[:5]

        bets = {}
        if honmei:
            h_num = honmei["horse_num"]
            h_name = honmei["horse_name"]
            bets["単勝"] = f"【単勝】 {h_num} ({h_name}) 1点"

            if himo_list:
                himo_nums = ", ".join([h["horse_num"] for h in himo_list])
                bets["馬連"] = f"【馬連軸流し】 {h_num} − {himo_nums} (計 {len(himo_list)} 点)"
                bets["ワイド"] = f"【ワイド軸流し】 {h_num} − {himo_nums} (計 {len(himo_list)} 点)"

            if taikou and tanana:
                t_num = taikou["horse_num"]
                a_num = tanana["horse_num"]
                other_himos = (
                    ", ".join([h["horse_num"] for h in predictions[3:6]])
                    if len(predictions) >= 6
                    else (
                        ", ".join([h["horse_num"] for h in predictions[3:]])
                        if len(predictions) > 3
                        else ""
                    )
                )

                if other_himos:
                    bets["3連複フォーメーション"] = f"【3連複フォーメーション】 1頭目: {h_num} / 2頭目: {t_num},{a_num} / 3頭目: {t_num},{a_num},{other_himos}"
                else:
                    bets["3連複フォーメーション"] = f"【3連複フォーメーション】 1頭目: {h_num} / 2頭目: {t_num} / 3頭目: {a_num}"

        mc_result = {}
        if mc_trials > 0:
            mc_sim = MonteCarloRaceSimulator(num_simulations=mc_trials)
            mc_result = mc_sim.simulate(race_json, predictions)

        pace_result = {}
        if NkPaceSimulator is not None:
            try:
                dist_str = str(race_json.get("race_distance", "1400"))
                dist_match = re.search(r"\d+", dist_str)
                dist_m = int(dist_match.group()) if dist_match else 1400
                race_track = str(race_json.get("race_track", ""))
                pace_sim = NkPaceSimulator(venue_name=race_track, distance_m=dist_m)
                pace_result = pace_sim.simulate(predictions, race_json, horse_master_dict)
            except Exception as e:
                logger.error(f"Pace simulation error: {e}")

        return {
            "race_info": race_json,
            "predictions": predictions,
            "recommended_bets": bets,
            "mc_result": mc_result,
            "pace_result": pace_result,
            "race_diagnosis": {
                "chaos_type": chaos_type,
                "chaos_stars": chaos_stars,
                "score_gap_5": round(score_gap_5, 1),
                "axis_confidence": axis_confidence,
                "bet_style": bet_style,
                "short_summary": short_summary,
            },
        }

    def generate_note_markdown(self, prediction_result: Dict[str, Any]) -> str:
        race_info = prediction_result.get("race_info", {})
        preds = prediction_result.get("predictions", [])
        bets = prediction_result.get("recommended_bets", {})
        diag = prediction_result.get("race_diagnosis", {})

        track = race_info.get("race_track", "")
        race_num = race_info.get("race_num", "")
        race_name = race_info.get("race_name", "")
        target_date = race_info.get("target_date", "")

        race_grade = race_info.get("race_grade", "")
        race_class = race_info.get("race_class", "")
        race_type = race_info.get("race_type", "")
        race_distance = race_info.get("race_distance", "")
        race_course = race_info.get("race_course", "")
        weather = race_info.get("weather", "晴")
        condition = race_info.get("condition", "良")

        cond_parts = [p for p in [race_class, race_grade] if p]
        cond_str = " / ".join(cond_parts) if cond_parts else "一般"

        course_str = f"{race_type}{race_distance}".strip()
        if race_course:
            course_str += f" ({race_course})"
        if not course_str:
            course_str = "情報なし"

        lines = [
            f"# 【出走全頭能力評価・徹底予想】{target_date} {track}{race_num}R {race_name}",
            "",
            "## 📊 AIレース診断・勝負度サマリー",
            f"*   **レース混戦度・波乱度**  :  **【{diag.get('chaos_type', '標準')}】 {diag.get('chaos_stars', '')}**  (上位〜5位スコア差: `{diag.get('score_gap_5', 0)}pt`)",
            f"*   **軸馬信頼度 (◎)**  :  **{diag.get('axis_confidence', '標準軸')}**",
            f"*   **推奨馬券スタイル**  :  **{diag.get('bet_style', 'バランス重視')}**",
            f"*   **AIレース分析見解**  : {diag.get('short_summary', '')}",
            "",
            "## 📌 レース概要・条件 ＆ 馬場・コースバイアス",
            f"*   **開催日・レース**  : {target_date} 【{track}】 第{race_num}R",
            f"*   **レース名・条件**  :  **{race_name}**  （条件: {cond_str}）",
            f"*   **コース・距離**  :  **{course_str}**",
            f"*   **天候・馬場状態**  :  **天候: {weather} / 馬場状態: {condition}**",
            "",
            "## 🎯 出走全頭・総合評価スコア一覧 (100点満点採点 / 馬能力最重視版)",
            "",
            "| 印 | 馬番 | 枠 | 馬名 | 騎手 | 総合スコア | 予測タイム (基準差) | タイム指数 | 主な評価根拠 |",
            "| :---: | :---: | :---: | :--- | :--- | :---: | :---: | :---: | :--- |",
        ]

        for p in preds:
            reasons_str = " / ".join(p.get("reasons", [])[:2]) if p.get("reasons") else "基本能力評価"
            score_str = f"{p['score']:.1f}点"
            idx_val = p.get("max_time_index")
            idx_str = f"{idx_val:.1f}" if idx_val is not None else "-"
            p_time = p.get("predicted_time", "-")
            t_diff = p.get("time_diff")
            diff_str = f"{t_diff:+.2f}s" if t_diff is not None else "-"
            time_pred_str = f"{p_time} ({diff_str})" if p_time != "-" else "-"
            lines.append(
                f"| **{p['mark']}** | {p['horse_num']} | {p['bracket_num']} | **{p['horse_name']}** | {p['jockey']} | `{score_str}` | `{time_pred_str}` | `{idx_str}` | {reasons_str} |"
            )

        pace_res = prediction_result.get("pace_result", {})
        if pace_res and format_pace_simulation_markdown:
            pace_md = format_pace_simulation_markdown(pace_res)
            if pace_md:
                lines.extend(["", pace_md])

        mc_res = prediction_result.get("mc_result", {})
        if mc_res and mc_res.get("summary"):
            mc_sim = MonteCarloRaceSimulator()
            mc_md = mc_sim.format_mc_simulation_markdown(mc_res)
            if mc_md:
                lines.extend(["", mc_md])

        lines.extend(["", "## 💡 上位・注目馬の個別評価詳細解説", ""])

        for p in preds:
            if p["mark"] in ["◎", "○", "▲", "☆", "△"]:
                mark_label = (
                    "本命"
                    if p["mark"] == "◎"
                    else (
                        "対抗"
                        if p["mark"] == "○"
                        else (
                            "単穴"
                            if p["mark"] == "▲"
                            else "特注穴馬" if p["mark"] == "☆" else "連下"
                        )
                    )
                )
                lines.append(
                    f"### {p['mark']} {mark_label}：{p['horse_num']}番 {p['horse_name']} (総合スコア: {p['score']}点)"
                )
                for r in p.get("reasons", []):
                    lines.append(f"*  {r}")
                lines.append("")

        lines.extend(["## 🎫 推奨買い目・資金配分アドバイス", ""])
        for b_type, b_desc in bets.items():
            lines.append(f"*  {b_desc}")

        lines.extend([
            "",
            "---",
            "*※本予想は馬自身の競走実績・タイム差・複勝率等の絶対能力評価を最重視した100点満点スコアリングロジックに基づき自動生成されています。*",
        ])

        return "\n".join(lines)
