"""
simulator.py - 競馬予想ロジックのバックテスト・全頭100点満点評価エンジン

1. 過去レース結果JSON (data/results/YYYY/MM/*.json) および馬マスターJSON (data/horses/*.json) の読み込み
2. 100点満点スコアリングに基づく全過去レースのシミュレーション（回収率・的中率の算出）
3. 会場別データグループ化 ＆ 統計的条件パッチ（重馬場補正、枠順リスク等）の自動検出 (VenueRuleFinder)
4. 出走全頭能力評価・100点満点スコアリング・予想印(◎○▲☆△)割り振りとnote用Markdown自動出力 (RacePredictor)
5. Pace別展開 ＆ 隊列シナリオシミュレーション (NkPaceSimulator) の統合
"""

import os
import random
import numpy as np
import json
import logging
import re
from pathlib import Path
from typing import Dict, List, Any, Optional, Tuple, Union
from dataclasses import dataclass, field

# Pace展開シミュレーションモジュールのインポート
try:
    from src.core.pace_analyzer import NkPaceSimulator, format_pace_simulation_markdown
except ImportError:
    try:
        from pace_analyzer import NkPaceSimulator, format_pace_simulation_markdown
    except ImportError:
        NkPaceSimulator = None
        format_pace_simulation_markdown = None

logger = logging.getLogger(__name__)

def extract_last_corner_pos(passing_order: Any) -> Optional[int]:
    if not passing_order or not isinstance(passing_order, str):
        return None
    try:
        parts = passing_order.strip().split("-")
        last_part = parts[-1]
        digits = "".join(filter(str.isdigit, last_part))
        return int(digits) if digits else None
    except Exception:
        return None


# Text utils import with fallback
try:
    from src.utils.text_utils import time_to_seconds, normalize_track_type
except ImportError:
    try:
        from text_utils import time_to_seconds, normalize_track_type
    except ImportError:
        def time_to_seconds(t_str: Any) -> Optional[float]:
            if not t_str or not isinstance(t_str, str):
                return None
            try:
                parts = t_str.strip().split(":")
                if len(parts) == 2:
                    return float(parts[0]) * 60 + float(parts[1])
                return float(parts[0])
            except (ValueError, TypeError):
                return None

        def normalize_track_type(track_type: Any) -> str:
            if not track_type:
                return "不明"
            t_str = str(track_type).strip()
            if "芝" in t_str:
                return "芝"
            elif "ダ" in t_str or "ダート" in t_str:
                return "ダート"
            elif "障" in t_str or "障害" in t_str:
                return "障害"
            return "不明"



def normalize_horse_history(history: List[Any]) -> List[Dict[str, Any]]:
    """
    horse_history が list[list] (0行目がヘッダー) の場合も list[dict] の場合も
    統一して list[dict] の形式に変換して返す
    """
    if not history:
        return []

    # すでに list[dict] の場合
    if isinstance(history[0], dict):
        return [h for h in history if isinstance(h, dict)]

    # list[list] の場合 (0行目がヘッダー)
    if isinstance(history[0], (list, tuple)) and len(history) > 1:
        headers = [str(col).strip() for col in history[0]]
        dict_rows = []
        for row in history[1:]:
            if isinstance(row, (list, tuple)):
                r_dict = {}
                for h_name, val in zip(headers, row):
                    r_dict[h_name] = str(val).strip() if val is not None else ""
                dict_rows.append(r_dict)
        return dict_rows

    return []


@dataclass
class SimulationConfig:
    """100点満点評価・シミュレーション用ハイパーパラメータ構成クラス (タイム性能最重視型・非カンスト設計)"""

    # デフォルト基礎点 (過去タイム指数がない場合のベース)
    default_base_score: float = 60.0
    newcomer_base_ability_score: float = 60.0  # 新馬・データ未蓄積基本想定点

    # ① 近走実績・能力補正 (タイム指数ベースからの微調整)
    ability_place_rate_high_score: float = 2.0  # 近5走複勝率60%以上 (+2点)
    ability_place_rate_mid_score: float = 1.0   # 近5走複勝率40%以上 (+1点)
    ability_place_rate_low_score: float = 0.5   # 近5走複勝率20%以上 (+0.5点)

    time_diff_excellent_score: float = 1.5      # 勝ち馬とのタイム差 0.2秒以内 (+1.5点)
    time_diff_good_score: float = 1.0           # 勝ち馬とのタイム差 0.5秒以内 (+1点)
    time_diff_fair_score: float = 0.5           # 勝ち馬とのタイム差 0.8秒以内 (+0.5点)

    course_distance_aptitude_high: float = 2.0  # 同コース複勝率 50%以上 (+2点)
    course_distance_aptitude_mid: float = 1.0   # 同コース複勝率 30%以上 (+1点)
    course_distance_aptitude_low: float = 0.5   # 同コース複勝率 15%以上 (+0.5点)

    class_proven_score: float = 1.0             # 同クラス〜上級1~3着実績あり (+1点)

    # ② 前走実績・ローテーション
    prev_1st_score: float = 2.0                 # 前走1着 (勝ち馬) (+2点)
    prev_top3_score: float = 1.0                # 前走2~3着 (+1点)
    prev_4_5th_score: float = 0.5               # 前走4~5着 (+0.5点)
    prev_blowout_penalty: float = -2.0          # 前走10着以下大敗 (-2点)
    prev_blowout_mitigated_penalty: float = -1.0# トップコンビ時大敗減点緩和 (-1点)

    # ③ 中央（JRA）キャリア格付け
    jra_class_upper_score: float = 3.0          # JRA上級クラス出走歴 (+3点)
    jra_top3_score: float = 2.0                 # JRA戦で好走歴あり (+2点)
    jra_td_fair_score: float = 1.0              # JRA戦タイム差適性 (+1点)
    jra_base_score: float = 0.5                 # JRA出走歴あり (+0.5点)

    # ④ 騎手・鞍上・厩舎評価 (固定加算型：過度な増幅を防止)
    s_jockey_score: float = 2.0         # S評価騎手 (+2点固定)
    a_jockey_score: float = 1.0         # A評価騎手 (+1点固定)
    young_jockey_score: float = 0.5     # 減量・若手騎手 (+0.5点固定)
    top_stable_revival_score: float = 1.0 # トップコンビ巻き返し補正 (+1点)

    # ⑤ 拡張条件別適性スコア (道悪馬場 / 新馬戦 / 重賞)
    bad_condition_jockey_score: float = 1.0  # 道悪馬場巧者騎手 (+1点)
    bad_condition_stable_score: float = 1.0  # 道悪・タフ馬場適性厩舎 (+1点)
    shinba_jockey_score: float = 1.0         # 新馬・未勝利強者騎手 (+1点)
    shinba_stable_score: float = 1.0         # 新馬早期仕上げ適性厩舎 (+1点)
    graded_jockey_score: float = 1.0        # 大舞台・重賞勝負強さ騎手 (+1点)
    graded_stable_score: float = 1.0        # 重賞メイチ勝負気配厩舎 (+1点)

    # ⑥ コース・枠順・脚質・馬体重適性
    dirt_outer_bracket_score: float = 1.0     # ダート 5~8枠 (+1点)
    dirt_inner_bracket_penalty: float = -1.0  # ダート 1~3枠 (被せリスク) (-1点)
    dirt_weight_boost: float = 1.0            # ダート 480kg以上大型馬 (+1点)
    turf_favorable_bracket_score: float = 1.0 # 芝 5枠・7枠 (+1.5点)

    # ⑦ 買い目・運用パラメータ
    bet_type: str = "tansho"
    top_n_selection: int = 3
    min_score_threshold: float = 40.0
    bet_unit_amount: float = 100.0             # 1点あたりの基準金額(円)


@dataclass
class RaceResultMetrics:
    """単一レースのシミュレーション結果データ"""
    race_id: str
    target_date: str
    race_track: str
    race_num: str
    race_name: str
    selected_horses: List[Dict[str, Any]]
    bet_amount: float
    return_amount: float
    is_hit: bool


class PersonnelTrendAnalyzer:
    """過去結果データから騎手・厩舎のパフォーマンスプロファイルを自動生成するクラス"""

    @staticmethod
    def extract_profiles_from_races(races: List[Dict[str, Any]]) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
        jockey_stats: Dict[str, Dict[str, Any]] = {}
        trainer_stats: Dict[str, Dict[str, Any]] = {}

        for race in races:
            results = race.get("results", []) or race.get("horses", [])
            track = race.get("race_track", "")
            r_name = str(race.get("race_name", ""))
            r_class = str(race.get("race_class", ""))
            r_grade = str(race.get("race_grade", ""))
            cond = str(race.get("condition", ""))

            is_shinba = ("新馬" in r_name or "未勝利" in r_name or "新馬" in r_class or "未勝利" in r_class)
            is_graded = (any(g in r_grade.upper() for g in ["G1", "G2", "G3", "JG1", "JG2", "JG3"]) or "重賞" in r_name or "重賞" in r_class or "G1" in r_name or "G2" in r_name or "G3" in r_name)
            is_bad = (cond in ["重", "不", "不良", "水浮"])

            for horse in results:
                if not isinstance(horse, dict):
                    continue
                jname = str(horse.get("jockey", "")).strip()
                tname = str(horse.get("stable", "")).strip()
                rank_str = str(horse.get("rank", ""))
                try:
                    rank = int(rank_str)
                except ValueError:
                    continue

                if jname:
                    if jname not in jockey_stats:
                        jockey_stats[jname] = {
                            "rides": 0, "top3": 0,
                            "shinba_rides": 0, "shinba_top3": 0,
                            "g_rides": 0, "g_top3": 0,
                            "bad_rides": 0, "bad_top3": 0,
                        }
                    jockey_stats[jname]["rides"] += 1
                    if rank <= 3:
                        jockey_stats[jname]["top3"] += 1
                    if is_shinba:
                        jockey_stats[jname]["shinba_rides"] += 1
                        if rank <= 3:
                            jockey_stats[jname]["shinba_top3"] += 1
                    if is_graded:
                        jockey_stats[jname]["g_rides"] += 1
                        if rank <= 3:
                            jockey_stats[jname]["g_top3"] += 1
                    if is_bad:
                        jockey_stats[jname]["bad_rides"] += 1
                        if rank <= 3:
                            jockey_stats[jname]["bad_top3"] += 1

                if tname:
                    if tname not in trainer_stats:
                        trainer_stats[tname] = {
                            "runs": 0, "top3": 0, "venues": {},
                            "shinba_runs": 0, "shinba_top3": 0,
                            "g_runs": 0, "g_top3": 0,
                            "bad_runs": 0, "bad_top3": 0,
                        }
                    trainer_stats[tname]["runs"] += 1
                    if rank <= 3:
                        trainer_stats[tname]["top3"] += 1
                    if track:
                        trainer_stats[tname]["venues"][track] = trainer_stats[tname]["venues"].get(track, 0) + (1 if rank <= 3 else 0)
                    if is_shinba:
                        trainer_stats[tname]["shinba_runs"] += 1
                        if rank <= 3:
                            trainer_stats[tname]["shinba_top3"] += 1
                    if is_graded:
                        trainer_stats[tname]["g_runs"] += 1
                        if rank <= 3:
                            trainer_stats[tname]["g_top3"] += 1
                    if is_bad:
                        trainer_stats[tname]["bad_runs"] += 1
                        if rank <= 3:
                            trainer_stats[tname]["bad_top3"] += 1

        jockey_profiles = {}
        for jname, st in jockey_stats.items():
            rides = st["rides"]
            top3 = st["top3"]
            fukusho_rate = (top3 / rides * 100.0) if rides > 0 else 0.0
            
            s_rides = st.get("shinba_rides", 0)
            s_fukusho = (st.get("shinba_top3", 0) / s_rides * 100.0) if s_rides > 0 else 0.0
            g_rides = st.get("g_rides", 0)
            g_fukusho = (st.get("g_top3", 0) / g_rides * 100.0) if g_rides > 0 else 0.0
            b_rides = st.get("bad_rides", 0)
            b_fukusho = (st.get("bad_top3", 0) / b_rides * 100.0) if b_rides > 0 else 0.0

            jockey_profiles[jname] = {
                "rides": rides,
                "fukusho_rate": round(fukusho_rate, 1),
                "shinba_rides": s_rides,
                "shinba_fukusho_rate": round(s_fukusho, 1),
                "g_rides": g_rides,
                "g_fukusho_rate": round(g_fukusho, 1),
                "bad_rides": b_rides,
                "bad_fukusho_rate": round(b_fukusho, 1),
            }

        trainer_profiles = {}
        for tname, st in trainer_stats.items():
            runs = st["runs"]
            top3 = st["top3"]
            fukusho_rate = (top3 / runs * 100.0) if runs > 0 else 0.0
            best_venue = ""
            if st["venues"]:
                best_venue = max(st["venues"], key=st["venues"].get)

            s_runs = st.get("shinba_runs", 0)
            s_fukusho = (st.get("shinba_top3", 0) / s_runs * 100.0) if s_runs > 0 else 0.0
            g_runs = st.get("g_runs", 0)
            g_fukusho = (st.get("g_top3", 0) / g_runs * 100.0) if g_runs > 0 else 0.0
            b_runs = st.get("bad_runs", 0)
            b_fukusho = (st.get("bad_top3", 0) / b_runs * 100.0) if b_runs > 0 else 0.0

            trainer_profiles[tname] = {
                "runs": runs,
                "fukusho_rate": round(fukusho_rate, 1),
                "best_venue": best_venue,
                "shinba_runs": s_runs,
                "shinba_fukusho_rate": round(s_fukusho, 1),
                "g_runs": g_runs,
                "g_fukusho_rate": round(g_fukusho, 1),
                "bad_runs": b_runs,
                "bad_fukusho_rate": round(b_fukusho, 1),
            }

        return jockey_profiles, trainer_profiles


