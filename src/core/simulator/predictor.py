"""
src/core/simulator/predictor.py
印打ち・最適買い目選出・Note投稿用Markdownレポート生成モジュール (指数差動的パターン＆マトリクス連動・馬単・3連単対応・買い目スリム化版)
"""

import logging
import re
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

try:
    from .evaluator import RaceEvaluator
except ImportError:
    try:
        from src.core.simulator.evaluator import RaceEvaluator
    except ImportError:
        from evaluator import RaceEvaluator

try:
    from .monte_carlo import MonteCarloRaceSimulator
except ImportError:
    try:
        from src.core.simulator.monte_carlo import MonteCarloRaceSimulator
    except ImportError:
        from monte_carlo import MonteCarloRaceSimulator

try:
    from src.verification.core.pace_analyzer import NkPaceSimulator, format_pace_simulation_markdown
except ImportError:
    try:
        from .pace_analyzer import NkPaceSimulator, format_pace_simulation_markdown
    except ImportError:
        try:
            from pace_analyzer import NkPaceSimulator, format_pace_simulation_markdown
        except ImportError:
            NkPaceSimulator = None
            format_pace_simulation_markdown = None

logger = logging.getLogger(__name__)


class RacePredictor:
    """レース評価結果から勝負度判定・最適券種マトリクス自動連動買い目パターン生成・Note原稿Markdown作成を行うクラス"""

    def __init__(self, evaluator: RaceEvaluator, matrix_json_path: Optional[str] = "data/venue_ticket_matrix.json"):
        self.evaluator = evaluator
        self.matrix_data = self._load_matrix_data(matrix_json_path)


    def _get_strategy_category(self, st_name: str) -> str:
        """戦略名から基準となる券種カテゴリ(単勝/馬単/馬連/ワイド/3連複/3連単)を抽出"""
        if "単勝" in st_name:
            return "単勝"
        elif "馬単" in st_name:
            return "馬単"
        elif "馬連" in st_name:
            return "馬連"
        elif "ワイド" in st_name:
            return "ワイド"
        elif "3連複" in st_name:
            return "3連複"
        elif "3連単" in st_name:
            return "3連単"
        return st_name

    def _load_matrix_data(self, json_path: Optional[str]) -> Optional[Dict[str, Any]]:
        """venue_ticket_matrix.json を読み込み"""
        if not json_path:
            return None
        p = Path(json_path)
        if not p.exists():
            p_scratch = Path("/workspace/scratch/data/venue_ticket_matrix.json")
            if p_scratch.exists():
                p = p_scratch
            else:
                return None
        try:
            with open(p, "r", encoding="utf-8") as fp:
                data = json.load(fp)
                logger.info(f"最適券種マトリクスデータ ({p}) の読み込みに成功しました。")
                return data.get("matrix_data")
        except Exception as e:
            logger.warning(f"最適券種マトリクスデータの読み込みエラー: {e}")
            return None

    def get_best_matrix_strategies(
        self,
        venue: str,
        race_class_cat: str,
        chaos_pattern: str,
        top_k: int = 4
    ) -> Tuple[List[Tuple[str, float, float]], str]:
        """
        多次元（会場 × レース格 × 混戦度 ➔ 各種組み合わせ）に基づいて最高回収率(ROI)の券種戦略群と参照キーを抽出
        """
        if not self.matrix_data:
            return [], ""

        venue_class_chaos_key = f"{venue} × {race_class_cat} × {chaos_pattern}"
        venue_chaos_key = f"{venue} × {chaos_pattern}"
        class_chaos_key = f"{race_class_cat} × {chaos_pattern}"
        venue_class_key = f"{venue} × {race_class_cat}"

        # 参照優先順位
        check_pairs = [
            (self.matrix_data.get("by_venue_class_chaos", {}), venue_class_chaos_key, f"{venue_class_chaos_key}"),
            (self.matrix_data.get("by_venue_and_chaos", {}), venue_chaos_key, f"{venue_chaos_key}"),
            (self.matrix_data.get("by_class_and_chaos", {}), class_chaos_key, f"{class_chaos_key}"),
            (self.matrix_data.get("by_chaos_pattern", {}), chaos_pattern, f"混戦度:{chaos_pattern}"),
            (self.matrix_data.get("by_venue_and_class", {}), venue_class_key, f"{venue_class_key}"),
            (self.matrix_data.get("by_venue", {}), venue, f"会場:{venue}"),
            (self.matrix_data.get("by_race_class", {}), race_class_cat, f"条件:{race_class_cat}"),
            (self.matrix_data, "overall", "全レース総合"),
        ]

        for group_dict, key_name, label in check_pairs:
            if group_dict and key_name in group_dict:
                st_dict = group_dict[key_name]
                if isinstance(st_dict, dict) and len(st_dict) > 0:
                    sorted_sts = []
                    for st_name, st_stat in st_dict.items():
                        b_amt = st_stat.get("bet_amount", 0.0)
                        ret_amt = st_stat.get("return_amount", 0.0)
                        races = st_stat.get("races", 0)
                        roi = (ret_amt / b_amt * 100.0) if b_amt > 0 else 0.0
                        hit_rate = (st_stat.get("hits", 0) / races * 100.0) if races > 0 else 0.0
                        if b_amt > 0:
                            sorted_sts.append((st_name, roi, hit_rate))

                    if sorted_sts:
                        sorted_sts.sort(key=lambda x: x[1], reverse=True)

                        # 🌟 カテゴリ重複排除 (3連単の2重選出等を防止) ＆ 券種分散による多角選出 (1〜4券種)
                        roi_over_100 = [s for s in sorted_sts if s[1] >= 100.0]

                        selected_sts = []
                        seen_cats = set()

                        target_list = roi_over_100 if roi_over_100 else sorted_sts

                        for st_item in target_list:
                            st_name, st_roi, _ = st_item
                            cat = self._get_strategy_category(st_name)
                            if cat not in seen_cats:
                                seen_cats.add(cat)
                                selected_sts.append(st_item)
                                if len(selected_sts) >= 4:
                                    break

                        # 最高ROIが極めて高い(250%以上)場合は超高回収率型として1〜2券種に限定、
                        # それ以外(100%〜250%)は的中率と回収率を両立させるため最大3〜4券種を採用
                        if selected_sts and roi_over_100:
                            top_roi = selected_sts[0][1]
                            if top_roi >= 250.0:
                                selected_sts = selected_sts[:2]
                            else:
                                selected_sts = selected_sts[:4]
                        else:
                            selected_sts = selected_sts[:2]

                        # 🌟 「馬単」救済・優先判定: もし選出された買い目に馬単が含まれておらず、
                        #    かつマトリクス内で馬単系戦略のROIが120%以上ある場合は「馬単」を補填採用する
                        has_umatan = any("馬単" in s[0] for s in selected_sts)
                        if not has_umatan and len(selected_sts) < 4:
                            best_umatan = next((s for s in sorted_sts if "馬単" in s[0] and s[1] >= 120.0), None)
                            if best_umatan:
                                selected_sts.append(best_umatan)

                        return selected_sts, label

        return [], ""

    def _build_strategy_bet_string(self, st_name: str, predictions: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """
        16種類の戦略名から、具体的な買い目文字列および詳細データを自動生成
        """
        honmei = next((p for p in predictions if p.get("mark") == "◎"), None)
        taikou = next((p for p in predictions if p.get("mark") == "○"), None)
        tanana = next((p for p in predictions if p.get("mark") == "▲"), None)
        anama = next((p for p in predictions if p.get("mark") == "☆"), None)
        himo_list = [p for p in predictions if p.get("mark") in ["○", "▲", "☆", "△"]]

        if not honmei:
            return None

        h1 = str(honmei["horse_num"]).zfill(2)
        h1_name = honmei["horse_name"]
        h2 = str(taikou["horse_num"]).zfill(2) if taikou else ""
        h2_name = taikou["horse_name"] if taikou else ""
        h3 = str(tanana["horse_num"]).zfill(2) if tanana else ""

        all_himos = [str(p["horse_num"]).zfill(2) for p in himo_list]
        himo_str = ", ".join(all_himos)
        top4 = [str(p["horse_num"]).zfill(2) for p in predictions[:4]]
        top4_str = ", ".join(top4)
        top5 = [str(p["horse_num"]).zfill(2) for p in predictions[:5] if p.get("mark") in ["◎", "○", "▲", "☆", "△"]]
        top5_str = ", ".join(top5)

        other_himos = [str(p["horse_num"]).zfill(2) for p in himo_list if str(p["horse_num"]).zfill(2) not in [h1, h2]][:3]
        other_himos_str = ", ".join(other_himos)

        if st_name == "単勝1点 (◎)":
            return {"category": "単勝", "desc": f"【単勝 (★マトリクス推奨)】 {h1} ({h1_name}) 1点", "detail": {"type": "single", "horses": [h1]}}

        elif st_name == "単勝2頭 (◎,○)" and h2:
            return {"category": "単勝", "desc": f"【単勝2頭押さえ (★マトリクス推奨)】 {h1} ({h1_name}), {h2} ({h2_name}) 計 2点", "detail": {"type": "multiple", "horses": [h1, h2]}}

        elif st_name == "馬連軸流し (◎−○▲☆△)" and all_himos:
            return {"category": "馬連", "desc": f"【馬連軸流し (★マトリクス推奨)】 {h1} − {himo_str} (計 {len(all_himos)}点)", "detail": {"type": "nagashi", "axis": [h1], "partners": all_himos}}

        elif st_name == "馬連2頭軸 (◎○−相手)" and h2:
            return {"category": "馬連", "desc": f"【馬連2頭軸流し (★マトリクス推奨)】 本線 {h1} − {h2} / 相手 {h1},{h2} − {other_himos_str}", "detail": {"type": "duo_nagashi", "axes": [h1, h2], "partners": other_himos}}

        elif st_name == "馬連BOX (上位4頭)" and len(top4) >= 2:
            cnt = (len(top4) * (len(top4) - 1)) // 2
            return {"category": "馬連", "desc": f"【馬連BOX (★マトリクス推奨)】 {top4_str} (計 {cnt}点)", "detail": {"type": "box", "horses": top4}}

        elif st_name == "馬単1着固定 (◎➔○▲☆△)" and all_himos:
            return {"category": "馬単", "desc": f"【馬単1着固定 (★マトリクス推奨)】 {h1} ➔ {himo_str} (計 {len(all_himos)}点)", "detail": {"type": "umatan_1axis", "axis": h1, "partners": all_himos}}

        elif st_name == "馬単2頭軸裏表 (◎⇄○/◎○➔相手)" and h2:
            pts = 2 + (2 * len(other_himos) if other_himos else 0)
            return {"category": "馬単", "desc": f"【馬単2頭軸裏表 (★マトリクス推奨)】 本線 {h1} ⇄ {h2} (2点) ＋ 相手 {h1},{h2} ➔ {other_himos_str} (計 {pts}点)", "detail": {"type": "umatan_duo", "axes": [h1, h2], "partners": other_himos}}

        elif st_name == "馬単BOX (上位4頭)" and len(top4) >= 2:
            cnt = len(top4) * (len(top4) - 1)
            return {"category": "馬単", "desc": f"【馬単BOX (★マトリクス推奨)】 {top4_str} (計 {cnt}点)", "detail": {"type": "box", "horses": top4}}

        elif st_name == "ワイド軸流し (◎−○▲)" and all_himos:
            w_himos = all_himos[:2]
            return {"category": "ワイド", "desc": f"【ワイド軸流し (★マトリクス推奨)】 {h1} − {', '.join(w_himos)} (計 {len(w_himos)}点)", "detail": {"type": "nagashi", "axis": [h1], "partners": w_himos}}

        elif st_name == "ワイドBOX (上位4頭)" and len(top4) >= 2:
            cnt = (len(top4) * (len(top4) - 1)) // 2
            return {"category": "ワイド", "desc": f"【ワイドBOX (★マトリクス推奨)】 {top4_str} (計 {cnt}点)", "detail": {"type": "box", "horses": top4}}

        elif st_name == "3連複1頭軸 (◎−○▲☆△)" and len(all_himos) >= 2:
            cnt = (len(all_himos) * (len(all_himos) - 1)) // 2
            return {"category": "3連複", "desc": f"【3連複1頭軸流し (★マトリクス推奨)】 {h1} − {himo_str} (計 {cnt}点)", "detail": {"type": "nagashi_1axis", "axis": [h1], "partners": all_himos}}

        elif st_name == "3連複2頭軸 (◎○−▲☆△)" and h2 and other_himos:
            return {"category": "3連複", "desc": f"【3連複2頭軸流し (★マトリクス推奨)】 {h1}, {h2} − {other_himos_str} (計 {len(other_himos)}点)", "detail": {"type": "nagashi_2axis", "axes": [h1, h2], "partners": other_himos}}

        elif st_name == "3連複フォーメーション (1:◎/2:○▲/3:○▲☆△)" and h2 and h3:
            leg2 = [h2, h3]
            leg3 = [h2, h3] + [p for p in all_himos if p not in [h2, h3]][:3]
            return {"category": "3連複", "desc": f"【3連複フォーメーション (★マトリクス推奨)】 1頭目: {h1} / 2頭目: {','.join(leg2)} / 3頭目: {','.join(leg3)}", "detail": {"type": "formation", "first": [h1], "second": leg2, "third": leg3}}

        elif st_name == "3連複BOX (上位5頭)" and len(top5) >= 3:
            cnt = (len(top5) * (len(top5) - 1) * (len(top5) - 2)) // 6
            return {"category": "3連複", "desc": f"【3連複BOX (★マトリクス推奨)】 {top5_str} (計 {cnt}点)", "detail": {"type": "box", "horses": top5}}

        elif st_name == "3連単1着固定 (1:◎/2:○▲/3:○▲☆△)" and h2 and h3:
            leg2 = [h2, h3]
            leg3 = [h2, h3] + [p for p in all_himos if p not in [h2, h3]][:3]
            return {"category": "3連単", "desc": f"【3連単1着固定フォーメーション (★マトリクス推奨)】 1着: {h1} ➔ 2着: {','.join(leg2)} ➔ 3着: {','.join(leg3)}", "detail": {"type": "formation", "first": [h1], "second": leg2, "third": leg3}}

        elif st_name == "3連単裏表フォーメーション (1・2:◎○➔3:▲☆△)" and h2 and other_himos:
            cnt = 2 * len(other_himos)
            return {"category": "3連単", "desc": f"【3連単裏表フォーメーション (★マトリクス推奨)】 1・2着: {h1},{h2} ➔ 3着: {other_himos_str} (計 {cnt}点)", "detail": {"type": "formation", "first": [h1, h2], "second": [h1, h2], "third": other_himos}}

        return None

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
        third_score = evaluated[2]["score"] if len(evaluated) >= 3 else (second_score - 3.0)
        fifth_score = evaluated[4]["score"] if len(evaluated) >= 5 else (top_score - 10.0)

        score_gap_1_2 = round(top_score - second_score, 1)
        score_gap_2_3 = round(second_score - third_score, 1)
        score_gap_1_5 = round(top_score - fifth_score, 1)

        track = str(race_json.get("race_track", "その他")).strip() or "その他"
        raw_r_num = str(race_json.get("race_num", "1")).strip()
        try:
            r_num = int(re.sub(r"\D", "", raw_r_num))
        except ValueError:
            r_num = 1

        race_name = str(race_json.get("race_name", ""))
        race_grade = str(race_json.get("race_grade", "")).upper()
        name_str = race_name.upper()

        is_grade = (
            any(g in race_grade for g in ["G1", "G2", "G3", "JPN1", "JPN2", "JPN3", "J.G1", "J.G2", "J.G3", "L", "OP", "重賞"]) or
            any(g in name_str for g in ["G1", "G2", "G3", "JPN1", "JPN2", "JPN3", "重賞"])
        )
        is_main = (r_num >= 9) or is_grade
        race_class_cat = "メイン・後半(9-12R)" if is_main else "平場・前半(1-8R)"

        # 🌟 指数差・混戦度による動的買い目パターンの判定
        if score_gap_1_2 >= 3.0 or (top_score >= 75.0 and score_gap_1_2 >= 2.0):
            bet_pattern = "DOMINANT_AXIS"
            chaos_pattern_key = "1強型 (DOMINANT)"
            chaos_type = "堅調レース (1強・軸不動)"
            chaos_stars = "★☆☆☆☆ (低)"
            axis_confidence = "【Sランク】鉄板軸 (圧倒的一強)"
            bet_style = "【本線絞り】単勝1点＆◎1着固定馬単/軸流し"
            short_summary = "1位馬の指数が抜け出ている【1強・軸不動型】レースです。◎を軸に本線絞りで手堅く狙う戦略が有効です。"
            max_delta = 2
        elif score_gap_1_2 <= 1.5 and score_gap_2_3 >= 1.5:
            bet_pattern = "DUO_BATTLE"
            chaos_pattern_key = "2強型 (DUO_BATTLE)"
            chaos_type = "標準〜好カード (2強・一騎討ち)"
            chaos_stars = "★★☆☆☆ (中)"
            axis_confidence = "【Aランク】有力2強 (◎○接戦)"
            bet_style = "【2強押さえ】単勝2頭＆◎○折り返し馬単・3連単裏表フォーメーション"
            short_summary = "◎と○の指数が拮抗している【2強・一騎討ち型】レースです。◎・○の単勝2頭押さえおよび馬単折り返し・3連単裏表フォーメーションで効率よく高配当を狙います。"
            max_delta = 3
        elif score_gap_1_2 <= 2.0 and (score_gap_2_3 < 1.5 or score_gap_1_5 <= 5.0):
            bet_pattern = "CHAOS_BOX"
            chaos_pattern_key = "大混戦型 (CHAOS_BOX)"
            chaos_type = "大混戦レース (波乱警戒・ヒモ荒れ)"
            chaos_stars = "★★★★★ (高)"
            axis_confidence = "【Cランク】混戦軸 (軸崩れ警戒)"
            bet_style = "【波乱警戒】単勝2頭押さえ＆馬単/ワイド/3連複BOX手広く展開"
            short_summary = "上位陣の指数差が非常に僅差な【大混戦・波乱警戒型】レースです。単勝2頭押さえおよび馬単/ワイド/3連複BOXで取りこぼしを防ぎます。"
            max_delta = 4
        else:
            bet_pattern = "STANDARD"
            chaos_pattern_key = "標準型 (STANDARD)"
            chaos_type = "標準レース (平穏〜中波乱)"
            chaos_stars = "★★★☆☆ (中)"
            axis_confidence = "【Bランク】標準軸 (展開次第)"
            bet_style = "【標準バランス】単勝1点＆馬単1着固定/馬連・3連複軸流し"
            short_summary = "標準的な混戦模様です。◎からの馬単流しおよび展開に対応した基本馬券構成で臨みます。"
            max_delta = 3

        # 🌟 venue_ticket_matrix.json から最適戦略をルックアップ
        best_matrix_sts, matrix_label = self.get_best_matrix_strategies(
            venue=track,
            race_class_cat=race_class_cat,
            chaos_pattern=chaos_pattern_key,
            top_k=2
        )

        top_matrix_st_name = None
        if best_matrix_sts:
            top_st_name, top_roi, top_hit = best_matrix_sts[0]
            top_matrix_st_name = top_st_name
            bet_style = f"【最適マトリクス推奨: {top_st_name} (実績ROI:{top_roi:.1f}%)】"
            if len(best_matrix_sts) >= 2:
                sub_st_name, sub_roi, _ = best_matrix_sts[1]
                short_summary += f" [過去データ検証: {matrix_label}では {top_st_name}(ROI {top_roi:.1f}%) および {sub_st_name}(ROI {sub_roi:.1f}%) が最高パフォーマンスを記録]"
            else:
                short_summary += f" [過去データ検証: {matrix_label}では {top_st_name}(ROI {top_roi:.1f}%) が最高パフォーマンスを記録]"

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

        # 🌟 動的推奨買い目の組み立て (余計な買い目をカットしスリム化)
        bets = {}
        bets_detail = {"bet_pattern": bet_pattern, "matrix_label": matrix_label}

        matrix_built = False
        if honmei and best_matrix_sts:
            m_bets = {}
            m_detail = {"bet_pattern": bet_pattern, "matrix_label": matrix_label}
            for st_idx, st_tuple in enumerate(best_matrix_sts):
                st_name, st_roi, _ = st_tuple
                b_info = self._build_strategy_bet_string(st_name, predictions)
                if b_info:
                    cat = b_info["category"]
                    label_tag = "★本線推奨" if st_idx == 0 else "★押さえ推奨"
                    desc = b_info["desc"].replace("(★マトリクス推奨)", f"({label_tag} / 実績ROI:{st_roi:.1f}%)")
                    
                    key_name = cat if cat not in m_bets else f"{cat}(押さえ)"
                    m_bets[key_name] = desc
                    m_detail[key_name] = b_info["detail"]
            
            if m_bets:
                bets = m_bets
                bets_detail = m_detail
                matrix_built = True

        # 🌟 マトリクスデータがない / マトリクス買い目が不成立の場合のフォールバック (スリム化版)
        if honmei and not matrix_built:
            h1_num = str(honmei["horse_num"]).zfill(2)
            h1_name = honmei["horse_name"]

            himo_nums_list = [str(h["horse_num"]).zfill(2) for h in himo_list]
            himo_nums_str = ", ".join(himo_nums_list)
            top2_himo_list = himo_nums_list[:2]
            top2_himo_str = ", ".join(top2_himo_list)

            if bet_pattern == "DOMINANT_AXIS":
                if himo_list:
                    bets["馬単"] = f"【馬単1頭軸流し(本線)】 {h1_num} ➔ {himo_nums_str} (計 {len(himo_list)} 点)"
                    bets_detail["馬単"] = {"type": "umatan_1axis", "axis": h1_num, "partners": himo_nums_list}

                    n_himo = len(himo_list)
                    trio_cnt = (n_himo * (n_himo - 1)) // 2 if n_himo >= 2 else 1
                    bets["3連複"] = f"【3連複1頭軸流し】 {h1_num} − {himo_nums_str} (計 {trio_cnt} 点)"
                    bets_detail["3連複"] = {"type": "nagashi_1axis", "axis": [h1_num], "partners": himo_nums_list}
                else:
                    bets["単勝"] = f"【単勝】 {h1_num} ({h1_name}) 1点"
                    bets_detail["単勝"] = {"type": "single", "horses": [h1_num]}

            elif bet_pattern == "DUO_BATTLE" and taikou:
                h2_num = str(taikou["horse_num"]).zfill(2)
                h2_name = taikou["horse_name"]
                other_himos = [str(h["horse_num"]).zfill(2) for h in himo_list if str(h["horse_num"]).zfill(2) not in [h1_num, h2_num]][:2]
                other_himos_str = ", ".join(other_himos) if other_himos else ""

                if other_himos:
                    umatan_pts = 2 + 2 * len(other_himos)
                    bets["馬単"] = f"【馬単2頭軸流し(裏表)】 本線 {h1_num} ⇄ {h2_num} (2点) ＋ 相手 {h1_num},{h2_num} ➔ {other_himos_str} (計 {umatan_pts} 点)"
                    bets_detail["馬単"] = {"type": "umatan_duo", "axes": [h1_num, h2_num], "partners": other_himos}

                    bets["3連単"] = f"【3連単フォーメーション(裏表)】 1・2着: {h1_num},{h2_num} ➔ 3着: {other_himos_str} (計 {2 * len(other_himos)} 点)"
                    bets_detail["3連単"] = {"type": "formation", "first": [h1_num, h2_num], "second": [h1_num, h2_num], "third": other_himos}
                else:
                    bets["馬単"] = f"【馬単折り返し】 {h1_num} ⇄ {h2_num} (計 2 点)"
                    bets_detail["馬単"] = {"type": "umatan_duo", "axes": [h1_num, h2_num], "partners": []}

                    bets["単勝"] = f"【単勝2頭押さえ】 {h1_num} ({h1_name}), {h2_num} ({h2_name}) 計 2 点"
                    bets_detail["単勝"] = {"type": "multiple", "horses": [h1_num, h2_num]}

            elif bet_pattern == "CHAOS_BOX":
                top4_himos = [str(h["horse_num"]).zfill(2) for h in predictions[:4]]
                top5_himos = [str(h["horse_num"]).zfill(2) for h in predictions[:5] if h["mark"] in ["◎", "○", "▲", "☆", "△"]]
                top4_str = ", ".join(top4_himos)
                top5_str = ", ".join(top5_himos)

                n_t4 = len(top4_himos)
                umatan_box_cnt = n_t4 * (n_t4 - 1) if n_t4 >= 2 else 1
                bets["馬単"] = f"【馬単BOX】 {top4_str} (計 {umatan_box_cnt} 点)"
                bets_detail["馬単"] = {"type": "box", "horses": top4_himos}

                n_t5 = len(top5_himos)
                trio_box_cnt = (n_t5 * (n_t5 - 1) * (n_t5 - 2)) // 6 if n_t5 >= 3 else 1
                bets["3連複"] = f"【3連複BOX】 {top5_str} (計 {trio_box_cnt} 点)"
                bets_detail["3連複"] = {"type": "box", "horses": top5_himos}

            else:  # STANDARD
                if himo_list:
                    bets["馬単"] = f"【馬単1頭軸流し(着順固定)】 {h1_num} ➔ {himo_nums_str} (計 {len(himo_list)} 点)"
                    bets_detail["馬単"] = {"type": "umatan_1axis", "axis": h1_num, "partners": himo_nums_list}

                if taikou and tanana:
                    t_num = str(taikou["horse_num"]).zfill(2)
                    a_num = str(tanana["horse_num"]).zfill(2)
                    other_himos_list = [str(h["horse_num"]).zfill(2) for h in predictions[3:] if h["mark"] in ["☆", "△"]][:3]
                    other_himos_str = ", ".join(other_himos_list)

                    second_leg = [h for h in [t_num, a_num] if h]
                    third_leg = [h for h in [t_num, a_num] + other_himos_list if h]

                    if other_himos_str:
                        bets["3連複"] = f"【3連複フォーメーション】 1頭目: {h1_num} / 2頭目: {t_num},{a_num} / 3頭目: {t_num},{a_num},{other_himos_str}"
                    else:
                        bets["3連複"] = f"【3連複フォーメーション】 1頭目: {h1_num} / 2頭目: {t_num} / 3頭目: {a_num}"

                    bets_detail["3連複"] = {"type": "formation", "first": [h1_num], "second": second_leg, "third": third_leg}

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
            "recommended_bets_detail": bets_detail,
            "mc_result": mc_result,
            "pace_result": pace_result,
            "race_diagnosis": {
                "chaos_type": chaos_type,
                "chaos_stars": chaos_stars,
                "score_gap_1_2": score_gap_1_2,
                "score_gap_5": round(score_gap_1_5, 1),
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
            f"*   **レース混戦度・波乱度**  :  **【{diag.get('chaos_type', '標準')}】 {diag.get('chaos_stars', '')}**  (1位〜2位差: `{diag.get('score_gap_1_2', 0)}pt` / 1位〜5位差: `{diag.get('score_gap_5', 0)}pt`)",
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
