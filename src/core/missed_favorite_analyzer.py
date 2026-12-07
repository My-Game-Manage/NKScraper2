"""
src/core/missed_favorite_analyzer.py
取りこぼし1番人気馬（1番人気1着＆AI評価△以下）の自動抽出および低評価要因分析モジュール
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


class MissedFavoriteAnalyzer:
    """世間では1番人気で実際に1着となったが、AIスコアリングで△以下（△・✕・−）と低評価になった馬を抽出し要因分析を行うクラス"""

    def analyze_missed_favorites(self, verified_races: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        照合済みレース結果データのリストから取りこぼし1番人気馬を抽出し、要因を自動分類・集計する
        """
        missed_items = []
        cause_counts = {
            "前走大敗ペナルティ適用": 0,
            "急激な距離変更ペナルティ適用": 0,
            "枠順・包まれペナルティ適用": 0,
            "馬体重急変ペナルティ適用": 0,
            "クラス/上級実績加点の不足": 0,
            "騎手・厩舎ボーナス不在": 0,
            "コース・回り適性加点なし": 0,
            "ベース能力指数の低水準": 0,
            "その他・複合要因": 0,
        }

        for vr in verified_races:
            track = str(vr.get("race_track", ""))
            r_num = str(vr.get("race_num", ""))
            r_num_fmt = r_num.zfill(2)
            r_name = str(vr.get("race_name", ""))

            for mv in vr.get("mark_verification", []):
                pop = str(mv.get("pop", ""))
                rank = mv.get("actual_rank", 99)
                mark = mv.get("mark", "−")

                # 条件: 単勝1番人気 ＆ 実際1着 ＆ AI判定印が △, ✕, − (◎, ○, ▲, ☆ の上位に選べなかった馬)
                if (pop == "1" or mv.get("is_1st_pop_win")) and rank == 1 and mark in ["△", "✕", "−"]:
                    reasons = mv.get("reasons", [])
                    reasons_text = " / ".join(reasons)
                    score = mv.get("score", 0.0)
                    h_num = str(mv.get("horse_num", "")).zfill(2)
                    h_name = str(mv.get("horse_name", ""))
                    jockey = str(mv.get("jockey", ""))

                    # 要因判定ロジック
                    detected_causes = []

                    if "前走大敗" in reasons_text or "不振継続" in reasons_text:
                        detected_causes.append("前走大敗ペナルティ適用")
                        cause_counts["前走大敗ペナルティ適用"] += 1

                    if "距離変更" in reasons_text or "失速リスク" in reasons_text:
                        detected_causes.append("急激な距離変更ペナルティ適用")
                        cause_counts["急激な距離変更ペナルティ適用"] += 1

                    if any(k in reasons_text for k in ["被せられ", "砂被り", "包まれ", "大外枠"]):
                        detected_causes.append("枠順・包まれペナルティ適用")
                        cause_counts["枠順・包まれペナルティ適用"] += 1

                    if "馬体重" in reasons_text:
                        detected_causes.append("馬体重急変ペナルティ適用")
                        cause_counts["馬体重急変ペナルティ適用"] += 1

                    if "同クラス1~3着実績あり" not in reasons_text and "重賞" not in reasons_text and "実績あり" not in reasons_text:
                        detected_causes.append("クラス/上級実績加点の不足")
                        cause_counts["クラス/上級実績加点の不足"] += 1

                    if "S評価騎手" not in reasons_text and "A評価騎手" not in reasons_text and "トップ厩舎" not in reasons_text:
                        detected_causes.append("騎手・厩舎ボーナス不在")
                        cause_counts["騎手・厩舎ボーナス不在"] += 1

                    if "得意" not in reasons_text and "適性良好" not in reasons_text and "同コース" not in reasons_text:
                        detected_causes.append("コース・回り適性加点なし")
                        cause_counts["コース・回り適性加点なし"] += 1

                    if score < 50.0 or "ベース能力(新馬・想定点)" in reasons_text:
                        detected_causes.append("ベース能力指数の低水準")
                        cause_counts["ベース能力指数の低水準"] += 1

                    if not detected_causes:
                        detected_causes.append("その他・複合要因")
                        cause_counts["その他・複合要因"] += 1

                    missed_items.append({
                        "race_track": track,
                        "race_num": r_num_fmt,
                        "race_name": r_name,
                        "horse_num": h_num,
                        "horse_name": h_name,
                        "jockey": jockey,
                        "mark": mark,
                        "score": score,
                        "reasons": reasons,
                        "detected_causes": detected_causes
                    })

        return {
            "total_missed_count": len(missed_items),
            "cause_counts": cause_counts,
            "missed_items": missed_items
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
            lines.append("###### ■ AI低評価（取りこぼし）を引き起こした主要因ランキング")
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
            # 会場ごとにグループ化
            by_track = {}
            for item in missed_items:
                t = item["race_track"]
                if t not in by_track:
                    by_track[t] = []
                by_track[t].append(item)

            for t_name, items in by_track.items():
                lines.append(f"■ **【{t_name}競馬場】**")
                for it in items:
                    c_str = " / ".join(it["detected_causes"])
                    lines.append(
                        f"*   **{it['race_num']}R {it['race_name']}** ｜ 🐴 **{it['horse_num']}番 {it['horse_name']}** ({it['jockey']}) ｜ 単勝1番人気 1着 ➔ **AI評価: `{it['mark']}`** (AIスコア: `{it['score']:.1f}点`)"
                    )
                    lines.append(f"    *   **推定低評価要因** : `{c_str}`")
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
            if cause_counts.get("前走大敗ペナルティ適用", 0) > 0:
                lines.append(f"{feedback_idx}.  **前走大敗ペナルティの条件緩和・限定化**: 前走10着以下等による減点(-2.0pt)が適用された馬が巻き返して勝利しています。騎手S/A評価馬やタイム指数上位馬においては減点幅を縮小(-1.0pt)する補正が有効です。")
                feedback_idx += 1

            if cause_counts.get("クラス/上級実績加点の不足", 0) > 0:
                lines.append(f"{feedback_idx}.  **昇級初戦・上級未勝利馬のポテンシャル評価強化**: 同クラス実績がない場合でも、前走タイム差ゼロやレイティングPeak保持馬に対するクラス適性初評価加点を検討できます。")
                feedback_idx += 1

            if cause_counts.get("コース・回り適性加点なし", 0) > 0:
                lines.append(f"{feedback_idx}.  **血統・コース初参戦馬のコース補正**: 過去走データがない初コース/初回り馬において、単勝1番人気の能力馬を取りこぼさないよう基本能力の重み付けを見直します。")
                feedback_idx += 1

            lines.append(f"{feedback_idx}.  **継続的なバックテスト検証**: 上記分析で抽出されたパターンを `config.py` パラメータへ反映し、`--filter_backtest` で全体回収率への影響をシミュレーション検証します。")

        return "\n".join(lines)