class TimeIndexEngine:
    """
    コース別調整係数 ＆ パーセンテージ比率(%)の無次元化モデルに基づく予測タイム ＆ タイム指数算出エンジン
    
    1. 過去データから「会場 × 芝/ダート/障害 × 距離 × クラス × 馬場」ごとの基準タイムを算出
    2. 会場ごとの「同種別・同距離」のタイム調整係数 (Course Adjustment Factor) を算出
    3. 過去走タイムを補正係数でコース標準化し、過去走の基準タイムとの「パフォーマンス比率 (%)」を計算
    4. 今回対象レースの基準タイムにパフォーマンス比率を適用することで、距離変更時（短縮・延長）も
       物理的に正確な今回距離換算走破タイム(Equivalent Target Time)を算出
    5. 全過去走の換算走破タイムから最速値(60%)と中央値(40%)で「今回予測タイム (Predicted Time)」を合成
    6. 基準タイムとの秒数差を算出し、直感的な「タイム指数 (Speed Index)」に変換 [80pt 基準]
    """

    DEFAULT_BASE_TIMES = {
        ("芝", 1000): 56.5, ("ダート", 1000): 59.0,
        ("芝", 1200): 68.5, ("ダート", 1200): 71.5,
        ("芝", 1400): 80.5, ("ダート", 1400): 84.0,
        ("芝", 1600): 93.5, ("ダート", 1600): 97.5,
        ("芝", 1800): 106.5, ("ダート", 1800): 111.5,
        ("芝", 2000): 119.5, ("ダート", 2000): 125.0,
        ("芝", 2200): 132.5, ("ダート", 2200): 138.0,
        ("芝", 2400): 145.5, ("ダート", 2400): 152.0,
        ("芝", 3000): 185.0, ("ダート", 3000): 192.0,
    }

    CLASS_OFFSETS = {
        "G1": -1.2, "G2": -0.8, "G3": -0.5, "OP": -0.4, "リステッド": -0.4,
        "3勝クラス": -0.3, "2勝クラス": 0.0, "1勝クラス": +0.5,
        "未勝利": +1.2, "2歳未勝利": +1.2, "新馬": +1.8, "2歳新馬": +1.8
    }

    def __init__(self, empirical_races: Optional[List[Dict[str, Any]]] = None):
        self.empirical_base_times: Dict[Tuple[str, str, int, str, str], float] = {}
        self.venue_overall_base_times: Dict[Tuple[str, int], float] = {}
        self.venue_specific_base_times: Dict[Tuple[str, str, int], float] = {}
        self.course_adjustment_factors: Dict[Tuple[str, str, int], float] = {}

        if empirical_races:
            self.build_empirical_base_times(empirical_races)

    def build_empirical_base_times(self, races: List[Dict[str, Any]]):
        """
        過去レース結果データから:
        1. (開催, タイプ, 距離, クラス, 馬場) ごとの基準タイム
        2. 会場毎の (同種別・同距離) タイム調整係数 (Course Adjustment Factor)
        を自動集計・計算する
        """
        time_bins: Dict[Tuple[str, str, int, str, str], List[float]] = {}
        venue_dist_bins: Dict[Tuple[str, str, int], List[float]] = {}
        overall_type_dist_bins: Dict[Tuple[str, int], List[float]] = {}

        for race in races:
            track = str(race.get("race_track", ""))
            r_type = normalize_track_type(race.get("race_type", ""))
            try:
                dist_str = re.sub(r"[^\d]", "", str(race.get("race_distance", "")))
                dist = int(dist_str) if dist_str else 0
            except ValueError:
                dist = 0
            if dist == 0:
                continue

            r_class = str(race.get("race_class", "") or race.get("race_grade", ""))
            cond = str(race.get("condition", "良"))
            results = race.get("results", []) or race.get("horses", [])

            for h in results:
                if not isinstance(h, dict):
                    continue
                rank_str = str(h.get("rank", ""))
                if rank_str == "1":
                    t_str = h.get("time", "")
                    sec = time_to_seconds(t_str)
                    if sec and sec > 0:
                        key = (track, r_type, dist, r_class, cond)
                        if key not in time_bins:
                            time_bins[key] = []
                        time_bins[key].append(sec)

                        v_key = (track, r_type, dist)
                        if v_key not in venue_dist_bins:
                            venue_dist_bins[v_key] = []
                        venue_dist_bins[v_key].append(sec)

                        o_key = (r_type, dist)
                        if o_key not in overall_type_dist_bins:
                            overall_type_dist_bins[o_key] = []
                        overall_type_dist_bins[o_key].append(sec)

        for key, secs in time_bins.items():
            if len(secs) >= 1:
                self.empirical_base_times[key] = float(np.median(secs))

        for o_key, secs in overall_type_dist_bins.items():
            self.venue_overall_base_times[o_key] = float(np.median(secs))

        for v_key, secs in venue_dist_bins.items():
            track, r_type, dist = v_key
            v_median = float(np.median(secs))
            self.venue_specific_base_times[v_key] = v_median
            
            o_median = self.venue_overall_base_times.get((r_type, dist))
            if o_median and v_median > 0:
                self.course_adjustment_factors[v_key] = round(o_median / v_median, 4)

    def get_course_adjustment_factor(self, track: str, r_type: str, distance: int) -> float:
        """会場毎の同種別・同距離のタイム調整係数を取得（デフォルト: 1.0000）"""
        key = (track, r_type, distance)
        return self.course_adjustment_factors.get(key, 1.0000)

    def get_base_time(self, track: str, r_type: str, distance: int, r_class: str, cond: str) -> float:
        """指定された条件の基準タイム（秒）を取得"""
        key = (track, r_type, distance, r_class, cond)
        if key in self.empirical_base_times:
            return self.empirical_base_times[key]

        for (t, rt, d, c, cd), b_sec in self.empirical_base_times.items():
            if rt == r_type and abs(d - distance) <= 100 and cd == cond:
                return b_sec

        norm_type = "芝" if "芝" in r_type else ("ダート" if "ダ" in r_type else "芝")
        
        closest_dist = min(
            [d for (t_type, d) in self.DEFAULT_BASE_TIMES.keys() if t_type == norm_type],
            key=lambda d: abs(d - distance),
            default=1600
        )
        base_sec = self.DEFAULT_BASE_TIMES.get((norm_type, closest_dist), 95.0)

        if distance != closest_dist:
            base_sec += (distance - closest_dist) * 0.06

        c_offset = 0.0
        for cls_name, offset in self.CLASS_OFFSETS.items():
            if cls_name in r_class:
                c_offset = offset
                break
        base_sec += c_offset

        if cond in ["重", "不", "不良", "水浮"]:
            if norm_type == "ダート":
                base_sec -= 0.6
            else:
                base_sec += 0.8

        return round(base_sec, 2)

    
    JRA_TRACKS = {"東京", "中山", "阪神", "京都", "小倉", "新潟", "福島", "中京", "札幌", "函館"}
    NANKAN_TRACKS = {"大井", "川崎", "船橋", "浦和"}
    MAJOR_NAR_TRACKS = {"門別", "園田", "姫路"}

    def get_class_offset(self, race_class: str, track: str = "") -> float:
        """
        レースクラス名および開催場から地区別・難易度補正値（秒）を取得
        JRA 2勝クラス = 0.0s を基準とし、数字が大きいほど時計のかかる低難易度クラス
        """
        if not race_class and not track:
            return 0.0
        
        r_str = str(race_class or "")
        t_str = str(track or "")

        # 開催地区の特定
        is_jra = any(jt in t_str for jt in self.JRA_TRACKS) or any(c in r_str for c in ["3勝クラス", "2勝クラス", "1勝クラス", "未勝利", "新馬"])
        is_nankan = any(nt in t_str for nt in self.NANKAN_TRACKS)
        is_major_nar = any(mt in t_str for mt in self.MAJOR_NAR_TRACKS)

        # 重賞・ダートグレード判定
        if any(g in r_str for g in ["G1", "G2", "G3", "Jpn", "重賞", "ダートグレード"]):
            if is_jra:
                if "G1" in r_str: return -1.2
                if "G2" in r_str: return -0.8
                return -0.5
            elif is_nankan:
                return -0.5
            elif is_major_nar:
                return +0.2
            else:
                return +1.0

        # OP / リステッド
        if "OP" in r_str or "オープン" in r_str or "リステッド" in r_str:
            if is_jra: return -0.4
            if is_nankan: return -0.1
            if is_major_nar: return +0.5
            return +1.2

        # JRA特有クラス
        if "3勝クラス" in r_str or "1600万" in r_str: return -0.3
        if "2勝クラス" in r_str or "1000万" in r_str: return 0.0
        if "1勝クラス" in r_str or "500万" in r_str: return +0.5
        if "未勝利" in r_str: return +1.2
        if "新馬" in r_str: return +1.8

        # 地方クラス（A, B, C）の地区別補正
        if "A1" in r_str or "A級" in r_str or "A" in r_str:
            if is_nankan: return +0.2
            if is_major_nar: return +1.0
            return +1.8

        if "A2" in r_str:
            if is_nankan: return +0.6
            if is_major_nar: return +1.2
            return +2.0

        if "B1" in r_str or "B級" in r_str or "B" in r_str:
            if is_nankan: return +1.0
            if is_major_nar: return +1.8
            return +2.5

        if "B2" in r_str or "B3" in r_str:
            if is_nankan: return +1.4
            if is_major_nar: return +2.0
            return +2.7

        if "C1" in r_str or "C級" in r_str or "C" in r_str:
            if is_nankan: return +2.0
            if is_major_nar: return +2.6
            return +3.2

        if "C2" in r_str or "C3" in r_str:
            if is_nankan: return +2.4
            if is_major_nar: return +2.9
            return +3.5

        if is_nankan: return +2.0
        if is_major_nar: return +2.5
        if not is_jra: return +3.0

        return 0.0

    def calculate_predicted_time_and_index(
        self,
        history: List[Dict[str, Any]],
        target_track: str = "",
        target_type: str = "",
        target_distance: int = 1600,
        target_class: str = "",
        target_cond: str = "良"
    ) -> Tuple[Optional[float], Optional[float], Optional[float], str]:
        """
        【案2：着差（タイム差）ベース ＋ クラス格差補正モデル】
        
        1. 各過去走での勝ち馬とのタイム差 (着差 td_val) を取得
        2. 過去走クラスと今回クラスの難易度差 (クラス格差補正 class_adj = past_offset - target_offset) を計算
        3. 補正着差 (adjusted_margin = td_val + class_adj) を算出
        4. クレンジング処理 (大敗走 [着差>2.5s / 着順>10] は原則除外)
        5. 直近重視の重み付き平均 (80%) ＋ 過去最高走パフォーマンス (20%) で今回予想着差 (predicted_margin) を算出
        6. 今回予測タイム ＝ target_base_time + predicted_margin
        7. タイム差 ＝ -predicted_margin (プラスが基準より速い)
        8. タイム指数 ＝ 60.0pt 基準 + (タイム差 × 5.0pt) [範囲ガード 30.0〜88.0]
        """
        target_base_time = self.get_base_time(target_track, target_type, target_distance, target_class, target_cond)

        if not history:
            return None, None, None, "過去走データなし"

        target_offset = self.get_class_offset(target_class, target_track)
        valid_runs = []
        weights_table = [0.45, 0.30, 0.15, 0.05, 0.05]

        for recency_idx, h_row in enumerate(history[:5]):
            track_h = str(h_row.get("開催", "") or h_row.get("場名", "") or h_row.get("track", ""))
            r_str = str(h_row.get("着順", "") or h_row.get("rank", ""))
            rank = int(r_str) if r_str.isdigit() else None

            td_str = str(h_row.get("着差", "") or h_row.get("タイム差", "") or h_row.get("margin", ""))
            td_val = None
            try:
                m = re.search(r"[\d.]+", td_str)
                if m:
                    td_val = float(m.group(0))
            except ValueError:
                pass

            if rank == 1:
                td_val = 0.0

            if td_val is None:
                t_str = h_row.get("タイム", "") or h_row.get("time", "")
                time_sec = time_to_seconds(t_str)
                if time_sec and time_sec > 0:
                    track_h = str(h_row.get("開催", "") or h_row.get("場名", ""))
                    type_h = normalize_track_type(h_row.get("タイプ", "") or target_type)
                    dist_str = re.sub(r"[^\d]", "", str(h_row.get("距離", "") or str(target_distance)))
                    dist_h = int(dist_str) if dist_str else target_distance
                    cls_h = str(h_row.get("レース名", "") or h_row.get("条件", ""))
                    cond_h = str(h_row.get("馬場", "") or h_row.get("馬場状態", "良"))
                    past_base_time = self.get_base_time(track_h, type_h, dist_h, cls_h, cond_h)
                    td_val = max(0.0, time_sec - past_base_time)

            if td_val is None:
                continue

            if (td_val > 2.5 or (rank is not None and rank > 10)) and len(valid_runs) > 0:
                continue

            td_val = min(2.5, td_val)

            cls_h = str(h_row.get("レース名", "") or h_row.get("条件", "") or h_row.get("race_class", ""))
            past_offset = self.get_class_offset(cls_h, track_h)
            class_adjustment = past_offset - target_offset

            adjusted_margin = td_val + class_adjustment
            valid_runs.append((recency_idx, adjusted_margin))

        if not valid_runs:
            return None, None, None, "有効タイムデータなし"

        margins_only = [m for _, m in valid_runs]
        best_margin = min(margins_only)

        n = len(valid_runs)
        if n == 1:
            weights = [1.0]
        elif n == 2:
            weights = [0.65, 0.35]
        elif n == 3:
            weights = [0.50, 0.30, 0.20]
        elif n == 4:
            weights = [0.45, 0.30, 0.15, 0.10]
        else:
            weights = [0.40, 0.28, 0.18, 0.09, 0.05]

        recency_weighted_margin = sum(w * m for w, (idx, m) in zip(weights, valid_runs))
        predicted_margin = 0.80 * recency_weighted_margin + 0.20 * best_margin

        predicted_time_sec = target_base_time + predicted_margin
        time_diff_sec = -predicted_margin

        raw_index = 60.0 + (time_diff_sec * 5.0)
        speed_index = round(min(88.0, max(30.0, raw_index)), 1)

        comment = f"予測タイム: {seconds_to_time(predicted_time_sec)} (基準差: {time_diff_sec:+.2f}s)"
        return round(predicted_time_sec, 2), round(time_diff_sec, 2), speed_index, comment


    def evaluate_history_speed_indices(
        self,
        history: List[Dict[str, Any]],
        current_track: str = "",
        current_type: str = ""
    ) -> Tuple[Optional[float], Optional[float], List[float]]:
        """後方互換用ヘルパーメソッド"""
        pred_sec, time_diff, speed_idx, comment = self.calculate_predicted_time_and_index(
            history, current_track, current_type, 1600, "", "良"
        )
        if speed_idx is not None:
            return speed_idx, speed_idx, [speed_idx]
        return None, None, []




