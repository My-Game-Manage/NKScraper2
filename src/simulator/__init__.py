"""
src/core/simulator/simulator.py
単一巨大ファイル時代の既存インポートに対する下位互換性 (Backward Compatibility) を保持するためのファサード (Facade) モジュール。

分割後の各専門モジュールから全クラス・全関数を re-export します。
"""
from .simulator import *