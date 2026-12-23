"""
src/core/simulator/evaluator.py
100点満点総合スコアリング評価エンジンモジュール (障害・平地分離対応版)
"""

import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple, TYPE_CHECKING

from .evaluator_constants import (
    DEFAULT_S_JOCKEYS, DEFAULT_A_JOCKEYS, DEFAULT_TOP_STABLES,
    DEFAULT_SHINBA_JOCKEYS, DEFAULT_SHINBA_STABLES, DEFAULT_GRADED_JOCKEYS,
    DEFAULT_GRADED_STABLES, DEFAULT_BAD_CONDITION_JOCKEYS, DEFAULT_BAD_CONDITION_STABLES,
    VENUE_PROFILES
)

from .config import SimulationConfig
from .sim_utils import normalize_horse_history, filter_past_history, seconds_to_time, time_to_seconds
from .time_index_engine import TimeIndexEngine
from .daily_bias_analyzer import DailyBiasAnalyzer
from .rating_engine import RatingEngine
from .venue_rule_finder import VenueRuleFinder

from src.utils.text_utils import get_track_turn_direction
from src.core.verification.pace_analyzer import NkPaceSimulator, format_pace_simulation_markdown


if TYPE_CHECKING:
    from backtest_engine import SimulationEngine

logger = logging.getLogger(__name__)


# 加点カテゴリ分類 (配点自動探索 tools/optimize_weights.py と対応)
_COMPONENT_CATEGORIES = [
    ("place_rate", r"好走率|複勝率\d|安定"),
    ("close_finish", r"接戦|最高スピード|着差"),
    ("course_apt", r"同コース|コース適性|距離適性|同距離"),
    ("turn_apt", r"回り|右回り|左回り"),
    ("bracket", r"外枠|内枠|枠"),
    ("prev_race", r"前走"),
    ("class", r"重賞|上位クラス|格上|クラス|レイティング|ポテンシャル"),
    ("jockey", r"騎手"),
    ("stable", r"厩舎"),
    ("bias", r"バイアス|前日"),
    ("pace", r"ペース想定|展開"),
    ("penalty", r"負け要因|リスク|不振"),
]


def score_components_from_reasons(reasons):
    """理由テキストからカテゴリ別加点内訳 {カテゴリ: 点数} を作る。

    配点の自動探索で使うため、予想JSONに数値として記録する。
    合計が score と一致しない分は "unparsed" に入れる。
    """
    comp = {}
    for r in reasons or []:
        m = re.search(r"ベース能力\(.*?\): ([\d.]+)点", r)
        if m:
            comp["base"] = comp.get("base", 0.0) + float(m.group(1))
            continue
        m = re.search(r"([+-][\d.]+)pt", r)
        if not m:
            continue
        cat = "other"
        for name, pat in _COMPONENT_CATEGORIES:
            if re.search(pat, r):
                cat = name
                break
        comp[cat] = comp.get(cat, 0.0) + float(m.group(1))
    return {k: round(v, 2) for k, v in comp.items() if v != 0}


CENTRAL_VENUES = ("札幌", "函館", "福島", "新潟", "東京", "中山", "中京", "京都", "阪神", "小倉")

def _is_central_track(track):
    return any(v in str(track or "") for v in CENTRAL_VENUES)

def origin_features_from_history(history, race_track):
    """中央・地方の由来を特徴量にする (2026-12-18)。

    転厩馬や交流重賞の地方馬評価は手作業の加減点では決めにくいため、
    生の由来情報だけ記録し、重みはブレンド学習に決めさせる。
    """
    if not history:
        return {"prev_is_central": None, "central_rate_5": None,
                "central_best_rank": None, "is_transfer_first": None}
    def track_of(h):
        return str(h.get("開催", "") or h.get("場名", "") or h.get("トラック", ""))
    prev_central = _is_central_track(track_of(history[0]))
    recent5 = history[:5]
    central_rate = sum(1 for h in recent5 if _is_central_track(track_of(h))) / len(recent5)
    central_ranks = []
    for h in history[:10]:
        if _is_central_track(track_of(h)):
            r = str(h.get("着順", ""))
            if r.isdigit():
                central_ranks.append(int(r))
    return {
        "prev_is_central": 1 if prev_central else 0,
        "central_rate_5": round(central_rate, 3),
        "central_best_rank": min(central_ranks) if central_ranks else None,
        "is_transfer_first": 1 if (prev_central and not _is_central_track(race_track)) else 0,
    }

def race_context_features(race_json, history, race_track, prior_bias):
    """交流・重賞と地元割合、前日バイアスの鮮度を記録する (2026-12-18)。

    記録のみで学習キーにはまだ入れない。由来4項目の検証と混ぜないため、
    効果測定は次の検証で学習キーへ足してから行う。
    """
    text = " ".join(str(race_json.get(k, "")) for k in ("race_name", "race_class", "race_grade"))
    is_exchange = 1 if "交流" in text else 0
    # Jpn3等は race_grade に入らない場合や全角・ローマ数字表記があるため、
    # レース名・クラス含む全体を正規化して探す (2026-12-23)。
    import unicodedata
    norm = unicodedata.normalize("NFKC", text).upper()
    for roman, digit in (("Ⅰ", "1"), ("Ⅱ", "2"), ("Ⅲ", "3"),
                         ("III", "3"), ("II", "2")):
        norm = norm.replace(roman, digit)
    is_graded = 1 if ("重賞" in text or re.search(r"(JPN|G|S)[123](?!\d)", norm)) else 0
    if history:
        recent5 = history[:5]
        local_rate = sum(1 for h in recent5
                         if race_track and race_track in str(h.get("開催", "") or h.get("場名", ""))) / len(recent5)
    else:
        local_rate = None
    bias_days = None
    target = "".join(filter(str.isdigit, str(race_json.get("target_date", ""))))
    prior = "".join(filter(str.isdigit, str((prior_bias or {}).get("prior_date", ""))))
    if len(target) == 8 and len(prior) == 8:
        from datetime import datetime
        try:
            bias_days = (datetime.strptime(target, "%Y%m%d") - datetime.strptime(prior, "%Y%m%d")).days
        except ValueError:
            bias_days = None
    return {
        "is_exchange": is_exchange,
        "is_graded": is_graded,
        "local_rate_5": round(local_rate, 3) if local_rate is not None else None,
        "exchange_local": round(max(is_exchange, is_graded) * local_rate, 3) if local_rate is not None else None,
        "bias_days_ago": bias_days,
    }

def sex_age_features(horse, race_json):
    """性別・年齢と季節の交互作用を記録する (2026-12-18)。

    若齢期や夏場に牝馬が強いという傾向の検証用。記録のみで学習キーには
    まだ入れない。夏場は6〜8月、若齢は3歳以下と定義する。
    """
    text = str(horse.get("horse_age") or horse.get("sex_age") or horse.get("性齢") or "")
    is_female = 1 if "牝" in text else 0
    is_gelding = 1 if text.startswith("セ") else 0
    m = re.search(r"(\d+)", text)
    age = int(m.group(1)) if m else None
    target = "".join(filter(str.isdigit, str(race_json.get("target_date", ""))))
    month = int(target[4:6]) if len(target) == 8 else None
    return {
        "age": age,
        "is_female": is_female,
        "is_gelding": is_gelding,
        "female_young": is_female if (age is not None and age <= 3) else 0,
        "female_summer": is_female if (month is not None and 6 <= month <= 8) else 0,
    }