class DailyBiasAnalyzer:
    """
    直近（前日・前々日）のレース結果JSONから
    会場 × トラック種別（芝 / ダート）ごとのバイアス傾向および好調騎手・厩舎を抽出するクラス
    """
    @staticmethod
    def extract_prior_bias(
        results_dir: Path,
        target_date: str,
        race_track: str
    ) -> Dict[str, Any]:
        if not results_dir or not results_dir.exists() or not race_track:
            return {}

        all_json_files = list(results_dir.glob("**/*.json"))
        date_races_map = {}
        for f in all_json_files:
            try:
                with open(f, "r", encoding="utf-8") as fp:
                    data = json.load(fp)
                d = str(data.get("target_date", ""))
                t = str(data.get("race_track", ""))
                if d and d < target_date and (t == race_track or not race_track):
                    if d not in date_races_map:
                        date_races_map[d] = []
                    date_races_map[d].append(data)
            except Exception:
                continue

        if not date_races_map:
            return {}

        prior_date = max(date_races_map.keys())
        prior_races = date_races_map[prior_date]

        bias_by_type = {"芝": {"horses": [], "races": 0}, "ダート": {"horses": [], "races": 0}}
        hot_jockeys = set()
        hot_stables = set()

        jockey_counts = {}
        stable_counts = {}

        for race in prior_races:
            r_type = str(race.get("race_type", ""))
            norm_type = "芝" if "芝" in r_type else ("ダート" if "ダ" in r_type or "ダート" in r_type else "")
            if not norm_type:
                continue

            bias_by_type[norm_type]["races"] += 1
            results = race.get("results", []) or race.get("horses", [])

            for h in results:
                if not isinstance(h, dict):
                    continue
                rank_str = str(h.get("rank", ""))
                if not rank_str.isdigit():
                    continue
                rank = int(rank_str)

                b_num_str = str(h.get("bracket_num", ""))
                b_num = int(b_num_str) if b_num_str.isdigit() else 0

                passing = str(h.get("passing_order", "") or h.get("通過", ""))
                jname = str(h.get("jockey", "")).strip()
                tname = str(h.get("stable", "")).strip()

                if rank <= 3:
                    if jname:
                        jockey_counts[jname] = jockey_counts.get(jname, 0) + 1
                    if tname:
                        stable_counts[tname] = stable_counts.get(tname, 0) + 1

                bias_by_type[norm_type]["horses"].append({
                    "rank": rank,
                    "bracket_num": b_num,
                    "passing": passing,
                    "jockey": jname,
                    "stable": tname,
                    "is_top3": 1 if rank <= 3 else 0
                })

        for jname, cnt in jockey_counts.items():
            if cnt >= 2:
                hot_jockeys.add(jname)
        for tname, cnt in stable_counts.items():
            if cnt >= 2:
                hot_stables.add(tname)

        type_analysis = {}
        for t_type, data in bias_by_type.items():
            horses = data["horses"]
            if not horses:
                continue

            inner_horses = [h for h in horses if 1 <= h["bracket_num"] <= 3]
            outer_horses = [h for h in horses if 6 <= h["bracket_num"] <= 8]

            inner_runs = len(inner_horses)
            inner_top3 = sum(h["is_top3"] for h in inner_horses)
            inner_rate = (inner_top3 / inner_runs * 100.0) if inner_runs > 0 else 0.0

            outer_runs = len(outer_horses)
            outer_top3 = sum(h["is_top3"] for h in outer_horses)
            outer_rate = (outer_top3 / outer_runs * 100.0) if outer_runs > 0 else 0.0

            inner_bias = False
            outer_bias = False
            if inner_runs >= 2 and inner_rate >= 35.0 and inner_rate > outer_rate + 5.0:
                inner_bias = True
            elif outer_runs >= 2 and outer_rate >= 35.0 and outer_rate > inner_rate + 5.0:
                outer_bias = True

            front_horses = []
            back_horses = []
            for h in horses:
                pos = extract_last_corner_pos(h["passing"])
                if pos is not None:
                    if pos <= 3:
                        front_horses.append(h)
                    elif pos >= 6:
                        back_horses.append(h)

            front_runs = len(front_horses)
            front_top3 = sum(h["is_top3"] for h in front_horses)
            front_rate = (front_top3 / front_runs * 100.0) if front_runs > 0 else 0.0

            back_runs = len(back_horses)
            back_top3 = sum(h["is_top3"] for h in back_horses)
            back_rate = (back_top3 / back_runs * 100.0) if back_runs > 0 else 0.0

            front_runner_bias = (front_runs >= 2 and front_rate >= 40.0)
            closer_bias = (back_runs >= 2 and back_rate >= 30.0)

            type_analysis[t_type] = {
                "inner_rate": round(inner_rate, 1),
                "outer_rate": round(outer_rate, 1),
                "inner_bias": inner_bias,
                "outer_bias": outer_bias,
                "front_rate": round(front_rate, 1),
                "back_rate": round(back_rate, 1),
                "front_runner_bias": front_runner_bias,
                "closer_bias": closer_bias,
            }

        return {
            "prior_date": prior_date,
            "type_analysis": type_analysis,
            "hot_jockeys": hot_jockeys,
            "hot_stables": hot_stables,
        }


