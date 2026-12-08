"""
src/core/simulator/utils.py
シミュレータ共通ユーティリティ関数群モジュール
"""

import re
from typing import Any, Dict, List, Optional, Tuple


def extract_date_digits(date_val: Any) -> str:
    """日付文字列または数値から8桁（または抽出できる桁）の数字文字列を取得"""
    if not date_val:
        return ""
    s_val = str(date_val).strip()
    digits = "".join(filter(str.isdigit, s_val))
    return digits[:8] if len(digits) >= 8 else digits


def filter_past_history(
    history: List[Dict[str, Any]],
    target_date_val: str,
    target_race_id: str = ""
) -> List[Dict[str, Any]]:
    """
    対象レースの日付・レースIDより未来（または当日同一レース）の成績を除外するフィルタ関数（データリーク防止）
    """
    if not history:
        return []
    target_date_norm = extract_date_digits(target_date_val)
    target_race_id_norm = str(target_race_id).strip()

    filtered = []
    for h_row in history:
        if not isinstance(h_row, dict):
            continue
        row_race_id = str(
            h_row.get("race_id", "")
            or h_row.get("race_id_str", "")
            or h_row.get("RID", "")
        ).strip()
        if target_race_id_norm and row_race_id and row_race_id == target_race_id_norm:
            continue

        row_date_raw = (
            h_row.get("日付")
            or h_row.get("date")
            or h_row.get("開催日")
            or h_row.get("target_date")
            or h_row.get("race_date")
            or ""
        )
        row_date_norm = extract_date_digits(row_date_raw)

        if len(row_date_norm) == 8 and len(target_date_norm) == 8:
            if row_date_norm >= target_date_norm:
                continue

        filtered.append(h_row)
    return filtered


def normalize_horse_history(raw_history: List[Any]) -> List[Dict[str, Any]]:
    """
    馬の過去戦績形式（List[List] または List[Dict]）を List[Dict] に正規化
    """
    if not raw_history:
        return []
    cleaned = []
    # Case A: List[List] format (where raw_history[0] is header row)
    if isinstance(raw_history, list) and len(raw_history) >= 1 and isinstance(raw_history[0], (list, tuple)):
        header = [str(col).strip() for col in raw_history[0]]
        for row in raw_history[1:]:
            if isinstance(row, (list, tuple)):
                row_dict = {}
                for col_name, val in zip(header, row):
                    row_dict[col_name] = str(val).strip() if val is not None else ""
                cleaned.append(row_dict)
    # Case B: List[Dict] format
    elif isinstance(raw_history, list):
        for h in raw_history:
            if isinstance(h, dict):
                cleaned.append(h)
    return cleaned


def extract_last_corner_pos(passing_order: Any) -> Optional[int]:
    """通過順位文字列（例: '3-3-2-1'）から最終コーナー通過順位を抽出"""
    if not passing_order:
        return None
    s_val = str(passing_order).strip()
    if not s_val or s_val in ["-", "データなし", "nan"]:
        return None
    parts = s_val.split("-")
    last_part = parts[-1].strip()
    m = re.search(r"\d+", last_part)
    if m:
        try:
            return int(m.group(0))
        except ValueError:
            return None


def normalize_track_type(race_type: Any) -> str:
    """レース種別（芝・ダート・障害）の正規化"""
    s = str(race_type or "")
    if "芝" in s:
        return "芝"
    elif "ダ" in s or "ダート" in s:
        return "ダート"
    elif "障" in s or "障害" in s:
        return "障害"
    return "ダート"


def time_to_seconds(time_str: Any) -> Optional[float]:
    """タイム文字列 (例: '1:34.5' や '94.5') を秒数 (float) に変換"""
    if not time_str or str(time_str).strip() in ["-", "データなし", "nan"]:
        return None
    s = str(time_str).strip()
    try:
        if ":" in s:
            parts = s.split(":")
            return float(parts[0]) * 60.0 + float(parts[1])
        return float(s)
    except (ValueError, TypeError):
        return None


def seconds_to_time(sec: Any) -> Optional[str]:
    """秒数 (float) をタイム文字列 (例: '1:34.5') に変換"""
    if sec is None or str(sec).strip() in ["", "-"]:
        return None
    try:
        s_float = float(sec)
        m = int(s_float // 60)
        s = s_float % 60
        if m > 0:
            return f"{m}:{s:04.1f}"
        return f"{s:.1f}"
    except (ValueError, TypeError):
        return None


def determine_axis_confidence_rank(
    top_score: float,
    second_score: float,
    third_score: Optional[float] = None,
    fifth_score: Optional[float] = None,
) -> Tuple[str, str]:
    """
    1位(◎)のスコアおよび2位(○)・3位(▲)・5位とのスコア差から軸信頼度ランク ('S', 'A', 'B', 'C') とラベルを判定
    """
    score_gap_1_2 = round(top_score - second_score, 1)
    t_score = third_score if third_score is not None else (second_score - 3.0)
    f_score = fifth_score if fifth_score is not None else (top_score - 10.0)
    score_gap_2_3 = round(second_score - t_score, 1)
    score_gap_1_5 = round(top_score - f_score, 1)

    if score_gap_1_2 >= 3.0 or (top_score >= 75.0 and score_gap_1_2 >= 2.0):
        return "S", "【Sランク】鉄板軸 (圧倒的一強)"
    elif (score_gap_1_2 >= 1.5) or (score_gap_1_2 <= 1.5 and score_gap_2_3 >= 1.5):
        return "A", "【Aランク】有力軸 (◎○一騎討ち/上位有力)"
    elif score_gap_1_2 <= 2.0 and (score_gap_2_3 < 1.5 or score_gap_1_5 <= 5.0):
        return "C", "【Cランク】混戦軸 (軸崩れ警戒)"
    else:
        return "B", "【Bランク】標準軸 (展開次第)"