def closing_rank_features(history):
    """近走の上り順位を記録する (2026-12-18)。記録のみで学習キーには未追加。

    上り順位は結果追記時に計算して戦績へ入れるため、古い戦績には無い。
    値が取れた走だけで集計し、無ければnull。
    """
    ranks = []
    for h in (history or [])[:5]:
        r = re.sub(r"\D", "", str(h.get("上り順位", "") or h.get("上がり順位", "") or ""))
        if r.isdigit():
            ranks.append(int(r))
    if not ranks:
        return {"closing_top3_rate_5": None, "closing_rank_avg_3": None,
                "closing_rank_runs": 0}
    recent3 = ranks[:3]
    return {
        "closing_top3_rate_5": round(sum(1 for r in ranks if r <= 3) / len(ranks), 3),
        "closing_rank_avg_3": round(sum(recent3) / len(recent3), 2),
        "closing_rank_runs": len(ranks),
    }

def wet_track_features(history, condition):
    """道悪実績を記録する (2026-12-20)。記録のみで学習キー未追加。

    雨天補助予想の土台。過去10走のうち稍重・重・不良だった走の
    3着以内率と平均着順、当日が道悪かとの交互作用を記録する。
    """
    wet_ranks = []
    for h in (history or [])[:10]:
        cond = str(h.get("馬場", "") or h.get("馬場状態", "") or "")
        if any(k in cond for k in ("稍", "重", "不")):
            r = re.sub(r"\D", "", str(h.get("着順", "") or ""))
            if r.isdigit():
                wet_ranks.append(int(r))
    is_wet = 1 if any(k in str(condition or "") for k in ("稍", "重", "不")) else 0
    rate = round(sum(1 for r in wet_ranks if r <= 3) / len(wet_ranks), 3) if wet_ranks else None
    return {
        "wet_runs_10": len(wet_ranks),
        "wet_top3_rate": rate,
        "wet_rank_avg": round(sum(wet_ranks) / len(wet_ranks), 2) if wet_ranks else None,
        "is_wet_today": is_wet,
        "wet_x_rate": round(is_wet * rate, 3) if rate is not None else None,
    }

_CLASS_LEVELS = [
    (("G1", "JPN1", "S1"), 112), (("G2", "G3", "JPN2", "JPN3", "S2"), 105),
    (("OP", "オープン", "リステッド", "S3", "重賞", "準重賞"), 97),
    (("3勝", "A級", "A1", "A2"), 90), (("2勝", "B級", "B1", "B2", "B3"), 82),
    (("1勝", "C級", "C1", "C2", "C3"), 74), (("未勝利", "新馬"), 68),
]

def _class_level(text):
    t = str(text or "").upper()
    for keys, level in _CLASS_LEVELS:
        if any(k in t for k in keys):
            return level
    return None

def class_change_features(history, race_json):
    """降級・昇級を記録する (2026-12-20)。記録のみで学習キー未追加。

    園田の降級馬のように、上のクラスから下がってきた馬は近走着順が
    悪くても格上で走れる。前走クラス水準と今回クラス水準の差を記録する。
    """
    cur = _class_level(" ".join(str(race_json.get(k, "")) for k in
                                ("race_class", "race_grade", "race_name")))
    prev = None
    if history:
        h = history[0]
        prev = _class_level(" ".join(str(h.get(k, "")) for k in
                                     ("クラス", "条件", "レース名")))
    diff = (prev - cur) if (prev is not None and cur is not None) else None
    return {
        "prev_class_level": prev,
        "class_level_diff": diff,
        "is_downgrade": 1 if (diff is not None and diff > 0) else 0,
        "is_upgrade": 1 if (diff is not None and diff < 0) else 0,
    }

_SIRE_STATS_CACHE = None

def sire_features(sire_name, is_turf, dist_m, is_wet, stats_path="data/sire_stats.json"):
    """種牡馬の産駒成績を記録する (2026-12-20)。記録のみで学習キー未追加。

    data/sire_stats.json (tools/build_sire_stats.py で生成) があれば、
    芝・ダート別 / 距離帯別 / 道悪の3着以内率を平滑化して記録する。
    平滑化は事前率0.25・重み20走で、産駒数が少ない父ほど平均へ寄る。
    """
    global _SIRE_STATS_CACHE
    empty = {"sire_runs": 0, "sire_top3_rate": None, "sire_surface_rate": None,
             "sire_band_rate": None, "sire_wet_rate": None}
    if not sire_name:
        return empty
    if _SIRE_STATS_CACHE is None:
        import json as _json
        import os as _os
        try:
            _SIRE_STATS_CACHE = _json.load(open(stats_path, encoding="utf-8")) if _os.path.exists(stats_path) else {}
        except Exception:
            _SIRE_STATS_CACHE = {}
    c = _SIRE_STATS_CACHE.get(sire_name)
    if not c:
        return empty
    def rate(n_key, t_key):
        n, t = c.get(n_key, 0), c.get(t_key, 0)
        return round((t + 0.25 * 20) / (n + 20), 3) if n else None
    surface = "turf" if is_turf else "dirt"
    band = "short" if dist_m <= 1400 else ("mile" if dist_m <= 1800 else "long")
    return {
        "sire_runs": c.get("n", 0),
        "sire_top3_rate": rate("n", "top3"),
        "sire_surface_rate": rate(f"{surface}_n", f"{surface}_top3"),
        "sire_band_rate": rate(f"{band}_n", f"{band}_top3"),
        "sire_wet_rate": rate("wet_n", "wet_top3") if is_wet else None,
    }

def gate_parity_features(horse_num, field_size):
    """馬番の奇偶とゲート待ち時間の代理指標を記録する (2026-12-18)。

    奇数馬番は先入れ、偶数馬番は後入れのため、奇数馬は全馬ゲートインまで
    待ち時間が発生する。gate_wait は「自分の後に入る馬の数」の近似で、
    奇数馬は残り全馬分、偶数馬はほぼ0として置く。記録のみで学習キー未追加。
    """
    try:
        num = int(str(horse_num).strip())
    except (ValueError, AttributeError):
        return {"horse_num_int": None, "is_odd_num": None, "gate_wait": None}
    is_odd = 1 if num % 2 == 1 else 0
    wait = max(0, field_size - num) if is_odd else 0
    return {"horse_num_int": num, "is_odd_num": is_odd, "gate_wait": wait}