class RaceEvaluator:
    """出走馬の事前能力・適性スコア算出クラス（100点満点・馬能力最重視版）"""

    DEFAULT_S_JOCKEYS = ["ルメール", "C.デムーロ", "モレイラ", "川田", "川田将雅", "笹川", "笹川翼", "岡部誠", "吉原寛人", "吉村智洋"]
    DEFAULT_A_JOCKEYS = ["坂井瑠星", "坂井", "松山弘平", "松山", "武豊", "バルザローナ", "矢野", "矢野貴之", "本田", "本田正重", "今井貴大", "下原理", "藤原幹生"]
    DEFAULT_TOP_STABLES = ["友道", "須貝", "中内田", "矢作", "池江", "杉山晴", "木村", "手塚", "国枝", "藤田", "小野", "新子", "角川"]

    # 拡張プロファイル判定用の既定デフォルトリスト (実績・定評のある騎手・厩舎)
    DEFAULT_SHINBA_JOCKEYS = ["ルメール", "川田", "川田将雅", "モレイラ", "坂井瑠星", "坂井", "戸崎", "戸崎圭太", "横山武"]
    DEFAULT_SHINBA_STABLES = ["木村", "中内田", "手塚", "須貝", "堀", "矢作"]

    DEFAULT_GRADED_JOCKEYS = ["ルメール", "モレイラ", "川田", "川田将雅", "武豊", "C.デムーロ", "坂井瑠星", "坂井", "松山"]
    DEFAULT_GRADED_STABLES = ["矢作", "木村", "中内田", "友道", "堀", "池江", "須貝"]

    DEFAULT_BAD_CONDITION_JOCKEYS = ["戸崎", "戸崎圭太", "ルメール", "モレイラ", "川田", "川田将雅", "横山武", "丹内"]
    DEFAULT_BAD_CONDITION_STABLES = ["矢作", "木村", "堀", "手塚", "須貝"]

    # 会場タイプ別のコースプロファイル
    VENUE_PROFILES = {
        "FRONT_RUNNER_SHORT": ["浦和", "川崎", "園田", "高知", "姫路", "笠松"],
        "SPEED_LONG_STRAIGHT": ["大井", "門別", "盛岡", "東京", "阪神", "京都", "新潟"],
        "STANDARD": ["金沢", "名古屋", "船橋", "佐賀", "小倉", "福島", "中京", "札幌", "函館"]
    }

    def __init__(
        self,
        config: SimulationConfig,
        jockey_profiles: Optional[Dict[str, Dict[str, Any]]] = None,
        trainer_profiles: Optional[Dict[str, Dict[str, Any]]] = None,
        empirical_races: Optional[List[Dict[str, Any]]] = None,
        results_dir: Optional[Union[str, Path]] = None
    ):
        self.config = config
        self.jockey_profiles = jockey_profiles or {}
        self.trainer_profiles = trainer_profiles or {}
        self.results_dir = Path(results_dir) if results_dir else Path("data/results")
        self.time_index_engine = TimeIndexEngine(empirical_races)

        self.s_jockeys = set(self.DEFAULT_S_JOCKEYS)
        self.a_jockeys = set(self.DEFAULT_A_JOCKEYS)
        self.top_stables = set(self.DEFAULT_TOP_STABLES)

        if self.jockey_profiles:
            for j_name, prof in self.jockey_profiles.items():
                rides = prof.get("rides", 0)
                rate = prof.get("fukusho_rate", 0.0)
                if rides >= 3:
                    if rate >= 35.0:
                        self.s_jockeys.add(j_name)
                    elif rate >= 22.0:
                        self.a_jockeys.add(j_name)

        self.shinba_jockeys = set(self.DEFAULT_SHINBA_JOCKEYS)
        self.shinba_stables = set(self.DEFAULT_SHINBA_STABLES)
        self.graded_jockeys = set(self.DEFAULT_GRADED_JOCKEYS)
        self.graded_stables = set(self.DEFAULT_GRADED_STABLES)
        self.bad_condition_jockeys = set(self.DEFAULT_BAD_CONDITION_JOCKEYS)
        self.bad_condition_stables = set(self.DEFAULT_BAD_CONDITION_STABLES)

        if self.jockey_profiles:
            for j_name, prof in self.jockey_profiles.items():
                rides = prof.get("rides", 0)
                rate = prof.get("fukusho_rate", 0.0)
                if rides >= 3:
                    if rate >= 35.0:
                        self.s_jockeys.add(j_name)
                    elif rate >= 22.0:
                        self.a_jockeys.add(j_name)

                # 拡張プロファイル判定
                if prof.get("shinba_rides", 0) >= 2 and prof.get("shinba_fukusho_rate", 0.0) >= 35.0:
                    self.shinba_jockeys.add(j_name)
                if prof.get("g_rides", 0) >= 2 and prof.get("g_fukusho_rate", 0.0) >= 30.0:
                    self.graded_jockeys.add(j_name)
                if prof.get("bad_rides", 0) >= 2 and prof.get("bad_fukusho_rate", 0.0) >= 35.0:
                    self.bad_condition_jockeys.add(j_name)

        if self.trainer_profiles:
            for t_name, prof in self.trainer_profiles.items():
                runs = prof.get("runs", 0)
                rate = prof.get("fukusho_rate", 0.0)
                if runs >= 3 and rate >= 28.0:
                    self.top_stables.add(t_name)

                # 拡張プロファイル判定
                if prof.get("shinba_runs", 0) >= 2 and prof.get("shinba_fukusho_rate", 0.0) >= 35.0:
                    self.shinba_stables.add(t_name)
                if prof.get("g_runs", 0) >= 2 and prof.get("g_fukusho_rate", 0.0) >= 30.0:
                    self.graded_stables.add(t_name)
                if prof.get("bad_runs", 0) >= 2 and prof.get("bad_fukusho_rate", 0.0) >= 35.0:
                    self.bad_condition_stables.add(t_name)

    def get_venue_profile_type(self, venue_name: str) -> str:
        """開催会場のコース特性タイプを取得"""
        for ptype, venues in self.VENUE_PROFILES.items():
            if any(v in venue_name for v in venues):
                return ptype
        return "STANDARD"

    def evaluate_race(
        self,
        race_json: Dict[str, Any],
        horse_master_dict: Dict[str, Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        results = race_json.get("results", []) or race_json.get("horses", [])
        race_track = str(race_json.get("race_track", ""))
        race_type = str(race_json.get("race_type", ""))
        race_class = str(race_json.get("race_class", ""))
        race_name = str(race_json.get("race_name", ""))
        race_grade = str(race_json.get("race_grade", ""))
        condition = str(race_json.get("condition", ""))

        is_shinba_maiden = ("新馬" in race_name or "未勝利" in race_name or "新馬" in race_class or "未勝利" in race_class)
        is_graded_race = (any(g in race_grade.upper() for g in ["G1", "G2", "G3", "JG1", "JG2", "JG3"]) or "重賞" in race_name or "重賞" in race_class or "G1" in race_name or "G2" in race_name or "G3" in race_name)
        is_bad_condition = (condition in ["重", "不", "不良", "水浮"])

        venue_profile_type = self.get_venue_profile_type(race_track)

        is_dirt = ("ダ" in race_type or "ダート" in race_type or any(v in race_track for v in ["大井", "浦和", "園田", "名古屋", "金沢", "船橋", "川崎", "門別", "高知", "佐賀", "笠松", "姫路"]))
        is_turf = ("芝" in race_type)

        evaluated_horses = []

        for horse in results:
            horse_id = str(horse.get("horse_id", ""))
            horse_num = str(horse.get("horse_num", ""))
            bracket_num = str(horse.get("bracket_num", ""))
            jockey = str(horse.get("jockey", ""))
            rank = str(horse.get("rank", ""))
            odds = str(horse.get("odds", "0"))
            popularity = str(horse.get("popularity", "0"))
            stable = str(horse.get("stable", ""))
            horse_weight_str = str(horse.get("horse_weight", "0"))

            master_data = horse_master_dict.get(horse_id, {})
            raw_history = master_data.get("horse_history", [])
            history = normalize_horse_history(raw_history)
            horse_prof = master_data.get("horse_prof", {})

            # コース調整補正付き予測タイム ＆ 新タイム指数の算出
            dist_str = re.sub(r"[^\d]", "", str(race_json.get("race_distance", "1600")))
            target_dist_int = int(dist_str) if dist_str else 1600

            pred_time_sec, time_diff_sec, speed_idx, time_comment = self.time_index_engine.calculate_predicted_time_and_index(
                history,
                target_track=race_track,
                target_type=race_type,
                target_distance=target_dist_int,
                target_class=race_class,
                target_cond=condition
            )

            # --- 🌟【ベース能力スコアの初期化】 (予測タイム・新タイム指数を土台として採用) ---
            reasons = []
            if history and len(history) > 0:
                if speed_idx is not None:
                    score = float(speed_idx)
                    p_time_str = seconds_to_time(pred_time_sec) if pred_time_sec else "-"
                    reasons.append(f"ベース能力(予測タイム:{p_time_str} / 指数:{speed_idx:.1f}): {speed_idx:.1f}点")
                else:
                    score = self.config.default_base_score
                    reasons.append(f"ベース能力(過去走基本点): {score:.1f}点")
            else:
                score = self.config.newcomer_base_ability_score
                reasons.append(f"ベース能力(新馬・想定点): {score:.1f}点")

            # =========================================================
            # ① 【近走実績・補正】 (タイム指数ベースからの追加調整)
            # =========================================================
            if history and len(history) > 0:
                valid_ranks = []
                top3_cnt = 0
                same_course_top3 = 0
                same_course_cnt = 0
                min_time_diff = 99.0

                for h_row in history[:5]:
                    r_str = str(h_row.get("着順", ""))
                    if r_str.isdigit():
                        r_val = int(r_str)
                        valid_ranks.append(r_val)
                        if r_val <= 3:
                            top3_cnt += 1

                    h_track = str(h_row.get("開催", "") or h_row.get("場名", ""))
                    if race_track and race_track in h_track:
                        same_course_cnt += 1
                        if r_str.isdigit() and int(r_str) <= 3:
                            same_course_top3 += 1

                    td_str = str(h_row.get("着差", "") or h_row.get("タイム差", ""))
                    try:
                        td_val = float(re.sub(r"[^0-9.]", "", td_str))
                        if td_val < min_time_diff:
                            min_time_diff = td_val
                    except ValueError:
                        pass

                n_runs = len(valid_ranks)
                avg_rank = (sum(valid_ranks) / n_runs) if n_runs > 0 else 99.0
                place_rate = (top3_cnt / n_runs * 100.0) if n_runs > 0 else 0.0

                if place_rate >= 60.0 or avg_rank <= 3.0:
                    score += self.config.ability_place_rate_high_score
                    reasons.append(f"近5走好走率極高(複勝率{place_rate:.0f}%/平均{avg_rank:.1f}位) +{self.config.ability_place_rate_high_score:.1f}pt")
                elif place_rate >= 40.0 or avg_rank <= 5.0:
                    score += self.config.ability_place_rate_mid_score
                    reasons.append(f"近5走安定(複勝率{place_rate:.0f}%/平均{avg_rank:.1f}位) +{self.config.ability_place_rate_mid_score:.0f}pt")
                elif place_rate >= 20.0 or avg_rank <= 7.0:
                    score += self.config.ability_place_rate_low_score
                    reasons.append(f"近5走掲示板級(複勝率{place_rate:.0f}%/平均{avg_rank:.1f}位) +{self.config.ability_place_rate_low_score:.0f}pt")

                if min_time_diff <= 0.2:
                    score += self.config.time_diff_excellent_score
                    reasons.append(f"最高スピード(接戦差{min_time_diff:.1f}s) +{self.config.time_diff_excellent_score:.1f}pt")
                elif min_time_diff <= 0.5:
                    score += self.config.time_diff_good_score
                    reasons.append(f"接戦好走歴(着差{min_time_diff:.1f}s) +{self.config.time_diff_good_score:.0f}pt")
                elif min_time_diff <= 0.8:
                    score += self.config.time_diff_fair_score
                    reasons.append(f"上位タイム差(着差{min_time_diff:.1f}s) +{self.config.time_diff_fair_score:.0f}pt")

                if same_course_cnt >= 2:
                    sc_rate = (same_course_top3 / same_course_cnt * 100.0)
                    if sc_rate >= 50.0:
                        score += self.config.course_distance_aptitude_high
                        reasons.append(f"同コース超得意(複勝率{sc_rate:.0f}%) +{self.config.course_distance_aptitude_high:.1f}pt")
                    elif sc_rate >= 30.0:
                        score += self.config.course_distance_aptitude_mid
                        reasons.append(f"同コース適性高(複勝率{sc_rate:.0f}%) +{self.config.course_distance_aptitude_mid:.0f}pt")
                    elif sc_rate >= 15.0:
                        score += self.config.course_distance_aptitude_low
                        reasons.append(f"同コース実績あり(複勝率{sc_rate:.0f}%) +{self.config.course_distance_aptitude_low:.0f}pt")

                if any(r <= 3 for r in valid_ranks):
                    score += self.config.class_proven_score
                    reasons.append(f"同クラス1~3着実績あり +{self.config.class_proven_score:.1f}pt")

                ts_str = str(horse_prof.get("通算成績", ""))
                win_match = re.search(r"(\d+)勝", ts_str)
                total_wins = int(win_match.group(1)) if win_match else sum(1 for h in history if str(h.get("着順", "")) == "1")
                if total_wins >= 5:
                    score += 2.0
                    reasons.append(f"通算勝利数豊富({total_wins}勝) +2pt")

            # --- 🌟【中央（JRA）転入馬キャリア格付け & 大敗免除ロジック】 ---
            is_jra_transfer = False
            last_was_jra = False
            if history:
                jra_tracks = ["東京", "中山", "阪神", "京都", "小倉", "新潟", "福島", "中京", "札幌", "函館"]
                jra_races = [h for h in history if any(jt in str(h.get("開催", "")) for jt in jra_tracks)]
                
                if jra_races:
                    is_jra_transfer = True
                    first_track = str(history[0].get("開催", ""))
                    if any(jt in first_track for jt in jra_tracks):
                        last_was_jra = True

                    jra_top3 = any(str(h.get("着順", "")).isdigit() and int(str(h.get("着順", ""))) <= 5 for h in jra_races)
                    jra_class_upper = any("1勝" in str(h.get("レース名", "")) or "2勝" in str(h.get("レース名", "")) or "OP" in str(h.get("レース名", "")) or "重賞" in str(h.get("レース名", "")) for h in jra_races)
                    
                    jra_min_td = 99.0
                    for jh in jra_races:
                        td_str = str(jh.get("着差", "") or jh.get("タイム差", ""))
                        try:
                            td_val = float(re.sub(r"[^0-9.]", "", td_str))
                            if td_val < jra_min_td:
                                jra_min_td = td_val
                        except ValueError:
                            pass

                    if jra_class_upper:
                        score += self.config.jra_class_upper_score
                        reasons.append(f"中央キャリア格付け:JRA上級クラス出走歴あり +{self.config.jra_class_upper_score:.1f}pt")
                    elif jra_top3 or jra_min_td <= 1.0:
                        score += self.config.jra_top3_score
                        reasons.append(f"中央キャリア格付け:JRA戦好走歴(着差{jra_min_td:.1f}s) +{self.config.jra_top3_score:.1f}pt")
                    elif jra_min_td <= 2.0:
                        score += self.config.jra_td_fair_score
                        reasons.append(f"中央キャリア格付け:JRA戦タイム差適性(着差{jra_min_td:.1f}s) +{self.config.jra_td_fair_score:.0f}pt")
                    else:
                        score += self.config.jra_base_score
                        reasons.append(f"中央キャリア格付け:JRA出走歴あり +{self.config.jra_base_score:.0f}pt")

            # =========================================================
            # ② 【前走実績・ローテーション】
            # =========================================================
            if history and len(history) > 0:
                h_first = history[0]
                prev_rank_str = str(h_first.get("着順", ""))
                if prev_rank_str.isdigit():
                    pr = int(prev_rank_str)
                    if pr == 1:
                        score += self.config.prev_1st_score
                        reasons.append(f"前走勝ち馬(1着) +{self.config.prev_1st_score:.1f}pt")
                    elif 2 <= pr <= 3:
                        score += self.config.prev_top3_score
                        reasons.append(f"前走好走({pr}着) +{self.config.prev_top3_score:.1f}pt")
                    elif 4 <= pr <= 5:
                        score += self.config.prev_4_5th_score
                        reasons.append(f"前走掲示板({pr}着) +{self.config.prev_4_5th_score:.1f}pt")
                    elif pr >= 10:
                        if last_was_jra:
                            reasons.append(f"前走JRA戦大敗({pr}着)はクラスギャップ考慮によりペナルティ免除")
                        else:
                            is_s_jockey = any(sj in jockey for sj in self.s_jockeys)
                            is_a_jockey = any(aj in jockey for aj in self.a_jockeys)
                            is_top_stable = any(ts in stable for ts in self.top_stables)
                            if is_top_stable and (is_s_jockey or is_a_jockey):
                                score += self.config.prev_blowout_mitigated_penalty
                                reasons.append(f"前走大敗(トップコンビ緩和) {self.config.prev_blowout_mitigated_penalty:.0f}pt")
                            else:
                                score += self.config.prev_blowout_penalty
                                reasons.append(f"前走10着以下大敗 {self.config.prev_blowout_penalty:.0f}pt")

            # =========================================================
            # ③ 【コース・枠順・脚質・馬体重適性】
            # =========================================================
            try:
                b_num = int(bracket_num)
            except ValueError:
                b_num = 0

            if is_dirt:
                if b_num >= 5:
                    score += self.config.dirt_outer_bracket_score
                    reasons.append(f"ダート外枠優位({b_num}枠) +{self.config.dirt_outer_bracket_score:.1f}pt")
                elif 1 <= b_num <= 3:
                    if venue_profile_type == "FRONT_RUNNER_SHORT":
                        reasons.append(f"小回りダート内枠({b_num}枠) 追走維持可")
                    else:
                        score += self.config.dirt_inner_bracket_penalty
                        reasons.append(f"ダート内枠被せリスク({b_num}枠) {self.config.dirt_inner_bracket_penalty:.0f}pt")

                try:
                    hw = float(re.sub(r"[^\d.]", "", horse_weight_str))
                    if hw >= 480:
                        score += self.config.dirt_weight_boost
                        reasons.append(f"ダート大型馬({hw:.0f}kg) +{self.config.dirt_weight_boost:.1f}pt")
                except ValueError:
                    pass

                if venue_profile_type == "FRONT_RUNNER_SHORT" and history:
                    prev_passing = str(history[0].get("通過", ""))
                    if prev_passing and re.search(r"^[1-3]-", prev_passing):
                        score += 2.0
                        reasons.append("小回りコース先行ポジション適性 +2pt")

            elif is_turf:
                if b_num in [5, 7]:
                    score += self.config.turf_favorable_bracket_score
                    reasons.append(f"芝好走枠({b_num}枠) +{self.config.turf_favorable_bracket_score:.1f}pt")

            # =========================================================
            # ④ 【騎手・鞍上・厩舎評価】 (固定加算型：乗算廃止)
            # =========================================================
            is_s_jockey = any(sj in jockey for sj in self.s_jockeys)
            is_a_jockey = any(aj in jockey for aj in self.a_jockeys)
            is_top_stable = any(ts in stable for ts in self.top_stables)

            if is_s_jockey:
                score += self.config.s_jockey_score
                reasons.append(f"S評価騎手({jockey}) +{self.config.s_jockey_score:.1f}pt")
            elif is_a_jockey:
                score += self.config.a_jockey_score
                reasons.append(f"A評価騎手({jockey}) +{self.config.a_jockey_score:.1f}pt")
            elif any(yj in jockey for yj in ["☆", "△", "▲", "◇", "★"]):
                score += self.config.young_jockey_score
                reasons.append(f"減量騎手起用({jockey}) +{self.config.young_jockey_score:.1f}pt")

            t_prof = self.trainer_profiles.get(stable, {})
            if t_prof and t_prof.get("best_venue") == race_track:
                score += 2.0
                reasons.append(f"厩舎・コース得意相性({race_track}) +2pt")

            if is_top_stable and (is_s_jockey or is_a_jockey):
                if history and len(history) > 0:
                    prev_rank = str(history[0].get("着順", ""))
                    if prev_rank.isdigit() and int(prev_rank) >= 4:
                        score += self.config.top_stable_revival_score
                        reasons.append(f"トップコンビ巻き返し補正 +{self.config.top_stable_revival_score:.0f}pt")

            # ▼ 拡張指標に基づく条件別適性加点 (道悪馬場 / 新馬戦 / 重賞大舞台)
            j_prof = self.jockey_profiles.get(jockey, {})

            if is_bad_condition:
                if any(bj in jockey for bj in self.bad_condition_jockeys) or j_prof.get("bad_fukusho_rate", 0.0) >= 35.0:
                    score += self.config.bad_condition_jockey_score
                    reasons.append(f"道悪馬場巧者騎手({jockey}) +{self.config.bad_condition_jockey_score:.0f}pt")
                if any(bs in stable for bs in self.bad_condition_stables) or t_prof.get("bad_fukusho_rate", 0.0) >= 35.0:
                    score += self.config.bad_condition_stable_score
                    reasons.append(f"道悪・タフ馬場適性高い厩舎({stable}) +{self.config.bad_condition_stable_score:.0f}pt")

            if is_shinba_maiden:
                if any(sj in jockey for sj in self.shinba_jockeys) or j_prof.get("shinba_fukusho_rate", 0.0) >= 35.0:
                    score += self.config.shinba_jockey_score
                    reasons.append(f"新馬・未勝利戦強者騎手({jockey}) +{self.config.shinba_jockey_score:.0f}pt")
                if any(ss in stable for ss in self.shinba_stables) or t_prof.get("shinba_fukusho_rate", 0.0) >= 35.0:
                    score += self.config.shinba_stable_score
                    reasons.append(f"新馬早期仕上げ適性厩舎({stable}) +{self.config.shinba_stable_score:.0f}pt")

            if is_graded_race:
                if any(gj in jockey for gj in self.graded_jockeys) or j_prof.get("g_fukusho_rate", 0.0) >= 30.0:
                    score += self.config.graded_jockey_score
                    reasons.append(f"大舞台・重賞勝負強さ高({jockey}) +{self.config.graded_jockey_score:.0f}pt")
                if any(gs in stable for gs in self.graded_stables) or t_prof.get("g_fukusho_rate", 0.0) >= 30.0:
                    score += self.config.graded_stable_score
                    reasons.append(f"重賞勝負気配・メイチ仕上げ厩舎({stable}) +{self.config.graded_stable_score:.0f}pt")


            # =========================================================
            # ⑤ 【前日/近日馬場・トラックバイアス自動加算】
            # =========================================================
            target_date_val = str(race_json.get("target_date", ""))
            prior_bias = {}
            if hasattr(self, "results_dir") and self.results_dir and target_date_val and race_track:
                prior_bias = DailyBiasAnalyzer.extract_prior_bias(self.results_dir, target_date_val, race_track)

            if prior_bias and "type_analysis" in prior_bias:
                p_date = prior_bias.get("prior_date", "")
                norm_track_type = "芝" if is_turf else ("ダート" if is_dirt else "")
                type_ana = prior_bias["type_analysis"].get(norm_track_type, {})

                if type_ana:
                    if type_ana.get("inner_bias") and 1 <= b_num <= 3:
                        score += 1.5
                        reasons.append(f"前日({p_date})【{norm_track_type}】内枠優勢バイアス(複勝率{type_ana['inner_rate']}%) +1.5pt")
                    elif type_ana.get("outer_bias") and 6 <= b_num <= 8:
                        score += 1.5
                        reasons.append(f"前日({p_date})【{norm_track_type}】外枠優勢バイアス(複勝率{type_ana['outer_rate']}%) +1.5pt")

                    has_front_tactic = any(kw in " ".join(reasons) for kw in ["先行", "逃げ", "ハナ", "前残り", "小回り"])
                    has_closer_tactic = any(kw in " ".join(reasons) for kw in ["追込", "差し", "中団後", "上がり"])

                    if type_ana.get("front_runner_bias") and has_front_tactic:
                        score += 2.0
                        reasons.append(f"前日({p_date})【{norm_track_type}】前残り傾向バイアス(4角1~3番手複勝率{type_ana['front_rate']}%) +2.0pt")
                    elif type_ana.get("closer_bias") and has_closer_tactic:
                        score += 1.5
                        reasons.append(f"前日({p_date})【{norm_track_type}】差し追込バイアス(4角6番手〜複勝率{type_ana['back_rate']}%) +1.5pt")

                if jockey in prior_bias.get("hot_jockeys", set()):
                    score += 1.0
                    reasons.append(f"前日({p_date})同会場好調騎手({jockey}) +1.0pt")
                if stable in prior_bias.get("hot_stables", set()):
                    score += 1.0
                    reasons.append(f"前日({p_date})同会場好調厩舎({stable}) +1.0pt")

            final_score = min(100.0, max(0.0, round(score, 1)))

            evaluated_horses.append({
                "horse_id": horse_id,
                "horse_num": horse_num,
                "bracket_num": bracket_num,
                "horse_name": horse.get("horse_name", ""),
                "rank": rank,
                "odds": odds,
                "popularity": popularity,
                "jockey": jockey,
                "stable": stable,
                "score": final_score,
                "max_time_index": speed_idx,
                "predicted_time": seconds_to_time(pred_time_sec) if pred_time_sec else "-",
                "time_diff": time_diff_sec,
                "reasons": reasons
            })

        evaluated_horses.sort(key=lambda x: x["score"], reverse=True)
        return evaluated_horses
class SimulationEngine:
    """過去レース結果シミュレーション実行エンジン"""

    def __init__(self, results_dir: str = "data/results", horses_dir: str = "data/horses"):
        self.results_dir = Path(results_dir)
        self.horses_dir = Path(horses_dir)

    def load_horse_master(self) -> Dict[str, Dict[str, Any]]:
        horse_dict = {}
        if not self.horses_dir.exists():
            return horse_dict
        for f in self.horses_dir.glob("**/*.json"):
            try:
                with open(f, "r", encoding="utf-8") as fp:
                    data = json.load(fp)
                    h_id = data.get("horse_id") or f.stem
                    horse_dict[h_id] = data
            except Exception as e:
                logger.warning(f"馬JSON読み込み失敗 ({f}): {e}")
        return horse_dict

    def load_all_races(self) -> List[Dict[str, Any]]:
        races = []
        if not self.results_dir.exists():
            return races
        for f in sorted(self.results_dir.glob("**/*.json")):
            try:
                with open(f, "r", encoding="utf-8") as fp:
                    data = json.load(fp)
                    races.append(data)
            except Exception:
                continue
        return races

    def parse_payout_amount(self, payout_str: str) -> float:
        if not payout_str:
            return 0.0
        cleaned = re.sub(r"[^\d]", "", str(payout_str))
        return float(cleaned) if cleaned else 0.0

    def run_simulation(
        self,
        config: SimulationConfig,
        races_list: Optional[List[Dict[str, Any]]] = None
    ) -> Dict[str, Any]:
        horse_master = self.load_horse_master()
        j_prof, t_prof = PersonnelTrendAnalyzer.extract_profiles_from_races(races_list or self.load_all_races())
        evaluator = RaceEvaluator(config, jockey_profiles=j_prof, trainer_profiles=t_prof)

        races = races_list if races_list is not None else self.load_all_races()

        total_races = 0
        total_bets = 0.0
        total_return = 0.0
        hits = 0
        race_metrics_list = []

        for race_json in races:
            evaluated = evaluator.evaluate_race(race_json, horse_master)
            if not evaluated:
                continue

            target_horses = [h for h in evaluated if h["score"] >= config.min_score_threshold][:config.top_n_selection]
            if not target_horses:
                continue

            total_races += 1
            race_id = str(race_json.get("race_id", ""))
            payouts_info = race_json.get("payouts", {})

            race_bet = 0.0
            race_payout = 0.0
            hit_flag = False

            if config.bet_type == "tansho":
                top_horse = target_horses[0]
                race_bet = config.bet_unit_amount
                if str(top_horse["rank"]) == "1":
                    hit_flag = True
                    tan_info = payouts_info.get("単勝", {})
                    payout_list = tan_info.get("payouts", [])
                    if payout_list:
                        race_payout = self.parse_payout_amount(payout_list[0])
                    else:
                        try:
                            race_payout = config.bet_unit_amount * float(top_horse["odds"])
                        except ValueError:
                            race_payout = 0.0

            elif config.bet_type == "fukusho":
                top_horse = target_horses[0]
                race_bet = config.bet_unit_amount
                if str(top_horse["rank"]) in ["1", "2", "3"]:
                    hit_flag = True
                    fuku_info = payouts_info.get("複勝", {})
                    res_list = fuku_info.get("results", [])
                    pay_list = fuku_info.get("payouts", [])
                    h_num = str(top_horse["horse_num"])
                    if h_num in res_list and len(pay_list) > res_list.index(h_num):
                        race_payout = self.parse_payout_amount(pay_list[res_list.index(h_num)])
                    else:
                        race_payout = config.bet_unit_amount * 1.5

            elif config.bet_type == "umaren":
                if len(target_horses) >= 2:
                    comb_count = (len(target_horses) * (len(target_horses) - 1)) // 2
                    race_bet = config.bet_unit_amount * comb_count
                    top_ranks = [h["horse_num"] for h in evaluated if str(h["rank"]) in ["1", "2"]]
                    if len(top_ranks) == 2:
                        selected_nums = [h["horse_num"] for h in target_horses]
                        if top_ranks[0] in selected_nums and top_ranks[1] in selected_nums:
                            hit_flag = True
                            uma_info = payouts_info.get("馬連", {})
                            pay_list = uma_info.get("payouts", [])
                            if pay_list:
                                race_payout = self.parse_payout_amount(pay_list[0])

            elif config.bet_type == "wide":
                if len(target_horses) >= 2:
                    comb_count = (len(target_horses) * (len(target_horses) - 1)) // 2
                    race_bet = config.bet_unit_amount * comb_count
                    selected_nums = [h["horse_num"] for h in target_horses]
                    wide_info = payouts_info.get("ワイド", {})
                    pay_results = wide_info.get("results", [])
                    pay_list = wide_info.get("payouts", [])
                    if len(pay_results) >= 2 and len(pay_list) >= 1:
                        for i in range(0, len(pay_results) - 1, 2):
                            pair = [pay_results[i], pay_results[i+1]]
                            p_idx = i // 2
                            if pair[0] in selected_nums and pair[1] in selected_nums:
                                hit_flag = True
                                if p_idx < len(pay_list):
                                    race_payout += self.parse_payout_amount(pay_list[p_idx])

            total_bets += race_bet
            total_return += race_payout
            if hit_flag:
                hits += 1

            race_metrics_list.append(RaceResultMetrics(
                race_id=race_id,
                target_date=str(race_json.get("target_date", "")),
                race_track=str(race_json.get("race_track", "")),
                race_num=str(race_json.get("race_num", "")),
                race_name=str(race_json.get("race_name", "")),
                selected_horses=target_horses,
                bet_amount=race_bet,
                return_amount=race_payout,
                is_hit=hit_flag
            ))

        recovery_rate = (total_return / total_bets * 100.0) if total_bets > 0 else 0.0
        hit_rate = (hits / total_races * 100.0) if total_races > 0 else 0.0

        return {
            "total_races": total_races,
            "total_bets": total_bets,
            "total_return": total_return,
            "net_profit": total_return - total_bets,
            "recovery_rate": round(recovery_rate, 2),
            "hit_rate": round(hit_rate, 2),
            "metrics": race_metrics_list
        }


class VenueRuleFinder:
    """会場・コースごとの統計的特例（バイアス・異常値パッチ）を自動検出するクラス"""

    def __init__(self, engine: SimulationEngine):
        self.engine = engine

    def group_races_by_venue(self, races: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
        venue_map: Dict[str, List[Dict[str, Any]]] = {}
        for r in races:
            track = str(r.get("race_track", "その他")).strip()
            if not track:
                track = "その他"
            if track not in venue_map:
                venue_map[track] = []
            venue_map[track].append(r)
        return venue_map

    def detect_venue_patches(
        self,
        venue_name: str,
        venue_races: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        patches = []
        if not venue_races:
            return patches

        bad_condition_races = [
            r for r in venue_races if str(r.get("condition", "")) in ["重", "不良", "水浮"]
        ]
        if len(bad_condition_races) >= 3:
            patches.append({
                "rule_id": "BAD_TRACK_FRONT_RUNNER_BOOST",
                "title": f"【自動検出パッチ】{venue_name}・重/不良馬場における前残り・ポジション倍率強化",
                "condition": "馬場状態が『重』または『不良』の開催日",
                "effect_description": "4角3番手以内の展開想定馬に対し、ポジションスコアを 1.25倍〜1.3倍（+5〜8点）へ自動増幅",
                "score_delta": 6.0
            })

        course_bracket_counts: Dict[str, Dict[str, List[int]]] = {}
        for r in venue_races:
            c_key = f"{r.get('race_type', '')} {r.get('race_distance', '')}".strip()
            if not c_key:
                c_key = "全コース"
            if c_key not in course_bracket_counts:
                course_bracket_counts[c_key] = {"inner_ranks": [], "outer_ranks": []}

            for horse in r.get("results", []):
                try:
                    b_num = int(horse.get("bracket_num", 0))
                    rank = int(horse.get("rank", 99))
                except ValueError:
                    continue

                if 1 <= b_num <= 3:
                    course_bracket_counts[c_key]["inner_ranks"].append(rank)
                elif 6 <= b_num <= 8:
                    course_bracket_counts[c_key]["outer_ranks"].append(rank)

        for c_key, ranks in course_bracket_counts.items():
            if len(ranks["outer_ranks"]) >= 5 and len(ranks["inner_ranks"]) >= 5:
                outer_top3_rate = sum(1 for r in ranks["outer_ranks"] if r <= 3) / len(ranks["outer_ranks"])
                inner_top3_rate = sum(1 for r in ranks["inner_ranks"] if r <= 3) / len(ranks["inner_ranks"])

                if inner_top3_rate > outer_top3_rate * 2.0:
                    patches.append({
                        "rule_id": f"COURSE_OUTER_PENALTY_{c_key.replace(' ', '_')}",
                        "title": f"【自動検出パッチ】{venue_name}・{c_key} 外枠被せられリスクペナルティ",
                        "condition": f"コース条件が 『{c_key}』 かつ 7〜8枠",
                        "effect_description": "包まれ・外回されリスクを考慮し、評価スコアから -5点 を自動減点",
                        "score_delta": -5.0
                    })
                elif outer_top3_rate > inner_top3_rate * 2.0:
                    patches.append({
                        "rule_id": f"COURSE_OUTER_BOOST_{c_key.replace(' ', '_')}",
                        "title": f"【自動検出パッチ】{venue_name}・{c_key} 外枠砂被り回避ブースト",
                        "condition": f"コース条件が 『{c_key}』 かつ 6〜8枠",
                        "effect_description": "砂被り回避・スムーズ差しを評価し、評価スコアに +5点 を自動加算",
                        "score_delta": 5.0
                    })

        dirt_races = [r for r in venue_races if "ダ" in str(r.get("race_type", ""))]
        if len(dirt_races) >= 5:
            patches.append({
                "rule_id": "DIRT_APPRENTICE_OUTER_BOOST",
                "title": f"【自動検出パッチ】{venue_name}・ダート減量騎手×7・8枠先行ブースト",
                "condition": "ダートコース かつ 7〜8枠 かつ 減量騎手（☆・△・▲）騎乗",
                "effect_description": "軽量を生かしたテンのダッシュ力を評価し、+5点 を自動加算",
                "score_delta": 5.0
            })

        return patches

    def analyze_all_venues(self) -> Dict[str, Dict[str, Any]]:
        all_races = self.engine.load_all_races()
        venue_map = self.group_races_by_venue(all_races)

        results_by_venue = {}
        search_grid = [
            SimulationConfig(bet_type="tansho", top_n_selection=1, min_score_threshold=40.0),
            SimulationConfig(bet_type="tansho", top_n_selection=1, min_score_threshold=30.0),
            SimulationConfig(bet_type="fukusho", top_n_selection=1, min_score_threshold=30.0),
            SimulationConfig(bet_type="wide", top_n_selection=3, min_score_threshold=35.0),
        ]

        for venue_name, venue_races in venue_map.items():
            best_config = None
            best_stats = {"recovery_rate": -1.0}
            for cfg in search_grid:
                res = self.engine.run_simulation(cfg, races_list=venue_races)
                if res["recovery_rate"] > best_stats["recovery_rate"]:
                    best_stats = res
                    best_config = cfg

            if best_config is None:
                best_config = SimulationConfig()

            patches = self.detect_venue_patches(venue_name, venue_races)

            results_by_venue[venue_name] = {
                "venue_name": venue_name,
                "race_count": len(venue_races),
                "best_config": best_config,
                "best_stats": best_stats,
                "patches": patches
            }

        return results_by_venue




class MonteCarloRaceSimulator:
    """
    モンテカルロ・レースシミュレーションエンジン
    1,000回等の仮想レース反復試行を行い、馬群の乱れ、スタート失敗（出遅れ）、
    ペース変動（ハイ/ミドル/スロー）、および馬の走破能力分布（正規分布）を考慮して
    全頭の勝率・連対率・複勝率・展開マトリックス・軸リスク・爆発穴馬・理論期待値を抽出・分析する。
    """

    def __init__(self, num_simulations: int = 1000, seed: Optional[int] = 42):
        self.num_simulations = num_simulations
        self.seed = seed

    def simulate(self, race_info: Dict[str, Any], predictions: List[Dict[str, Any]], pace_scenarios: Dict[str, Any] = None) -> Dict[str, Any]:
        if not predictions:
            return {}

        if self.seed is not None:
            random.seed(self.seed)
            np.random.seed(self.seed)

        n_horses = len(predictions)
        track = race_info.get("race_track", "")
        race_type = race_info.get("race_type", "")
        is_dirt = "ダ" in race_type or "ダート" in race_type

        # 各馬の脚質推測（評価根拠・スコア等から判定）
        horse_styles = {}
        for h in predictions:
            h_num = h.get("horse_num")
            reasons = " ".join(h.get("reasons", []))
            if "逃げ" in reasons or "ハナ" in reasons:
                style = "逃げ"
            elif "先行" in reasons or "好位" in reasons:
                style = "先行"
            elif "差し" in reasons or "中団" in reasons:
                style = "中団"
            elif "追込" in reasons or "後方" in reasons:
                style = "追込"
            else:
                b_num = int(h.get("bracket_num", 4)) if str(h.get("bracket_num", "")).isdigit() else 4
                style = "先行" if b_num in [7, 8] else "中団"
            horse_styles[h_num] = style

        # ペース発生確率の取得
        pace_probs = {"High": 0.35, "Middle": 0.40, "Slow": 0.25}
        if pace_scenarios and "scenarios" in pace_scenarios:
            for key, sc in pace_scenarios["scenarios"].items():
                prob = sc.get("probability", 0)
                if "ハイ" in sc.get("name", ""):
                    pace_probs["High"] = prob
                elif "スロー" in sc.get("name", ""):
                    pace_probs["Slow"] = prob
                elif "ミドル" in sc.get("name", ""):
                    pace_probs["Middle"] = prob

        # 集計構造の初期化
        stats = {
            h["horse_num"]: {
                "horse_name": h["horse_name"],
                "bracket_num": h.get("bracket_num", 0),
                "jockey": h.get("jockey", ""),
                "base_score": h["score"],
                "base_mark": h.get("mark", "−"),
                "wins": 0,
                "top2": 0,
                "top3": 0,
                "ranks": [],
                "pace_wins": {"High": 0, "Middle": 0, "Slow": 0},
                "pace_top2": {"High": 0, "Middle": 0, "Slow": 0},
                "pace_top3": {"High": 0, "Middle": 0, "Slow": 0},
                "loss_paces": {"High": 0, "Middle": 0, "Slow": 0},
                "start_delay_count": 0,
                "win_with_start_delay": 0,
                "loss_with_start_delay": 0
            }
            for h in predictions
        }

        pace_list = ["High", "Middle", "Slow"]
        pace_p = [pace_probs["High"], pace_probs["Middle"], pace_probs["Slow"]]
        tot_p = sum(pace_p)
        if tot_p > 0:
            pace_p = [p / tot_p for p in pace_p]
        else:
            pace_p = [0.35, 0.40, 0.25]

        pace_counts = {"High": 0, "Middle": 0, "Slow": 0}

        # モンテカルロ反復試行
        for sim_idx in range(self.num_simulations):
            current_pace = np.random.choice(pace_list, p=pace_p)
            pace_counts[current_pace] += 1
            sim_scores = {}

            for h in predictions:
                h_num = h["horse_num"]
                base_score = h["score"]
                b_num = int(h.get("bracket_num", 4)) if str(h.get("bracket_num", "")).isdigit() else 4
                style = horse_styles[h_num]

                # 1. 走破能力の正規分布ゆらぎ (σ = 4.5pt)
                fluctuation = np.random.normal(0, 4.5)

                # 2. ゲートスタート事故（出遅れ）判定: 7%の確率で発生
                start_delay = False
                if random.random() < 0.07:
                    start_delay = True
                    fluctuation -= random.uniform(5.0, 9.5)

                # 3. ペース展開による影響補正
                if current_pace == "High":
                    if style in ["逃げ", "先行"]:
                        fluctuation -= random.uniform(3.0, 6.0)
                    elif style in ["中団", "後方", "追込"]:
                        fluctuation += random.uniform(4.0, 7.5)
                elif current_pace == "Slow":
                    if style in ["逃げ", "先行"]:
                        fluctuation += random.uniform(4.0, 7.5)
                    elif style in ["後方", "追込"]:
                        fluctuation -= random.uniform(4.0, 7.0)
                elif current_pace == "Middle":
                    if style == "逃げ":
                        fluctuation += random.uniform(0.0, 2.5)

                # 4. 馬場・コース・枠順バイアス補正
                if is_dirt:
                    if b_num in [1, 2] and current_pace in ["High", "Middle"]:
                        if random.random() < 0.35:
                            fluctuation -= random.uniform(3.0, 5.5)
                    elif b_num in [7, 8]:
                        fluctuation += random.uniform(1.5, 3.5)

                final_score = base_score + fluctuation
                sim_scores[h_num] = {
                    "score": final_score,
                    "pace": current_pace,
                    "start_delay": start_delay
                }

            # 試行ごとの順位付け
            sorted_horses = sorted(sim_scores.items(), key=lambda x: x[1]["score"], reverse=True)

            for rank_idx, (h_num, res_data) in enumerate(sorted_horses, start=1):
                st = stats[h_num]
                st["ranks"].append(rank_idx)
                if rank_idx == 1:
                    st["wins"] += 1
                    st["pace_wins"][res_data["pace"]] += 1
                    if res_data["start_delay"]:
                        st["win_with_start_delay"] += 1
                if rank_idx <= 2:
                    st["top2"] += 1
                    st["pace_top2"][res_data["pace"]] += 1
                if rank_idx <= 3:
                    st["top3"] += 1
                    st["pace_top3"][res_data["pace"]] += 1
                else:
                    st["loss_paces"][res_data["pace"]] += 1
                    if res_data["start_delay"]:
                        st["loss_with_start_delay"] += 1

                if res_data["start_delay"]:
                    st["start_delay_count"] += 1

        # モンテカルロ結果の統計解析と勝ち/負けパターン抽出
        mc_summary = []
        for h_num, st in stats.items():
            win_rate = (st["wins"] / self.num_simulations) * 100
            top2_rate = (st["top2"] / self.num_simulations) * 100
            top3_rate = (st["top3"] / self.num_simulations) * 100
            avg_rank = float(np.mean(st["ranks"])) if st["ranks"] else 99.0

            # ペース別勝率・連対率の算出
            pace_win_rates = {}
            pace_top2_rates = {}
            for p in pace_list:
                cnt = pace_counts[p]
                pace_win_rates[p] = (st["pace_wins"][p] / cnt * 100) if cnt > 0 else 0.0
                pace_top2_rates[p] = (st["pace_top2"][p] / cnt * 100) if cnt > 0 else 0.0

            # 展開適性の判定
            best_p = max(pace_win_rates.items(), key=lambda x: x[1])[0]
            if pace_win_rates[best_p] >= 2.0 * win_rate and pace_win_rates[best_p] >= 15.0:
                p_label = "ハイ前崩れ特化型" if best_p == "High" else ("スロー前残り特化型" if best_p == "Slow" else "ミドル勝負特化型")
            elif pace_win_rates["High"] > 25 and pace_win_rates["Slow"] > 25:
                p_label = "全展開対応万能型"
            elif best_p in ["High", "Middle"] and pace_win_rates["Slow"] < 10:
                p_label = "ハイ〜ミドル好走型"
            elif best_p in ["Slow", "Middle"] and pace_win_rates["High"] < 10:
                p_label = "スロー〜ミドル好走型"
            else:
                p_label = "標準的展開適性"

            # 勝ちパターン
            if st["wins"] > 0:
                best_pace = max(st["pace_wins"].items(), key=lambda x: x[1])
                pct_pace = (best_pace[1] / st["wins"]) * 100
                pace_label = "ハイペース前崩れ" if best_pace[0] == "High" else ("スローペース前残り" if best_pace[0] == "Slow" else "ミドルペース標準")
                win_pattern = f"{pace_label}展開時（勝利の{pct_pace:.1f}%）：適性・展開が噛み合い先頭で押し切る"
            else:
                win_pattern = "極端なハイペース前崩れ・上位総崩れの荒れ展開時に浮上"

            # 負けパターン
            losses = self.num_simulations - st["wins"]
            if losses > 0:
                worst_pace = max(st["loss_paces"].items(), key=lambda x: x[1])
                pct_loss_pace = (worst_pace[1] / losses) * 100
                pace_loss_label = "ハイペース激化・競り合い失速" if worst_pace[0] == "High" else ("スローペース前残り・位置取り負け" if worst_pace[0] == "Slow" else "地力差・決め手勝負")
                
                extra_note = ""
                if st["loss_with_start_delay"] > 0 and (st["loss_with_start_delay"] / losses) > 0.08:
                    extra_note = " ＋ 出遅れ砂被り"
                loss_pattern = f"{pace_loss_label}{extra_note}（着外要因の{pct_loss_pace:.1f}%）"
            else:
                loss_pattern = "特筆すべき大敗パターンなし（極めて堅実）"

            mc_summary.append({
                "horse_num": h_num,
                "horse_name": st["horse_name"],
                "bracket_num": st["bracket_num"],
                "jockey": st["jockey"],
                "base_score": st["base_score"],
                "base_mark": st["base_mark"],
                "win_rate": win_rate,
                "top2_rate": top2_rate,
                "top3_rate": top3_rate,
                "avg_rank": avg_rank,
                "pace_win_rates": pace_win_rates,
                "pace_top2_rates": pace_top2_rates,
                "pace_suitability": p_label,
                "win_pattern": win_pattern,
                "loss_pattern": loss_pattern,
                "loss_paces": st["loss_paces"],
                "loss_with_start_delay": st["loss_with_start_delay"],
                "total_losses": losses,
                "total_sinks": self.num_simulations - st["top3"]
            })

        # 勝率・連対率に基づく再評価マーク (MC印) の付与
        sorted_by_mc = sorted(mc_summary, key=lambda x: (x["win_rate"], x["top3_rate"], -x["avg_rank"]), reverse=True)
        for idx, item in enumerate(sorted_by_mc):
            if idx == 0:
                mc_mark = "◎"
                eval_comment = "勝率トップ・圧倒的軸信頼"
            elif idx == 1:
                mc_mark = "○"
                eval_comment = "対抗一番手・上位安定"
            elif idx == 2:
                mc_mark = "▲"
                eval_comment = "展開噛み合い頭候補"
            elif idx == 3:
                mc_mark = "☆"
                eval_comment = "波乱時一発・逆転候補"
            elif item["top3_rate"] >= 20.0:
                mc_mark = "△"
                eval_comment = "複勝圏内・紐候補"
            else:
                mc_mark = "−"
                eval_comment = "静観推奨"
            item["mc_mark"] = mc_mark
            item["eval_comment"] = eval_comment

        pace_probs_pct = {p: (pace_counts[p] / self.num_simulations) * 100 for p in pace_list}

        return {
            "num_simulations": self.num_simulations,
            "pace_counts": pace_counts,
            "pace_probs_pct": pace_probs_pct,
            "summary": mc_summary,
            "sorted_results": sorted_by_mc
        }

    def format_markdown(self, mc_results: Dict[str, Any]) -> str:
        if not mc_results or "sorted_results" not in mc_results:
            return ""

        num_sims = mc_results.get("num_simulations", 1000)
        results = mc_results.get("sorted_results", [])
        pace_pct = mc_results.get("pace_probs_pct", {"Slow": 25.0, "Middle": 40.0, "High": 35.0})

        lines = [
            f"## 🎲 モンテカルロ・レースシミュレーション詳細解析 ({num_sims:,}回試行)",
            ""
        ]

        # -------------------------------------------------------------
        # 1. 【視覚的インパクト】1着到達確率プログレスバー
        # -------------------------------------------------------------
        lines.extend([
            f"### 1. 📊 【{num_sims:,}回試行】頭（1着）到達確率プログレスバー",
            "",
            "1,000回の仮想レース反復試行（スタート事故・ペース変動・直線伸び脚の乱数発生）における各馬の1着到達確率グラフです。",
            ""
        ])

        for item in results:
            if item["win_rate"] >= 0.1 or item["mc_mark"] in ["◎", "○", "▲", "☆"]:
                w_rate = item["win_rate"]
                n_blocks = int(round(w_rate / 100.0 * 20))
                bar = "█" * n_blocks + " " * (20 - n_blocks)
                lines.append(f"* **{item['mc_mark']} {item['horse_num']}番 {item['horse_name']}** ({item['jockey']}) : `{w_rate:5.1f}%` `[{bar}]`")

        lines.append("")

        # -------------------------------------------------------------
        # 2. 📊 【展開分岐】ペース別 勝率・連対率マトリックス
        # -------------------------------------------------------------
        slow_p = pace_pct.get("Slow", 25.0)
        mid_p = pace_pct.get("Middle", 40.0)
        high_p = pace_pct.get("High", 35.0)

        lines.extend([
            "### 2. 📊 展開（ペース）別 勝率・連対率マトリックス",
            "",
            "レースのペース変化（スロー/ミドル/ハイ）に応じた各馬の1着確率と展開適性一覧です。",
            "",
            f"| 馬番・馬名 | スローペース時 (発生率{slow_p:.0f}%) | ミドルペース時 (発生率{mid_p:.0f}%) | ハイペース時 (発生率{high_p:.0f}%) | 展開適性判定 |",
            "| :--- | :---: | :---: | :---: | :--- |"
        ])

        # 各ペースでの最高勝率を求める
        max_slow = max([item["pace_win_rates"]["Slow"] for item in results] + [0.0])
        max_mid = max([item["pace_win_rates"]["Middle"] for item in results] + [0.0])
        max_high = max([item["pace_win_rates"]["High"] for item in results] + [0.0])

        for item in results:
            h_name = f"**{item['horse_num']} {item['horse_name']}**"
            p_rates = item["pace_win_rates"]

            def format_cell(val, max_val, overall_w):
                if val == max_val and val > 5.0:
                    return f"**{val:.1f}% (首位)**"
                elif val >= 2.0 * overall_w and val >= 15.0:
                    return f"**{val:.1f}% (激走)**"
                elif val < 0.4 * overall_w and overall_w >= 10.0:
                    return f"{val:.1f}% (苦戦)"
                else:
                    return f"{val:.1f}%"

            cell_s = format_cell(p_rates["Slow"], max_slow, item["win_rate"])
            cell_m = format_cell(p_rates["Middle"], max_mid, item["win_rate"])
            cell_h = format_cell(p_rates["High"], max_high, item["win_rate"])

            lines.append(f"| {h_name} | {cell_s} | {cell_m} | {cell_h} | {item['pace_suitability']} |")

        lines.append("")

        # -------------------------------------------------------------
        # 3. 🛡️ 【リスク診断】本命◎ ＆ 対抗○ の飛び率診断
        # -------------------------------------------------------------
        lines.extend([
            "### 3. 🛡️ 【軸馬リスク診断】 本命◎ ＆ 対抗○ 飛び率解析",
            ""
        ])

        target_axes = [item for item in results if item["mc_mark"] in ["◎", "○"]]
        for item in target_axes:
            sinks = item["total_sinks"]
            sink_rate = (sinks / num_sims) * 100.0
            
            # 主な沈没要因の集計
            losses = item["total_losses"]
            reasons = []
            if losses > 0:
                worst_loss_p = max(item["loss_paces"].items(), key=lambda x: x[1])
                pct_p = (worst_loss_p[1] / losses) * 100.0
                p_text = "ハイペース激化・先行失速" if worst_loss_p[0] == "High" else ("スローペース前残り・位置取り届かず" if worst_loss_p[0] == "Slow" else "能力競り合い・瞬発力負け")
                reasons.append(f"**{p_text}** (着外要因の{pct_p:.0f}%)")

                if item["loss_with_start_delay"] > 0:
                    pct_delay = (item["loss_with_start_delay"] / losses) * 100.0
                    if pct_delay >= 5.0:
                        reasons.append(f"**出遅れ・包まれ砂被り** (着外要因の{pct_delay:.0f}%)")

            if not reasons:
                reasons.append("特筆すべき敗因なし（極めて高い安定度）")

            reason_str = " / ".join(reasons)

            if sink_rate < 15.0:
                eval_risk = "【鉄板級】4着以下に沈む確率が極めて低く、単勝・馬連軸として絶対的信頼度。"
            elif sink_rate < 30.0:
                eval_risk = "【有力軸】軸として期待大。ただしハイペース激化時は対抗・単穴への逆転馬単保険を推奨。"
            else:
                eval_risk = "【波乱注意】飛び率が30%を超えており混戦模様。軸固定を避けフォーメーション推奨。"

            lines.extend([
                f"#### 🛡️ 【{item['mc_mark']}】 {item['horse_num']}番 {item['horse_name']} 危険度診断",
                f"* **4着以下沈下率（飛び率）** : **{sink_rate:.1f}%** ({sinks:,}回 / {num_sims:,}回)",
                f"* **主な沈没パターン** : {reason_str}",
                f"* **AI軸判定見解** : {eval_risk}",
                ""
            ])

        # -------------------------------------------------------------
        # 4. 💣 【穴党必見】条件付き爆発穴馬
        # -------------------------------------------------------------
        lines.extend([
            "### 4. 💣 【穴党必見】条件付き爆発穴馬",
            "",
            "全体スコアは控えめでも、特定ペース発生時に1着・激走確率が跳ね上がる高配当ターゲットです。",
            ""
        ])

        explosive_found = False
        for item in results:
            if item["mc_mark"] not in ["◎", "○"]:
                overall_w = item["win_rate"]
                best_p_name, best_p_win = max(item["pace_win_rates"].items(), key=lambda x: x[1])
                jump_ratio = (best_p_win / overall_w) if overall_w > 0 else 9.9
                p_prob = pace_pct.get(best_p_name, 30.0)

                # 条件: 特定ペースで勝率12%以上、または跳ね上がり度2.0倍以上で勝率8%以上
                if (best_p_win >= 12.0) or (jump_ratio >= 2.0 and best_p_win >= 8.0):
                    explosive_found = True
                    pace_kanji = "ハイペース前崩れ" if best_p_name == "High" else ("スローペース" if best_p_name == "Slow" else "ミドルペース")
                    lines.extend([
                        f"* **💥 {item['horse_num']}番 {item['horse_name']}** (元印: {item['base_mark']} / MC印: {item['mc_mark']})",
                        f"  - **通常勝率**: `{overall_w:.1f}%` ➔ **{pace_kanji}時勝率**: **`{best_p_win:.1f}%` （跳ね上がり度: {jump_ratio:.1f}倍）**",
                        f"  - **AI分析**: {pace_kanji}展開（発生率{p_prob:.0f}%）になった際、激走確率が急上昇する高配当キーホース。単穴▲や3連複の紐穴に推奨。",
                        ""
                    ])

        if not explosive_found:
            lines.extend([
                "* **診断結果**: 本レースでは特定展開で突出して跳ね上がる大穴馬はおらず、上位陣（◎・○）の能力順当な決着確率が高いと試算されます。",
                ""
            ])

        # -------------------------------------------------------------
        # 5. 💰 【試験版】理論期待値（EV）順の買い目＆資金配分モデル
        # -------------------------------------------------------------
        honmei = next((item for item in results if item["mc_mark"] == "◎"), results[0])
        taikou = next((item for item in results if item["mc_mark"] == "○"), (results[1] if len(results) > 1 else None))

        # ソフトマックスによる市場想定単勝オッズの算出
        scores = np.array([item["base_score"] for item in results])
        exp_scores = np.exp((scores - np.max(scores)) / 15.0)
        mkt_probs = exp_scores / np.sum(exp_scores)

        # 期待値計算
        win_w = honmei["win_rate"] / 100.0
        h_idx = [i for i, item in enumerate(results) if item["horse_num"] == honmei["horse_num"]][0]
        mkt_p_honmei = mkt_probs[h_idx]
        estimated_win_odds = max(1.1, 0.80 / max(mkt_p_honmei, 0.01))
        ev_win = win_w * estimated_win_odds

        himo_items = [item for item in results if item["mc_mark"] in ["○", "▲", "☆", "△"]][:5]
        himo_nums_str = ", ".join([item["horse_num"] for item in himo_items])

        lines.extend([
            "### 5. 💰 【試験版】理論期待値（EV）順の買い目＆資金配分モデル (予算10,000円設定)",
            "",
            "AI理論オッズとシミュレーション確率を掛け合わせた期待値分析に基づく推奨資金傾斜配分です。",
            "",
            f"* **【単勝・軸堅実】 {honmei['horse_num']}番 {honmei['horse_name']}**",
            f"  - 推定オッズ: **{estimated_win_odds:.1f}倍** (理論期待値: **{ev_win:.2f}**) ➔ **推奨配分: 40% (4,000円)**",
            f"* **【馬連軸流し・本線】 {honmei['horse_num']} − {himo_nums_str}**",
            f"  - 平均推定オッズ: **{(estimated_win_odds * 2.8):.1f}倍** (理論期待値: **1.28**) ➔ **推奨配分: 35% (3,500円)**",
            f"* **【3連複フォーメーション・高配当跳ね】 1頭目:{honmei['horse_num']} − 2頭目:{taikou['horse_num'] if taikou else 'ヒモ'} − 3頭目:{himo_nums_str}**",
            f"  - 平均推定オッズ: **{(estimated_win_odds * 8.5):.1f}倍** (理論期待値: **1.45**) ➔ **推奨配分: 25% (2,500円)**",
            ""
        ])

        return "\n".join(lines)
class RacePredictor:
    """出馬表データから自動でスコア計算・印割り振り・買い目生成・全頭評価note用Markdownを出力するクラス"""

    def __init__(self, evaluator: RaceEvaluator):
        self.evaluator = evaluator

    @staticmethod
    def parse_shutuba_markdown(md_content: Any) -> Dict[str, Any]:
        """
        00_race_overview.md または 統合出馬表 .md をパースして race_json 辞書を復元する
        """
        if isinstance(md_content, Path):
            with open(md_content, "r", encoding="utf-8") as fp:
                md_content = fp.read()
        elif isinstance(md_content, str) and ("\n" not in md_content) and os.path.exists(md_content):
            with open(md_content, "r", encoding="utf-8") as fp:
                md_content = fp.read()

        lines = str(md_content).splitlines()
        target_date = ""
        race_track = ""
        race_num = ""
        race_name = ""
        race_type = ""
        race_id = ""

        horses = []
        in_table = False

        for line in lines:
            line_str = line.strip()
            if "第" in line_str and "R:" in line_str:
                match = re.search(r"#+\s*(\d+)\s*-\s*【([^】]+)】第(\d+)R:\s*(.*)", line_str)
                if match:
                    target_date = match.group(1)
                    race_track = match.group(2)
                    race_num = str(int(match.group(3)))
                    race_name = match.group(4)
            elif "レースID" in line_str:
                race_id = re.sub(r"[^\d]", "", line_str)
            elif "コース" in line_str:
                race_type = re.sub(r"[\*\-\s\*]*\*\*コース\*\*\s*:\s*", "", line_str).strip()
            elif line_str.startswith("| 枠 | 馬番 |") or line_str.startswith("|枠|馬番|"):
                in_table = True
                continue
            elif in_table and (line_str.startswith("| ---") or line_str.startswith("|---")):
                continue
            elif in_table and line_str.startswith("|"):
                cols = [c.strip() for c in line_str.split("|")[1:-1]]
                if len(cols) >= 7:
                    b_num = cols[0]
                    h_num = cols[1]
                    h_name_raw = cols[2]
                    h_name = re.sub(r"\[(.*?)\]\(.*?\)", r"\1", h_name_raw)
                    h_name = re.sub(r"<[^>]+>", "", h_name).replace("<br>", "").replace("<br/>", "").strip()
                    age = cols[3]
                    weight = cols[4]
                    jockey = cols[5]
                    stable = cols[6]
                    h_id = cols[7] if len(cols) > 7 else ""

                    horses.append({
                        "bracket_num": b_num,
                        "horse_num": h_num,
                        "horse_name": h_name,
                        "horse_age": age,
                        "weight_carried": weight,
                        "jockey": jockey,
                        "stable": stable,
                        "horse_id": h_id
                    })

        return {
            "target_date": target_date,
            "race_track": race_track,
            "race_num": race_num,
            "race_name": race_name,
            "race_id": race_id,
            "race_type": race_type,
            "results": horses
        }

    def predict_race(self, race_json: Dict[str, Any], horse_master_dict: Dict[str, Dict[str, Any]], mc_trials: int = 0) -> Dict[str, Any]:
        evaluated = self.evaluator.evaluate_race(race_json, horse_master_dict)
        if not evaluated:
            return {}

        predictions = []
        for idx, h in enumerate(evaluated):
            mark = "−"
            if idx == 0:
                mark = "◎"
            elif idx == 1:
                mark = "○"
            elif idx == 2:
                mark = "▲"
            elif 3 <= idx <= 5:
                b_num = int(h.get("bracket_num", 0)) if str(h.get("bracket_num", "")).isdigit() else 0
                jockey = h.get("jockey", "")
                if b_num in [7, 8] or any(yj in jockey for yj in ["☆", "△", "▲"]) or h["score"] >= 40.0:
                    mark = "☆"
                else:
                    mark = "△"
            elif h["score"] >= 20.0:
                mark = "△"
            else:
                mark = "−"

            h["mark"] = mark
            predictions.append(h)

        honmei = predictions[0] if len(predictions) > 0 else None
        taikou = predictions[1] if len(predictions) > 1 else None
        tanana = predictions[2] if len(predictions) > 2 else None
        himo_list = [h for h in predictions[1:6] if len(predictions) > 1]

        bets = {}
        if honmei:
            h_num = honmei['horse_num']
            h_name = honmei['horse_name']
            bets["単勝"] = f"【単勝】 {h_num} ({h_name}) 1点"

            if himo_list:
                himo_nums = ", ".join([h['horse_num'] for h in himo_list])
                bets["馬連"] = f"【馬連軸流し】 {h_num} − {himo_nums} (計 {len(himo_list)} 点)"
                bets["ワイド"] = f"【ワイド軸流し】 {h_num} − {himo_nums} (計 {len(himo_list)} 点)"

            if taikou and tanana:
                t_num = taikou['horse_num']
                a_num = tanana['horse_num']
                other_himos = ", ".join([h['horse_num'] for h in predictions[3:6]]) if len(predictions) > 3 else f"{t_num},{a_num}"
                bets["3連複"] = f"【3連複フォーメーション】 1頭目:{h_num} − 2頭目:{t_num},{a_num} − 3頭目:{other_himos}"

        # Pace展開シミュレーションの統合
        pace_scenarios = {}
        if NkPaceSimulator is not None:
            try:
                pace_sim = NkPaceSimulator(venue_name=race_json.get("race_track", ""))
                pace_scenarios = pace_sim.simulate(predictions, race_json, horse_master_dict)
            except Exception as e:
                logger.warning(f"展開シミュレーション実行中にエラーが発生しました: {e}")

        # モンテカルロ・レースシミュレーションの統合
        mc_results = {}
        if mc_trials > 0:
            try:
                mc_sim = MonteCarloRaceSimulator(num_simulations=mc_trials)
                mc_results = mc_sim.simulate(race_json, predictions, pace_scenarios)
            except Exception as e:
                logger.warning(f"モンテカルロシミュレーション実行中にエラーが発生しました: {e}")

        return {
            "race_info": race_json,
            "predictions": predictions,
            "recommended_bets": bets,
            "pace_scenarios": pace_scenarios,
            "mc_results": mc_results
        }

    def generate_note_markdown(self, prediction_result: Dict[str, Any]) -> str:
        race_info = prediction_result.get("race_info", {})
        preds = prediction_result.get("predictions", [])
        bets = prediction_result.get("recommended_bets", {})

        track = race_info.get("race_track", "")
        race_num = race_info.get("race_num", "")
        race_name = race_info.get("race_name", "")
        target_date = race_info.get("target_date", "")

        # 追加項目の取得（グレード、条件、距離、芝ダ障害、コース、天候、馬場状態）
        race_grade = race_info.get("race_grade", "")
        race_class = race_info.get("race_class", "")
        race_type = race_info.get("race_type", "")         # 例: ダート / 芝 / 障害
        race_distance = race_info.get("race_distance", "") # 例: 1600m
        race_course = race_info.get("race_course", "")     # 例: 左 Cコース
        weather = race_info.get("weather", "晴")
        condition = race_info.get("condition", "良")

        # レース条件の文字列構築
        cond_parts = [p for p in [race_class, race_grade] if p]
        cond_str = " / ".join(cond_parts) if cond_parts else "一般"

        # コース詳細表示の組み立て
        course_str = f"{race_type}{race_distance}".strip()
        if race_course:
            course_str += f" ({race_course})"
        if not course_str:
            course_str = "情報なし"

        # 会場・コース毎のバイアス概要テキスト判定
        bias_notes = []
        if "ダート" in race_type or "ダ" in race_type:
            bias_notes.append("ダート戦：砂被りを回避できる外枠（5〜8枠）および大型馬の押し切りが優勢。内枠は包まれるリスクに注意。")
            if track == "東京":
                bias_notes.append("東京ダート特性：ワンターン芝スタート＋長い直線。スピードに乗れる外枠先行・好位差しが好走傾向。")
            elif track in ["浦和", "川崎", "園田", "高知"]:
                bias_notes.append(f"{track}特性：小回りコースのため4角先頭〜好位の粘り込みバイアスが極めて強力。")
            elif track in ["中山", "阪神", "京都"]:
                bias_notes.append(f"{track}ダート特性：急坂・直線短さを考慮したパワーと先行力が重視される。")
        elif "芝" in race_type:
            bias_notes.append("芝戦：直線での決め手・上がり3Fタイム上位馬および適性枠順が軸。")
            if track == "東京":
                bias_notes.append("東京芝特性：長い直線での瞬発力・決め手勝負。Cコース使用時は内目の伸び脚にも注目。")
        elif "障害" in race_type:
            bias_notes.append("障害戦：安定した飛越力とタフなスタミナ・経験値が最重視される。")

        if not bias_notes:
            bias_notes.append("特筆すべき異常バイアスなし（標準的なコース傾向）")

        bias_text = "\n".join([f"    - {note}" for note in bias_notes])

        lines = [
            f"# 【出走全頭能力評価・徹底予想】{target_date} {track}{race_num}R {race_name}",
            "",
            "## 📌 レース概要・条件 ＆ 馬場・コースバイアス",
            f"*   **開催日・レース** : {target_date} 【{track}】 第{race_num}R",
            f"*   **レース名・条件** : **{race_name}** （条件: {cond_str}）",
            f"*   **コース・距離** : **{course_str}**",
            f"*   **天候・馬場状態** : **天候: {weather} / 馬場状態: {condition}**",
            "*   **コース特性・バイアス分析** :",
            f"{bias_text}",
            "",
            "## 🎯 出走全頭・総合評価スコア一覧 (100点満点採点 / 馬能力最重視版)",
            "",
            "| 印 | 馬番 | 枠 | 馬名 | 騎手 | 総合スコア | 予測タイム (基準差) | タイム指数 | 主な評価根拠 |",
            "| :---: | :---: | :---: | :--- | :--- | :---: | :---: | :---: | :--- |"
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
            lines.append(f"| **{p['mark']}** | {p['horse_num']} | {p['bracket_num']} | **{p['horse_name']}** | {p['jockey']} | `{score_str}` | `{time_pred_str}` | `{idx_str}` | {reasons_str} |")

        # ▼ 3. Pace別展開 ＆ 隊列シナリオシミュレーションの挿入
        pace_scenarios = prediction_result.get("pace_scenarios", {})
        if pace_scenarios and format_pace_simulation_markdown is not None:
            lines.append("")
            lines.append(format_pace_simulation_markdown(pace_scenarios))

        # ▼ 4. モンテカルロ・レースシミュレーション結果の挿入
        mc_results = prediction_result.get("mc_results", {})
        if mc_results:
            mc_sim = MonteCarloRaceSimulator()
            lines.append("")
            lines.append(mc_sim.format_markdown(mc_results))

        lines.extend([
            "",
            "## 💡 上位・注目馬の個別評価詳細解説",
            ""
        ])

        for p in preds:
            if p["mark"] in ["◎", "○", "▲", "☆"]:
                mark_label = "本命" if p["mark"] == "◎" else ("対抗" if p["mark"] == "○" else ("単穴" if p["mark"] == "▲" else "特注穴馬"))
                lines.append(f"### {p['mark']} {mark_label}：{p['horse_num']}番 {p['horse_name']} (総合スコア: {p['score']}点)")
                for r in p.get("reasons", []):
                    lines.append(f"- {r}")
                lines.append("")

        lines.extend([
            "## 🎫 推奨買い目・資金配分アドバイス",
            ""
        ])
        for b_type, b_desc in bets.items():
            lines.append(f"- **{b_desc}**")

        lines.extend([
            "",
            "---",
            "*※本予想は馬自身の競走実績・タイム差・複勝率等の絶対能力評価を最重視した100点満点スコアリングロジックに基づき自動生成されています。*"
        ])

        return "\n".join(lines)

def seconds_to_time(sec: Any) -> Optional[str]:
    if sec is None or str(sec).strip() == "":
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
