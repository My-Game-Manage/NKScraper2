import sys
import logging
import pandas as pd
from typing import Union, List, Dict, Any

try:
    from src.utils.text_utils import (
        dataframe_to_markdown_table,
        extract_last_corner_pos,
        get_tactics,
        normalize_track_type,
    )
except ImportError:
    from text_utils import (
        dataframe_to_markdown_table,
        extract_last_corner_pos,
        get_tactics,
        normalize_track_type,
    )

logger = logging.getLogger(__name__)

COLUMN_MAPPING = {
    "race_track": "開催",
    "rank": "着順",
    "bracket_num": "枠番",
    "horse_num": "馬番",
    "horse_name": "馬名",
    "horse_age": "性齢",
    "weight_carried": "斤量",
    "jockey": "騎手",
    "jockey_id": "騎手ID",
    "jockey_url": "騎手URL",
    "stable": "厩舎",
    "stable_id": "厩舎ID",
    "time": "タイム",
    "margin": "着差",
    "popularity": "人気",
    "odds": "オッズ",
    "last3f": "上り",
    "passing_order": "通過",
    "horse_weight": "馬体重",
    "weight_diff": "馬体重増減",
    "race_type": "タイプ",
    "race_distance": "距離",
    "race_name": "レース名",
    "race_grade": "グレード",
    "race_class": "クラス",
    "condition": "馬場状態",
    "weather": "天候",
}


def prepare_flat_dataframe(all_races_data: Union[List[Dict[str, Any]], Dict[str, Any]]) -> pd.DataFrame:
    """入力データをフラットなDataFrameに正規化し、英語キーを日本語キーにマッピングする共通関数"""
    if not all_races_data:
        return pd.DataFrame()

    flat_data = []
    if isinstance(all_races_data, dict):
        for race_key, race_list in all_races_data.items():
            if isinstance(race_list, list):
                for item in race_list:
                    if isinstance(item, dict) and ("results" in item or "horses" in item):
                        res_list = item.get("results", []) or item.get("horses", [])
                        for h in res_list:
                            if isinstance(h, dict):
                                h_copy = dict(h)
                                if "race_track" not in h_copy and "race_track" in item:
                                    h_copy["race_track"] = item["race_track"]
                                if "target_date" not in h_copy and "target_date" in item:
                                    h_copy["target_date"] = item["target_date"]
                                flat_data.append(h_copy)
                    elif isinstance(item, dict):
                        flat_data.append(item)
    elif isinstance(all_races_data, list):
        for item in all_races_data:
            if isinstance(item, dict) and ("results" in item or "horses" in item):
                res_list = item.get("results", []) or item.get("horses", [])
                for h in res_list:
                    if isinstance(h, dict):
                        h_copy = dict(h)
                        if "race_track" not in h_copy and "race_track" in item:
                            h_copy["race_track"] = item["race_track"]
                        if "target_date" not in h_copy and "target_date" in item:
                            h_copy["target_date"] = item["target_date"]
                        flat_data.append(h_copy)
            elif isinstance(item, dict):
                flat_data.append(item)

    if not flat_data:
        return pd.DataFrame()

    df = pd.DataFrame(flat_data)
    df.columns = df.columns.astype(str).str.replace(r'[\s\u3000]', '', regex=True)

    df = df.rename(columns=COLUMN_MAPPING)
    return df


def classify_grade_category(row: pd.Series) -> str:
    """レース名・グレード・クラスからグレード区分（新馬・未勝利 / 重賞G1-G3 / 条件戦）を判定"""
    r_name = str(row.get("レース名", ""))
    r_grade = str(row.get("グレード", ""))
    r_class = str(row.get("クラス", ""))
    combined = f"{r_name} {r_grade} {r_class}"

    if any(g in combined for g in ["G1", "G2", "G3", "GⅠ", "GⅡ", "GⅢ", "Jpn1", "Jpn2", "Jpn3", "JpnⅠ", "JpnⅡ", "JpnⅢ", "重賞"]):
        return "重賞"
    elif any(s in combined for s in ["新馬", "未勝利"]):
        return "新馬未勝利"
    else:
        return "一般条件戦"