def style_features_from_history(history):
    """過去走の通過順位・上がりから脚質特徴を作る。

    early_ratio: 序盤位置/頭数 (小さいほど前)。closing: 上がり3F平均秒。
    front_rate: 4角3番手以内だった割合。
    """
    early, closing, front, n = [], [], 0, 0
    for h in (history or [])[:5]:
        passing = str(h.get("通過", "") or "")
        parts = [x for x in passing.split("-") if x.strip().isdigit()]
        field = str(h.get("頭数", "") or "")
        if parts and field.isdigit() and int(field) > 0:
            early.append(int(parts[0]) / int(field))
            if int(parts[-1]) <= 3:
                front += 1
            n += 1
        up = str(h.get("上り", "") or h.get("上がり", "") or "")
        try:
            v = float(up)
            if 30.0 < v < 45.0:
                closing.append(v)
        except ValueError:
            pass
    if not early:
        return {}
    return {
        "early_ratio": round(sum(early) / len(early), 3),
        "front_rate": round(front / n, 3) if n else 0.0,
        "closing_3f": round(sum(closing) / len(closing), 2) if closing else None,
        "style_runs": n,
    }


def apply_position_index(evaluated_horses):
    """メンバー構成から隊列を想定し、位置取り指数を加減点する。

    - 前に行く馬 (early_ratio<=0.25) が1頭だけ: 単騎逃げ +1.5
    - 前に行く馬が3頭以上: 逃げ争いで前は -1.0、差し (early>=0.6) は +1.0
    - 前に行く馬が0頭: スローペース想定で前目 (early<=0.4) +1.0、追込 -0.5
    """
    styled = [h for h in evaluated_horses if h.get("style_features")]
    if len(styled) < 4:
        return
    front = [h for h in styled if h["style_features"]["early_ratio"] <= 0.25]
    for h in styled:
        er = h["style_features"]["early_ratio"]
        adj, msg = 0.0, ""
        if len(front) == 1 and h is front[0]:
            adj, msg = 1.5, "位置取り指数: 単騎逃げ想定 +1.5pt"
        elif len(front) >= 3 and er <= 0.25:
            adj, msg = -1.0, "位置取り指数: 逃げ争い想定 -1.0pt"
        elif len(front) >= 3 and er >= 0.6:
            adj, msg = 1.0, "位置取り指数: 前崩れ展開想定 +1.0pt"
        elif len(front) == 0 and er <= 0.4:
            adj, msg = 1.0, "位置取り指数: スローペース前残り想定 +1.0pt"
        elif len(front) == 0 and er >= 0.75:
            adj, msg = -0.5, "位置取り指数: スローペース後方不利 -0.5pt"
        if adj:
            h["score"] = round(h["score"] + adj, 1)
            h["reasons"].append(msg)
    evaluated_horses.sort(key=lambda x: x["score"], reverse=True)


def apply_blend_model(evaluated_horses, model_path="data/blend_model.json"):
    """学習済みブレンドモデルの重みで現行スコアを補正する。

    blended = (1-alpha) * score + alpha * (62 + 5 * 回帰評価)
    モデルファイルが無ければ何もしない。元のスコアは original_score に残す。
    """
    import json as _json
    import os as _os
    if not _os.path.exists(model_path):
        return
    try:
        model = _json.load(open(model_path, encoding="utf-8"))
    except Exception:
        return
    keys, w, alpha = model["keys"], model["weights"], model.get("alpha", 0.5)
    med, mu, sd = model["median"], model["mean"], model["sd"]
    style_keys = ("early_ratio", "front_rate", "closing_3f")
    for h in evaluated_horses:
        reg = 0.0
        for j, k in enumerate(keys):
            src = h.get("style_features") if k in style_keys else h.get("features")
            v = (src or {}).get(k)
            if not isinstance(v, (int, float)):
                v = med.get(k, 0)
            reg += w[j] * (v - mu[j]) / (sd[j] or 1)
        h["original_score"] = h["score"]
        h["blend_reg"] = round(reg, 3)
        h["score"] = round((1 - alpha) * h["score"] + alpha * (62 + 5 * reg), 1)
    evaluated_horses.sort(key=lambda x: x["score"], reverse=True)


def apply_exchange_correction(evaluated_horses):
    """交流・重賞専用補正 (2026-12-23)。

    地方の格下相手で積んだ好走率・コース/回り適性・前日バイアス加点は
    交流重賞では能力差を逆転させやすいため半分に割り引き、代わりに
    Peakレイティングと中央実績を上積みする。地元割合が高い馬も割り引く。
    比較検証用に環境変数 KEIBA_EXCHANGE_CORRECTION=0 で無効化できる。
    補正量は features.exchange_adj、補正前スコアは pre_exchange_score に残す。
    """
    import os as _os
    if _os.environ.get("KEIBA_EXCHANGE_CORRECTION", "1") == "0":
        return
    if not evaluated_horses:
        return
    feats0 = evaluated_horses[0].get("features") or {}
    if not (feats0.get("is_exchange") or feats0.get("is_graded")):
        return
    for h in evaluated_horses:
        comp = h.get("score_components") or {}
        feats = h.get("features") or {}
        local_form = sum(max(comp.get(k, 0.0), 0.0)
                         for k in ("place_rate", "course_apt", "turn_apt", "bias"))
        adj = -0.5 * local_form
        peak = feats.get("peak_rating")
        if isinstance(peak, (int, float)):
            adj += 0.03 * (peak - 90.0)
        central_rate = feats.get("central_rate_5")
        if isinstance(central_rate, (int, float)):
            adj += 1.0 * central_rate
        central_best = feats.get("central_best_rank")
        if isinstance(central_best, (int, float)) and central_best <= 3:
            adj += 0.5
        exchange_local = feats.get("exchange_local")
        if isinstance(exchange_local, (int, float)):
            adj -= 1.5 * exchange_local
        adj = round(adj, 2)
        h["pre_exchange_score"] = h["score"]
        h["score"] = round(h["score"] + adj, 1)
        feats["exchange_adj"] = adj
        h["features"] = feats
        if isinstance(h.get("score_components"), dict):
            h["score_components"]["exchange"] = adj
        h.setdefault("reasons", []).append(f"交流・重賞補正 {adj:+.1f}pt")
    evaluated_horses.sort(key=lambda x: x["score"], reverse=True)


