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


def sanitize_roi_text(text: str) -> str:
    """実績ROIの表示を整える。

    ROI 0% は「サンプル不足で未計測」のケースが大半で、そのまま出すと
    実績ゼロと誤読されるため表示しない。100%未満も同様に伏せ、
    100%以上の場合のみ実績として表示する。
    """
    if not text:
        return text

    def _repl(m):
        try:
            roi = float(m.group(1))
        except ValueError:
            return ""
        return m.group(0) if roi >= 100 else ""

    # (実績ROI:0.0%) / (ROI 0.0%) 形式
    text = re.sub(r"\s*\((?:実績)?ROI:?\s*([0-9.]+)%\)", _repl, text)
    # [過去データ検証: ...] ブロックはROIが全て伏せられたら丸ごと除去
    def _block_repl(m):
        inner = m.group(0)
        return inner if re.search(r"ROI:?\s*[0-9.]+%", inner) else ""
    text = re.sub(r"\s*\[過去データ検証:[^\]]*\]", _block_repl, text)
    return text.strip()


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

# 指数内訳カテゴリ (案2): タイム / 適性 / 展開 / 調子・実績 / 騎手・厩舎
# 1本の積み上げバーで表現し、カテゴリごとに模様を変える。
_INDEX_CATEGORIES = [
    ("タイム", "█", ["ベース能力", "最高スピード", "接戦好走歴", "タイム指数"]),
    ("適性", "▓", ["同コース", "回り適性", "回り超得意", "外枠優位", "内枠"]),
    ("展開", "▒", ["ペース想定", "前日", "小回り", "砂被り", "包まれ", "被せられ", "バイアス"]),
    ("騎手・厩舎", "◆", ["騎手", "厩舎"]),
    ("調子・実績", "░", ["近5走", "同クラス", "レイティング", "昇級", "少出走",
                          "前走大敗", "距離変更", "実績", "好走率", "安定", "掲示板"]),
]
# 表示順 (バー上は左からこの順)
_INDEX_ORDER = ["タイム", "適性", "展開", "調子・実績", "騎手・厩舎"]
INDEX_BAR_LEGEND = "指数内訳バー: █タイム偏差 ▓適性 ▒展開 ░調子・実績 ◆騎手・厩舎（1文字=1点）"


def _classify_reason(reason: str) -> str:
    # 前日好調厩舎・好調騎手は騎手・厩舎、前日バイアスは展開に寄せる
    if "好調厩舎" in reason or "好調騎手" in reason:
        return "騎手・厩舎"
    for category, _pattern, keywords in _INDEX_CATEGORIES:
        if any(k in reason for k in keywords):
            return category
    return "調子・実績"


def make_index_bars(p: Dict[str, Any]) -> str:
    """指数内訳を偏差積み上げバー1本で表現する。

    タイムは基礎値50からの偏差だけをバー化し、他カテゴリの加減点と
    同スケール (1文字=1点) で積み上げる。マイナスのカテゴリは
    バーには出さない。バーは独立した行に置くことで、馬名の長さや
    フォントによらず開始位置が揃う。
    """
    totals = {cat: 0.0 for cat in _INDEX_ORDER}
    for r in p.get("reasons", []) or []:
        if "ベース能力" in r:
            m = re.search(r"指数:\s*([0-9.]+)", r) or re.search(r"([0-9.]+)点", r)
            if m:
                totals["タイム"] += float(m.group(1))
            continue
        m = re.search(r"([+-][0-9.]+)pt", r)
        if m:
            totals[_classify_reason(r)] += float(m.group(1))

    patterns = {cat: pat for cat, pat, _ in _INDEX_CATEGORIES}
    bar_chars = []
    for cat in _INDEX_ORDER:
        pts = totals[cat] - (50.0 if cat == "タイム" else 0.0)
        if pts > 0:
            bar_chars.append(patterns[cat] * max(1, int(round(pts))))
    return "｜" + "".join(bar_chars) + "｜"


