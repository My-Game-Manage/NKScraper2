"""既存の data/horses と data/results から馬インデックスを初期構築する。

使い方: python tools/build_horse_index.py [--test]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.client.horse_index import build_index_from_data

if __name__ == "__main__":
    index = build_index_from_data(is_test="--test" in sys.argv)
    print(f"馬インデックス構築完了: {len(index.horses)}頭 -> {index.path}")
