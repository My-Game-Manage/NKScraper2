"""
src/core/simulator/simulator.py
単一巨大ファイル時代の既存インポートに対する下位互換性 (Backward Compatibility) を保持するためのファサード (Facade) モジュール。

分割後の各専門モジュールから全クラス・全関数を re-export します。
"""

from .config import SimulationConfig
from .utils import (
    extract_date_digits,
    filter_past_history,
    normalize_horse_history,
    extract_last_corner_pos,
    normalize_track_type,
    time_to_seconds,
    seconds_to_time,
    determine_axis_confidence_rank,
)
from .time_index_engine import TimeIndexEngine
from .bias_analyzer import (
    PersonnelTrendAnalyzer,
    DailyBiasAnalyzer,
)
from .evaluator import (
    RaceEvaluator,
    VenueRuleFinder,
)
from .monte_carlo import (
    generate_rank_stack_bar,
    MonteCarloRaceSimulator,
)
from .predictor import RacePredictor
from .backtest_engine import SimulationEngine

__all__ = [
    # Config
    "SimulationConfig",
    # Utils
    "extract_date_digits",
    "filter_past_history",
    "normalize_horse_history",
    "extract_last_corner_pos",
    "normalize_track_type",
    "time_to_seconds",
    "seconds_to_time",
    "determine_axis_confidence_rank",
    # Engine & Analyzer
    "TimeIndexEngine",
    "PersonnelTrendAnalyzer",
    "DailyBiasAnalyzer",
    "RaceEvaluator",
    "VenueRuleFinder",
    "generate_rank_stack_bar",
    "MonteCarloRaceSimulator",
    "RacePredictor",
    "SimulationEngine",
]