def classify_track_condition_category(row: pd.Series) -> str:
    """馬場状態から（道悪：重・不良 / 良・稍重）を判定"""
    cond = str(row.get("馬場状態", "")).strip()
    if cond in ["重", "不良", "水浮", "不", "重不"]:
        return "道悪"
    elif cond in ["良", "稍重", "稍", "良稍"]:
        return "良稍重"
    return "良稍重" if not cond else cond


class NkReportAnalyzer:
    """Markdown形式の各種競馬レポート（バイアス・騎手適性・厩舎適性）生成クラス"""

    def generate_daily_bias_markdown(
        self,
        target_date: str,
        all_races_data: Union[List[Dict[str, Any]], Dict[str, Any]],
        race_date_str: str = "",
        venue_str: str = "",
    ) -> str:
        """
        全レース分のデータをまとめたものから当該日バイアスを解析し、芝・ダート別に分離したMarkdownを生成する（ID主体管理）
        """
        df = prepare_flat_dataframe(all_races_data)
        if df.empty:
            return "# 当該日レース傾向・馬場バイアス分析データ\n\n有効なデータが存在しません。"

        non_numeric_tokens = ["取", "除", "中", "失", "取消", "除外", "中止", "失格", "データなし", ""]

        if "着順" in df.columns:
            df["着順"] = df["着順"].replace(non_numeric_tokens, pd.NA)
            df["着順"] = pd.to_numeric(df["着順"], errors="coerce")

        if "枠" in df.columns and "枠番" not in df.columns:
            df["枠番"] = df["枠"]
        if "枠番" in df.columns:
            df["枠番"] = pd.to_numeric(df["枠番"], errors="coerce")

        if "人気" in df.columns:
            df["人気"] = pd.to_numeric(df["人気"], errors="coerce")

        df["is_win"] = (df["着順"] == 1).fillna(False).astype(int)
        df["is_top2"] = (df["着順"].le(2)).fillna(False).astype(int)
        df["is_top3"] = (df["着順"].le(3)).fillna(False).astype(int)

        df["タイプ_norm"] = df["タイプ"].apply(normalize_track_type) if "タイプ" in df.columns else "不明"

        year = target_date[:4] if len(target_date) >= 8 else ""
        month = target_date[4:6] if len(target_date) >= 8 else ""
        day = target_date[6:8] if len(target_date) >= 8 else ""

        title_header = f"# {year}-{month}-{day}日傾向・馬場バイアス解析レポート"
        if race_date_str or venue_str:
            title_header = f"# 【{race_date_str} {venue_str}】傾向・馬場バイアス解析レポート"

        md_parts = [title_header, "\n"]

        # ▼ 芝・ダート・障害ごとに分類
        available_types = [t for t in ["芝", "ダート", "障害"] if t in df["タイプ_norm"].values]
        if not available_types:
            available_types = ["全種別"]

        section_idx = 1
        for t_type in available_types:
            sub_df = df[df["タイプ_norm"] == t_type] if t_type != "全種別" else df
            if sub_df.empty:
                continue

            md_parts.append(f"## {section_idx}. 🟩 【{t_type}コース】 傾向・バイアス分析\n\n")

            # 1. 枠番・馬番別のバイアス集計
            draw_summary_df = pd.DataFrame()
            if "枠番" in sub_df.columns:
                draw_grouped = sub_df.groupby("枠番").agg(
                    出走頭数=("着順", "count"),
                    勝利数=("is_win", "sum"),
                    連対数=("is_top2", "sum"),
                    複勝数=("is_top3", "sum"),
                ).reset_index()

                draw_grouped["勝率"] = (draw_grouped["勝利数"] / draw_grouped["出走頭数"] * 100).round(1).astype(str) + "%"
                draw_grouped["連対率"] = (draw_grouped["連対数"] / draw_grouped["出走頭数"] * 100).round(1).astype(str) + "%"
                draw_grouped["複勝率"] = (draw_grouped["複勝数"] / draw_grouped["出走頭数"] * 100).round(1).astype(str) + "%"
                draw_summary_df = draw_grouped[["枠番", "出走頭数", "勝利数", "勝率", "連対数", "連対率", "複勝数", "複勝率"]]

            # 2. 脚質・4角ポジション別の残存率集計
            corner_summary_df = pd.DataFrame()
            if "通過" in sub_df.columns:
                sub_df = sub_df.copy()
                sub_df["4角順位"] = sub_df["通過"].apply(extract_last_corner_pos)

                def categorize_4th_corner(pos):
                    if pd.isna(pos):
                        return "不明"
                    if pos == 1:
                        return "1番手 (逃げ)"
                    elif pos <= 3:
                        return "2〜3番手 (好位・先行)"
                    elif pos <= 5:
                        return "4〜5番手 (中団前)"
                    else:
                        return "6番手以降 (中団後・追込)"

                sub_df["4角位置帯"] = sub_df["4角順位"].apply(categorize_4th_corner)

                corner_grouped = sub_df.groupby("4角位置帯").agg(
                    該当頭数=("着順", "count"),
                    勝利数=("is_win", "sum"),
                    連対数=("is_top2", "sum"),
                    複勝数=("is_top3", "sum"),
                ).reset_index()

                corner_grouped["勝率"] = (corner_grouped["勝利数"] / corner_grouped["該当頭数"] * 100).round(1).astype(str) + "%"
                corner_grouped["連対率"] = (corner_grouped["連対数"] / corner_grouped["該当頭数"] * 100).round(1).astype(str) + "%"
                corner_grouped["複勝率"] = (corner_grouped["複勝数"] / corner_grouped["該当頭数"] * 100).round(1).astype(str) + "%"

                category_order = ["1番手 (逃げ)", "2〜3番手 (好位・先行)", "4〜5番手 (中団前)", "6番手以降 (中団後・追込)", "不明"]
                corner_grouped["sort_key"] = corner_grouped["4角位置帯"].apply(lambda x: category_order.index(x) if x in category_order else 99)
                corner_grouped = corner_grouped.sort_values("sort_key").drop(columns=["sort_key"]).reset_index(drop=True)

                corner_summary_df = corner_grouped[["4角位置帯", "該当頭数", "勝利数", "勝率", "連対数", "連対率", "複勝数", "複勝率"]]

            md_parts.extend([
                f"### {section_idx}-1. {t_type} 枠番・馬番別バイアスサマリー\n\n",
                dataframe_to_markdown_table(draw_summary_df),
                f"\n\n### {section_idx}-2. {t_type} 4角ポジション別残存率サマリー\n\n",
                dataframe_to_markdown_table(corner_summary_df),
                "\n\n",
            ])
            section_idx += 1

        # 3. 当日全レース横断の騎手・厩舎トレンド集計
        jockey_summary_df = pd.DataFrame()
        if "騎手ID" in df.columns:
            jockey_grouped = df.groupby("騎手ID").agg(
                騎手=("騎手", lambda x: x.mode()[0] if not x.mode().empty else "不明"),
                騎乗数=("着順", "count"),
                勝利数=("is_win", "sum"),
                連対数=("is_top2", "sum"),
                複勝数=("is_top3", "sum"),
            ).reset_index()

            jockey_grouped["勝率"] = (jockey_grouped["勝利数"] / jockey_grouped["騎乗数"] * 100).round(1).astype(str) + "%"
            jockey_grouped["複勝率"] = (jockey_grouped["複勝数"] / jockey_grouped["騎乗数"] * 100).round(1).astype(str) + "%"
            jockey_grouped = jockey_grouped.sort_values(by=["勝利数", "複勝数", "騎乗数"], ascending=[False, False, False]).reset_index(drop=True)
            jockey_summary_df = jockey_grouped[["騎手ID", "騎手", "騎乗数", "勝利数", "勝率", "連対数", "複勝数", "複勝率"]].head(10)

        trainer_summary_df = pd.DataFrame()
        if "厩舎ID" in df.columns:
            trainer_grouped = df.groupby("厩舎ID").agg(
                厩舎=("厩舎", lambda x: x.mode()[0] if not x.mode().empty else "不明"),
                出走数=("着順", "count"),
                勝利数=("is_win", "sum"),
                複勝数=("is_top3", "sum"),
            ).reset_index()

            trainer_grouped["勝率"] = (trainer_grouped["勝利数"] / trainer_grouped["出走数"] * 100).round(1).astype(str) + "%"
            trainer_grouped["複勝率"] = (trainer_grouped["複勝数"] / trainer_grouped["出走数"] * 100).round(1).astype(str) + "%"
            trainer_grouped = trainer_grouped.sort_values(by=["勝利数", "複勝数", "出走数"], ascending=[False, False, False]).reset_index(drop=True)
            trainer_summary_df = trainer_grouped[["厩舎ID", "厩舎", "出走数", "勝利数", "勝率", "複勝数", "複勝率"]].head(10)

        md_parts.extend([
            f"## {section_idx}. 当日好調騎手トップ10（ID管理）\n\n",
            dataframe_to_markdown_table(jockey_summary_df),
            f"\n\n## {section_idx + 1}. 当日好調厩舎トップ10（ID管理）\n\n",
            dataframe_to_markdown_table(trainer_summary_df),
        ])

        return "".join(md_parts)

    def generate_jockey_style_aptitude_markdown(self, all_history_data: Union[List[Dict[str, Any]], Dict[str, Any]]) -> str:
        """
        蓄積されたレース結果データから「騎手IDベース」で戦術（脚質）およびグレード・道悪適性を分析する
        """
        df = prepare_flat_dataframe(all_history_data)
        if df.empty or "騎手ID" not in df.columns:
            return "# 🏇 騎手スタイル・グレード・道悪適性分析プロファイル\n\nデータが存在しません。"

        df["着順_num"] = pd.to_numeric(df["着順"], errors="coerce")
        df["is_win"] = (df["着順_num"] == 1).fillna(False).astype(int)
        df["is_top3"] = (df["着順_num"] <= 3).fillna(False).astype(int)

        df["タイプ_norm"] = df["タイプ"].apply(normalize_track_type) if "タイプ" in df.columns else "不明"
        df["展開脚質"] = df["通過"].apply(get_tactics) if "通過" in df.columns else "不明"
        df["グレード区分"] = df.apply(classify_grade_category, axis=1)
        df["馬場区分"] = df.apply(classify_track_condition_category, axis=1)

        # 1. 騎手スタイル・戦術基本集計
        jockey_tactics = df.groupby(["騎手ID", "展開脚質"]).agg(
            騎乗数=("着順_num", "count"),
            勝利数=("is_win", "sum"),
            複勝数=("is_top3", "sum"),
        ).reset_index()
        jockey_tactics["複勝率_num"] = (jockey_tactics["複勝数"] / jockey_tactics["騎乗数"] * 100).round(1)

        jockey_course = df.groupby(["騎手ID", "タイプ_norm"]).agg(
            騎乗数=("着順_num", "count"),
            複勝数=("is_top3", "sum"),
        ).reset_index()
        jockey_course["複勝率_num"] = (jockey_course["複勝数"] / jockey_course["騎乗数"] * 100).round(1)

        results = []
        grade_results = []
        track_cond_results = []

        for j_id, group in df.groupby("騎手ID"):
            total_rides = len(group)
            if total_rides < 1:
                continue

            jockey_name = group["騎手"].mode()[0] if "騎手" in group.columns and not group["騎手"].mode().empty else str(j_id)
            total_wins = group["is_win"].sum()
            total_top3 = group["is_top3"].sum()
            overall_win_rate = f"{(total_wins / total_rides * 100):.1f}%"
            overall_top3_rate = f"{(total_top3 / total_rides * 100):.1f}%"

            # 戦術・コース (全NAチェック追加)
            tac_g = jockey_tactics[jockey_tactics["騎手ID"] == j_id]
            valid_tac = tac_g["複勝率_num"].dropna() if not tac_g.empty else pd.Series(dtype=float)
            if not valid_tac.empty:
                best_tactic_row = tac_g.loc[valid_tac.idxmax()]
                best_tactic = f"{best_tactic_row['展開脚質']} ({best_tactic_row['複勝率_num']}%)"
            else:
                best_tactic = "データ不足"

            c_g = jockey_course[jockey_course["騎手ID"] == j_id]
            valid_c = c_g["複勝率_num"].dropna() if not c_g.empty else pd.Series(dtype=float)
            if not valid_c.empty:
                best_course_row = c_g.loc[valid_c.idxmax()]
                best_course = f"{best_course_row['タイプ_norm']} ({best_course_row['複勝率_num']}%)"
            else:
                best_course = "データ不足"

            results.append({
                "騎手ID": j_id,
                "騎手名": jockey_name,
                "通算騎乗数": total_rides,
                "通算勝率": overall_win_rate,
                "通算複勝率": overall_top3_rate,
                "得意戦術 (最高複勝率脚質)": best_tactic,
                "得意コース (芝/ダ)": best_course,
            })

            # 2. グレード別集計 (新馬・未勝利 vs 重賞)
            shinba_df = group[group["グレード区分"] == "新馬未勝利"]
            g_df = group[group["グレード区分"] == "重賞"]

            s_rides = len(shinba_df)
            s_top3 = shinba_df["is_top3"].sum()
            s_rate = f"{(s_top3 / s_rides * 100):.1f}%" if s_rides > 0 else "0.0%"

            g_rides = len(g_df)
            g_top3 = g_df["is_top3"].sum()
            g_rate = f"{(g_top3 / g_rides * 100):.1f}%" if g_rides > 0 else "0.0%"

            # 評価コメント
            if s_rides >= 3 and (s_top3 / s_rides) >= 0.4:
                g_eval = "新馬戦上位・若駒育成力◎"
            elif g_rides >= 2 and (g_top3 / g_rides) >= 0.3:
                g_eval = "大舞台・重賞勝負強さ◎"
            else:
                g_eval = "標準的"

            grade_results.append({
                "騎手ID": j_id,
                "騎手名": jockey_name,
                "新馬・未勝利騎乗数": s_rides,
                "新馬戦複勝率": s_rate,
                "重賞(G1~G3)騎乗数": g_rides,
                "重賞複勝率": g_rate,
                "グレード別適性判定": g_eval
            })

            # 3. 馬場コンディション別集計 (道悪：重・不良)
            bad_df = group[group["馬場区分"] == "道悪"]
            good_df = group[group["馬場区分"] == "良稍重"]

            bad_rides = len(bad_df)
            bad_top3 = bad_df["is_top3"].sum()
            bad_rate = f"{(bad_top3 / bad_rides * 100):.1f}%" if bad_rides > 0 else "0.0%"

            good_rides = len(good_df)
            good_top3 = good_df["is_top3"].sum()
            good_rate = f"{(good_top3 / good_rides * 100):.1f}%" if good_rides > 0 else "0.0%"

            if bad_rides >= 2 and (bad_top3 / bad_rides) >= (good_top3 / max(good_rides, 1) + 0.1):
                cond_eval = "道悪巧者・荒れ馬場得意"
            elif bad_rides >= 2 and (bad_top3 / bad_rides) >= 0.4:
                cond_eval = "道悪好走率高"
            else:
                cond_eval = "標準"

            track_cond_results.append({
                "騎手ID": j_id,
                "騎手名": jockey_name,
                "良・稍重騎乗数": good_rides,
                "良・稍重複勝率": good_rate,
                "道悪(重・不良)騎乗数": bad_rides,
                "道悪複勝率": bad_rate,
                "道悪適性判定": cond_eval
            })

        res_df = pd.DataFrame(results).sort_values(by="通算騎乗数", ascending=False).reset_index(drop=True)
        g_res_df = pd.DataFrame(grade_results).sort_values(by="新馬・未勝利騎乗数", ascending=False).reset_index(drop=True)
        c_res_df = pd.DataFrame(track_cond_results).sort_values(by="道悪(重・不良)騎乗数", ascending=False).reset_index(drop=True)

        md_lines = [
            "# 🏇 騎手スタイル・グレード別・道悪適性詳細分析プロファイル\n",
            "## 1. 騎手スタイル ＆ 戦術基本適性プロファイル",
            dataframe_to_markdown_table(res_df),
            "\n## 2. 🥇 騎手別 グレード・クラス別成績 (新馬・未勝利戦 ＆ 重賞G1~G3)",
            dataframe_to_markdown_table(g_res_df),
            "\n## 3. ☔ 騎手別 馬場状態（良馬場 vs 道悪：重・不良）適性",
            dataframe_to_markdown_table(c_res_df),
        ]

        return "\n".join(md_lines)

    def generate_trainer_venue_aptitude_markdown(self, all_history_data: Union[List[Dict[str, Any]], Dict[str, Any]]) -> str:
        """
        蓄積されたレース結果データから「厩舎IDベース」で会場適性・グレード別・道悪適性を分析する
        """
        df = prepare_flat_dataframe(all_history_data)
        if df.empty or "厩舎ID" not in df.columns:
            return "# 🏛️ 厩舎バイタル・グレード別・道悪適性分析プロファイル\n\nデータが存在しません。"

        if "開催" not in df.columns:
            df["開催"] = "当日開催"

        df["着順_num"] = pd.to_numeric(df["着順"], errors="coerce")
        df["is_win"] = (df["着順_num"] == 1).fillna(False).astype(int)
        df["is_top3"] = (df["着順_num"] <= 3).fillna(False).astype(int)

        df["グレード区分"] = df.apply(classify_grade_category, axis=1)
        df["馬場区分"] = df.apply(classify_track_condition_category, axis=1)

        trainer_venue = df.groupby(["厩舎ID", "開催"]).agg(
            出走数=("着順_num", "count"),
            勝利数=("is_win", "sum"),
            複勝数=("is_top3", "sum"),
        ).reset_index()

        trainer_venue["複勝率_num"] = (trainer_venue["複勝数"] / trainer_venue["出走数"] * 100).round(1)

        results = []
        grade_results = []
        track_cond_results = []

        for t_id, group in df.groupby("厩舎ID"):
            total_runs = len(group)
            if total_runs < 1:
                continue

            trainer_name = group["厩舎"].mode()[0] if "厩舎" in group.columns and not group["厩舎"].mode().empty else str(t_id)

            total_wins = group["is_win"].sum()
            total_top3 = group["is_top3"].sum()
            overall_win_rate = f"{(total_wins / total_runs * 100):.1f}%"
            overall_top3_rate = f"{(total_top3 / total_runs * 100):.1f}%"

            # 会場適性 (全NAチェック追加)
            v_group = trainer_venue[trainer_venue["厩舎ID"] == t_id]
            valid_v = v_group["複勝率_num"].dropna() if not v_group.empty else pd.Series(dtype=float)
            if not valid_v.empty:
                best_row = v_group.loc[valid_v.idxmax()]
                best_venue = f"{best_row['開催']} ({best_row['複勝率_num']}%)"
                worst_row = v_group.loc[valid_v.idxmin()]
                worst_venue = f"{worst_row['開催']} ({worst_row['複勝率_num']}%)"
            else:
                best_venue, worst_venue = "データ不足", "データ不足"

            results.append({
                "厩舎ID": t_id,
                "厩舎名": trainer_name,
                "総出走数": total_runs,
                "通算勝率": overall_win_rate,
                "通算複勝率": overall_top3_rate,
                "得意競馬場（コース・輸送適性）": best_venue,
                "苦手競馬場（遠征等）": worst_venue,
            })

            # 2. グレード別集計 (新馬戦仕上げ vs 重賞メイチ)
            shinba_df = group[group["グレード区分"] == "新馬未勝利"]
            g_df = group[group["グレード区分"] == "重賞"]

            s_runs = len(shinba_df)
            s_top3 = shinba_df["is_top3"].sum()
            s_rate = f"{(s_top3 / s_runs * 100):.1f}%" if s_runs > 0 else "0.0%"

            g_runs = len(g_df)
            g_top3 = g_df["is_top3"].sum()
            g_rate = f"{(g_top3 / g_runs * 100):.1f}%" if g_runs > 0 else "0.0%"

            if s_runs >= 3 and (s_top3 / s_runs) >= 0.4:
                g_eval = "早期仕上げ・新馬戦強力"
            elif g_runs >= 2 and (g_top3 / g_runs) >= 0.3:
                g_eval = "勝負気配・重賞メイチ型"
            else:
                g_eval = "標準的"

            grade_results.append({
                "厩舎ID": t_id,
                "厩舎名": trainer_name,
                "新馬・未勝利出走数": s_runs,
                "新馬戦複勝率": s_rate,
                "重賞(G1~G3)出走数": g_runs,
                "重賞複勝率": g_rate,
                "厩舎仕上げ特性": g_eval
            })

            # 3. 馬場状態別集計 (道悪：重・不良)
            bad_df = group[group["馬場区分"] == "道悪"]
            good_df = group[group["馬場区分"] == "良稍重"]

            bad_runs = len(bad_df)
            bad_top3 = bad_df["is_top3"].sum()
            bad_rate = f"{(bad_top3 / bad_runs * 100):.1f}%" if bad_runs > 0 else "0.0%"

            good_runs = len(good_df)
            good_top3 = good_df["is_top3"].sum()
            good_rate = f"{(good_top3 / good_runs * 100):.1f}%" if good_runs > 0 else "0.0%"

            if bad_runs >= 2 and (bad_top3 / bad_runs) >= 0.4:
                cond_eval = "道悪・タフ馬場巧者"
            else:
                cond_eval = "標準"

            track_cond_results.append({
                "厩舎ID": t_id,
                "厩舎名": trainer_name,
                "良・稍重出走数": good_runs,
                "良・稍重複勝率": good_rate,
                "道悪(重・不良)出走数": bad_runs,
                "道悪複勝率": bad_rate,
                "タフ馬場適性評価": cond_eval
            })

        res_df = pd.DataFrame(results).sort_values(by="総出走数", ascending=False).reset_index(drop=True)
        g_res_df = pd.DataFrame(grade_results).sort_values(by="新馬・未勝利出走数", ascending=False).reset_index(drop=True)
        c_res_df = pd.DataFrame(track_cond_results).sort_values(by="道悪(重・不良)出走数", ascending=False).reset_index(drop=True)

        # 4. ローテーション（出走間隔）別集計
        rot_results = []
        try:
            from simulator import PersonnelTrendAnalyzer
            _, trainer_profiles = PersonnelTrendAnalyzer.extract_profiles_from_races(all_history_data if isinstance(all_history_data, list) else [])
        except Exception:
            trainer_profiles = {}

        for t_id, group in df.groupby("厩舎ID"):
            trainer_name = group["厩舎"].mode()[0] if "厩舎" in group.columns and not group["厩舎"].mode().empty else str(t_id)
            t_prof = trainer_profiles.get(trainer_name, {})
            rot_results.append({
                "厩舎ID": t_id,
                "厩舎名": trainer_name,
                "鉄砲出走数": t_prof.get("teppo_runs", 0),
                "鉄砲複勝率": f"{t_prof.get('teppo_fukusho_rate', 0.0):.1f}%",
                "叩き2戦目出走数": t_prof.get("tattaki2_runs", 0),
                "叩き2戦複勝率": f"{t_prof.get('tattaki2_fukusho_rate', 0.0):.1f}%",
                "連闘出走数": t_prof.get("short_runs", 0),
                "連闘複勝率": f"{t_prof.get('short_fukusho_rate', 0.0):.1f}%",
                "得意ローテーション": t_prof.get("best_rotation", "標準的")
            })

        r_res_df = pd.DataFrame(rot_results).sort_values(by="鉄砲出走数", ascending=False).reset_index(drop=True) if rot_results else pd.DataFrame()

        md_lines = [
            "# 🏛️ 厩舎バイタル・グレード別・道悪・ローテーション適性詳細分析プロファイル\n",
            "## 1. 厩舎バイタル ＆ 会場適性基本プロファイル",
            dataframe_to_markdown_table(res_df),
            "\n## 2. 🥇 厩舎別 グレード・クラス別成績 (新馬戦早期仕上げ ＆ 重賞メイチ)",
            dataframe_to_markdown_table(g_res_df),
            "\n## 3. ☔ 厩舎別 馬場状態（良馬場 vs 道悪：重・不良）適性",
            dataframe_to_markdown_table(c_res_df),
            "\n## 4. 🔄 厩舎別 ローテーション（鉄砲・叩き2戦目・連闘）適性プロファイル",
            dataframe_to_markdown_table(r_res_df),
        ]

        return "\n".join(md_lines)
