"""
src/core/missed_favorite_analyzer.py
取りこぼし1番人気馬（1番人気1着＆AI評価△以下）の優先順位・差分比較による詳細低評価要因分析モジュール
"""

import re
import logging
from typing import Dict, List, Any, Optional

logger = logging.getLogger(__name__)


def format_date_str(date_val: str) -> str:
    """YYYYMMDD を YYYY年MM月DD日 形式にフォーマット"""
    d_str = "".join(filter(str.isdigit, str(date_val)))
    if len(d_str) == 8:
        return f"{d_str[:4]}年{int(d_str[4:6])}月{int(d_str[6:8])}日"
    return str(date_val)


def _extract_base_index(reasons: List[str]) -> Optional[float]:
    """理由リストからベース能力・タイム指数を抽出"""
    for r in reasons:
        m = re.search(r"指数:\s*([0-9.]+)", r) or re.search(r"([0-9.]+)点", r)
        if m:
            try:
                return float(m.group(1))
            except ValueError:
                pass
    return None


class MissedFavoriteAnalyzer:
    """世間では1番人気で実際に1着となったが、AIスコアリングで△以下（△・✕・−）と低評価になった馬を抽出し要因分析を行うクラス"""

    def analyze_missed_favorites(self, verified_races: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        照合済みレース結果データのリストから取りこぼし1番人気馬を抽出し、
        本命馬(◎)との相対比較および減点優先順位に基づき真の低評価原因を特定する
        """
        missed_items = []
        low_top3_items = []  # 1〜3着なのに低評価 (△以下)
        high_flop_items = []  # 高評価 (◎○▲) なのに凡走 (7着以下)
        high_abnormal_items = []  # 高評価 (◎○▲) だが除外・中止・失格・照合不可等で正常完走でない馬
        cause_counts = {
            "前走大敗ペナルティの過剰減点": 0,
            "急激な距離変更ペナルティの適用": 0,
            "枠順・コース構造ペナルティの適用": 0,
            "馬体重急変ペナルティの適用": 0,
            "本命馬(◎)とのタイム指数・基本能力差": 0,
            "昇級初戦(完勝/高指数未達)のポテンシャル未反映": 0,
            "キャリア浅い少出走馬の勝率・ポテンシャル未反映": 0,
            "本命馬(◎)との騎手・厩舎ボーナス差": 0,
            "本命馬(◎)とのコース・回り適性加点差": 0,
            "本命馬(◎)とのクラス・実績加点差": 0,
            "その他・複合要素": 0,
        }

        for vr in verified_races:
            track = str(vr.get("race_track", ""))
            r_num = str(vr.get("race_num", ""))
            r_num_fmt = r_num.zfill(2)
            r_name = str(vr.get("race_name", ""))

            mark_verifs = vr.get("mark_verification", [])
            if not mark_verifs:
                continue

            # レース内の本命馬 (◎) を特定
            honmei = next((m for m in mark_verifs if m.get("mark") == "◎"), None)
            honmei_score = honmei.get("score", 60.0) if honmei else 60.0
            honmei_reasons = honmei.get("reasons", []) if honmei else []
            honmei_reasons_text = " / ".join(honmei_reasons)
            honmei_base_idx = _extract_base_index(honmei_reasons)

            for mv in mark_verifs:
                pop = str(mv.get("pop", ""))
                rank = mv.get("actual_rank", 99)
                rank_raw = str(mv.get("actual_rank_raw", "") or "").strip()
                result_found = mv.get("result_found", True)
                mark = mv.get("mark", "−")
                # 着順が数字でない馬 (除外・競走中止・失格・取消等) は
                # prediction_verifier 側で actual_rank=99 になる。
                # 結果データに該当馬が無い場合も 99 になるため、状態を分けて保持する。
                if not result_found:
                    abnormal_status = "照合不可（結果データに該当馬なし・要確認）"
                elif rank_raw and not rank_raw.isdigit():
                    abnormal_status = rank_raw
                elif isinstance(rank, int) and rank >= 99:
                    abnormal_status = "着順不明（99）"
                else:
                    abnormal_status = ""

                # --- 追加反省項目の収集 (2026-12-20) ---
                _base = {
                    "race_track": track, "race_num": r_num_fmt, "race_name": r_name,
                    "horse_num": str(mv.get("horse_num", "")).zfill(2),
                    "horse_name": str(mv.get("horse_name", "")),
                    "jockey": str(mv.get("jockey", "")),
                    "mark": mark, "score": mv.get("score", 0.0),
                    "actual_rank": rank, "actual_rank_raw": rank_raw,
                    "result_found": result_found,
                    "abnormal_status": abnormal_status, "pop": pop,
                    "reasons": mv.get("reasons", []),
                    "honmei_num": str(honmei.get("horse_num", "")).zfill(2) if honmei else "",
                    "honmei_name": str(honmei.get("horse_name", "")) if honmei else "",
                    "honmei_score": honmei_score,
                    "score_gap": max(0.0, honmei_score - mv.get("score", 0.0)),
                }
                if isinstance(rank, int) and 1 <= rank <= 3 and mark in ["△", "✕", "−"]:
                    low_top3_items.append(_base)
                # 異常走・照合不可は「凡走」とは分けて別枠へ入れる。
                if mark in ["◎", "○", "▲"] and abnormal_status:
                    high_abnormal_items.append(_base)
                elif isinstance(rank, int) and 7 <= rank < 99 and mark in ["◎", "○", "▲"]:
                    high_flop_items.append(_base)

                # 条件: 単勝1番人気 ＆ 実際1着 ＆ AI判定印が △, ✕, − (◎, ○, ▲, ☆ の上位に選べなかった馬)
                if (pop == "1" or mv.get("is_1st_pop_win")) and rank == 1 and mark in ["△", "✕", "−"]:
                    reasons = mv.get("reasons", [])
                    reasons_text = " / ".join(reasons)
                    score = mv.get("score", 0.0)
                    h_num = str(mv.get("horse_num", "")).zfill(2)
                    h_name = str(mv.get("horse_name", ""))
                    jockey = str(mv.get("jockey", ""))
                    target_base_idx = _extract_base_index(reasons)

                    score_gap = max(0.0, honmei_score - score)

                    # --- 優先順位・差分比較による要因特定ロジック ---
                    detected_causes = []
                    details_explanation = []

                    # 1. 優先度1: 明確な自動ペナルティ（減点）の有無
                    has_penalty = False
                    if "前走大敗" in reasons_text or "不振継続" in reasons_text:
                        c_name = "前走大敗ペナルティの過剰減点"
                        detected_causes.append(c_name)
                        details_explanation.append("前走大敗(10着以下)リスクによる減点(-2.0pt)が直接響いてスコアが低下。")
                        has_penalty = True

                    if "距離変更" in reasons_text or "失速リスク" in reasons_text:
                        c_name = "急激な距離変更ペナルティの適用"
                        detected_causes.append(c_name)
                        details_explanation.append("近5走平均距離からの急変(±400m以上)ペナルティ(-2.0pt)が評価を押し下げ。")
                        has_penalty = True

                    if any(k in reasons_text for k in ["被せられ", "砂被り", "包まれ"]):
                        c_name = "枠順・コース構造ペナルティの適用"
                        detected_causes.append(c_name)
                        details_explanation.append("小回り大外枠または重/不良ダート内枠の展開・砂被りペナルティ(-1.5〜2.5pt)を適用。")
                        has_penalty = True

                    if "馬体重" in reasons_text and "増減" in reasons_text:
                        c_name = "馬体重急変ペナルティの適用"
                        detected_causes.append(c_name)
                        details_explanation.append("馬体重大幅増減(±10kg以上)の仕上がり懸念ペナルティ(-1.5pt)を適用。")
                        has_penalty = True

                    # 2. 優先度2: タイム指数・基本能力の差
                    index_gap_exist = False
                    if honmei_base_idx is not None and target_base_idx is not None:
                        idx_diff = honmei_base_idx - target_base_idx
                        if idx_diff >= 3.0:
                            c_name = "本命馬(◎)とのタイム指数・基本能力差"
                            detected_causes.append(c_name)
                            details_explanation.append(f"ベース能力指数が{target_base_idx:.1f}で、本命◎({honmei_base_idx:.1f})に{idx_diff:.1f}pt及ばず。")
                            index_gap_exist = True
                    elif score < 50.0 or "新馬・想定点" in reasons_text:
                        c_name = "本命馬(◎)とのタイム指数・基本能力差"
                        detected_causes.append(c_name)
                        details_explanation.append("過去走の走破タイム・指数水準が低く基本能力スコアが伸び悩んだ。")
                        index_gap_exist = True

                    # 3. 優先度3: 本命馬(◎)にあって対象馬になかった加点差分 (相対比較)
                    # A. 騎手・厩舎ボーナス差
                    honmei_has_jockey = any(k in honmei_reasons_text for k in ["S評価騎手", "A評価騎手", "トップ厩舎"])
                    target_has_jockey = any(k in reasons_text for k in ["S評価騎手", "A評価騎手", "トップ厩舎"])
                    if honmei_has_jockey and not target_has_jockey:
                        c_name = "本命馬(◎)との騎手・厩舎ボーナス差"
                        detected_causes.append(c_name)
                        details_explanation.append("本命馬(◎)には陣営・騎手ボーナス(+1.0〜3.0pt)が加算されたが、本馬には未付与。")

                    # B. コース・回り適性加点差
                    honmei_has_track = any(k in honmei_reasons_text for k in ["同コース", "同回り", "超得意", "適性良好"])
                    target_has_track = any(k in reasons_text for k in ["同コース", "同回り", "超得意", "適性良好"])
                    if honmei_has_track and not target_has_track:
                        c_name = "本命馬(◎)とのコース・回り適性加点差"
                        detected_causes.append(c_name)
                        details_explanation.append("本命馬(◎)にはコース・左右回り適性加点(+1.0〜2.0pt)が付与されたが、本馬は実績未評価。")

                    # C. クラス・重賞実績加点差
                    honmei_has_class = any(k in honmei_reasons_text for k in ["同クラス1~3着", "重賞", "OP・上級"])
                    target_has_class = any(k in reasons_text for k in ["同クラス1~3着", "重賞", "OP・上級"])
                    if honmei_has_class and not target_has_class:
                        c_name = "本命馬(◎)とのクラス・実績加点差"
                        detected_causes.append(c_name)
                        details_explanation.append("本命馬(◎)には実績上位加点(+1.0〜2.0pt)が付与されたが、本馬は昇級初戦等で未付与。")

                    # 4. 優先度4: それでも要因がない場合（昇級初戦ポテンシャル/キャリア未評価）
                    if not detected_causes:
                        if "質的条件合致" not in reasons_text and "同クラス1~3着実績あり" not in reasons_text:
                            c_name = "昇級初戦(完勝/高指数未達)のポテンシャル未反映"
                            detected_causes.append(c_name)
                            details_explanation.append("前走1着での昇級戦。前走着差完勝・高タイム指数・人気上がり最速の質的条件を満たせず加点漏れ。")
                        elif "少出走・キャリア高実績" not in reasons_text:
                            c_name = "キャリア浅い少出走馬の勝率・ポテンシャル未反映"
                            detected_causes.append(c_name)
                            details_explanation.append("通算4走以下の浅いキャリア。勝率・複勝率の潜在能力基準を満たせず加点漏れ。")
                        else:
                            c_name = "その他・複合要素"
                            detected_causes.append(c_name)
                            details_explanation.append("各種加点の微小な差によるスコア競合。")

                    # --- 主因 (Primary Cause) の決定 ---
                    if has_penalty:
                        primary_cause = detected_causes[0]
                    elif index_gap_exist:
                        primary_cause = "本命馬(◎)とのタイム指数・基本能力差"
                    else:
                        primary_cause = detected_causes[0]

                    cause_counts[primary_cause] = cause_counts.get(primary_cause, 0) + 1

                    missed_items.append({
                        "race_track": track,
                        "race_num": r_num_fmt,
                        "race_name": r_name,
                        "horse_num": h_num,
                        "horse_name": h_name,
                        "jockey": jockey,
                        "mark": mark,
                        "score": score,
                        "honmei_num": str(honmei.get("horse_num", "")).zfill(2) if honmei else "",
                        "honmei_name": str(honmei.get("horse_name", "")) if honmei else "",
                        "honmei_score": honmei_score,
                        "score_gap": score_gap,
                        "primary_cause": primary_cause,
                        "details_explanation": details_explanation,
                        "reasons": reasons,
                    })

        return {
            "total_missed_count": len(missed_items),
            "cause_counts": cause_counts,
            "missed_items": missed_items,
            "low_top3_items": low_top3_items,
            "high_flop_items": high_flop_items,
            "high_abnormal_items": high_abnormal_items,
        }

    def format_missed_favorites_markdown(self, analysis_result: Dict[str, Any], target_date: str = "", category: str = "ALL") -> str:
        """
        取りこぼし分析結果を note 投稿および分析検証用の Markdown (テーブル不使用・リスト形式) に整形する
        """
        missed_items = analysis_result.get("missed_items", [])
        cause_counts = analysis_result.get("cause_counts", {})
        total_cnt = analysis_result.get("total_missed_count", 0)

        formatted_date = format_date_str(target_date) if target_date else "対象期間"
        cat_str = f" ({category})" if category in ["JRA", "NAR"] else ""

        divider = "--------------------------------------------------------------------------------"

        lines = [
            f"### 【競馬AI・反省＆ギャップ分析】{formatted_date}{cat_str} 取りこぼし1番人気勝ち馬（1番人気1着 ＆ AI低評価）回顧レポート",
            "",
            f"世間（オッズ）では単勝1番人気に支持され、実際に1着入線したものの、AIのスコアリングロジックでは△以下（△・✕・−）と低評価（◎〜☆外）にしてしまったレースの要因特定および反省分析ログです。",
            "",
            divider,
            "",
            "##### 📊 1. 取りこぼし全体サマリー ＆ 要因別発生頻度",
            "",
            f"*   **該当取りこぼし件数** : **{total_cnt} 件**",
            ""
        ]

        if total_cnt > 0:
            lines.append("###### ■ AI低評価（取りこぼし）を引き起こした主因ランキング")
            sorted_causes = sorted(cause_counts.items(), key=lambda x: x[1], reverse=True)
            for cause_name, cnt in sorted_causes:
                if cnt > 0:
                    pct = (cnt / total_cnt) * 100.0
                    lines.append(f"*   **{cause_name}** : `{cnt}件` (`{pct:.1f}%`)")
            lines.append("")

        lines.extend([
            divider,
            "",
            "##### 📋 2. レース別 取りこぼし1番人気勝ち馬 詳細分析一覧",
            ""
        ])

        if not missed_items:
            lines.append("*   *※本対象日・カテゴリにおいて、1番人気1着馬の取りこぼし（△以下判定）はありませんでした。AI上位評価（◎〜☆）で正常に捉えられています。*")
            lines.append("")
        else:
            by_track = {}
            for item in missed_items:
                t = item["race_track"]
                if t not in by_track:
                    by_track[t] = []
                by_track[t].append(item)

            for t_name, items in by_track.items():
                lines.append(f"■ **【{t_name}競馬場】**")
                for it in items:
                    h_info = f" (本命◎: {it['honmei_num']}番{it['honmei_name']} `{it['honmei_score']:.1f}点` / 差: `{it['score_gap']:.1f}pt`)" if it.get("honmei_num") else ""
                    lines.append(
                        f"*   **{it['race_num']}R {it['race_name']}** ｜ 🐴 **{it['horse_num']}番 {it['horse_name']}** ({it['jockey']}) ｜ 単勝1番人気 1着 ➔ **AI評価: `{it['mark']}`** (AIスコア: `{it['score']:.1f}点`{h_info})"
                    )
                    lines.append(f"    *   🎯 **決定的な主因** : **`{it['primary_cause']}`**")
                    if it.get("details_explanation"):
                        lines.append("    *   🔍 **詳細比較・差分解説** :")
                        for d_exp in it["details_explanation"]:
                            lines.append(f"        *   {d_exp}")
                    lines.append("    *   **AI判定スコア内訳** :")
                    for r in it["reasons"]:
                        lines.append(f"        *   {r}")
                lines.append("")

        lines.extend([
            divider,
            "",
            "##### 📝 3. モデル改修・ロジック改善へのフィードバック提案",
            ""
        ])

        if total_cnt == 0:
            lines.append("1.  **現行ロジックの良好な機能確認**: 1番人気勝ち馬を漏らさず上位評価群（◎〜☆）に収めており、基本スコアリングモデルが健全に機能しています。")
        else:
            feedback_idx = 1
            if cause_counts.get("前走大敗ペナルティの過剰減点", 0) > 0:
                lines.append(f"{feedback_idx}.  **前走大敗ペナルティの条件緩和・限定化**: 前走10着以下等による減点(-2.0pt)が適用された馬が巻き返して勝利しています。騎手S/A評価馬やタイム指数上位馬においては減点幅を縮小(-1.0pt)する補正が有効です。")
                feedback_idx += 1

            if cause_counts.get("昇級初戦(完勝/高指数未達)のポテンシャル未反映", 0) > 0:
                lines.append(f"{feedback_idx}.  **昇級初戦における質的条件の検証**: 昇級初戦の1着馬でも、前走完勝(0.2s差以上)・高タイム指数・人気上がり最速といった明確な根拠を持つ馬へ加点ロジック(Item 1)の条件適合を進めます。")
                feedback_idx += 1

            if cause_counts.get("本命馬(◎)との騎手・厩舎ボーナス差", 0) > 0:
                lines.append(f"{feedback_idx}.  **騎手・厩舎ボーナスの重み付け調整**: 本命馬(◎)に与えられる陣営ボーナスの配点が大きく、能力評価で肉薄する馬が逆転される傾向が見られます。ベース能力スコアの比重をやや引き上げる調整が推奨されます。")
                feedback_idx += 1

            lines.append(f"{feedback_idx}.  **継続的なバックテスト検証**: 上記分析で抽出されたパターンを `config.py` パラメータへ反映し、`--filter_backtest` で全体回収率への影響をシミュレーション検証します。")

        # --- 追加反省項目 (2026-12-20): 1〜3着低評価 / 高評価凡走 ---
        low_items = analysis_result.get("low_top3_items", [])
        flop_items = analysis_result.get("high_flop_items", [])
        abnormal_items = analysis_result.get("high_abnormal_items", [])
        lines.extend(["", divider, "",
                      "##### 📋 4. 1〜3着低評価馬（3着以内 ＆ AI評価△以下）", "",
                      f"*   **該当件数** : **{len(low_items)} 件**", ""])
        if not low_items:
            lines.append("*   *※該当なし。3着以内は全て◎〜☆で捉えられています。*")
        for it in low_items:
            lines.append(
                f"*   **{it['race_track']}{it['race_num']}R {it['race_name']}** ｜ "
                f"🐴 **{it['horse_num']}番 {it['horse_name']}** ({it['jockey']}) ｜ "
                f"実際{it['actual_rank']}着（{it['pop']}番人気）➔ **AI評価: `{it['mark']}`** "
                f"(AIスコア: `{it['score']:.1f}点` / ◎との差: `{it['score_gap']:.1f}pt`)")
            for r in it["reasons"]:
                lines.append(f"    *   {r}")
        lines.extend(["", divider, "",
                      "##### 📋 5. 高評価凡走馬（AI評価◎○▲ ＆ 7着以下）", "",
                      f"*   **該当件数** : **{len(flop_items)} 件**（異常走別枠 {len(abnormal_items)} 件を除く）", ""])
        if not flop_items:
            lines.append("*   *※該当なし。◎○▲は全て6着以内でした。*")
        for it in flop_items:
            lines.append(
                f"*   **{it['race_track']}{it['race_num']}R {it['race_name']}** ｜ "
                f"🐴 **{it['horse_num']}番 {it['horse_name']}** ({it['jockey']}) ｜ "
                f"**AI評価: `{it['mark']}`** (AIスコア: `{it['score']:.1f}点`) ➔ 実際{it['actual_rank']}着（{it['pop']}番人気）")
            for r in it["reasons"]:
                lines.append(f"    *   {r}")
        lines.extend(["", divider, "",
                      "##### 📋 5-2. 高評価・異常走別枠（AI評価◎○▲ ＆ 除外・中止・失格・照合不可等）", "",
                      f"*   **該当件数** : **{len(abnormal_items)} 件**", ""])
        if not abnormal_items:
            lines.append("*   *※該当なし。*")
        for it in abnormal_items:
            pop_text = f"{it['pop']}番人気" if str(it.get("pop", "")).isdigit() and it["pop"] != "0" else "人気なし"
            lines.append(
                f"*   **{it['race_track']}{it['race_num']}R {it['race_name']}** ｜ "
                f"🐴 **{it['horse_num']}番 {it['horse_name']}** ({it['jockey']}) ｜ "
                f"**AI評価: `{it['mark']}`** (AIスコア: `{it['score']:.1f}点`) ➔ "
                f"{it.get('abnormal_status') or '着順不明（99）'}（{pop_text}）")

        return "\n".join(lines)
