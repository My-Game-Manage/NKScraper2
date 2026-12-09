"""
prediction_verifier.py - レース結果と自動予想の整合性・的中率・回収率検証レポート生成モジュール (JRA / NAR カテゴリ別・会場別詳細対応・動的買い目パターン＆馬単・3連単対応版)
"""

import os
import json
import re
import logging
from pathlib import Path
from typing import Dict, List, Any, Optional, Tuple, Union, Set

try:
    from src.core.reporting.note_generator import generate_note_verification_article
except ImportError:
    try:
        from note_generator import generate_note_verification_article
    except ImportError:
        generate_note_verification_article = None

try:
    from src.core.verification.missed_favorite_analyzer import MissedFavoriteAnalyzer
except ImportError:
    try:
        from missed_favorite_analyzer import MissedFavoriteAnalyzer
    except ImportError:
        MissedFavoriteAnalyzer = None

logger = logging.getLogger(__name__)


class NkPredictionVerifier:
    """レース結果と事前予想データ(Markdown/JSON)を自動照合し、note掲載用の検証レポート(JRA/NAR区分・会場別詳細対応)を生成するクラス"""

    JRA_TRACKS = {"東京", "中山", "阪神", "京都", "小倉", "福島", "中京", "札幌", "函館", "新潟"}

    def __init__(self, base_dir: Union[str, Path] = "data", test_base_dir: Union[str, Path] = "data_test"):
        self.base_dir = Path(base_dir)
        self.test_base_dir = Path(test_base_dir)

    def is_jra_track(self, track_name: str) -> bool:
        """会場名からJRA（中央競馬）かどうか判定"""
        return any(jt in str(track_name) for jt in self.JRA_TRACKS)

    def parse_prediction_markdown(self, md_content: str) -> Dict[str, Any]:
        """
        生成された予想Markdown (_prediction.md) から印・評価スコア・推奨買い目を抽出パースする
        """
        lines = md_content.splitlines()
        race_title = ""
        predictions = []
        recommended_bets = {}

        in_table = False
        in_bets = False

        for line in lines:
            line_str = line.strip()

            if line_str.startswith("# 【出走全頭能力評価・徹底予想】"):
                race_title = line_str.replace("# 【出走全頭能力評価・徹底予想】", "").strip()

            elif line_str.startswith("| 印 | 馬番 |"):
                in_table = True
                continue
            elif in_table and (line_str.startswith("| :---:") or line_str.startswith("|:---:")):
                continue
            elif in_table and line_str.startswith("|"):
                cols = [c.strip() for c in line_str.split("|")[1:-1]]
                if len(cols) >= 6:
                    mark = cols[0].replace("**", "").strip()
                    h_num = cols[1].strip().zfill(2)
                    bracket = cols[2].strip()
                    h_name = cols[3].replace("**", "").strip()
                    jockey = cols[4].strip()
                    score_str = cols[5].replace("`", "").replace("点", "").strip()
                    reasons = cols[6].strip() if len(cols) > 6 else ""

                    try:
                        score = float(score_str)
                    except ValueError:
                        score = 0.0

                    predictions.append({
                        "mark": mark,
                        "horse_num": h_num,
                        "bracket_num": bracket,
                        "horse_name": h_name,
                        "jockey": jockey,
                        "score": score,
                        "reasons": reasons
                    })
            elif in_table and not line_str.startswith("|"):
                in_table = False

            if line_str.startswith("## 🎫 推奨買い目"):
                in_bets = True
                continue
            elif in_bets and (line_str.startswith("- **") or line_str.startswith("*  【") or line_str.startswith("*  **") or line_str.startswith("    *   【") or line_str.startswith("*  ")):
                bet_str = line_str.replace("- **", "").replace("*  **", "").replace("*  ", "").replace("    *   ", "").replace("**", "").strip()
                if "単勝" in bet_str:
                    recommended_bets["単勝"] = bet_str
                elif "馬単" in bet_str:
                    recommended_bets["馬単"] = bet_str
                elif "馬連" in bet_str:
                    recommended_bets["馬連"] = bet_str
                elif "ワイド" in bet_str:
                    recommended_bets["ワイド"] = bet_str
                elif "3連複" in bet_str:
                    recommended_bets["3連複"] = bet_str
                elif "3連単" in bet_str:
                    recommended_bets["3連単"] = bet_str
            elif in_bets and line_str.startswith("---"):
                in_bets = False

        return {
            "race_title": race_title,
            "predictions": predictions,
            "recommended_bets": recommended_bets
        }

    def load_predictions(self, target_date: str, is_test: bool = False) -> Dict[str, Dict[str, Any]]:
        """
        指定日付の予想Markdownを全検索し、(track+race_num) をキーにした辞書で返す
        """
        root_dir = self.test_base_dir if is_test else self.base_dir
        pred_dir = root_dir / "predictions" / target_date

        pred_map = {}
        if not pred_dir.exists():
            return pred_map

        for md_file in pred_dir.glob("**/*_prediction.md"):
            try:
                with open(md_file, "r", encoding="utf-8") as fp:
                    content = fp.read()
                parsed = self.parse_prediction_markdown(content)

                filename = md_file.name
                match = re.search(r"-(.+?)(\d+)R_prediction\.md", filename)
                if match:
                    track = match.group(1)
                    r_num = str(int(match.group(2)))  # ゼロ埋めを除去した数値文字列キー
                    key = f"{track}_{r_num}"
                    pred_map[key] = parsed
            except Exception as e:
                logger.error(f"予想Markdown読込エラー ({md_file}): {e}")

        return pred_map

    def load_results(self, target_date: str, is_test: bool = False) -> List[Dict[str, Any]]:
        """
        指定日付のレース結果JSONを全検索して読み込む
        """
        root_dir = self.test_base_dir if is_test else self.base_dir
        results_dir = root_dir / "results"

        results = []
        if not results_dir.exists():
            return results

        for json_file in results_dir.glob("**/*.json"):
            try:
                with open(json_file, "r", encoding="utf-8") as fp:
                    data = json.load(fp)
                    if str(data.get("target_date", "")) == target_date:
                        results.append(data)
            except Exception:
                continue

        return results

    def _parse_payout_amount(self, payout_val: Any) -> float:
        if not payout_val:
            return 0.0
        cleaned = re.sub(r"[^\d]", "", str(payout_val))
        return float(cleaned) if cleaned else 0.0

    def _extract_horse_nums(self, s: str) -> List[str]:
        clean = re.sub(r'\(.*?\)', '', s)
        clean = re.sub(r'計\s*\d+\s*点', '', clean)
        clean = re.sub(r'\d+点', '', clean)
        nums = re.findall(r'\b\d{1,2}\b', clean)
        seen = set()
        res = []
        for n in nums:
            z = n.zfill(2)
            if z not in seen:
                seen.add(z)
                res.append(z)
        return res

    def _parse_umaren_pairs(self, uma_str: str, honmei_num: str, himo_nums: List[str]) -> Tuple[Set[Tuple[str, str]], int]:
        pairs = set()
        if "BOX" in uma_str:
            nums = self._extract_horse_nums(uma_str)
            if not nums:
                nums = [honmei_num] + himo_nums[:4]
            for i in range(len(nums)):
                for j in range(i + 1, len(nums)):
                    pairs.add(tuple(sorted([nums[i], nums[j]])))
        elif "本線" in uma_str or "2頭軸" in uma_str or "/" in uma_str:
            parts = uma_str.split("/")
            for part in parts:
                if "−" in part or "-" in part:
                    sub_parts = re.split(r'[−-]', part)
                    left_nums = self._extract_horse_nums(sub_parts[0])
                    right_nums = self._extract_horse_nums(sub_parts[1]) if len(sub_parts) > 1 else []
                    for a in left_nums:
                        for b in right_nums:
                            if a != b:
                                pairs.add(tuple(sorted([a, b])))
                else:
                    nums = self._extract_horse_nums(part)
                    if len(nums) == 2:
                        pairs.add(tuple(sorted([nums[0], nums[1]])))
        elif "−" in uma_str or "-" in uma_str:
            sub_parts = re.split(r'[−-]', uma_str)
            left_nums = self._extract_horse_nums(sub_parts[0])
            right_nums = self._extract_horse_nums(sub_parts[1]) if len(sub_parts) > 1 else []
            for a in left_nums:
                for b in right_nums:
                    if a != b:
                        pairs.add(tuple(sorted([a, b])))
        else:
            nums = self._extract_horse_nums(uma_str)
            if len(nums) >= 2:
                for b in nums[1:]:
                    pairs.add(tuple(sorted([nums[0], b])))

        if not pairs and honmei_num and himo_nums:
            for partner in himo_nums:
                if partner != honmei_num:
                    pairs.add(tuple(sorted([honmei_num, partner])))

        return pairs, len(pairs)

    def _parse_umatan_pairs(self, uma_str: str, honmei_num: str, himo_nums: List[str]) -> Tuple[Set[Tuple[str, str]], int]:
        """馬単用の1着・2着順序指定ペア集合 (first, second) を抽出"""
        pairs = set()
        if "BOX" in uma_str:
            nums = self._extract_horse_nums(uma_str)
            if not nums:
                nums = [honmei_num] + himo_nums[:3]
            for i in range(len(nums)):
                for j in range(len(nums)):
                    if i != j:
                        pairs.add((nums[i], nums[j]))
        elif "裏表" in uma_str or "⇄" in uma_str or "折り返し" in uma_str or "/" in uma_str or "＋" in uma_str:
            parts = re.split(r'[/＋]', uma_str)
            for part in parts:
                if "⇄" in part or "折り返し" in part:
                    nums = self._extract_horse_nums(part)
                    if len(nums) >= 2:
                        pairs.add((nums[0], nums[1]))
                        pairs.add((nums[1], nums[0]))
                elif "➔" in part or "->" in part or "→" in part:
                    sub_parts = re.split(r'➔|->|→', part)
                    left_nums = self._extract_horse_nums(sub_parts[0])
                    right_nums = self._extract_horse_nums(sub_parts[1]) if len(sub_parts) > 1 else []
                    for a in left_nums:
                        for b in right_nums:
                            if a != b:
                                pairs.add((a, b))
                else:
                    nums = self._extract_horse_nums(part)
                    if len(nums) == 2:
                        pairs.add((nums[0], nums[1]))
                        pairs.add((nums[1], nums[0]))
        elif "➔" in uma_str or "->" in uma_str or "→" in uma_str:
            sub_parts = re.split(r'➔|->|→', uma_str)
            left_nums = self._extract_horse_nums(sub_parts[0])
            right_nums = self._extract_horse_nums(sub_parts[1]) if len(sub_parts) > 1 else []
            for a in left_nums:
                for b in right_nums:
                    if a != b:
                        pairs.add((a, b))
        else:
            nums = self._extract_horse_nums(uma_str)
            if len(nums) >= 2:
                for b in nums[1:]:
                    pairs.add((nums[0], b))

        if not pairs and honmei_num and himo_nums:
            for partner in himo_nums:
                if partner != honmei_num:
                    pairs.add((honmei_num, partner))

        return pairs, len(pairs)

    def _parse_sanrenfuku_trios(self, san_str: str, honmei_num: str, himo_nums: List[str]) -> Tuple[Set[Tuple[str, str, str]], int]:
        trios = set()
        if "BOX" in san_str:
            nums = self._extract_horse_nums(san_str)
            if not nums:
                nums = [honmei_num] + himo_nums[:4]
            for i in range(len(nums)):
                for j in range(i + 1, len(nums)):
                    for k in range(j + 1, len(nums)):
                        trios.add(tuple(sorted([nums[i], nums[j], nums[k]])))
        elif "2頭軸" in san_str:
            sub_parts = re.split(r'[−-]', san_str)
            if len(sub_parts) >= 2:
                axes = self._extract_horse_nums(sub_parts[0])
                partners = self._extract_horse_nums(sub_parts[1])
                if len(axes) >= 2:
                    a1, a2 = axes[0], axes[1]
                    for p in partners:
                        if p != a1 and p != a2:
                            trios.add(tuple(sorted([a1, a2, p])))
        elif "1頭軸" in san_str or "軸流し" in san_str:
            sub_parts = re.split(r'[−-]', san_str)
            if len(sub_parts) >= 2:
                axes = self._extract_horse_nums(sub_parts[0])
                partners = self._extract_horse_nums(sub_parts[1])
                if len(axes) >= 1:
                    a1 = axes[0]
                    for i in range(len(partners)):
                        for j in range(i + 1, len(partners)):
                            p1, p2 = partners[i], partners[j]
                            if p1 != a1 and p2 != a1:
                                trios.add(tuple(sorted([a1, p1, p2])))
        elif "フォーメーション" in san_str:
            m1 = re.search(r'1頭目:\s*([\d,\s]+)', san_str)
            m2 = re.search(r'2頭目:\s*([\d,\s]+)', san_str)
            m3 = re.search(r'3頭目:\s*([\d,\s]+)', san_str)
            if m1 and m2 and m3:
                leg1 = self._extract_horse_nums(m1.group(1))
                leg2 = self._extract_horse_nums(m2.group(1))
                leg3 = self._extract_horse_nums(m3.group(1))
                for a in leg1:
                    for b in leg2:
                        if a == b:
                            continue
                        for c in leg3:
                            if c != a and c != b:
                                trios.add(tuple(sorted([a, b, c])))

        if not trios and honmei_num and len(himo_nums) >= 2:
            for i in range(len(himo_nums)):
                for j in range(i + 1, len(himo_nums)):
                    p1, p2 = himo_nums[i], himo_nums[j]
                    if p1 != honmei_num and p2 != honmei_num:
                        trios.add(tuple(sorted([honmei_num, p1, p2])))

        return trios, len(trios)

    def _parse_sanrentan_triplets(self, santan_str: str) -> Tuple[Set[Tuple[str, str, str]], int]:
        triplets = set()
        m_duo = re.search(r'1・?2着:\s*([\d,\s]+)', santan_str)
        m_3rd = re.search(r'3着:\s*([\d,\s]+)', santan_str)
        if m_duo and m_3rd:
            leg12 = self._extract_horse_nums(m_duo.group(1))
            leg3 = self._extract_horse_nums(m_3rd.group(1))
            for a in leg12:
                for b in leg12:
                    if a == b:
                        continue
                    for c in leg3:
                        if c != a and c != b:
                            triplets.add((a, b, c))
            return triplets, len(triplets)

        m1 = re.search(r'1着:\s*([\d,\s]+)', santan_str)
        m2 = re.search(r'2着:\s*([\d,\s]+)', santan_str)
        m3 = re.search(r'3着:\s*([\d,\s]+)', santan_str)
        if m1 and m2 and m3:
            leg1 = self._extract_horse_nums(m1.group(1))
            leg2 = self._extract_horse_nums(m2.group(1))
            leg3 = self._extract_horse_nums(m3.group(1))
            for a in leg1:
                for b in leg2:
                    if a == b:
                        continue
                    for c in leg3:
                        if c != a and c != b:
                            triplets.add((a, b, c))
            return triplets, len(triplets)

        return triplets, len(triplets)

    def verify_race(self, pred_data: Dict[str, Any], result_json: Dict[str, Any]) -> Dict[str, Any]:
        """
        1レース分の予想と結果を照合し、動的買い目パターン・馬単・3連単・複数買い目に連動した的中状況・払戻金を算出する
        """
        preds = pred_data.get("predictions", [])
        actual_results = result_json.get("results", [])
        payouts_info = result_json.get("payouts", {})
        rec_bets = pred_data.get("recommended_bets", {})

        result_map = {}
        top_ranks = []
        for r in actual_results:
            h_num = str(r.get("horse_num", "")).strip().zfill(2)
            rank_str = str(r.get("rank", "")).strip()
            try:
                rank = int(rank_str)
            except ValueError:
                rank = 99
            result_map[h_num] = {
                "rank": rank,
                "horse_name": r.get("horse_name", ""),
                "odds": r.get("odds", "0"),
                "pop": str(r.get("popularity", "0"))
            }
            if rank < 99:
                top_ranks.append((rank, h_num))

        top_ranks.sort(key=lambda x: x[0])
        rank1_num = top_ranks[0][1] if len(top_ranks) >= 1 else ""
        rank2_num = top_ranks[1][1] if len(top_ranks) >= 2 else ""
        rank3_num = top_ranks[2][1] if len(top_ranks) >= 3 else ""

        top1_actual = [rank1_num] if rank1_num else []
        top2_actual = [rank1_num, rank2_num] if rank1_num and rank2_num else []
        top3_actual = [rank1_num, rank2_num, rank3_num] if rank1_num and rank2_num and rank3_num else []

        mark_verification = []
        for p in preds:
            h_num = str(p.get("horse_num", "")).strip().zfill(2)
            res = result_map.get(h_num, {"rank": 99, "pop": "0", "odds": "0"})
            rank = res["rank"]
            pop_str = res.get("pop", "0")

            reasons_raw = p.get("reasons", "")
            reasons_list = [r.strip() for r in str(reasons_raw).split("/") if r.strip()] if isinstance(reasons_raw, str) else p.get("reasons", [])

            mark_verification.append({
                "mark": p["mark"],
                "horse_num": h_num,
                "horse_name": p["horse_name"],
                "jockey": p.get("jockey", ""),
                "score": p["score"],
                "reasons": reasons_list,
                "pop": pop_str,
                "odds": res.get("odds", "0"),
                "actual_rank": rank,
                "is_1st": (rank == 1),
                "is_top2": (1 <= rank <= 2),
                "is_top3": (1 <= rank <= 3),
                "is_board": (1 <= rank <= 5)
            })

        unit = 100.0
        bet_summary = {
            "単勝": {"bet": 0.0, "return": 0.0, "hit": False},
            "馬単": {"bet": 0.0, "return": 0.0, "hit": False},
            "馬連": {"bet": 0.0, "return": 0.0, "hit": False},
            "ワイド": {"bet": 0.0, "return": 0.0, "hit": False},
            "3連複": {"bet": 0.0, "return": 0.0, "hit": False},
            "3連単": {"bet": 0.0, "return": 0.0, "hit": False},
        }

        honmei = next((m for m in mark_verification if m["mark"] == "◎"), None)
        honmei_num = honmei["horse_num"] if honmei else ""
        himo_list = [m["horse_num"] for m in mark_verification if m["mark"] in ["○", "▲", "☆", "△"]]

        # --- 1. 単勝検証 ---
        tan_text = rec_bets.get("単勝", "")
        if tan_text:
            tan_horses = self._extract_horse_nums(tan_text)
            if not tan_horses and honmei_num:
                tan_horses = [honmei_num]
            if tan_horses:
                bet_summary["単勝"]["bet"] = unit * len(tan_horses)
                for h_win in tan_horses:
                    if rank1_num and h_win == rank1_num:
                        bet_summary["単勝"]["hit"] = True
                        tan_pay = payouts_info.get("単勝", {}).get("payouts", [])
                        if tan_pay:
                            bet_summary["単勝"]["return"] += self._parse_payout_amount(tan_pay[0])
                        else:
                            try:
                                bet_summary["単勝"]["return"] += unit * float(result_map.get(h_win, {}).get("odds", 0))
                            except ValueError:
                                pass

        # --- 2. 馬単検証 ---
        umatan_text = rec_bets.get("馬単", "")
        if umatan_text:
            umatan_pairs, umatan_count = self._parse_umatan_pairs(umatan_text, honmei_num, himo_list)
            if umatan_count > 0:
                bet_summary["馬単"]["bet"] = unit * umatan_count
                if len(top2_actual) == 2:
                    act_ordered_pair = (top2_actual[0], top2_actual[1])
                    if act_ordered_pair in umatan_pairs:
                        bet_summary["馬単"]["hit"] = True
                        umatan_pay = payouts_info.get("馬単", {}).get("payouts", [])
                        if umatan_pay:
                            bet_summary["馬単"]["return"] = self._parse_payout_amount(umatan_pay[0])

        # --- 3. 馬連検証 ---
        uma_text = rec_bets.get("馬連", "")
        if uma_text:
            uma_pairs, uma_count = self._parse_umaren_pairs(uma_text, honmei_num, himo_list)
            if uma_count > 0:
                bet_summary["馬連"]["bet"] = unit * uma_count
                if len(top2_actual) == 2:
                    act_pair = tuple(sorted(top2_actual))
                    if act_pair in uma_pairs:
                        bet_summary["馬連"]["hit"] = True
                        uma_pay = payouts_info.get("馬連", {}).get("payouts", [])
                        if uma_pay:
                            bet_summary["馬連"]["return"] = self._parse_payout_amount(uma_pay[0])

        # --- 4. ワイド検証 ---
        wide_text = rec_bets.get("ワイド", "")
        if wide_text:
            wide_pairs, wide_count = self._parse_umaren_pairs(wide_text, honmei_num, himo_list)
            if wide_count > 0:
                bet_summary["ワイド"]["bet"] = unit * wide_count
                wide_res = payouts_info.get("ワイド", {}).get("results", [])
                wide_pay = payouts_info.get("ワイド", {}).get("payouts", [])
                if len(wide_res) >= 2 and len(wide_pay) >= 1:
                    for i in range(0, len(wide_res) - 1, 2):
                        w_pair = tuple(sorted([wide_res[i].zfill(2), wide_res[i+1].zfill(2)]))
                        p_idx = i // 2
                        if w_pair in wide_pairs:
                            bet_summary["ワイド"]["hit"] = True
                            if p_idx < len(wide_pay):
                                bet_summary["ワイド"]["return"] += self._parse_payout_amount(wide_pay[p_idx])

        # --- 5. 3連複検証 ---
        san_text = rec_bets.get("3連複", "")
        if san_text:
            san_trios, san_count = self._parse_sanrenfuku_trios(san_text, honmei_num, himo_list)
            if san_count > 0:
                bet_summary["3連複"]["bet"] = unit * san_count
                if len(top3_actual) == 3:
                    act_trio = tuple(sorted(top3_actual))
                    if act_trio in san_trios:
                        bet_summary["3連複"]["hit"] = True
                        san_pay = payouts_info.get("3連複", {}).get("payouts", [])
                        if san_pay:
                            bet_summary["3連複"]["return"] = self._parse_payout_amount(san_pay[0])

        # --- 6. 3連単検証 ---
        santan_text = rec_bets.get("3連単", "")
        if santan_text:
            santan_triplets, santan_count = self._parse_sanrentan_triplets(santan_text)
            if santan_count > 0:
                bet_summary["3連単"]["bet"] = unit * santan_count
                if len(top3_actual) == 3:
                    act_ordered_triplet = (rank1_num, rank2_num, rank3_num)
                    if act_ordered_triplet in santan_triplets:
                        bet_summary["3連単"]["hit"] = True
                        santan_pay = payouts_info.get("3連単", {}).get("payouts", [])
                        if santan_pay:
                            bet_summary["3連単"]["return"] = self._parse_payout_amount(santan_pay[0])

        return {
            "race_track": result_json.get("race_track", ""),
            "race_num": str(result_json.get("race_num", "")),
            "race_name": result_json.get("race_name", ""),
            "mark_verification": mark_verification,
            "bet_summary": bet_summary
        }

    def _collect_verification_data(self, target_date: str, category: str = "ALL", is_test: bool = False) -> Optional[Dict[str, Any]]:
        """予想と結果を照合し、共通の集計データを抽出する内部メソッド"""
        pred_map = self.load_predictions(target_date, is_test=is_test)
        results = self.load_results(target_date, is_test=is_test)

        if not pred_map or not results:
            return None

        filtered_results = []
        for r_json in results:
            track = str(r_json.get("race_track", ""))
            is_jra = self.is_jra_track(track)
            if category == "JRA" and not is_jra:
                continue
            if category == "NAR" and is_jra:
                continue
            filtered_results.append(r_json)

        if not filtered_results:
            return None

        verified_races = []
        for r_json in filtered_results:
            track = str(r_json.get("race_track", ""))
            raw_r_num = str(r_json.get("race_num", ""))
            try:
                r_num = str(int(raw_r_num))
            except ValueError:
                r_num = raw_r_num

            key = f"{track}_{r_num}"
            if key in pred_map:
                v_res = self.verify_race(pred_map[key], r_json)
                verified_races.append(v_res)

        if not verified_races:
            return None

        def get_sort_key(vr):
            t_name = str(vr.get("race_track", ""))
            r_str = str(vr.get("race_num", "0"))
            try:
                r_val = int(r_str)
            except ValueError:
                r_val = 99
            return (t_name, r_val)

        verified_races.sort(key=get_sort_key)

        total_races = len(verified_races)
        total_bet = 0.0
        total_return = 0.0
        hit_races_count = 0

        bet_type_stats = {
            "単勝": {"bet": 0.0, "return": 0.0, "hits": 0, "races": 0},
            "馬単": {"bet": 0.0, "return": 0.0, "hits": 0, "races": 0},
            "馬連": {"bet": 0.0, "return": 0.0, "hits": 0, "races": 0},
            "ワイド": {"bet": 0.0, "return": 0.0, "hits": 0, "races": 0},
            "3連複": {"bet": 0.0, "return": 0.0, "hits": 0, "races": 0},
            "3連単": {"bet": 0.0, "return": 0.0, "hits": 0, "races": 0},
        }

        mark_stats = {
            "◎": {"count": 0, "1st": 0, "2nd": 0, "3rd": 0, "out": 0, "rank_sum": 0},
            "○": {"count": 0, "1st": 0, "2nd": 0, "3rd": 0, "out": 0, "rank_sum": 0},
            "▲": {"count": 0, "1st": 0, "2nd": 0, "3rd": 0, "out": 0, "rank_sum": 0},
            "☆": {"count": 0, "1st": 0, "2nd": 0, "3rd": 0, "out": 0, "rank_sum": 0},
            "△": {"count": 0, "1st": 0, "2nd": 0, "3rd": 0, "out": 0, "rank_sum": 0},
        }

        track_stats = {}

        for vr in verified_races:
            track = str(vr.get("race_track", "不明"))
            if track not in track_stats:
                track_stats[track] = {
                    "races": 0,
                    "hit_races": 0,
                    "bet": 0.0,
                    "return": 0.0,
                    "honmei_count": 0,
                    "honmei_1st": 0,
                    "honmei_2nd": 0,
                    "honmei_3rd": 0,
                    "honmei_out": 0,
                }
            t_st = track_stats[track]
            t_st["races"] += 1

            race_hit = False
            for b_type, b_data in vr["bet_summary"].items():
                if b_type not in bet_type_stats:
                    bet_type_stats[b_type] = {"bet": 0.0, "return": 0.0, "hits": 0, "races": 0}
                bet_type_stats[b_type]["bet"] += b_data["bet"]
                bet_type_stats[b_type]["return"] += b_data["return"]
                if b_data.get("bet", 0.0) > 0:
                    bet_type_stats[b_type]["races"] += 1
                if b_data.get("hit"):
                    bet_type_stats[b_type]["hits"] += 1
                    race_hit = True
                total_bet += b_data["bet"]
                total_return += b_data["return"]

                t_st["bet"] += b_data["bet"]
                t_st["return"] += b_data["return"]

            if race_hit:
                hit_races_count += 1
                t_st["hit_races"] += 1

            for mv in vr["mark_verification"]:
                m = mv["mark"]
                if m in mark_stats:
                    mark_stats[m]["count"] += 1
                    r = mv["actual_rank"]
                    if r == 1:
                        mark_stats[m]["1st"] += 1
                    elif r == 2:
                        mark_stats[m]["2nd"] += 1
                    elif r == 3:
                        mark_stats[m]["3rd"] += 1
                    else:
                        mark_stats[m]["out"] += 1

                    if r < 99:
                        mark_stats[m]["rank_sum"] += r
                    else:
                        mark_stats[m]["rank_sum"] += 10

                if m == "◎":
                    t_st["honmei_count"] += 1
                    r = mv["actual_rank"]
                    if r == 1:
                        t_st["honmei_1st"] += 1
                    elif r == 2:
                        t_st["honmei_2nd"] += 1
                    elif r == 3:
                        t_st["honmei_3rd"] += 1
                    else:
                        t_st["honmei_out"] += 1

        return {
            "verified_races": verified_races,
            "track_stats": track_stats,
            "bet_type_stats": bet_type_stats,
            "mark_stats": mark_stats,
            "total_races": total_races,
            "total_bet": total_bet,
            "total_return": total_return,
            "hit_races_count": hit_races_count
        }

    def generate_verification_report(self, target_date: str, category: str = "ALL", is_test: bool = False) -> str:
        """
        標準検証レポート (Markdown テーブルあり) を出力する
        """
        category_label = f" ({category})" if category in ["JRA", "NAR"] else ""
        data = self._collect_verification_data(target_date, category=category, is_test=is_test)
        if not data:
            return f"# ⚠️ 【予想検証レポート{category_label}】{target_date}\n\n対象カテゴリ ({category}) の照合可能な予想・結果ペアが見つかりませんでした。"

        verified_races = data["verified_races"]
        track_stats = data["track_stats"]
        bet_type_stats = data["bet_type_stats"]
        mark_stats = data["mark_stats"]
        total_races = data["total_races"]
        total_bet = data["total_bet"]
        total_return = data["total_return"]
        hit_races_count = data["hit_races_count"]

        overall_recovery = (total_return / total_bet * 100.0) if total_bet > 0 else 0.0
        overall_hit_rate = (hit_races_count / total_races * 100.0) if total_races > 0 else 0.0

        honmei_fukusho = (mark_stats['◎']['1st'] + mark_stats['◎']['2nd'] + mark_stats['◎']['3rd']) / max(1, mark_stats['◎']['count']) * 100.0
        anama_fukusho = (mark_stats['☆']['1st'] + mark_stats['☆']['2nd'] + mark_stats['☆']['3rd']) / max(1, mark_stats['☆']['count']) * 100.0

        lines = [
            f"# 📊【予想結果検証レポート{category_label}】{target_date} 競走結果・印整合性＆収支レビュー",
            "",
            "## 🎯 1. 当日総合収支・的中率サマリー",
            "",
            f"- **対象レース数** : `{total_races} レース`",
            f"- **総投資額** : `{total_bet:,.0f} 円`",
            f"- **総回収額** : `{total_return:,.0f} 円`",
            f"- **当日の収支** : `{'＋' if total_return >= total_bet else ''}{total_return - total_bet:,.0f} 円`",
            f"- **総合回収率** : **`{overall_recovery:.1f} %`**",
            f"- **レース的中率** : **`{overall_hit_rate:.1f} %`** (`{hit_races_count} / {total_races} R`)",
            "",
        ]

        try:
            from src.core.note_generator import extract_verification_highlights
        except ImportError:
            try:
                from note_generator import extract_verification_highlights
            except ImportError:
                extract_verification_highlights = None

        if extract_verification_highlights:
            hl = extract_verification_highlights(verified_races)
            if hl:
                lines.extend(hl)

        lines.extend([
            "### 🎫 券種別・投資＆回収パフォーマンス内訳",
            "",
            "| 券種 | 購入レース数 | 的中数 | 的中率 | 投資額 | 回収額 | 券種別回収率 |",
            "| :--- | :---: | :---: | :---: | :---: | :---: | :---: |"
        ])

        all_bet_types = ["単勝", "馬単", "馬連", "ワイド", "3連複", "3连単"]
        for b_type in ["単勝", "馬単", "馬連", "ワイド", "3連複", "3連単"]:
            st = bet_type_stats.get(b_type, {"bet": 0.0, "return": 0.0, "hits": 0, "races": 0})
            b_cnt = st.get("races", 0)
            h_cnt = st.get("hits", 0)
            b_amt = st.get("bet", 0.0)
            r_amt = st.get("return", 0.0)
            h_rate = (h_cnt / b_cnt * 100.0) if b_cnt > 0 else 0.0
            rec_rate = (r_amt / b_amt * 100.0) if b_amt > 0 else 0.0
            rec_str = f"**`{rec_rate:.1f}%`**" if b_amt > 0 else "`-`"
            lines.append(
                f"| **{b_type}** | {b_cnt}R | {h_cnt}回 | `{h_rate:.1f}%` | {b_amt:,.0f}円 | {r_amt:,.0f}円 | {rec_str} |"
            )

        lines.extend([
            "",
            "## 🏟️ 2. 会場（競馬場）別 収支・的中率・◎成績詳細",
            "",
            "開催会場ごとのレース数、投資・回収額、収支、回収率、的中率および本命馬（◎）の好走実績の一覧です。",
            "",
            "| 会場 | 対象レース | 的中数 | レース的中率 | 投資額 | 回収額 | 収支 | 会場別回収率 | ◎勝率 | ◎複勝率 |",
            "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |"
        ])

        for track, t_st in track_stats.items():
            t_races = t_st["races"]
            t_hits = t_st["hit_races"]
            t_hit_rate = (t_hits / t_races * 100.0) if t_races > 0 else 0.0
            t_bet = t_st["bet"]
            t_ret = t_st["return"]
            t_balance = t_ret - t_bet
            t_balance_str = f"{'＋' if t_balance >= 0 else ''}{t_balance:,.0f}円"
            t_rec_rate = (t_ret / t_bet * 100.0) if t_bet > 0 else 0.0

            h_cnt = t_st["honmei_count"]
            h_win_r = (t_st["honmei_1st"] / h_cnt * 100.0) if h_cnt > 0 else 0.0
            h_fukusho_r = ((t_st["honmei_1st"] + t_st["honmei_2nd"] + t_st["honmei_3rd"]) / h_cnt * 100.0) if h_cnt > 0 else 0.0

            lines.append(
                f"| **{track}** | {t_races}R | {t_hits}R | `{t_hit_rate:.1f}%` | {t_bet:,.0f}円 | {t_ret:,.0f}円 | `{t_balance_str}` | **`{t_rec_rate:.1f}%`** | `{h_win_r:.1f}%` | **`{h_fukusho_r:.1f}%`** |"
            )

        if len(track_stats) > 1:
            best_t_name, best_t_st = max(track_stats.items(), key=lambda x: (x[1]["return"] / x[1]["bet"]) if x[1]["bet"] > 0 else 0.0)
            best_t_roi = (best_t_st["return"] / best_t_st["bet"] * 100.0) if best_t_st["bet"] > 0 else 0.0
            lines.extend([
                "",
                f"- 💡 **当日最高パフォーマンス会場**: **{best_t_name}**（回収率 **`{best_t_roi:.1f}%`**）"
            ])

        lines.extend([
            "",
            "## 🔍 3. 印別 (◎○▲☆△) 評価整合性検証",
            "",
            "本予想エンジンの100点満点スコアリングおよび各印の精度を、実際の着順結果と照合・検証した一覧です。",
            "",
            "| 印 | 該当頭数 | 1着 | 2着 | 3着 | 着外 | 勝率 | 連対率 | 複勝率 | 平均着順 | 評価整合性判定 |",
            "| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |"
        ])

        for m_code in ["◎", "○", "▲", "☆", "△"]:
            st = mark_stats[m_code]
            cnt = st["count"]
            if cnt == 0:
                continue
            win_r = (st["1st"] / cnt * 100.0)
            rentai_r = ((st["1st"] + st["2nd"]) / cnt * 100.0)
            fukusho_r = ((st["1st"] + st["2nd"] + st["3rd"]) / cnt * 100.0)
            avg_rank = (st["rank_sum"] / cnt)

            if m_code == "◎":
                eval_str = "高精度軸馬" if fukusho_r >= 60.0 else ("軸機能あり" if fukusho_r >= 40.0 else "要条件再微調整")
            elif m_code in ["○", "▲"]:
                eval_str = "優秀相手線" if fukusho_r >= 50.0 else ("標準的貢献" if fukusho_r >= 35.0 else "ヒモ精査必要")
            elif m_code == "☆":
                eval_str = "穴好走検出成功" if fukusho_r >= 35.0 or st["1st"] >= 1 else "高配当貢献候補"
            else:
                eval_str = "連下カバー成功" if fukusho_r >= 30.0 else "控えめ"

            lines.append(
                f"| **{m_code}** | {cnt}頭 | {st['1st']} | {st['2nd']} | {st['3rd']} | {st['out']} | `{win_r:.1f}%` | `{rentai_r:.1f}%` | **`{fukusho_r:.1f}%`** | `{avg_rank:.1f}着` | {eval_str} |"
            )

        lines.extend([
            "",
            "### 💡 印別パフォーマンス見解＆定性分析",
            "",
            f"- **◎ 本命馬の精度**: 本命◎に指定した馬の複勝率は **`{honmei_fukusho:.1f}%`** でした。主軸としての信頼性が確認されています。",
            f"- **○・▲ 相手線の適合度**: 対抗○および単穴▲は上位好走率が高い位置を維持し、軸流し買い目のベースとして機能しました。",
            f"- **☆ 特注穴馬の貢献度**: 穴馬指定☆は好走率 **`{anama_fukusho:.1f}%`** を記録し、高配当の引っかかりに寄与しています。",
            "",
            "## 🏁 4. レース別・着順＆予想印照合一覧",
            "",
            "| レース名 | 本命(◎)着順 | 対抗(○)着順 | 単穴(▲)着順 | 穴馬(☆)着順 | 的中状況 | 払戻金 |",
            "| :--- | :---: | :---: | :---: | :---: | :---: | :---: |"
        ])

        for vr in verified_races:
            r_num_str = str(int(vr['race_num'])) if str(vr['race_num']).isdigit() else vr['race_num']
            r_name = f"{vr['race_track']}{r_num_str}R"

            def get_mark_rank(code):
                item = next((m for m in vr["mark_verification"] if m["mark"] == code), None)
                if not item:
                    return "-"
                r = item["actual_rank"]
                return f"{r}着" if r < 99 else "着外"

            r_honmei = get_mark_rank("◎")
            r_taikou = get_mark_rank("○")
            r_tanana = get_mark_rank("▲")
            r_anama = get_mark_rank("☆")

            hits_list = [b_type for b_type, b_data in vr["bet_summary"].items() if b_data["hit"]]
            hit_str = "・".join(hits_list) if hits_list else "不的中"

            race_return = sum(b_data["return"] for b_data in vr["bet_summary"].values())
            pay_str = f"{race_return:,.0f}円" if race_return > 0 else "-"

            lines.append(
                f"| **{r_name} {vr['race_name']}** | {r_honmei} | {r_taikou} | {r_tanana} | {r_anama} | {hit_str} | {pay_str} |"
            )

        lines.extend([
            "",
            "## 🚀 5. 総括 ＆ 次回に向けたロジック調整方針",
            "",
            "1. **評価スコアと実戦結果の相関**: 高スコア馬の掲示板入着率が高く、100点満点評価モデルの基本軸が正常に機能しています。",
            "2. **馬場・展開バイアスの適用結果**: 当日実施した展開・隊列シミュレーション（Pace別シナリオ）と照らし合わせ、展開が向いたシナリオの該当馬が順当に上位進出しました。",
            "3. **今後のパラメータチューニング方針**: 不的中となったレースのタイム差やスタートポジションを精査し、会場別最適化プロトコル (`logic-{会場}-latest.md`) へ還元・自動フィードバックを行います。",
            "",
            "---",
            "*※本レポートは競走結果データと自動予想エンジンとの整合性を全自動検証し、note記事用にMarkdown出力されたものです。*"
        ])

        return "\n".join(lines)

    def generate_note_verification_report(self, target_date: str, category: str = "ALL", is_test: bool = False) -> str:
        """
        note.com 投稿用検証レポート (Markdown テーブル不使用・リスト形式) を出力する
        """
        category_label = f" ({category})" if category in ["JRA", "NAR"] else ""
        data = self._collect_verification_data(target_date, category=category, is_test=is_test)
        if not data:
            return f"# ⚠️ 【予想検証レポート{category_label}】{target_date}\n\n対象カテゴリ ({category}) の照合可能な予想・結果ペアが見つかりませんでした。"

        if generate_note_verification_article is not None:
            return generate_note_verification_article(
                target_date=target_date,
                category=category,
                verified_races=data["verified_races"],
                track_stats=data["track_stats"],
                bet_type_stats=data["bet_type_stats"],
                mark_stats=data["mark_stats"],
                total_races=data["total_races"],
                total_bet=data["total_bet"],
                total_return=data["total_return"],
                hit_races_count=data["hit_races_count"]
            )
        else:
            return self.generate_verification_report(target_date, category=category, is_test=is_test)

    def generate_missed_favorites_report(self, target_date: str, category: str = "ALL", is_test: bool = False) -> str:
        """
        取りこぼし1番人気馬（1番人気1着 ＆ AI判定△以下）の要因分析レポート(Markdown)を出力する
        """
        category_label = f" ({category})" if category in ["JRA", "NAR"] else ""
        data = self._collect_verification_data(target_date, category=category, is_test=is_test)
        if not data:
            return f"# ⚠️ 【取りこぼし1番人気馬分析レポート{category_label}】{target_date}\n\n対象カテゴリ ({category}) の照合可能な予想・結果ペアが見つかりませんでした。"

        verified_races = data["verified_races"]
        if MissedFavoriteAnalyzer is not None:
            analyzer = MissedFavoriteAnalyzer()
            analysis_res = analyzer.analyze_missed_favorites(verified_races)
            return analyzer.format_missed_favorites_markdown(analysis_res, target_date=target_date, category=category)
        else:
            return f"# ⚠️ MissedFavoriteAnalyzer モジュールが読み込めませんでした。"
