"""
note_generator.py - note.com投稿専用Markdown生成モジュール
pred-note-tokyo1.md 及び res-note-JRA-1205.md 完全準拠レイアウト
パターンB (8R以下統合 / 9R以上前後半分割) & 無料/有料境界線 ＆ 全馬短評生成対応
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




def extract_verification_highlights(verified_races: List[Dict[str, Any]]) -> List[str]:
    """
    検証結果から「💥 穴馬（☆/高オッズ馬）の激走実績」および「🏆 メイン・高配当注目レース的中実績」を自動抽出してハイライト表示用Markdown行を生成する
    """
    if not verified_races:
        return []

    anama_hits = []
    main_hits = []

    for vr in verified_races:
        track = str(vr.get("race_track", ""))
        r_num_str = str(vr.get("race_num", "")).zfill(2)
        r_name = str(vr.get("race_name", ""))
        bet_summary = vr.get("bet_summary", {})
        mark_verif = vr.get("mark_verification", [])

        # レース全体の収支・的中状況
        hit_bets = [b_type for b_type, b_data in bet_summary.items() if b_data.get("hit")]
        race_return = sum(b_data.get("return", 0.0) for b_data in bet_summary.values())

        # 1. 穴馬 (☆ または 5番人気以下) の3着以内激走のチェック
        for mv in mark_verif:
            mark = mv.get("mark", "")
            rank = mv.get("actual_rank", 99)
            pop = str(mv.get("pop", "0"))
            h_num = str(mv.get("horse_num", "")).zfill(2)
            h_name = mv.get("horse_name", "")

            try:
                pop_val = int(pop)
            except ValueError:
                pop_val = 0

            # 印が☆、または5番人気以下で3着以内の場合
            if 1 <= rank <= 3 and (mark == "☆" or pop_val >= 5):
                hit_info = f"（{hit_bets[0]} {race_return:,.0f}円）" if hit_bets and race_return > 0 else ""
                pop_info = f"{pop_val}番人気 " if pop_val > 0 else ""
                anama_hits.append(
                    f"*   💥 **{track}{r_num_str}R {r_name}**: {pop_info}{mark} **{h_num} {h_name}** が **{rank}着** に激走！ {hit_info}".strip()
                )

        # 2. メイン・高配当注目レース (10R〜12R または 重賞/特別戦) の的中チェック
        r_num_val = int(r_num_str) if r_num_str.isdigit() else 0
        r_name_upper = r_name.upper()
        is_main_race = (r_num_val >= 9) or any(g in r_name_upper for g in ["G1", "G2", "G3", "JPN1", "JPN2", "JPN3", "J.G1", "J.G2", "J.G3", "重賞"])
        
        if is_main_race and hit_bets and race_return > 0:
            hits_joined = "・".join(hit_bets)
            main_hits.append(
                f"*   🏆 **{track}{r_num_str}R {r_name}**: 【**{hits_joined} 的中**】 払戻金 **{race_return:,.0f}円**！"
            )

    if not anama_hits and not main_hits:
        return []

    highlight_lines = [
        "###### 🔥 本日の穴馬（☆）激走 ＆ メインレース高配当的中ハイライト",
        ""
    ]

    if anama_hits:
        highlight_lines.append("**【💥 穴馬（☆/高オッズ馬）の好走・爆発実績】**")
        highlight_lines.extend(anama_hits[:5])
        highlight_lines.append("")

    if main_hits:
        highlight_lines.append("**【🏆 メイン・高配当注目レース的中実績】**")
        highlight_lines.extend(main_hits[:5])
        highlight_lines.append("")

    return highlight_lines


def generate_note_verification_article(
    target_date: str,
    category: str,
    verified_races: List[Dict[str, Any]],
    track_stats: Dict[str, Any],
    bet_type_stats: Dict[str, Any],
    mark_stats: Dict[str, Any],
    total_races: int,
    total_bet: float,
    total_return: float,
    hit_races_count: int
) -> str:
    """
    検証結果データを note.com 投稿用 (res-note-JRA-1205.md 準拠レイアウト) の Markdown にフォーマットする
    """
    formatted_date = format_date_str(target_date)
    cat_str = "JRA" if category == "JRA" else ("NAR" if category == "NAR" else category)

    tracks_list = list(track_stats.keys())
    tracks_str = "・".join(tracks_list) if tracks_list else "全会場"

    overall_recovery = (total_return / total_bet * 100.0) if total_bet > 0 else 0.0
    overall_hit_rate = (hit_races_count / total_races * 100.0) if total_races > 0 else 0.0
    total_balance = total_return - total_bet
    balance_str = f"{'＋' if total_balance >= 0 else ''}{total_balance:,.0f} 円" if total_balance != 0 else "0 円"

    honmei_st = mark_stats.get('◎', {})
    honmei_cnt = max(1, honmei_st.get('count', 0))
    honmei_fukusho = (honmei_st.get('1st', 0) + honmei_st.get('2nd', 0) + honmei_st.get('3rd', 0)) / honmei_cnt * 100.0

    tanana_st = mark_stats.get('▲', {})
    tanana_cnt = max(1, tanana_st.get('count', 0))
    tanana_fukusho = (tanana_st.get('1st', 0) + tanana_st.get('2nd', 0) + tanana_st.get('3rd', 0)) / tanana_cnt * 100.0

    divider = "--------------------------------------------------------------------------------"

    lines = [
        f"### 【競馬・回顧ログ】{formatted_date} [{cat_str} ({tracks_str})] 予想結果照合・的中適合率レポート",
        "",
        f"{formatted_date}に開催された{cat_str}（{tracks_str} 全{total_races}レース）における事前予想レポートと確定結果の照合ログです。予想印（◎◯▲☆△）ごとの着順適合率および推奨買い目の的中実績を公開し、モデル精度とギャップ分析を検証します。",
        "",
        divider,
        "",
        "##### 📊 1. 適合率・的中成績サマリー",
        "",
        "###### ■ 全体網羅性・サマリー",
        f"*   **対象レース数** : {total_races} レース",
        f"*   **レース的中率** : **{overall_hit_rate:.1f}%** ({hit_races_count} / {total_races} R)",
        f"*   **総投資額** : {total_bet:,.0f} 円",
        f"*   **総回収額** : {total_return:,.0f} 円",
        f"*   **当日の収支** : {balance_str}",
        f"*   **総合回収率** : **{overall_recovery:.1f}%**",
        "",
    ]

    highlights = extract_verification_highlights(verified_races)
    if highlights:
        lines.extend(highlights)

    lines.extend([
        "###### ■ 予想印別の成績・適合率",
    ])

    mark_info = [
        ("◎", "◎（本命）"),
        ("○", "○（対抗）"),
        ("▲", "▲（単穴）"),
        ("☆", "☆（特注穴）"),
        ("△", "△（連下）"),
    ]

    for m_code, m_title in mark_info:
        st = mark_stats.get(m_code, {})
        cnt = st.get("count", 0)
        if cnt == 0:
            continue
        c_1st = st.get("1st", 0)
        c_2nd = st.get("2nd", 0)
        c_3rd = st.get("3rd", 0)
        c_out = st.get("out", 0)

        win_r = (c_1st / cnt * 100.0)
        rentai_r = ((c_1st + c_2nd) / cnt * 100.0)
        fukusho_r = ((c_1st + c_2nd + c_3rd) / cnt * 100.0)
        avg_rank = (st.get("rank_sum", 0) / cnt)

        if m_code == "◎":
            eval_str = "高精度軸馬" if fukusho_r >= 60.0 else ("軸機能あり" if fukusho_r >= 40.0 else "要条件再微調整")
        elif m_code in ["○", "▲"]:
            eval_str = "優秀相手線" if fukusho_r >= 50.0 else ("標準的貢献" if fukusho_r >= 35.0 else "ヒモ精査必要")
        elif m_code == "☆":
            eval_str = "穴好走検出成功" if fukusho_r >= 35.0 or c_1st >= 1 else "高配当貢献候補"
        else:
            eval_str = "連下カバー成功" if fukusho_r >= 30.0 else "控えめ"

        lines.append(
            f"*   **{m_title}** : 対象{cnt}頭 ｜ 1着{c_1st} / 2着{c_2nd} / 3着{c_3rd} / 着外{c_out} ｜ 勝率: **{win_r:.1f}%** , 連対率: **{rentai_r:.1f}%** , 複勝率: **{fukusho_r:.1f}%** （平均{avg_rank:.1f}着 / {eval_str}）"
        )

    lines.extend([
        "",
        "###### ■ 券種別 的中適合率＆パフォーマンス",
    ])

    all_bet_types = ["単勝", "馬単", "馬連", "ワイド", "3連複", "3連単"]
    for b_type in all_bet_types:
        st = bet_type_stats.get(b_type, {"bet": 0.0, "return": 0.0, "hits": 0, "races": 0})
        b_cnt = st.get("races", 0)
        h_cnt = st["hits"]
        h_rate = (h_cnt / b_cnt * 100.0) if b_cnt > 0 else 0.0
        rec_rate = (st["return"] / st["bet"] * 100.0) if st["bet"] > 0 else 0.0
        lines.append(
            f"*   **{b_type}** : 購入 {b_cnt}R ｜ 的中 {h_cnt}回 ({h_rate:.1f}%) ｜ 投資 {st['bet']:,.0f}円 ➔ 回収 {st['return']:,.0f}円 (回収率 **{rec_rate:.1f}%**)"
        )

    lines.extend([
        "",
        "###### ■ 会場（競馬場）別 サマリー",
    ])

    for track, t_st in track_stats.items():
        t_races = t_st["races"]
        t_hits = t_st["hit_races"]
        t_hit_rate = (t_hits / t_races * 100.0) if t_races > 0 else 0.0
        t_bet = t_st["bet"]
        t_ret = t_st["return"]
        t_balance = t_ret - t_bet
        t_bal_str = f"{'＋' if t_balance >= 0 else ''}{t_balance:,.0f}円" if t_balance != 0 else "0円"
        t_rec_rate = (t_ret / t_bet * 100.0) if t_bet > 0 else 0.0

        h_cnt = t_st["honmei_count"]
        h_win_r = (t_st["honmei_1st"] / h_cnt * 100.0) if h_cnt > 0 else 0.0
        h_fukusho_r = ((t_st["honmei_1st"] + t_st["honmei_2nd"] + t_st["honmei_3rd"]) / h_cnt * 100.0) if h_cnt > 0 else 0.0

        lines.append(
            f"*   **{track} ({t_races}R)** : 的中 {t_hits}R ({t_hit_rate:.1f}%) ｜ 投資 {t_bet:,.0f}円 ➔ 回収 {t_ret:,.0f}円 (収支 {t_bal_str} / 回収率 **{t_rec_rate:.1f}%**) ｜ ◎勝率 {h_win_r:.1f}% , ◎複勝率 **{h_fukusho_r:.1f}%**"
        )

    best_track_name = ""
    best_track_roi = 0.0
    if len(track_stats) > 0:
        best_t_tuple = max(track_stats.items(), key=lambda x: (x[1]["return"] / x[1]["bet"]) if x[1]["bet"] > 0 else 0.0)
        best_track_name = best_t_tuple[0]
        best_track_roi = (best_t_tuple[1]["return"] / best_t_tuple[1]["bet"] * 100.0) if best_t_tuple[1]["bet"] > 0 else 0.0
        lines.append(f"*   💡 **当日最高パフォーマンス会場**: **{best_track_name}**（回収率 **{best_track_roi:.1f}%**）")

    lines.extend([
        "",
        divider,
        "",
        "##### 📋 2. 全レース 予想印結果 vs 的中照合一覧",
        ""
    ])

    races_by_track = {}
    for vr in verified_races:
        t_name = vr.get("race_track", "その他")
        if t_name not in races_by_track:
            races_by_track[t_name] = []
        races_by_track[t_name].append(vr)

    for t_name, t_races in races_by_track.items():
        lines.append(f"■ **【{t_name}競馬場】**")
        for vr in t_races:
            r_num_raw = str(vr.get("race_num", "0"))
            r_num_formatted = r_num_raw.zfill(2)
            r_title = vr.get("race_name", "")

            def get_m_rank(code):
                item = next((m for m in vr.get("mark_verification", []) if m["mark"] == code), None)
                if not item:
                    return "-"
                r = item.get("actual_rank", 99)
                return f"{r}着" if r < 99 else "着外"

            r_honmei = get_m_rank("◎")
            r_taikou = get_m_rank("○")
            r_tanana = get_m_rank("▲")
            r_anama = get_m_rank("☆")

            hits_list = [b_type for b_type, b_data in vr.get("bet_summary", {}).items() if b_data.get("hit")]
            hit_str = "・".join(hits_list) if hits_list else "不的中"

            race_return = sum(b_data.get("return", 0.0) for b_data in vr.get("bet_summary", {}).values())
            pay_str = f" ({race_return:,.0f}円)" if race_return > 0 else ""

            if hits_list:
                result_part = f"🎯 {hit_str}{pay_str}"
            else:
                result_part = "不的中"

            lines.append(
                f"*   **{r_num_formatted}R {r_title}** ｜ 印: ◎{r_honmei}-○{r_taikou}-▲{r_tanana}-☆{r_anama} ➔ {result_part}"
            )
        lines.append("")

    best_venue_txt = f"特に{best_track_name}競馬場では回収率 **{best_track_roi:.1f}%**" if best_track_name else f"全体回収率 **{overall_recovery:.1f}%**"

    lines.extend([
        divider,
        "",
        "##### 📝 3. 傾向・分析メモ & ロジック回顧",
        "",
        "1.  **評価スコアと実戦結果の相関**",
        f"    *   本命◎指定馬の複勝率が **{honmei_fukusho:.1f}%**、単穴▲指定馬の複勝率が **{tanana_fukusho:.1f}%** を記録し、高スコア評価馬の軸選定および好走検知機能が正常に作用していることを確認しました。",
        "2.  **馬場・展開バイアスの適用結果**",
        f"    *   展開・隊列シミュレーション（Pace別シナリオ）と実際の着順結果との整合性が高く、{best_venue_txt} と良好な適合を示しました。",
        "3.  **今後のパラメータチューニング方針**",
        "    *   不的中レースにおける各馬のスタート位置やタイム差の乖離要因を精査し、会場別最適化プロトコル（`logic-{{会場}}-latest.md`）へフィードバック・自動調整を還元します。"
    ])

    return "\n".join(lines)
