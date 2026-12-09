"""
src/core/verification/bet_parser.py
予想Markdownの推奨買い目テキストの構文解析および購入組み合わせ（ペア/トリオ）抽出モジュール
"""

import re
import logging
from typing import Any, List, Set, Tuple

logger = logging.getLogger(__name__)


class BetParser:
    """推奨買い目テキストの構文解析および賭式別（馬連/馬単/3連複/3連単）購入組み合わせ抽出クラス"""

    @staticmethod
    def parse_payout_amount(payout_val: Any) -> float:
        """払戻金額の数値変換"""
        if isinstance(payout_val, (int, float)):
            return float(payout_val)
        s = str(payout_val).replace(",", "").replace("円", "").strip()
        try:
            return float(s)
        except ValueError:
            return 0.0

    @staticmethod
    def parse_umaren_pairs(uma_str: str, honmei_num: str, himo_nums: List[str]) -> Tuple[Set[Tuple[str, str]], int]:
        """馬連の買い目文字列から組合せペア(順不同)を抽出"""
        pairs: Set[Tuple[str, str]] = set()
        count = 0

        # 流し・ながし表記
        if "流" in uma_str or "ながし" in uma_str or "軸" in uma_str:
            for h in himo_nums:
                if h != honmei_num:
                    pair = tuple(sorted([honmei_num.zfill(2), h.zfill(2)]))
                    pairs.add(pair)
            count = len(pairs)
        # BOX表記
        elif "BOX" in uma_str or "ボックス" in uma_str:
            all_nums = list(set([honmei_num.zfill(2)] + [h.zfill(2) for h in himo_nums]))
            for i in range(len(all_nums)):
                for j in range(i + 1, len(all_nums)):
                    pair = tuple(sorted([all_nums[i], all_nums[j]]))
                    pairs.add(pair)
            count = len(pairs)
        else:
            # 直接数字ペア抽出 (例: 01-05, 01-06)
            matches = re.findall(r"(\d{1,2})[-ー—〜~](\d{1,2})", uma_str)
            for m1, m2 in matches:
                pair = tuple(sorted([m1.zfill(2), m2.zfill(2)]))
                pairs.add(pair)
            count = len(pairs) if pairs else 1

        return pairs, count

    @staticmethod
    def parse_umatan_pairs(uma_str: str, honmei_num: str, himo_nums: List[str]) -> Tuple[Set[Tuple[str, str]], int]:
        """馬単の買い目文字列から組合せペア(着順固定)を抽出"""
        pairs: Set[Tuple[str, str]] = set()
        count = 0

        if "マルチ" in uma_str or "折り返し" in uma_str:
            for h in himo_nums:
                if h != honmei_num:
                    pairs.add((honmei_num.zfill(2), h.zfill(2)))
                    pairs.add((h.zfill(2), honmei_num.zfill(2)))
            count = len(pairs)
        elif "1着軸" in uma_str or "1頭軸" in uma_str or "→" in uma_str or "->" in uma_str:
            for h in himo_nums:
                if h != honmei_num:
                    pairs.add((honmei_num.zfill(2), h.zfill(2)))
            count = len(pairs)
        elif "2着軸" in uma_str:
            for h in himo_nums:
                if h != honmei_num:
                    pairs.add((h.zfill(2), honmei_num.zfill(2)))
            count = len(pairs)
        elif "BOX" in uma_str or "ボックス" in uma_str:
            all_nums = list(set([honmei_num.zfill(2)] + [h.zfill(2) for h in himo_nums]))
            for i in range(len(all_nums)):
                for j in range(len(all_nums)):
                    if i != j:
                        pairs.add((all_nums[i], all_nums[j]))
            count = len(pairs)
        else:
            matches = re.findall(r"(\d{1,2})[-ー—〜~>→](\d{1,2})", uma_str)
            for m1, m2 in matches:
                pairs.add((m1.zfill(2), m2.zfill(2)))
            count = len(pairs) if pairs else 1

        return pairs, count

    @staticmethod
    def parse_sanrenfuku_trios(san_str: str, honmei_num: str, himo_nums: List[str]) -> Tuple[Set[Tuple[str, str, str]], int]:
        """3連複の買い目文字列からトリオ(順不同)を抽出"""
        trios: Set[Tuple[str, str, str]] = set()
        count = 0

        himo_cleaned = [h.zfill(2) for h in himo_nums if h.zfill(2) != honmei_num.zfill(2)]

        if "1頭軸" in san_str or "軸1頭" in san_str:
            for i in range(len(himo_cleaned)):
                for j in range(i + 1, len(himo_cleaned)):
                    trio = tuple(sorted([honmei_num.zfill(2), himo_cleaned[i], himo_cleaned[j]]))
                    trios.add(trio)
            count = len(trios)
        elif "BOX" in san_str or "ボックス" in san_str:
            all_nums = list(set([honmei_num.zfill(2)] + himo_cleaned))
            for i in range(len(all_nums)):
                for j in range(i + 1, len(all_nums)):
                    for k in range(j + 1, len(all_nums)):
                        trio = tuple(sorted([all_nums[i], all_nums[j], all_nums[k]]))
                        trios.add(trio)
            count = len(trios)
        else:
            matches = re.findall(r"(\d{1,2})[-ー—〜~](\d{1,2})[-ー—〜~](\d{1,2})", san_str)
            for m1, m2, m3 in matches:
                trio = tuple(sorted([m1.zfill(2), m2.zfill(2), m3.zfill(2)]))
                trios.add(trio)
            count = len(trios) if trios else 1

        return trios, count

    @staticmethod
    def parse_sanrentan_triplets(santan_str: str) -> Tuple[Set[Tuple[str, str, str]], int]:
        """3連単の買い目文字列からトリプレット(着順固定)を抽出"""
        triplets: Set[Tuple[str, str, str]] = set()
        # [→->] を [→>\-] または [→\->] に修正
        matches = re.findall(r"(\d{1,2})[→>\-](\d{1,2})[→>\-](\d{1,2})", santan_str)
        for m1, m2, m3 in matches:
            triplets.add((m1.zfill(2), m2.zfill(2), m3.zfill(2)))
        count = len(triplets) if triplets else 1
        return triplets, count
