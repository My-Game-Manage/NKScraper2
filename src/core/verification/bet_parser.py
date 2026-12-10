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
    def _extract_numbers(text: str) -> List[str]:
        """テキストから2桁ゼロパディングされた馬番リストを抽出"""
        nums = re.findall(r"\b\d{1,2}\b", text)
        return [n.zfill(2) for n in nums]

    @staticmethod
    def parse_umaren_pairs(uma_str: str, honmei_num: str, himo_nums: List[str]) -> Tuple[Set[Tuple[str, str]], int]:
        """馬連・ワイドの買い目文字列から組合せペア(順不同)を抽出"""
        pairs: Set[Tuple[str, str]] = set()

        # 1. 馬連2頭軸流し: 【馬連2頭軸流し】 本線 01 − 02 / 相手 01,02 − 03, 04
        if "2頭軸" in uma_str:
            main_match = re.search(r"本線\s*(\d{1,2})\s*[-−ー—〜~➔\->→]\s*(\d{1,2})", uma_str)
            if main_match:
                m1, m2 = main_match.group(1).zfill(2), main_match.group(2).zfill(2)
                pairs.add(tuple(sorted([m1, m2])))
            partner_match = re.search(r"相手\s*([\d\s,]+)[-−ー—〜~➔\->→]\s*([\d\s,]+)", uma_str)
            if partner_match:
                axes = BetParser._extract_numbers(partner_match.group(1))
                partners = BetParser._extract_numbers(partner_match.group(2))
                for a in axes:
                    for p in partners:
                        if a != p:
                            pairs.add(tuple(sorted([a, p])))

        # 2. BOX表記: 【馬連BOX】 01, 02, 03, 04
        elif "BOX" in uma_str or "ボックス" in uma_str:
            nums = BetParser._extract_numbers(uma_str)
            if not nums:
                nums = list(set([honmei_num.zfill(2)] + [h.zfill(2) for h in himo_nums]))
            for i in range(len(nums)):
                for j in range(i + 1, len(nums)):
                    if nums[i] != nums[j]:
                        pairs.add(tuple(sorted([nums[i], nums[j]])))

        # 3. 1頭軸流し: 【馬連軸流し】 01 − 02, 03, 04
        elif "流" in uma_str or "ながし" in uma_str or "軸" in uma_str or "−" in uma_str or "-" in uma_str:
            parts = re.split(r"[-−ー—〜~➔\->→]", uma_str)
            if len(parts) >= 2:
                axes = BetParser._extract_numbers(parts[0])
                partners = BetParser._extract_numbers(parts[1])
                axis = axes[-1] if axes else honmei_num.zfill(2)
                for p in partners:
                    if p != axis:
                        pairs.add(tuple(sorted([axis, p])))
            else:
                for h in himo_nums:
                    if h != honmei_num:
                        pairs.add(tuple(sorted([honmei_num.zfill(2), h.zfill(2)])))

        # 4. 直接数字ペア抽出 (例: 01-05, 01-06)
        else:
            matches = re.findall(r"(\d{1,2})\s*[-−ー—〜~➔\->→]\s*(\d{1,2})", uma_str)
            for m1, m2 in matches:
                pair = tuple(sorted([m1.zfill(2), m2.zfill(2)]))
                pairs.add(pair)

        # フォールバック
        if not pairs and honmei_num and himo_nums:
            for h in himo_nums:
                if h != honmei_num:
                    pairs.add(tuple(sorted([honmei_num.zfill(2), h.zfill(2)])))

        count = len(pairs) if pairs else 1
        return pairs, count

    @staticmethod
    def parse_umatan_pairs(uma_str: str, honmei_num: str, himo_nums: List[str]) -> Tuple[Set[Tuple[str, str]], int]:
        """馬単の買い目文字列から組合せペア(着順固定)を抽出"""
        pairs: Set[Tuple[str, str]] = set()

        # 1. 馬単2頭軸裏表: 【馬単2頭軸裏表】 本線 01 ⇄ 02 (2点) ＋ 相手 01,02 ➔ 03, 04 (計 6点)
        if "裏表" in uma_str or "2頭軸" in uma_str:
            main_match = re.search(r"本線\s*(\d{1,2})\s*[⇄↔\-=]\s*(\d{1,2})", uma_str)
            if main_match:
                m1, m2 = main_match.group(1).zfill(2), main_match.group(2).zfill(2)
                pairs.add((m1, m2))
                pairs.add((m2, m1))
            partner_match = re.search(r"相手\s*([\d\s,]+)[➔\->→]\s*([\d\s,]+)", uma_str)
            if partner_match:
                axes = BetParser._extract_numbers(partner_match.group(1))
                partners = BetParser._extract_numbers(partner_match.group(2))
                for a in axes:
                    for p in partners:
                        if a != p:
                            pairs.add((a, p))

        # 2. 折り返し / マルチ: 【馬単折り返し】 01 ⇄ 02
        elif "折り返し" in uma_str or "マルチ" in uma_str or "⇄" in uma_str:
            match = re.search(r"(\d{1,2})\s*[⇄↔]\s*(\d{1,2})", uma_str)
            if match:
                m1, m2 = match.group(1).zfill(2), match.group(2).zfill(2)
                pairs.add((m1, m2))
                pairs.add((m2, m1))
            else:
                for h in himo_nums:
                    if h != honmei_num:
                        pairs.add((honmei_num.zfill(2), h.zfill(2)))
                        pairs.add((h.zfill(2), honmei_num.zfill(2)))

        # 3. BOX表記: 【馬単BOX】 01, 02, 03, 04
        elif "BOX" in uma_str or "ボックス" in uma_str:
            nums = BetParser._extract_numbers(uma_str)
            if not nums:
                nums = list(set([honmei_num.zfill(2)] + [h.zfill(2) for h in himo_nums]))
            for i in range(len(nums)):
                for j in range(len(nums)):
                    if i != j:
                        pairs.add((nums[i], nums[j]))

        # 4. 1着固定 / 1頭軸流し: 【馬単1着固定】 01 ➔ 02, 03, 04
        elif "1着" in uma_str or "1頭軸" in uma_str or "本線" in uma_str or "➔" in uma_str or "→" in uma_str or "->" in uma_str:
            parts = re.split(r"[➔\->→]", uma_str)
            if len(parts) >= 2:
                axes = BetParser._extract_numbers(parts[0])
                partners = BetParser._extract_numbers(parts[1])
                axis = axes[-1] if axes else honmei_num.zfill(2)
                for p in partners:
                    if p != axis:
                        pairs.add((axis, p))
            else:
                for h in himo_nums:
                    if h != honmei_num:
                        pairs.add((honmei_num.zfill(2), h.zfill(2)))

        # 5. 直接ペア抽出
        else:
            matches = re.findall(r"(\d{1,2})\s*[-−ー—〜~➔\->→]\s*(\d{1,2})", uma_str)
            for m1, m2 in matches:
                pairs.add((m1.zfill(2), m2.zfill(2)))

        # フォールバック
        if not pairs and honmei_num and himo_nums:
            for h in himo_nums:
                if h != honmei_num:
                    pairs.add((honmei_num.zfill(2), h.zfill(2)))

        count = len(pairs) if pairs else 1
        return pairs, count

    @staticmethod
    def parse_sanrenfuku_trios(san_str: str, honmei_num: str, himo_nums: List[str]) -> Tuple[Set[Tuple[str, str, str]], int]:
        """3連複の買い目文字列からトリオ(順不同)を抽出"""
        trios: Set[Tuple[str, str, str]] = set()

        # 1. フォーメーション: 【3連複フォーメーション】 1頭目: 01 / 2頭目: 02,03 / 3頭目: 02,03,04,05
        if "フォーメーション" in san_str or "1頭目" in san_str:
            parts = re.split(r"[/／]", san_str)
            legs = []
            for p in parts:
                nums = BetParser._extract_numbers(p)
                if nums:
                    legs.append(nums)
            if len(legs) >= 3:
                for a in legs[0]:
                    for b in legs[1]:
                        for c in legs[2]:
                            if len(set([a, b, c])) == 3:
                                trios.add(tuple(sorted([a, b, c])))

        # 2. 2頭軸流し: 【3連複2頭軸流し】 01, 02 − 03, 04
        elif "2頭軸" in san_str:
            parts = re.split(r"[-−ー—〜~➔\->→]", san_str)
            if len(parts) >= 2:
                axes = BetParser._extract_numbers(parts[0])
                partners = BetParser._extract_numbers(parts[1])
                if len(axes) >= 2:
                    for p in partners:
                        if p not in axes:
                            trios.add(tuple(sorted([axes[0], axes[1], p])))

        # 3. 1頭軸流し: 【3連複1頭軸流し】 01 − 02, 03, 04, 05
        elif "1頭軸" in san_str or "軸1頭" in san_str or "流" in san_str or "−" in san_str or "-" in san_str:
            parts = re.split(r"[-−ー—〜~➔\->→]", san_str)
            if len(parts) >= 2:
                axes = BetParser._extract_numbers(parts[0])
                partners = BetParser._extract_numbers(parts[1])
                axis = axes[-1] if axes else honmei_num.zfill(2)
                for i in range(len(partners)):
                    for j in range(i + 1, len(partners)):
                        p1, p2 = partners[i], partners[j]
                        if len(set([axis, p1, p2])) == 3:
                            trios.add(tuple(sorted([axis, p1, p2])))

        # 4. BOX表記: 【3連複BOX】 01, 02, 03, 04, 05
        elif "BOX" in san_str or "ボックス" in san_str:
            nums = BetParser._extract_numbers(san_str)
            if len(nums) < 3:
                nums = list(set([honmei_num.zfill(2)] + [h.zfill(2) for h in himo_nums]))
            for i in range(len(nums)):
                for j in range(i + 1, len(nums)):
                    for k in range(j + 1, len(nums)):
                        if len(set([nums[i], nums[j], nums[k]])) == 3:
                            trios.add(tuple(sorted([nums[i], nums[j], nums[k]])))

        # 5. 直接トリオ抽出
        else:
            matches = re.findall(r"(\d{1,2})\s*[-−ー—〜~➔\->→]\s*(\d{1,2})\s*[-−ー—〜~➔\->→]\s*(\d{1,2})", san_str)
            for m1, m2, m3 in matches:
                trio = tuple(sorted([m1.zfill(2), m2.zfill(2), m3.zfill(2)]))
                trios.add(trio)

        # フォールバック
        if not trios and honmei_num and len(himo_nums) >= 2:
            himo_cleaned = [h.zfill(2) for h in himo_nums if h.zfill(2) != honmei_num.zfill(2)]
            for i in range(len(himo_cleaned)):
                for j in range(i + 1, len(himo_cleaned)):
                    trios.add(tuple(sorted([honmei_num.zfill(2), himo_cleaned[i], himo_cleaned[j]])))

        count = len(trios) if trios else 1
        return trios, count

    @staticmethod
    def parse_sanrentan_triplets(santan_str: str) -> Tuple[Set[Tuple[str, str, str]], int]:
        """3連単の買い目文字列からトリプレット(着順固定)を抽出"""
        triplets: Set[Tuple[str, str, str]] = set()

        # 1. 裏表フォーメーション: 【3連単裏表フォーメーション】 1・2着: 01,02 ➔ 3着: 03,04
        if "裏表" in santan_str:
            m_top2 = re.search(r"1[・,]2着:\s*([\d\s,]+)", santan_str)
            m_3rd = re.search(r"3着:\s*([\d\s,]+)", santan_str)
            if m_top2 and m_3rd:
                top2 = BetParser._extract_numbers(m_top2.group(1))
                third = BetParser._extract_numbers(m_3rd.group(1))
                if len(top2) >= 2:
                    t1, t2 = top2[0], top2[1]
                    for t3 in third:
                        if t3 not in [t1, t2]:
                            triplets.add((t1, t2, t3))
                            triplets.add((t2, t1, t3))

        # 2. フォーメーション / 1着固定: 【3連単1着固定フォーメーション】 1着: 01 ➔ 2着: 02,03 ➔ 3着: 02,03,04,05
        elif "フォーメーション" in santan_str or "1着" in santan_str or "1頭目" in santan_str:
            parts = re.split(r"[➔\->→/／]", santan_str)
            legs = []
            for p in parts:
                nums = BetParser._extract_numbers(p)
                if nums:
                    legs.append(nums)
            if len(legs) >= 3:
                for a in legs[0]:
                    for b in legs[1]:
                        for c in legs[2]:
                            if len(set([a, b, c])) == 3:
                                triplets.add((a, b, c))

        # 3. BOX表記: 【3連単BOX】 01, 02, 03, 04
        elif "BOX" in santan_str or "ボックス" in santan_str:
            nums = BetParser._extract_numbers(santan_str)
            for a in nums:
                for b in nums:
                    for c in nums:
                        if len(set([a, b, c])) == 3:
                            triplets.add((a, b, c))

        # 4. 直接表記: 01➔02➔03 / 01→02→03
        else:
            matches = re.findall(r"(\d{1,2})\s*[➔\->→]\s*(\d{1,2})\s*[➔\->→]\s*(\d{1,2})", santan_str)
            for m1, m2, m3 in matches:
                triplets.add((m1.zfill(2), m2.zfill(2), m3.zfill(2)))

        count = len(triplets) if triplets else 1
        return triplets, count