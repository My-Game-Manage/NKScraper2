"""
src/core/simulator/rating_engine.py
レースレベル(グレード・クラス)・着差・斤量から競走馬の客観的パフォーマンス・レイティングを自動算出するエンジン
"""

import re
import logging
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


class RatingEngine:
    """
    過去走のレースレベル(グレード・クラス)、着差、斤量から
    馬の「パフォーマンス・レイティング」および「最高/近走レイティング」を自動算出するクラス
    """

    # レースクラス・グレード別 基準レイティング (1着相当値)
    BASE_RATINGS = {
        "G1_JPN1_S1": 112.0,        # G1, Jpn1, S1, 東京大賞典, 全日本2歳優駿, 帝王賞 等
        "G2_G3_JPN2_JPN3_S2": 105.0,   # G2, G3, Jpn2, Jpn3, S2, 勝島王冠, 黒船賞 等
        "OP_LISTED_S3": 97.0,       # OP, リステッド, L, S3, 報知オールスターC 等
        "CLASS_3_A": 90.0,          # JRA 3勝クラス(1600万), 地方A級(A1, A2)
        "CLASS_2_B": 82.0,          # JRA 2勝クラス(1000万), 地方B級(B1, B2, B3)
        "CLASS_1_C": 74.0,          # JRA 1勝クラス(500万), 地方C級(C1, C2, C3)
        "MAIDEN_NEW": 68.0,         # 未勝利, 新馬
    }

    @classmethod
    def get_base_rating(cls, race_name: str, race_grade: str, race_class: str) -> float:
        """レース情報から基準レイティング(1着相当値)を判定"""
        name_upper = str(race_name or "").upper()
        grade_upper = str(race_grade or "").upper()
        class_upper = str(race_class or "").upper()
        full_text = f"{name_upper} {grade_upper} {class_upper}"

        # 1. G1 / Jpn1 / S1
        if any(g in full_text for g in [
            "G1", "G 1", "JPN1", "S1", "S 1", "東京大賞典", "全日本2歳", "帝王賞",
            "JBCクラシック", "JBCスプリント", "JBCレディスクラシック", "ジャパンダート",
            "羽田盃", "東京ダービー", "川崎記念", "かしわ記念", "マイルCS南部杯", "有馬記念",
            "日本ダービー", "ジャパンカップ", "宝塚記念", "天皇賞", "安田記念", "マイルCS",
            "スプリンターズ", "高松宮記念", "フェブラリー", "チャンピオンズ"
        ]):
            return cls.BASE_RATINGS["G1_JPN1_S1"]

        # 2. G2 / G3 / Jpn2 / Jpn3 / S2
        if any(g in full_text for g in [
            "G2", "G3", "G 2", "G 3", "JPN2", "JPN3", "S2", "S 2", "勝島王冠", "クラスター",
            "黒船賞", "マーキュリー", "白山大賞典", "日本テレビ盃", "ダイオライト", "東京記念",
            "レディスプレリュード", "兵庫GT", "かきつばた", "サマーチャンピオン", "プロキオン", "武蔵野",
            "みやこ", "根岸", "平安", "東海", "アンタレス", "エルム", "シリウス"
        ]):
            return cls.BASE_RATINGS["G2_G3_JPN2_JPN3_S2"]

        # 3. 重賞 (一般/S3) / OP / リステッド
        if any(g in full_text for g in ["重賞", "S3", "S 3", "オープン", "OP", "リステッド", " (L)", "（L）"]):
            return cls.BASE_RATINGS["OP_LISTED_S3"]

        # 4. 3勝クラス / A級
        if any(g in full_text for g in ["3勝", "1600万", "A1", "A2", "A級", "A 1", "A 2"]):
            return cls.BASE_RATINGS["CLASS_3_A"]

        # 5. 2勝クラス / B級
        if any(g in full_text for g in ["2勝", "1000万", "B1", "B2", "B3", "B級", "B 1", "B 2", "B 3"]):
            return cls.BASE_RATINGS["CLASS_2_B"]

        # 6. 1勝クラス / C級
        if any(g in full_text for g in ["1勝", "500万", "C1", "C2", "C3", "C級", "C 1", "C 2", "C 3"]):
            return cls.BASE_RATINGS["CLASS_1_C"]

        # 7. 未勝利 / 新馬
        if any(g in full_text for g in ["未勝利", "新馬"]):
            return cls.BASE_RATINGS["MAIDEN_NEW"]

        # デフォルト(判定不能な平場等)
        return cls.BASE_RATINGS["CLASS_1_C"]

    @classmethod
    def calculate_race_performance_rating(cls, race_row: Dict[str, Any]) -> Optional[float]:
        """過去1走のデータから走破パフォーマンスレイティングを計算"""
        r_name = str(race_row.get("レース名", "") or race_row.get("race_name", "") or race_row.get("R名", ""))
        r_grade = str(race_row.get("グレード", "") or race_row.get("race_grade", "") or race_row.get("grade", ""))
        r_class = str(race_row.get("クラス", "") or race_row.get("条件", "") or race_row.get("race_class", ""))

        base_rating = cls.get_base_rating(r_name, r_grade, r_class)

        # 着差 (秒)
        td_str = str(race_row.get("着差", "") or race_row.get("タイム差", "") or "0.0")
        try:
            td_val = float(re.sub(r"[^0-9.]", "", td_str))
        except ValueError:
            td_val = 0.0

        # 着順チェック (着差データ不備の場合の補正)
        r_str = str(race_row.get("着順", "1"))
        if r_str.isdigit():
            rank = int(r_str)
            if rank > 1 and td_val == 0.0:
                td_val = (rank - 1) * 0.2

        margin_penalty = min(20.0, td_val * 10.0)

        # 斤量補正 (基準57kg)
        w_str = str(race_row.get("斤量", "") or race_row.get("weight_carried", "") or "57.0")
        try:
            w_val = float(re.sub(r"[^0-9.]", "", w_str))
        except ValueError:
            w_val = 57.0
        weight_adj = (w_val - 57.0) * 1.0

        perf_rating = base_rating - margin_penalty + weight_adj
        return round(perf_rating, 1)

    @classmethod
    def calculate_horse_rating_profile(cls, history: List[Dict[str, Any]]) -> Dict[str, Any]:
        """馬の過去走履歴から Peak Rating / Recent Average Rating を計算"""
        if not history:
            return {"peak_rating": 70.0, "recent_rating": 70.0, "history_ratings": []}

        ratings = []
        for row in history[:10]:
            r_val = cls.calculate_race_performance_rating(row)
            if r_val is not None:
                ratings.append(r_val)

        if not ratings:
            return {"peak_rating": 70.0, "recent_rating": 70.0, "history_ratings": []}

        peak_rating = max(ratings)
        recent_3 = ratings[:3]
        recent_rating = round(sum(recent_3) / len(recent_3), 1)

        return {
            "peak_rating": peak_rating,
            "recent_rating": recent_rating,
            "history_ratings": ratings
        }