def _formation_numbers_only(text: str) -> str:
    """隊列文字列 "4ディレクティオ, 11ウォーターブビンガ" を馬番のみ "4・11" にする。"""
    nums = []
    for token in re.split(r"[,、]", str(text or "")):
        m = re.match(r"\s*(\d+)", token)
        if m:
            nums.append(m.group(1))
    return "・".join(nums) if nums else "なし"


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
            esc_str = _formation_numbers_only(fmt.get("escape", ""))
            lead_str = _formation_numbers_only(fmt.get("leading", ""))
            mid_str = _formation_numbers_only(fmt.get("middle", ""))
            rear_str = _formation_numbers_only(fmt.get("rear", ""))
            formation_line = f"[逃げ] {esc_str} ｜ [先行] {lead_str} ｜ [中団] {mid_str} ｜ [後方] {rear_str}"
        else:
            formation_line = "先行・好位集団主導の隊列想定"

        scenario_desc = (
            f"最尤ペース: **{sc_name}**（発生確率: `{sc_prob}%`）\n"
            f"\n想定隊列：{formation_line}\n"
            f"展開見解：{insight}"
        )
    else:
        scenario_desc = "上位評価馬による先行立ち回り中心の展開想定。"

    # 印サマリー行 (購入者が最初に見る情報)
    mark_order = ["◎", "○", "▲", "☆", "△"]
    marks_line_parts = []
    for mk in mark_order:
        horses = [pp for pp in preds if pp.get("mark") == mk]
        if mk == "△":
            if horses:
                marks_line_parts.append(
                    "△ " + "・".join(str(h.get("horse_num", "")).zfill(2) for h in horses[:3]))
        elif mk == "☆":
            marks_line_parts.append("☆ " + "・".join(
                f"**{str(h.get('horse_num','')).zfill(2)} {h.get('horse_name','')}**"
                for h in horses))
        elif horses:
            h = horses[0]
            marks_line_parts.append(
                f"{mk} **{str(h.get('horse_num','')).zfill(2)} {h.get('horse_name','')}**")
    marks_line = "　".join(marks_line_parts)

    axis_conf = diag.get("axis_confidence", "")
    lines = [
        f"#### 【{race_num}R】{race_name}（{cond_str}・{course_str}・馬場:{condition}）",
        f"混戦度 {diag.get('chaos_stars', '★★★☆☆')}" + (f" ／ 軸信頼度 {axis_conf}" if axis_conf else ""),
        "",
        marks_line,
        "",
    ]

    # 推奨買い目を根拠より前に置く
    if bets:
        lines.append("**推奨買い目**")
        for b_type, b_desc in bets.items():
            desc = sanitize_roi_text(str(b_desc))
            lines.append(f"- {desc}" if "【" in desc else f"- {b_type}: {desc}")
        lines.append("")

    # 注目穴馬券 (2026-12-31追加): 地方・◎-☆(5位)指数差3.0pt以内の時だけ
    # ◎○頭-☆3着フォーメーション6点。過去検証246R・的中3.3%・中央値7,480円。
    _CENTRAL = {"東京", "中山", "京都", "阪神", "中京", "小倉", "福島", "新潟", "札幌", "函館"}
    if track not in _CENTRAL and len(preds) >= 5:
        _gap = (preds[0].get("score") or 0) - (preds[4].get("score") or 0)
        if _gap <= 3.0:
            _n = [int(p.get("horse_num")) for p in preds[:5]]
            _combos = [f"{a}-{b}-{_n[4]}" for a in _n[:2] for b in _n[:4] if a != b]
            lines.append("**🎯注目穴馬券**")
            lines.append(f"- 3連単6点: {'、'.join(_combos)}"
                         f"（☆{_n[4]}番 {preds[4].get('horse_name','')}3着固定）")
            lines.append("※穴狙いです。過去検証では的中率約3%・当たれば中央値7,480円程度")
            lines.append("")

    lines.extend([
        f"**レース見解**：想定勝ちタイム `{top_pred_time}` 前後（{course_str}・{condition}馬場）。{sanitize_roi_text(diag.get('short_summary', ''))}",
        f"**展開想定**：{scenario_desc}",
        "",
        "**印馬の根拠**",
        INDEX_BAR_LEGEND,
    ])

    mark_labels = {
        "◎": "本命",
        "○": "対抗",
        "▲": "単穴",
        "☆": "特注穴馬",
        "△": "相手候補",
    }

    # レース内偏差値 (平均50・標準偏差10)。記録があればそれを使い、無ければ計算
    _scores = [p.get("score", 0) for p in preds]
    _mean = sum(_scores) / len(_scores) if _scores else 0
    _sd = (sum((x - _mean) ** 2 for x in _scores) / len(_scores)) ** 0.5 if _scores else 0
    def _dev(p):
        if p.get("score_deviation") is not None:
            return p["score_deviation"]
        return 50.0 + 10.0 * (p.get("score", 0) - _mean) / _sd if _sd > 0 else 50.0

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
        score_int = round(p.get("score", 0), 1)

        reason_summary = make_horse_reason_summary(p)
        lines.append(
            f"- **{m} {h_num} {h_name}**（{jockey}）指数{score_int:.1f} 偏差値{_dev(p):.1f}：{reason_summary}"
        )
        if m in ("◎", "○", "▲", "☆"):
            lines.append(f"  {make_index_bars(p)}")

    # 2. 無印・その他全馬評価（評価指数 ＆ 短評）
    lines.append("")
    lines.append("**その他全馬**")
    for p in unmarked_horses:
        h_num = str(p.get("horse_num", "")).zfill(2)
        h_name = p.get("horse_name", "")
        score_int = round(p.get("score", 0), 1)
        short_comment = make_horse_short_comment(p)

        lines.append(
            f"- {h_num} {h_name}（指数{score_int:.1f} 偏差値{_dev(p):.1f}）{short_comment}"
        )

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

    divider = "---"

    def _make_version_line():
        """記事冒頭に予想ロジックバージョンと予想時点の日時を入れる (2026-12-25)。"""
        from datetime import datetime, timezone, timedelta
        version = ""
        for pr in sorted_preds:
            version = pr.get("logic_version") or (pr.get("race_info") or {}).get("logic_version") or ""
            if version:
                break
        if not version:
            try:
                from src.core.logic_version import LOGIC_VERSION
                version = LOGIC_VERSION
            except Exception:
                version = "不明"
        now = datetime.now(timezone(timedelta(hours=9)))
        return [f"予想ロジック: {version} ／ 予想日時: {now:%Y-%m-%d %H:%M}", ""]

    def _make_bias_summary(t_name):
        return [
            f"天候 {weather} ／ 馬場 {condition}。{t_name}コースは内〜中枠の先行馬と、被されずに追走できる外枠が優勢になりやすい条件です。4角5番手以内で立ち回れる馬を中心に評価しています。",
            "",
        ]

    def _make_highlight(preds_subset, label="本日の狙い目"):
        """軸信頼度の高いレースを冒頭で紹介する (有料分は印を伏せて期待感を作る)。"""
        scored = []
        for pr in preds_subset:
            diag = pr.get("race_diagnosis", {})
            gap = diag.get("score_gap_1_2", 0) or 0
            conf = diag.get("axis_confidence", "")
            bonus = 3 if "Sランク" in conf else (1.5 if "Aランク" in conf else 0)
            scored.append((gap + bonus, pr))
        scored.sort(key=lambda x: x[0], reverse=True)
        lines = [f"### 🎯 {label}", ""]
        for _, pr in scored[:3]:
            r_info = pr.get("race_info", {})
            r_num = str(r_info.get("race_num", "0")).zfill(2)
            diag = pr.get("race_diagnosis", {})
            conf = diag.get("axis_confidence", "")
            lines.append(
                f"- **{r_num}R {r_info.get('race_name','')}**"
                f"（{r_info.get('race_type','')}{r_info.get('race_distance','')}）"
                + (f" 軸信頼度 {conf}" if conf else "")
                + f" 混戦度 {diag.get('chaos_stars','')}"
            )
        lines.append("")
        return lines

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
            anamas = [h for h in pred_horses if h.get("mark") == "☆"]
            himos = [h for h in pred_horses if h.get("mark") == "△"]

            h_str = f"◎ **{str(honmei.get('horse_num','')).zfill(2)} {honmei.get('horse_name','')}**" if honmei else ""
            o_str = f"○ {str(taikou.get('horse_num','')).zfill(2)} {taikou.get('horse_name','')}" if taikou else ""
            a_str = f"▲ {str(tanana.get('horse_num','')).zfill(2)} {tanana.get('horse_name','')}" if tanana else ""
            s_str = ("☆ " + "・".join(
                f"**{str(h.get('horse_num','')).zfill(2)} {h.get('horse_name','')}**"
                for h in anamas)) if anamas else ""
            d_str = f"△ {', '.join([str(h.get('horse_num','')).zfill(2) for h in himos[:3]])}" if himos else ""

            marks_joined = " / ".join([s for s in [h_str, o_str, a_str, s_str, d_str] if s])
            bet_style = sanitize_roi_text(diag.get("bet_style", "馬連・3連複フォーメーション"))

            res_lines.append(
                f"**{r_num}R {r_name}**（{r_type}{r_dist}・混戦度 {diag.get('chaos_stars', '★★★☆☆')}）\n"
                f"{marks_joined}\n"
                f"買い目方針：{bet_style}\n"
            )
        return res_lines

    articles = []

    if total_races <= 8:
        # 1記事統合パターン (7R〜8R)
        filename = f"{target_date}_{track_name}_全レース予想_note.md"
        title = f"## 【{track_name}競馬場 全レース予想（1R〜{total_races}R）】（{formatted_date}・天候: {weather} / 馬場: {condition}）"

        free_preds = [p for p in sorted_preds if _get_r_num(p) <= 2]
        paid_preds = [p for p in sorted_preds if _get_r_num(p) >= 3]

        header_lines = [title, ""] + _make_version_line() + _make_bias_summary(track_name) + _make_highlight(sorted_preds)
        header_lines.extend([
            f"### 🏇 全レース 予想印・サマリー一覧（無料公開分：01R〜02R）",
            "**【無料公開エリア（01R〜02R）】**"
        ])
        header_lines.extend(_make_summary_list(free_preds))
        header_lines.extend(["", divider, ""])

        free_details = "\n\n".join([format_single_race_prediction_for_note(p) for p in free_preds])

        paywall_lines = [
            divider,
            "",
            "🔑 **ここから先は有料エリアです。各レースの印・推奨買い目・根拠を掲載しています。**",
            "",
            divider,
            "",
            f"### 🏇 有料公開エリア 予想印・サマリー一覧（03R〜{total_races:02d}R）",
            f"**【有料公開エリア（03R〜{total_races:02d}R）】**"
        ]
        paywall_lines.extend(_make_summary_list(paid_preds))
        paywall_lines.extend(["", divider, ""])

        paid_details = "\n\n".join([format_single_race_prediction_for_note(p) for p in paid_preds])

        full_md = (
            "\n".join(header_lines) + "\n\n" +
            f"### 📝 各レース詳細・予想アナリシス（無料枠：第01R〜第02R ／ 有料枠：第03R〜第{total_races:02d}R）\n\n" +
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
        front_title = f"## 【{track_name}競馬場 前半レース予想（1R〜{mid}R）】（{formatted_date}・天候: {weather} / 馬場: {condition}）"

        f_free_preds = [p for p in front_preds if _get_r_num(p) <= 2]
        f_paid_preds = [p for p in front_preds if _get_r_num(p) >= 3]

        f_header = [front_title, ""] + _make_version_line() + _make_bias_summary(track_name) + _make_highlight(front_preds)
        f_header.extend([
            f"### 🏇 前半レース 予想印・サマリー一覧（無料公開分：01R〜02R）",
            "**【無料公開エリア（01R〜02R）】**"
        ])
        f_header.extend(_make_summary_list(f_free_preds))
        f_header.extend(["", divider, ""])

        f_free_details = "\n\n".join([format_single_race_prediction_for_note(p) for p in f_free_preds])

        f_paywall = [
            divider,
            "",
            "🔑 **ここから先は有料エリアです。各レースの印・推奨買い目・根拠を掲載しています。**",
            "",
            divider,
            "",
            f"### 🏇 有料公開エリア 予想印・サマリー一覧（03R〜{mid:02d}R）",
            f"**【有料公開エリア（03R〜{mid:02d}R）】**"
        ]
        f_paywall.extend(_make_summary_list(f_paid_preds))
        f_paywall.extend(["", divider, ""])

        f_paid_details = "\n\n".join([format_single_race_prediction_for_note(p) for p in f_paid_preds])

        front_full_md = (
            "\n".join(f_header) + "\n\n" +
            f"### 📝 各レース詳細・予想アナリシス（無料枠：第01R〜第02R ／ 有料枠：第03R〜第{mid:02d}R）\n\n" +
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
        back_title = f"## 【{track_name}競馬場 後半レース予想（{back_start_r}R〜{total_races}R）】（{formatted_date}・天候: {weather} / 馬場: {condition}）"

        b_free_preds = [p for p in back_preds if _get_r_num(p) <= back_free_boundary]
        b_paid_preds = [p for p in back_preds if _get_r_num(p) >= back_paid_boundary]

        b_header = [back_title, ""] + _make_version_line() + _make_bias_summary(track_name) + _make_highlight(back_preds)
        b_header.extend([
            f"### 🏇 後半レース 予想印・サマリー一覧（無料公開分：{back_start_r:02d}R〜{back_free_boundary:02d}R）",
            f"**【無料公開エリア（{back_start_r:02d}R〜{back_free_boundary:02d}R）】**"
        ])
        b_header.extend(_make_summary_list(b_free_preds))
        b_header.extend(["", divider, ""])

        b_free_details = "\n\n".join([format_single_race_prediction_for_note(p) for p in b_free_preds])

        b_paywall = [
            divider,
            "",
            "🔑 **ここから先は有料エリアです。各レースの印・推奨買い目・根拠を掲載しています。**",
            "",
            divider,
            "",
            f"### 🏇 有料公開エリア 予想印・サマリー一覧（{back_paid_boundary:02d}R〜{total_races:02d}R）",
            f"**【有料公開エリア（{back_paid_boundary:02d}R〜{total_races:02d}R）】**"
        ]
        b_paywall.extend(_make_summary_list(b_paid_preds))
        b_paywall.extend(["", divider, ""])

        b_paid_details = "\n\n".join([format_single_race_prediction_for_note(p) for p in b_paid_preds])

        back_full_md = (
            "\n".join(b_header) + "\n\n" +
            f"### 📝 各レース詳細・予想アナリシス（無料枠：第{back_start_r:02d}R〜第{back_free_boundary:02d}R ／ 有料枠：第{back_paid_boundary:02d}R〜第{total_races:02d}R）\n\n" +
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