class RaceEvaluator:
    """出走馬の各種実績・能力・陣営・枠順・バイアス等を統合し100点満点スコアリングを実施する評価クラス"""
    DEFAULT_S_JOCKEYS = DEFAULT_S_JOCKEYS
    DEFAULT_A_JOCKEYS = DEFAULT_A_JOCKEYS
    DEFAULT_TOP_STABLES = DEFAULT_TOP_STABLES
    DEFAULT_SHINBA_JOCKEYS = DEFAULT_SHINBA_JOCKEYS
    DEFAULT_SHINBA_STABLES = DEFAULT_SHINBA_STABLES
    DEFAULT_GRADED_JOCKEYS = DEFAULT_GRADED_JOCKEYS
    DEFAULT_GRADED_STABLES = DEFAULT_GRADED_STABLES
    DEFAULT_BAD_CONDITION_JOCKEYS = DEFAULT_BAD_CONDITION_JOCKEYS
    DEFAULT_BAD_CONDITION_STABLES = DEFAULT_BAD_CONDITION_STABLES
    VENUE_PROFILES = VENUE_PROFILES

    def __init__(
        self,
        config: Any,
        jockey_profiles: Optional[Dict[str, Dict[str, Any]]] = None,
        trainer_profiles: Optional[Dict[str, Dict[str, Any]]] = None,
        empirical_races: Optional[List[Dict[str, Any]]] = None,
        results_dir: Optional[Path] = None
    ):
        self.config = config
        self.jockey_profiles = jockey_profiles or {}
        self.trainer_profiles = trainer_profiles or {}
        self.empirical_races = empirical_races or []
        self.results_dir = Path(results_dir) if results_dir else Path("data/results")
        self.time_index_engine = TimeIndexEngine(empirical_races) if TimeIndexEngine else None

        self.s_jockeys = set(self.DEFAULT_S_JOCKEYS)
        self.a_jockeys = set(self.DEFAULT_A_JOCKEYS)
        self.top_stables = set(self.DEFAULT_TOP_STABLES)

        self.s_jockey_ids: Set[str] = set()
        self.a_jockey_ids: Set[str] = set()
        self.top_stable_ids: Set[str] = set()

        self.shinba_jockeys = set(self.DEFAULT_SHINBA_JOCKEYS)
        self.shinba_stables = set(self.DEFAULT_SHINBA_STABLES)
        self.graded_jockeys = set(self.DEFAULT_GRADED_JOCKEYS)
        self.graded_stables = set(self.DEFAULT_GRADED_STABLES)
        self.bad_condition_jockeys = set(self.DEFAULT_BAD_CONDITION_JOCKEYS)
        self.bad_condition_stables = set(self.DEFAULT_BAD_CONDITION_STABLES)

        master_paths = [
            self.results_dir.parent / "analysis" / "personnel_master.json",
            Path("data/analysis/personnel_master.json"),
            Path("data_test/analysis/personnel_master.json")
        ]

        for m_path in master_paths:
            if m_path.exists():
                try:
                    with open(m_path, "r", encoding="utf-8") as f:
                        m_data = json.load(f)
                        for jid, jinfo in m_data.get("jockeys", {}).items():
                            r_lvl = jinfo.get("rank_level", "")
                            jname = jinfo.get("name", "")
                            clean_jid = re.sub(r"\D", "", str(jid))
                            if r_lvl == "S":
                                self.s_jockey_ids.add(str(jid))
                                if clean_jid:
                                    self.s_jockey_ids.add(clean_jid)
                                if jname:
                                    self.s_jockeys.add(jname)
                            elif r_lvl == "A":
                                self.a_jockey_ids.add(str(jid))
                                if clean_jid:
                                    self.a_jockey_ids.add(clean_jid)
                                if jname:
                                    self.a_jockeys.add(jname)

                        for sid, sinfo in m_data.get("stables", {}).items():
                            clean_sid = re.sub(r"\D", "", str(sid))
                            sname = sinfo.get("name", "")
                            if sinfo.get("is_top_stable", False):
                                self.top_stable_ids.add(str(sid))
                                if clean_sid:
                                    self.top_stable_ids.add(clean_sid)
                                if sname:
                                    self.top_stables.add(sname)
                    break
                except Exception as e:
                    logger.warning(f"personnel_master.json 読み込みエラー ({m_path}): {e}")

        if self.jockey_profiles:
            for j_key, prof in self.jockey_profiles.items():
                rides = prof.get("rides", 0)
                rate = prof.get("fukusho_rate", 0.0)
                clean_k = re.sub(r"\D", "", str(j_key))
                if rides >= 3:
                    if rate >= 35.0:
                        self.s_jockeys.add(str(j_key))
                        if clean_k:
                            self.s_jockey_ids.add(clean_k)
                    elif rate >= 22.0:
                        self.a_jockeys.add(str(j_key))
                        if clean_k:
                            self.a_jockey_ids.add(clean_k)

        if self.trainer_profiles:
            for t_key, prof in self.trainer_profiles.items():
                runs = prof.get("runs", 0)
                rate = prof.get("fukusho_rate", 0.0)
                clean_k = re.sub(r"\D", "", str(t_key))
                if runs >= 3 and rate >= 28.0:
                    self.top_stables.add(str(t_key))
                    if clean_k:
                        self.top_stable_ids.add(clean_k)

    def get_venue_profile_type(self, venue_name: str) -> str:
        for ptype, venues in self.VENUE_PROFILES.items():
            if any(v in venue_name for v in venues):
                return ptype
        return "STANDARD"

    def evaluate_race(
        self,
        race_json: Dict[str, Any],
        horse_master_dict: Dict[str, Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        results = race_json.get("shutuba_horses", []) or race_json.get("results", []) or race_json.get("horses", [])
        race_track = str(race_json.get("race_track", ""))
        race_type = str(race_json.get("race_type", ""))
        race_class = str(race_json.get("race_class", ""))
        race_name = str(race_json.get("race_name", ""))
        race_grade = str(race_json.get("race_grade", ""))
        condition = str(race_json.get("condition", ""))

        is_obstacle_target = ("障" in race_type or "障害" in race_type or "障害" in race_class)
        is_bad_condition = (condition in ["重", "不", "不良", "水浮"])
        venue_profile_type = self.get_venue_profile_type(race_track)

        is_dirt = ("ダ" in race_type or "ダート" in race_type or any(v in race_track for v in ["大井", "浦和", "園田", "名古屋", "金沢", "船橋", "川崎", "門別", "高知", "佐賀", "笠松", "姫路"]))
        is_turf = ("芝" in race_type)
        target_type_norm = "障害" if is_obstacle_target else ("芝" if is_turf else ("ダート" if is_dirt else ("芝" if "芝" in race_type else "ダート")))

        dist_str = re.sub(r"[^0-9]", "", str(race_json.get("race_distance", "1600")))
        target_dist_int = int(dist_str) if dist_str else 1600

        current_turn = get_track_turn_direction(race_track, target_dist_int) if callable(get_track_turn_direction) else None

        target_date_val = str(race_json.get("target_date", ""))
        prior_bias = {}
        if self.results_dir and target_date_val and race_track and DailyBiasAnalyzer:
            prior_bias = DailyBiasAnalyzer.extract_prior_bias(
                self.results_dir,
                target_date_val,
                race_track,
                all_races=self.empirical_races
            )

        horse_ratings_map = {}
        for h_item in results:
            h_id_tmp = str(h_item.get("horse_id", ""))
            h_name_tmp = str(h_item.get("horse_name", "")).strip()
            clean_h_id_tmp = re.sub(r"\D", "", h_id_tmp)
            m_data = (
                horse_master_dict.get(h_id_tmp)
                or horse_master_dict.get(clean_h_id_tmp)
                or horse_master_dict.get(h_name_tmp)
                or {}
            )
            h_hist_raw = m_data.get("horse_history", [])
            h_hist = filter_past_history(
                normalize_horse_history(h_hist_raw),
                target_date_val,
                str(race_json.get("race_id", ""))
            )
            r_prof = RatingEngine.calculate_horse_rating_profile(h_hist) if RatingEngine else {"peak_rating": 70.0, "recent_rating": 70.0}
            key_id = h_id_tmp or h_name_tmp
            if key_id:
                horse_ratings_map[key_id] = r_prof

        field_peaks = [prof["peak_rating"] for prof in horse_ratings_map.values()]
        sorted_peaks = sorted(field_peaks, reverse=True) if field_peaks else [70.0]
        max_peak = sorted_peaks[0]
        second_peak = sorted_peaks[1] if len(sorted_peaks) > 1 else max_peak
        peak_margin = max_peak - second_peak

        field_recents = [prof["recent_rating"] for prof in horse_ratings_map.values()]
        sorted_recents = sorted(field_recents, reverse=True) if field_recents else [70.0]
        max_recent = sorted_recents[0]

        evaluated_horses = []

        for horse in results:
            distance_diff_avg = None
            distance_diff_prev = None
            horse_id = str(horse.get("horse_id", ""))
            horse_name = str(horse.get("horse_name", "")).strip()
            h_key = horse_id or horse_name
            r_prof = horse_ratings_map.get(h_key, {"peak_rating": 70.0, "recent_rating": 70.0, "history_ratings": []})
            peak_r = r_prof.get("peak_rating", 70.0)
            recent_r = r_prof.get("recent_rating", 70.0)
            horse_num = str(horse.get("horse_num", ""))
            bracket_num = str(horse.get("bracket_num", ""))

            jockey_id = str(horse.get("jockey_id", "")).strip()
            clean_j_id = re.sub(r"\D", "", jockey_id)
            jockey = str(horse.get("jockey", "")).strip()

            stable_id = str(horse.get("stable_id", "")).strip()
            clean_s_id = re.sub(r"\D", "", stable_id)
            stable = str(horse.get("stable", "")).strip()

            rank = str(horse.get("rank", ""))
            odds = str(horse.get("odds", "0"))
            popularity = str(horse.get("popularity", "0"))

            horse_name = str(horse.get("horse_name", "")).strip()
            clean_h_id = re.sub(r"\D", "", horse_id)
            master_data = (
                horse_master_dict.get(horse_id)
                or horse_master_dict.get(clean_h_id)
                or horse_master_dict.get(horse_name)
                or {}
            )
            raw_history = master_data.get("horse_history", [])

            history = normalize_horse_history(raw_history)
            target_date_val = str(race_json.get("target_date", ""))
            target_race_id_val = str(race_json.get("race_id", ""))
            history = filter_past_history(history, target_date_val, target_race_id_val)

            # 🌟 障害と平地の分離フィルタリング
            def _is_obs_row(h_row):
                h_track = str(h_row.get("開催", "") or h_row.get("場名", "") or h_row.get("トラック", ""))
                h_type = str(h_row.get("race_type", "") or h_row.get("種別", ""))
                h_class = str(h_row.get("クラス", "") or h_row.get("条件", ""))
                return "障" in h_track or "障害" in h_type or "障害" in h_class

            if is_obstacle_target:
                matching_history = [h for h in history if _is_obs_row(h)]
            else:
                matching_history = [h for h in history if not _is_obs_row(h)]

            if self.time_index_engine:
                pred_time_sec, time_diff_sec, speed_idx, time_comment = self.time_index_engine.calculate_predicted_time_and_index(
                    matching_history,
                    target_track=race_track,
                    target_type=target_type_norm,
                    target_distance=target_dist_int,
                    target_class=race_class,
                    target_cond=condition
                )
            else:
                pred_time_sec, time_diff_sec, speed_idx, time_comment = None, 0.0, None, ""

            reasons = []
            if history and len(history) > 0:
                if speed_idx is not None:
                    score = float(speed_idx)
                    p_time_str = seconds_to_time(pred_time_sec) if pred_time_sec else "-"
                    reasons.append(f"ベース能力(予測タイム:{p_time_str} / 指数:{speed_idx:.1f}): {speed_idx:.1f}点")
                else:
                    score = getattr(self.config, "default_base_score", 60.0)
                    reasons.append(f"ベース能力(過去走基本点): {score:.1f}点")
            else:
                score = getattr(self.config, "newcomer_base_ability_score", 60.0)
                reasons.append(f"ベース能力(新馬・想定点): {score:.1f}点")

            # 🌟 成績・好走率評価 (同種別過去走を中心に判定)
            eval_hist = matching_history if matching_history else history
            if eval_hist and len(eval_hist) > 0:
                valid_ranks = []
                top3_cnt = 0
                same_course_top3 = 0
                same_course_cnt = 0
                same_turn_top3 = 0
                same_turn_cnt = 0
                min_time_diff = 99.0
                has_graded_top5 = False
                has_upper_class_top3 = False

                for h_row in eval_hist[:10]:
                    r_str = str(h_row.get("着順", ""))
                    r_val = 99
                    if r_str.isdigit():
                        r_val = int(r_str)
                        valid_ranks.append(r_val)
                        if r_val <= 3:
                            top3_cnt += 1

                    h_track = str(h_row.get("開催", "") or h_row.get("場名", ""))
                    h_dist = h_row.get("距離", "")
                    if race_track and race_track in h_track:
                        same_course_cnt += 1
                        if r_val <= 3:
                            same_course_top3 += 1

                    if callable(get_track_turn_direction) and current_turn:
                        past_turn = get_track_turn_direction(h_track, h_dist)
                        if past_turn == current_turn:
                            same_turn_cnt += 1
                            if r_val <= 3:
                                same_turn_top3 += 1

                    td_str = str(h_row.get("着差", "") or h_row.get("タイム差", ""))
                    td_val = 99.0
                    try:
                        td_val = float(re.sub(r"[^0-9.]", "", td_str))
                        if td_val < min_time_diff:
                            min_time_diff = td_val
                    except ValueError:
                        pass

                    h_class = str(h_row.get("クラス", "") or h_row.get("条件", "") or h_row.get("race_class", ""))
                    h_grade = str(h_row.get("グレード", "") or h_row.get("race_grade", "") or h_row.get("grade", ""))
                    h_rname = str(h_row.get("レース名", "") or h_row.get("race_name", "") or h_row.get("R名", ""))

                    is_h_graded = (
                        any(g in h_grade.upper() for g in ["G1", "G2", "G3", "JPN1", "JPN2", "JPN3", "JG1", "JG2", "JG3"])
                        or any(g in h_rname or g in h_class for g in ["重賞", "S1", "S2", "S3", "G1", "G2", "G3", "Jpn1", "Jpn2", "Jpn3"])
                    )

                    is_h_upper = is_h_graded or any(
                        u in h_class or u in h_rname
                        for u in ["オープン", "OP", "リステッド", " (L)", "（L）", "3勝", "1600万"]
                    )

                    if is_h_graded and (r_val <= 5 or td_val <= 0.5):
                        has_graded_top5 = True
                    if is_h_upper and (r_val <= 3 or td_val <= 0.5):
                        has_upper_class_top3 = True

                n_runs = len(valid_ranks)
                avg_rank = (sum(valid_ranks) / n_runs) if n_runs > 0 else 99.0
                place_rate = (top3_cnt / n_runs * 100.0) if n_runs > 0 else 0.0

                high_sc = getattr(self.config, "ability_place_rate_high_score", 2.0)
                mid_sc = getattr(self.config, "ability_place_rate_mid_score", 1.0)
                low_sc = getattr(self.config, "ability_place_rate_low_score", 0.5)

                if place_rate >= 60.0 or avg_rank <= 3.0:
                    score += high_sc
                    reasons.append(f"近5走好走率極高(複勝率{place_rate:.0f}%/平均{avg_rank:.1f}位) +{high_sc:.1f}pt")
                elif place_rate >= 40.0 or avg_rank <= 5.0:
                    score += mid_sc
                    reasons.append(f"近5走安定(複勝率{place_rate:.0f}%/平均{avg_rank:.1f}位) +{mid_sc:.1f}pt")
                elif place_rate >= 20.0 or avg_rank <= 7.0:
                    score += low_sc
                    reasons.append(f"近5走掲示板級(複勝率{place_rate:.0f}%/平均{avg_rank:.1f}位) +{low_sc:.1f}pt")

                # 🌟 Item 2: 少出走・キャリア浅い高勝率/高複勝率馬の潜在能力加点
                win_cnt = sum(1 for r in valid_ranks if r == 1)
                win_rate = (win_cnt / n_runs * 100.0) if n_runs > 0 else 0.0
                if 1 <= n_runs <= 4:
                    young_pot_sc = getattr(self.config, "young_potential_score", 1.0)
                    if win_rate >= 50.0 or place_rate >= 75.0:
                        score += young_pot_sc
                        reasons.append(f"【少出走・キャリア高実績】キャリア{n_runs}戦(勝率{win_rate:.0f}%/複勝率{place_rate:.0f}%)潜在能力評価 +{young_pot_sc:.1f}pt")


                # 🌟 Item 1: 質的条件を満たす昇級初戦前走1着馬の評価 (完勝/高指数/上位人気)
                prev_row = eval_hist[0] if len(eval_hist) > 0 else {}
                prev_rank_str = str(prev_row.get("着順", ""))
                prev_is_1st = (prev_rank_str == "1")
                has_same_class_proven = any(r <= 3 for r in valid_ranks[1:]) if len(valid_ranks) > 1 else False

                if prev_is_1st and not has_same_class_proven:
                    prev_td_str = str(prev_row.get("着差", "") or prev_row.get("タイム差", ""))
                    prev_td_val = 99.0
                    try:
                        prev_td_val = float(re.sub(r"[^0-9.-]", "", prev_td_str))
                    except ValueError:
                        pass
                    is_decisive_win = (prev_td_val <= -0.2) or ("馬身" in prev_td_str and not any(k in prev_td_str for k in ["クビ", "ハナ", "頭"]))
                    prev_high_index = (speed_idx is not None and speed_idx >= 60.0) or (recent_r >= 85.0)
                    prev_pop = str(prev_row.get("人気", "") or prev_row.get("popularity", ""))
                    prev_is_top_pop = (prev_pop in ["1", "2"])

                    if is_decisive_win or prev_high_index or prev_is_top_pop:
                        qual_stepup_sc = getattr(self.config, "qualified_stepup_score", 1.0)
                        score += qual_stepup_sc
                        reasons.append(f"【質的条件合致・昇級戦】前走1着(完勝/高指数/上位人気)勢い評価 +{qual_stepup_sc:.1f}pt")


                ex_sc = getattr(self.config, "time_diff_excellent_score", 1.5)
                gd_sc = getattr(self.config, "time_diff_good_score", 1.0)

                if min_time_diff <= 0.2:
                    score += ex_sc
                    reasons.append(f"最高スピード(接戦差{min_time_diff:.1f}s) +{ex_sc:.1f}pt")
                elif min_time_diff <= 0.5:
                    score += gd_sc
                    reasons.append(f"接戦好走歴(着差{min_time_diff:.1f}s) +{gd_sc:.1f}pt")

                cd_high = getattr(self.config, "course_distance_aptitude_high", 2.0)
                cd_mid = getattr(self.config, "course_distance_aptitude_mid", 1.0)

                if same_course_cnt >= 2:
                    sc_rate = (same_course_top3 / same_course_cnt * 100.0)
                    if sc_rate >= 50.0:
                        score += cd_high
                        reasons.append(f"同コース超得意(複勝率{sc_rate:.0f}%) +{cd_high:.1f}pt")
                    elif sc_rate >= 30.0:
                        score += cd_mid
                        reasons.append(f"同コース適性高(複勝率{sc_rate:.0f}%) +{cd_mid:.1f}pt")

                if same_turn_cnt >= 2 and current_turn:
                    turn_rate = (same_turn_top3 / same_turn_cnt * 100.0)
                    turn_high_sc = getattr(self.config, "turn_aptitude_high_score", 1.5)
                    turn_mid_sc = getattr(self.config, "turn_aptitude_mid_score", 1.0)
                    if turn_rate >= 60.0:
                        score += turn_high_sc
                        reasons.append(f"【{current_turn}超得意】同回り過去走(複勝率{turn_rate:.0f}% / {same_turn_top3}/{same_turn_cnt}走) +{turn_high_sc:.1f}pt")
                    elif turn_rate >= 40.0:
                        score += turn_mid_sc
                        reasons.append(f"【{current_turn}適性良好】同回り過去走(複勝率{turn_rate:.0f}% / {same_turn_top3}/{same_turn_cnt}走) +{turn_mid_sc:.1f}pt")
                elif same_turn_cnt >= 3 and same_turn_top3 == 0 and current_turn:
                    turn_unfit_pen = getattr(self.config, "turn_unfit_penalty", -1.0)
                    score += turn_unfit_pen
                    reasons.append(f"【自動検出不振要因】{current_turn}コース実績乏しい(過去{same_turn_cnt}走で3着以内なし) {turn_unfit_pen:+.1f}pt")

                class_proven_sc = getattr(self.config, "class_proven_score", 1.0)
                if any(r <= 3 for r in valid_ranks):
                    score += class_proven_sc
                    reasons.append(f"同クラス1~3着実績あり +{class_proven_sc:.1f}pt")

                graded_score = getattr(self.config, "graded_proven_score", 2.0)
                upper_score = getattr(self.config, "upper_class_proven_score", 1.0)

                if has_graded_top5:
                    score += graded_score
                    reasons.append(f"重賞・グレード競走実績あり(5着以内/接戦) +{graded_score:.1f}pt")
                elif has_upper_class_top3:
                    score += upper_score
                    reasons.append(f"OP・上級クラス好走実績あり(3着以内/接戦) +{upper_score:.1f}pt")

            try:
                b_num = int(bracket_num)
            except ValueError:
                b_num = 0

            dirt_outer_sc = getattr(self.config, "dirt_outer_bracket_score", 1.0)
            turf_fav_sc = getattr(self.config, "turf_favorable_bracket_score", 1.0)

            if is_dirt:
                if b_num >= 5:
                    score += dirt_outer_sc
                    reasons.append(f"ダート外枠優位({b_num}枠) +{dirt_outer_sc:.1f}pt")
            elif is_turf:
                if b_num in [5, 7]:
                    score += turf_fav_sc
                    reasons.append(f"芝好走枠({b_num}枠) +{turf_fav_sc:.1f}pt")

            is_s_jockey = (
                (jockey_id and jockey_id in self.s_jockey_ids)
                or (clean_j_id and clean_j_id in self.s_jockey_ids)
                or any(sj in jockey for sj in self.s_jockeys if sj)
            )
            is_a_jockey = (
                (jockey_id and jockey_id in self.a_jockey_ids)
                or (clean_j_id and clean_j_id in self.a_jockey_ids)
                or any(aj in jockey for aj in self.a_jockeys if aj)
            )

            s_jockey_sc = getattr(self.config, "s_jockey_score", 2.0)
            a_jockey_sc = getattr(self.config, "a_jockey_score", 1.0)

            if is_s_jockey:
                score += s_jockey_sc
                reasons.append(f"S評価騎手({jockey}) +{s_jockey_sc:.1f}pt")
            elif is_a_jockey:
                score += a_jockey_sc
                reasons.append(f"A評価騎手({jockey}) +{a_jockey_sc:.1f}pt")

            is_top_stable = (
                (stable_id and stable_id in self.top_stable_ids)
                or (clean_s_id and clean_s_id in self.top_stable_ids)
                or any(st in stable for st in self.top_stables if st)
            )

            if is_top_stable:
                top_stable_pts = getattr(self.config, "top_stable_revival_score", 1.5)
                score += top_stable_pts
                reasons.append(f"トップ厩舎・リーディング上位({stable}) +{top_stable_pts:.1f}pt")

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

                if (jockey and jockey in prior_bias.get("hot_jockeys", set())) or (jockey_id and jockey_id in prior_bias.get("hot_jockeys", set())):
                    score += 1.0
                    reasons.append(f"前日({p_date})同会場好調騎手({jockey}) +1.0pt")
                if (stable and stable in prior_bias.get("hot_stables", set())) or (stable_id and stable_id in prior_bias.get("hot_stables", set())):
                    score += 1.0
                    reasons.append(f"前日({p_date})同会場好調厩舎({stable}) +1.0pt")

            h_key = horse_id or horse_name
            r_prof = horse_ratings_map.get(h_key, {"peak_rating": 70.0, "recent_rating": 70.0, "history_ratings": []})
            peak_r = r_prof.get("peak_rating", 70.0)
            recent_r = r_prof.get("recent_rating", 70.0)

            if peak_r >= 105.0:
                score += 2.0
                reasons.append(f"【G1/超抜レイティング保持(Peak:{peak_r:.1f})】 +2.0pt")
            elif peak_r >= 95.0:
                score += 1.5
                reasons.append(f"【G2/G3/OP級レイティング保持(Peak:{peak_r:.1f})】 +1.5pt")
            elif peak_r >= 88.0:
                score += 1.0
                reasons.append(f"【3勝/A級レイティング保持(Peak:{peak_r:.1f})】 +1.0pt")

            if peak_r == max_peak and peak_r >= 90.0:
                if peak_margin >= 3.0:
                    score += 2.5
                    reasons.append(f"【メンバー単独最上位レイティング(Peak:{peak_r:.1f} / 2位差:{peak_margin:.1f})】 +2.5pt")
                else:
                    score += 1.5
                    reasons.append(f"【メンバー最高レイティング(Peak:{peak_r:.1f})】 +1.5pt")
            elif (max_peak - peak_r <= 6.0) and peak_r >= 88.0:
                score += 1.0
                reasons.append(f"【メンバー上位レイティング(Peak:{peak_r:.1f})】 +1.0pt")

            # 🌟 Item 3: Peak Rating メンバー上位馬のクラス実績未反映カバー
            peak_pot_sc = getattr(self.config, "peak_rating_potential_score", 1.0)
            if (peak_r == max_peak or (max_peak - peak_r <= 2.0)) and peak_r >= 85.0:
                if not any(r <= 3 for r in valid_ranks) and not has_upper_class_top3:
                    score += peak_pot_sc
                    reasons.append(f"【ポテンシャルレイティング保証】同クラス実績未反映もメンバー最高峰レイティング保持(Peak:{peak_r:.1f}) +{peak_pot_sc:.1f}pt")


            if recent_r >= 95.0 or (recent_r == max_recent and recent_r >= 88.0):
                score += 1.0
                reasons.append(f"【近走高レイティングパフォーマンス(近走平均:{recent_r:.1f})】 +1.0pt")

            # 🌟 負け要因・失速リスク評価 (障害を除外した平地同種別履歴で計算)
            if eval_hist and len(eval_hist) > 0:
                past_dists = []
                for h_row in eval_hist[:5]:
                    d_s = re.sub(r"[^0-9]", "", str(h_row.get("距離", "0")))
                    if d_s.isdigit() and int(d_s) > 0:
                        past_dists.append(int(d_s))
                if past_dists:
                    avg_past_d = sum(past_dists) / len(past_dists)
                    distance_diff_avg = target_dist_int - avg_past_d
                    distance_diff_prev = target_dist_int - past_dists[0]
                    # 大幅延長のみ減点。短縮は脚質次第でプラスにも働くため一律減点しない
                    # (2026-12-15: 短縮馬は減点で印を落とされた割によく走っていた)。
                    # 距離差そのものは features に記録し、ブレンド学習で重みを決める。
                    if distance_diff_avg >= 400:
                        dist_pen = getattr(self.config, "distance_shift_penalty", -2.0)
                        score += dist_pen
                        reasons.append(f"【自動検出負け要因】急激な距離延長(過去走平均{avg_past_d:.0f}m➔今回{target_dist_int}m)適応失速リスク {dist_pen:+.1f}pt")
                    elif distance_diff_avg <= -400:
                        reasons.append(f"大幅な距離短縮(過去走平均{avg_past_d:.0f}m➔今回{target_dist_int}m)")

            w_diff_str = str(horse.get("weight_diff", "0"))
            try:
                w_diff_val = float(re.sub(r"[^0-9.-]", "", w_diff_str))
                if abs(w_diff_val) >= 10.0:
                    w_pen = getattr(self.config, "weight_shift_penalty", -1.5)
                    score += w_pen
                    reasons.append(f"【自動検出負け要因】馬体重急激増減({w_diff_val:+.0f}kg)仕上がり・体調リスク {w_pen:+.1f}pt")
            except ValueError:
                pass

            if venue_profile_type == "FRONT_RUNNER_SHORT" and b_num in [7, 8]:
                short_outer_pen = getattr(self.config, "short_track_outer_penalty", -2.0)
                score += short_outer_pen
                reasons.append(f"【自動検出負け要因】小回り会場({race_track})大外枠({b_num}枠)被せられ・距離ロスリスク {short_outer_pen:+.1f}pt")

            if is_dirt and is_bad_condition and b_num in [1, 2]:
                bad_inner_pen = getattr(self.config, "bad_track_inner_penalty", -1.5)
                score += bad_inner_pen
                reasons.append(f"【自動検出負け要因】重/不良ダート内枠(1~2枠)砂被り失速リスク {bad_inner_pen:+.1f}pt")

            if eval_hist and len(eval_hist) > 0:
                prev_r_str = str(eval_hist[0].get("着順", ""))
                if prev_r_str.isdigit() and int(prev_r_str) >= 10:
                    if not (is_s_jockey or is_a_jockey or is_top_stable or has_graded_top5 or peak_r >= 100.0):
                        blowout_pen = getattr(self.config, "unmitigated_blowout_penalty", -2.0)
                        score += blowout_pen
                        reasons.append(f"【自動検出負け要因】前走大敗({prev_r_str}着)理由なき不振継続リスク {blowout_pen:+.1f}pt")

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
                "predicted_time": seconds_to_time(pred_time_sec) if pred_time_sec else "-",
                "time_diff": time_diff_sec,
                "max_time_index": speed_idx,
                "reasons": reasons,
                "style_features": style_features_from_history(matching_history),
                "features": {
                    "base_index": speed_idx if speed_idx is not None else getattr(self.config, "newcomer_base_ability_score", 60.0),
                    "place_rate_5": locals().get("place_rate"),
                    "avg_rank_5": locals().get("avg_rank"),
                    "peak_rating": peak_r,
                    "recent_rating": recent_r,
                    "bracket": b_num,
                    "weight_diff": locals().get("w_diff_val"),
                    "prev_rank": int(str(eval_hist[0].get("着順", ""))) if eval_hist and str(eval_hist[0].get("着順", "")).isdigit() else None,
                    "jockey_fukusho_rate": (self.jockey_profiles.get(jockey_id) or self.jockey_profiles.get(clean_j_id) or self.jockey_profiles.get(jockey) or {}).get("fukusho_rate"),
                    "jockey_rides": (self.jockey_profiles.get(jockey_id) or self.jockey_profiles.get(clean_j_id) or self.jockey_profiles.get(jockey) or {}).get("rides"),
                    "stable_fukusho_rate": (self.trainer_profiles.get(stable_id) or self.trainer_profiles.get(clean_s_id) or self.trainer_profiles.get(stable) or {}).get("fukusho_rate") if True else None,
                    "is_s_jockey": bool(locals().get("is_s_jockey")),
                    "is_a_jockey": bool(locals().get("is_a_jockey")),
                    "is_top_stable": bool(locals().get("is_top_stable")),
                    "distance_diff_avg": locals().get("distance_diff_avg"),
                    "distance_diff_prev": locals().get("distance_diff_prev"),
                    **origin_features_from_history(matching_history, race_track),
                    **race_context_features(race_json, matching_history, race_track, prior_bias),
                    **sex_age_features(horse, race_json),
                    **closing_rank_features(matching_history),
                    **gate_parity_features(horse_num, len(results)),
                    **wet_track_features(matching_history, condition),
                    **class_change_features(matching_history, race_json),
                    **sire_features(((master_data.get("horse_prof") or {}).get("sire") or {}).get("name"),
                                    is_turf, target_dist_int, is_bad_condition),
                },
                "pedigree": {
                    "sire": ((master_data.get("horse_prof") or {}).get("sire") or {}).get("name"),
                    "dam_sire": ((master_data.get("horse_prof") or {}).get("dam_sire") or {}).get("name"),
                },
                "raw_reasons": horse.get("reasons", []),
                "peak_rating": peak_r,
                "recent_rating": recent_r
            })

        evaluated_horses.sort(key=lambda x: x["score"], reverse=True)

        # レース内の中央転入馬割合を記録 (2026-12-20、記録のみ)
        if evaluated_horses:
            _tr = [h["features"].get("is_transfer_first") or 0 for h in evaluated_horses]
            _rate = round(sum(_tr) / len(_tr), 3)
            for h in evaluated_horses:
                h["features"]["transfer_rate_in_race"] = _rate
                h["features"]["transfer_x_self"] = round(_rate * (h["features"].get("is_transfer_first") or 0), 3)

        if NkPaceSimulator is not None and evaluated_horses:
            try:
                dist_str = str(race_json.get("race_distance", "1400"))
                dist_match = re.search(r'\d+', dist_str)
                dist_m = int(dist_match.group()) if dist_match else 1400

                pace_sim = NkPaceSimulator(venue_name=race_track, distance_m=dist_m)
                pace_res = pace_sim.simulate(evaluated_horses, race_json, horse_master_dict)

                if pace_res:
                    sc_a = pace_res.get("scenario_a", {})
                    sc_b = pace_res.get("scenario_b", {})
                    prob_high = sc_a.get("probability", 0)
                    prob_slow = sc_b.get("probability", 0)

                    if prob_high >= 40:
                        pace_mode = "HIGH"
                    elif prob_slow >= 40:
                        pace_mode = "SLOW"
                    else:
                        pace_mode = "MID"

                    if pace_mode != "MID":
                        for h in evaluated_horses:
                            h_id = str(h.get("horse_id", ""))
                            master = horse_master_dict.get(h_id)
                            tactic, _ = pace_sim._determine_tactic(h, master)

                            adj = 0.0
                            reason_msg = ""

                            if pace_mode == "HIGH":
                                if tactic == "逃げ":
                                    adj = -1.5
                                    reason_msg = "ハイペース想定(逃げ競合・ハナ争い負荷) -1.5pt"
                                elif tactic in ["差し", "追込"]:
                                    adj = 1.5
                                    reason_msg = "ハイペース想定(前崩れ展開好機) +1.5pt"
                            elif pace_mode == "SLOW":
                                if tactic in ["逃げ", "先行"]:
                                    adj = 1.5
                                    reason_msg = "スローペース想定(単騎前残り恵まれ) +1.5pt"
                                elif tactic == "追込":
                                    adj = -1.0
                                    reason_msg = "スローペース想定(後方届かず懸念) -1.0pt"

                            if adj != 0.0:
                                h["score"] = min(100.0, max(0.0, round(h["score"] + adj, 1)))
                                h["reasons"].append(reason_msg)

                        evaluated_horses.sort(key=lambda x: x["score"], reverse=True)
            except Exception as e:
                logger.error(f"Pace score adjustment error: {e}")

        apply_position_index(evaluated_horses)

        for h in evaluated_horses:
            comp = score_components_from_reasons(h.get("reasons"))
            diff = round(h["score"] - sum(comp.values()), 2)
            if diff != 0:
                comp["unparsed"] = diff
            h["score_components"] = comp

        apply_blend_model(evaluated_horses)
        apply_exchange_correction(evaluated_horses)

        # レース内偏差値を記録 (2026-12-20)。平均50・標準偏差10。
        if evaluated_horses:
            _scores = [h["score"] for h in evaluated_horses]
            _mean = sum(_scores) / len(_scores)
            _var = sum((x - _mean) ** 2 for x in _scores) / len(_scores)
            _sd = _var ** 0.5
            for h in evaluated_horses:
                _dev = 50.0 + 10.0 * (h["score"] - _mean) / _sd if _sd > 0 else 50.0
                h["score_deviation"] = round(_dev, 1)
                h["features"]["score_deviation"] = round(_dev, 1)

        return evaluated_horses
