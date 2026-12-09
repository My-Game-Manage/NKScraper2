"""
src/core/reporting/note_prediction_formatter.py
note.com 事前予想記事 Markdown 生成モジュール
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


def make_horse_reason_summary(p: Dict[str, Any]) -> str:
    """印馬 (◎○▲☆△) の選定根拠テキストを読みやすく生成"""
    reasons = p.get("reasons", [])
    if not reasons:
        return "基本能力・指数上位評価。"

    clean_reasons = []
    for r in reasons:
        if "ベース能力" in r:
            m = re.search(r"予測タイム:([0-9:.]+)", r)
            if m:
                clean_reasons.append(f"予測タイム {m.group(1)} 前後")
            continue
        clean_reasons.append(r)

    if clean_reasons:
        return "。".join(clean_reasons[:3]) + "。"
    return "総合スコアリング評価最上位。"

def make_horse_short_comment(p: Dict[str, Any]) -> str:
    """無印・その他馬の短評メッセージを自動生成"""
    reasons = p.get("reasons", [])
    score = p.get("score", 0.0)

    risk_reasons = [r for r in reasons if any(k in r for k in ["減点", "リスク", "大敗", "被せられ", "包まれ", "不振", "失速", "二桁"])]
    boost_reasons = [r for r in reasons if any(k in r for k in ["加点", "良好", "実績", "好走", "適性", "高確率"])]

    if risk_reasons:
        clean_r = [re.sub(r"^[【\(\[].*?[\]\)\】]", "", r).strip() for r in risk_reasons]
        txt = " / ".join(clean_r[:2])
        return f"（短評：{txt}）"
    elif boost_reasons:
        clean_r = [re.sub(r"^[【\(\[].*?[\]\)\】]", "", r).strip() for r in boost_reasons]
        txt = " / ".join(clean_r[:2])
        return f"（短評：{txt}。展開・条件一変で浮上狙う）"
    else:
        if score >= 50.0:
            return "（短評：一定の基本能力はあるが、上位抗争馬と比較して決め手にひと押し不足）"
        elif score >= 35.0:
            return "（短評：近走内容・指数ともに目立った強調材料に乏しく静観が妥当）"
        else:
            return "（短評：クラス適性・追走力に課題が残り、静観評価）"

def format_single_race_prediction_for_note(pred_result: Dict[str, Any]) -> str:
    """
    1レース分の詳細予想を pred-note-tokyo1.md 準拠のリスト＆短評形式に整形する
    """
    race_info = pred_result.get("race_info", {})
    preds = pred_result.get("predictions", [])
    bets = pred_result.get("recommended_bets", {})
    diag = pred_result.get("race_diagnosis", {})
    pace_res = pred_result.get("pace_result", {})

    track = race_info.get("race_track", "")
    race_num = str(race_info.get("race_num", "")).zfill(2)
    race_name = race_info.get("race_name", "")

    race_grade = race_info.get("race_grade", "")
    race_class = race_info.get("race_class", "")
    race_type = race_info.get("race_type", "")
    race_distance = race_info.get("race_distance", "")
    race_course = race_info.get("race_course", "")
    weather = race_info.get("weather", "晴")
    condition = race_info.get("condition", "良")

    cond_parts = [p for p in [race_class, race_grade] if p]
    cond_str = " / ".join(cond_parts) if cond_parts else "一般"

    course_str = f"{race_type}{race_distance}".strip()
    if race_course:
        course_str += f" ({race_course})"
    if not course_str:
        course_str = "情報なし"

    # 想定勝ちタイム（◎の本命馬の予測タイムを取得）
    honmei = preds[0] if preds else {}
    top_pred_time = honmei.get("predicted_time", "1:35.0")
    if top_pred_time == "-":
        top_pred_time = "標準想定"

    # 展開シミュレーションから最尤ペース・想定隊列・展開見解を取得
    best_sc = None
    max_prob = -1
    if pace_res and isinstance(pace_res, dict):
        for sc_key in ["scenario_a", "scenario_b", "scenario_c"]:
            sc = pace_res.get(sc_key)
            if isinstance(sc, dict):
                prob = sc.get("probability", -1)
                if prob > max_prob:
                    max_prob = prob
                    best_sc = sc

    if best_sc:
        sc_name = best_sc.get("name", "標準ペース")
        sc_prob = best_sc.get("probability", 0)
        insight = best_sc.get("insight", "上位評価馬による先行立ち回り中心の展開想定。")

        fmt = best_sc.get("formation", {})
        if isinstance(fmt, dict):
            esc_str = fmt.get("escape", "") or "なし"
            lead_str = fmt.get("leading", "") or "なし"
            mid_str = fmt.get("middle", "") or "なし"
            rear_str = fmt.get("rear", "") or "なし"
            formation_line = f"[逃げ] {esc_str} ｜ [先行] {lead_str} ｜ [中団] {mid_str} ｜ [後方] {rear_str}"
        else:
            formation_line = "先行・好位集団主導の隊列想定"

        scenario_desc = (
            f"最尤ペース: **{sc_name}**（発生確率: `{sc_prob}%`）\n"
            f"    *   **想定隊列** : {formation_line}\n"
            f"    *   **展開見解** : {insight}"
        )
    else:
        scenario_desc = "上位評価馬による先行立ち回り中心の展開想定。"

    lines = [
        f"###### 【第{race_num}R】{race_name}（条件：{cond_str}・{course_str}・馬場:{condition}） [混戦度：{diag.get('chaos_stars', '★★★☆☆')}]",
        f"*   **レース基本環境・想定時計** : 物理想定勝ちタイム `{top_pred_time}` 前後 （{course_str}・{condition}馬場）。{diag.get('short_summary', '')}",
        f"*   **予想展開＆隊列シナリオ** : {scenario_desc}",
        f"*   **予想印と選定根拠（印馬分析）** :"
    ]

    mark_labels = {
        "◎": "本命",
        "○": "対抗",
        "▲": "単穴",
        "☆": "特注穴馬",
        "△": "相手候補",
    }

    # 印馬と無印馬を分離
    marked_horses = []
    unmarked_horses = []

    for p in preds:
        m = p.get("mark", "−")
        if m in ["◎", "○", "▲", "☆", "△"]:
            marked_horses.append(p)
        else:
            unmarked_horses.append(p)

    # 1. 印馬の分析リスト
    for p in marked_horses:
        m = p.get("mark", "−")
        m_label = mark_labels.get(m, "相手")
        h_num = str(p.get("horse_num", "")).zfill(2)
        h_name = p.get("horse_name", "")
        jockey = p.get("jockey", "")
        score_int = int(round(p.get("score", 0)))

        reason_summary = make_horse_reason_summary(p)
        lines.append(
            f"    *   **{m} {m_label}（{h_num} {h_name}・{jockey}） [評価指数: {score_int}/100]** : {reason_summary}"
        )

    # 2. 無印・その他全馬評価（評価指数 ＆ 短評）
    lines.append("*   **無印・その他全馬評価（評価指数 ＆ 短評）** :")
    for p in unmarked_horses:
        h_num = str(p.get("horse_num", "")).zfill(2)
        h_name = p.get("horse_name", "")
        score_int = int(round(p.get("score", 0)))
        short_comment = make_horse_short_comment(p)

        lines.append(
            f"    *   **{h_num} {h_name}** [評価指数: {score_int}/100] : {short_comment}"
        )

    # 3. 推奨買い目
    lines.append("*   **推奨買い目** :")
    for b_type, b_desc in bets.items():
        if "【" in str(b_desc):
            lines.append(f"    *   {b_desc}")
        else:
            lines.append(f"    *   {b_type} : {b_desc}")

    lines.append("")
    return "\n".join(lines)

def generate_note_prediction_articles(
    target_date: str,
    track_name: str,
    race_pred_list: List[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """
    パターンBに基づき、1会場分の予想データから note 投稿用 Markdown 記事群を作成する
    pred-note-tokyo1.md 準拠レイアウト (トラックバイアス総括・サマリー一覧・無料/有料境界線付き)
    """
    if not race_pred_list:
        return []

    def _get_r_num(res):
        r_info = res.get("race_info", {})
        r_str = str(r_info.get("race_num", "0"))
        try:
            return int(r_str)
        except ValueError:
            return 99

    sorted_preds = sorted(race_pred_list, key=_get_r_num)
    total_races = len(sorted_preds)
    formatted_date = format_date_str(target_date)

    # 天候・馬場情報の取得
    first_race_info = sorted_preds[0].get("race_info", {}) if sorted_preds else {}
    weather = first_race_info.get("weather", "晴")
    condition = first_race_info.get("condition", "良")

    divider = "--------------------------------------------------------------------------------"

    def _make_bias_summary(t_name):
        return [
            "###### 📊 トラックバイアス＆環境総括",
            "1.  **枠順バイアス** :",
            f"    *   **{t_name}コース** : 当日の馬場状態および枠順傾向から、内〜中枠の先行馬および被されずにスムーズに追走できる外枠優勢。",
            "2.  **脚質・4角位置取りバイアス** :",
            "    *   4角5番手以内の好位・立ち回り馬が勝利の大半を占める「先行・好位粘り込み」バイアス重視。",
            "3.  **騎手・厩舎トレンド** :",
            "    *   リーディング上位騎手および地元・大手有力厩舎所属馬の勝ち切り力が高い水準を維持。",
            "",
            divider,
            ""
        ]

    def _make_summary_list(preds_subset, is_free=True):
        res_lines = []
        for p in preds_subset:
            r_info = p.get("race_info", {})
            r_num = str(r_info.get("race_num", "0")).zfill(2)
            r_name = r_info.get("race_name", "")
            r_type = r_info.get("race_type", "")
            r_dist = r_info.get("race_distance", "")
            diag = p.get("race_diagnosis", {})

            pred_horses = p.get("predictions", [])
            honmei = next((h for h in pred_horses if h.get("mark") == "◎"), {})
            taikou = next((h for h in pred_horses if h.get("mark") == "○"), {})
            tanana = next((h for h in pred_horses if h.get("mark") == "▲"), {})
            anama = next((h for h in pred_horses if h.get("mark") == "☆"), {})
            himos = [h for h in pred_horses if h.get("mark") == "△"]

            h_str = f"◎ **{str(honmei.get('horse_num','')).zfill(2)} {honmei.get('horse_name','')}**" if honmei else ""
            o_str = f"○ {str(taikou.get('horse_num','')).zfill(2)} {taikou.get('horse_name','')}" if taikou else ""
            a_str = f"▲ {str(tanana.get('horse_num','')).zfill(2)} {tanana.get('horse_name','')}" if tanana else ""
            s_str = f"☆ **{str(anama.get('horse_num','')).zfill(2)} {anama.get('horse_name','')}**" if anama else ""
            d_str = f"△ {', '.join([str(h.get('horse_num','')).zfill(2) for h in himos[:3]])}" if himos else ""

            marks_joined = " / ".join([s for s in [h_str, o_str, a_str, s_str, d_str] if s])
            bet_style = diag.get("bet_style", "馬連・3連複フォーメーション")

            res_lines.append(
                f"*   **{r_num}R {r_name}** （{r_type}{r_dist} / 混戦度: {diag.get('chaos_stars', '★★★☆☆')}）\n"
                f"    *  {marks_joined}\n"
                f"    *  買い目方針: {bet_style}"
            )
        return res_lines

    articles = []

    if total_races <= 8:
        # 1記事統合パターン (7R〜8R)
        filename = f"{target_date}_{track_name}_全レース予想_note.md"
        title = f"###### 【{track_name}競馬場 全レース高精度予想アナリシス（1R〜{total_races}R）】（{formatted_date}・天候: {weather} / 馬場: {condition}）"

        free_preds = [p for p in sorted_preds if _get_r_num(p) <= 2]
        paid_preds = [p for p in sorted_preds if _get_r_num(p) >= 3]

        header_lines = [title, ""] + _make_bias_summary(track_name)
        header_lines.extend([
            f"###### 🏇 全レース 予想印・サマリー一覧（無料公開分：01R〜02R）",
            "**【無料公開エリア（01R〜02R）】**"
        ])
        header_lines.extend(_make_summary_list(free_preds))
        header_lines.extend(["", divider, ""])

        free_details = "\n\n".join([format_single_race_prediction_for_note(p) for p in free_preds])

        paywall_lines = [
            divider,
            "",
            "🔑 **【ここから先は有料プレミアムエリアとなります】**",
            "",
            divider,
            "",
            f"###### 🏇 有料公開エリア 予想印・サマリー一覧（03R〜{total_races:02d}R）",
            f"**【有料公開エリア（03R〜{total_races:02d}R）】**"
        ]
        paywall_lines.extend(_make_summary_list(paid_preds))
        paywall_lines.extend(["", divider, ""])

        paid_details = "\n\n".join([format_single_race_prediction_for_note(p) for p in paid_preds])

        full_md = (
            "\n".join(header_lines) + "\n\n" +
            f"###### 📝 各レース詳細・予想アナリシス（無料枠：第01R〜第02R ／ 有料枠：第03R〜第{total_races:02d}R）\n\n" +
            free_details + "\n\n" +
            "\n".join(paywall_lines) + "\n\n" +
            paid_details + "\n\n" +
            f"{divider}\n*※本予想は馬自身の競走実績・タイム差・複勝率等の絶対能力評価を最重視した100点満点スコアリングロジックに基づき自動生成されています。*"
        )

        articles.append({
            "filename": filename,
            "title": title,
            "track_name": track_name,
            "type": "ALL",
            "content": full_md
        })

    else:
        # 2記事分割パターン (N >= 9)
        mid = total_races // 2
        front_preds = [p for p in sorted_preds if _get_r_num(p) <= mid]
        back_preds = [p for p in sorted_preds if _get_r_num(p) > mid]

        # 1. 前半戦記事
        front_filename = f"{target_date}_{track_name}_前半戦予想_1R-{mid}R_note.md"
        front_title = f"###### 【{track_name}競馬場 前半レース高精度予想アナリシス（1R〜{mid}R）】（{formatted_date}・天候: {weather} / 馬場: {condition}）"

        f_free_preds = [p for p in front_preds if _get_r_num(p) <= 2]
        f_paid_preds = [p for p in front_preds if _get_r_num(p) >= 3]

        f_header = [front_title, ""] + _make_bias_summary(track_name)
        f_header.extend([
            f"###### 🏇 前半レース 予想印・サマリー一覧（無料公開分：01R〜02R）",
            "**【無料公開エリア（01R〜02R）】**"
        ])
        f_header.extend(_make_summary_list(f_free_preds))
        f_header.extend(["", divider, ""])

        f_free_details = "\n\n".join([format_single_race_prediction_for_note(p) for p in f_free_preds])

        f_paywall = [
            divider,
            "",
            "🔑 **【ここから先は有料プレミアムエリアとなります】**",
            "",
            divider,
            "",
            f"###### 🏇 有料公開エリア 予想印・サマリー一覧（03R〜{mid:02d}R）",
            f"**【有料公開エリア（03R〜{mid:02d}R）】**"
        ]
        f_paywall.extend(_make_summary_list(f_paid_preds))
        f_paywall.extend(["", divider, ""])

        f_paid_details = "\n\n".join([format_single_race_prediction_for_note(p) for p in f_paid_preds])

        front_full_md = (
            "\n".join(f_header) + "\n\n" +
            f"###### 📝 各レース詳細・予想アナリシス（無料枠：第01R〜第02R ／ 有料枠：第03R〜第{mid:02d}R）\n\n" +
            f_free_details + "\n\n" +
            "\n".join(f_paywall) + "\n\n" +
            f_paid_details + "\n\n" +
            f"{divider}\n*※本予想は100点満点AIスコアリングに基づき自動生成されています。*"
        )

        articles.append({
            "filename": front_filename,
            "title": front_title,
            "track_name": track_name,
            "type": "FRONT",
            "content": front_full_md
        })

        # 2. 後半戦記事
        back_start_r = mid + 1
        back_free_boundary = back_start_r + 1
        back_paid_boundary = back_start_r + 2

        back_filename = f"{target_date}_{track_name}_後半戦予想_{back_start_r}R-{total_races}R_note.md"
        back_title = f"###### 【{track_name}競馬場 後半レース高精度予想アナリシス（{back_start_r}R〜{total_races}R）】（{formatted_date}・天候: {weather} / 馬場: {condition}）"

        b_free_preds = [p for p in back_preds if _get_r_num(p) <= back_free_boundary]
        b_paid_preds = [p for p in back_preds if _get_r_num(p) >= back_paid_boundary]

        b_header = [back_title, ""] + _make_bias_summary(track_name)
        b_header.extend([
            f"###### 🏇 後半レース 予想印・サマリー一覧（無料公開分：{back_start_r:02d}R〜{back_free_boundary:02d}R）",
            f"**【無料公開エリア（{back_start_r:02d}R〜{back_free_boundary:02d}R）】**"
        ])
        b_header.extend(_make_summary_list(b_free_preds))
        b_header.extend(["", divider, ""])

        b_free_details = "\n\n".join([format_single_race_prediction_for_note(p) for p in b_free_preds])

        b_paywall = [
            divider,
            "",
            "🔑 **【ここから先は有料プレミアムエリアとなります】**",
            "",
            divider,
            "",
            f"###### 🏇 有料公開エリア 予想印・サマリー一覧（{back_paid_boundary:02d}R〜{total_races:02d}R）",
            f"**【有料公開エリア（{back_paid_boundary:02d}R〜{total_races:02d}R）】**"
        ]
        b_paywall.extend(_make_summary_list(b_paid_preds))
        b_paywall.extend(["", divider, ""])

        b_paid_details = "\n\n".join([format_single_race_prediction_for_note(p) for p in b_paid_preds])

        back_full_md = (
            "\n".join(b_header) + "\n\n" +
            f"###### 📝 各レース詳細・予想アナリシス（無料枠：第{back_start_r:02d}R〜第{back_free_boundary:02d}R ／ 有料枠：第{back_paid_boundary:02d}R〜第{total_races:02d}R）\n\n" +
            b_free_details + "\n\n" +
            "\n".join(b_paywall) + "\n\n" +
            b_paid_details + "\n\n" +
            f"{divider}\n*※本予想は100点満点AIスコアリングに基づき自動生成されています。*"
        )

        articles.append({
            "filename": back_filename,
            "title": back_title,
            "track_name": track_name,
            "type": "BACK",
            "content": back_full_md
        })

    return articles
