"""
src/core/reporting/writer.py
ファイル保存一元管理モジュール
・note投稿用Markdown記事: data/note_articles/{YYYYMMDD}/ へ一元集約
・システム用蓄積データ: predictions / reports / protocols / analysis 等の構造化JSONへ保存
"""

import copy
import hashlib
import json
import logging
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

logger = logging.getLogger(__name__)

try:
    from src.core.logic_version import LOGIC_VERSION
except Exception:  # pragma: no cover
    LOGIC_VERSION = "unknown"

# キーの同義語マッピング定義
FIELD_ALIASES = {
    "sire": ["sire", "父"],
    "dam": ["dam", "母"],
    "bms": ["bms", "dam_sire", "母父", "母の父"],
    "birth_date": ["birth_date", "生年月日"],
    "trainer": ["trainer", "調教師"],
    "owner": ["owner", "馬主"],
    "breeder": ["breeder", "生産者"],
}

def get_profile_value(horse_prof: Dict[str, Any], field_name: str) -> str:
    """日本語キー・英語キーの双方から値を取り出すヘルパー"""
    aliases = FIELD_ALIASES.get(field_name, [field_name])
    for key in aliases:
        if key in horse_prof and horse_prof[key]:
            val = horse_prof[key]
            # 血統データが辞書形式 {"name": "マクフィ", "url": "..."} の場合
            if isinstance(val, dict):
                return str(val.get("name", "")).strip()
            return str(val).strip()
    return ""

def normalize_horse_prof_keys(horse_prof: Dict[str, Any]) -> Dict[str, Any]:
    """日本語キーを標準英字キーへ正規化・補填する"""
    normalized = dict(horse_prof)
    
    mapping = {
        "生年月日": "birth_date",
        "調教師": "trainer",
        "馬主": "owner",
        "生産者": "breeder",
        "dam_sire": "bms",
    }
    
    for jp_key, en_key in mapping.items():
        if jp_key in normalized and en_key not in normalized:
            val = normalized[jp_key]
            if isinstance(val, dict) and "name" in val:
                normalized[en_key] = val["name"]
            else:
                normalized[en_key] = val
                
    return normalized

def get_now_jst_iso() -> str:
    """現在時刻(JST)をISO8601形式文字列で取得"""
    return datetime.now(timezone(timedelta(hours=9), 'JST')).isoformat(timespec='seconds')


def detect_missing_fields(horse_prof: Dict[str, Any]) -> List[str]:
    """プロフィールデータから未取得・欠損している重要項目キーを正確に判定"""
    target_fields = ["sire", "dam", "bms", "birth_date", "trainer", "owner", "breeder"]
    missing = []
    
    for field in target_fields:
        val_str = get_profile_value(horse_prof, field)
        if not val_str or val_str in ["-", "データなし", "不明", "None", "NoneNone"]:
            missing.append(field)
            
    return missing

class NkWriter:
    """ファイル書き込みおよびディレクトリパス管理クラス"""

    def __init__(self, base_dir: Union[str, Path] = "data"):
        self.base_dir = Path(base_dir)

    def _get_base_dir(self, is_test: bool = False) -> Path:
        """テストモードかどうかに応じたルートディレクトリを取得"""
        return Path("data_test") if is_test else self.base_dir

    # =========================================================================
    # 1. 汎用書き込みヘルパー
    # =========================================================================

    def save_json_data(
        self,
        data: Union[Dict[str, Any], List[Any]],
        relative_path: Union[str, Path],
        is_test: bool = False,
    ) -> Path:
        """任意データを JSON 形式（UTF-8 / インデント付き）で指定パスに保存"""
        root_dir = self._get_base_dir(is_test)
        file_path = root_dir / relative_path

        file_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(file_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            logger.info(f"💾 JSON保存完了: {file_path}")
            return file_path
        except Exception as e:
            logger.error(f"❌ JSON保存失敗 ({file_path}): {e}")
            raise

    def save_note_article(
        self,
        target_date: str,
        filename: str,
        content: str,
        is_test: bool = False,
    ) -> Path:
        """
        【使い捨て】note投稿用 Markdown (.md) 記事を data/note_articles/{YYYYMMDD}/ に一元保存
        ・事前予想記事、事後検証レポート、原典照合用出馬表など
        """
        root_dir = self._get_base_dir(is_test)
        date_dir = root_dir / "note_articles" / target_date
        date_dir.mkdir(parents=True, exist_ok=True)

        if not filename.endswith(".md"):
            filename += ".md"

        file_path = date_dir / filename
        try:
            with open(file_path, "w", encoding="utf-8") as f:
                f.write(content)
            logger.info(f"📝 note投稿用記事出力完了: {file_path}")
            return file_path
        except Exception as e:
            logger.error(f"❌ note記事保存失敗 ({file_path}): {e}")
            raise

    # =========================================================================
    # 2. システム蓄積データ用 JSON 保存メソッド
    # =========================================================================

    def save_prediction_json(
        self,
        target_date: str,
        track_name: str,
        predictions_data: Dict[str, Any],
        is_test: bool = False,
    ) -> Path:
        """
        【蓄積】会場ごとの予想構造化データ (1R〜12Rの全スコア・印・買い目) を保存
        保存先: data/predictions/{YYYYMMDD}/{会場}_predictions.json
        """
        rel_path = Path("predictions") / target_date / f"{track_name}_predictions.json"
        data = copy.deepcopy(predictions_data)
        # race_info には取得時の生データ (shutuba_horses / horse_infos =
        # 全頭分の horse_history) が丸ごと入っており、予想JSONが数MBに
        # 膨らむ。蓄積用JSONには不要なので保存前に取り除く。
        for race in data.get("predictions", []) or []:
            race_info = race.get("race_info") if isinstance(race, dict) else None
            if isinstance(race_info, dict):
                for heavy_key in ("shutuba_horses", "horse_infos", "race_info"):
                    race_info.pop(heavy_key, None)
        data.setdefault("logic_version", LOGIC_VERSION)
        # 会場別プロトコル（自動更新される配点・パッチ）のスナップショットを記録。
        # プロトコルは結果取得のたびに上書きされるため、予想時点の内容を
        # ハッシュで固定しないと、後から「どの配点で予想したか」追えない。
        if "protocol_snapshot" not in data:
            proto_path = self._get_base_dir(is_test) / "protocols" / f"logic_{track_name}.json"
            snapshot = {"protocol_version": None, "config_hash": None}
            try:
                if proto_path.exists():
                    proto = json.loads(proto_path.read_text(encoding="utf-8"))
                    snapshot["protocol_version"] = proto.get("version")
                    payload = json.dumps(
                        {"best_config": proto.get("best_config"),
                         "patches": proto.get("patches")},
                        ensure_ascii=False, sort_keys=True)
                    snapshot["config_hash"] = hashlib.sha256(
                        payload.encode("utf-8")).hexdigest()[:12]
            except Exception as e:
                logger.warning(f"プロトコルスナップショット記録失敗: {e}")
            data["protocol_snapshot"] = snapshot
        return self.save_json_data(data, rel_path, is_test=is_test)

    def save_verification_json(
        self,
        target_date: str,
        category: str,
        verification_data: Dict[str, Any],
        is_test: bool = False,
    ) -> Path:
        """
        【蓄積】予想結果検証・収支レポート数値データを保存
        保存先: data/reports/{YYYYMMDD}/verification_{JRA|NAR}_{YYYYMMDD}.json
        """
        cat_str = "JRA" if category == "JRA" else ("NAR" if category == "NAR" else category)
        rel_path = Path("reports") / target_date / f"verification_{cat_str}_{target_date}.json"
        return self.save_json_data(verification_data, rel_path, is_test=is_test)

    def save_protocol_json(
        self,
        venue_name: str,
        protocol_data: Dict[str, Any],
        is_test: bool = False,
    ) -> Path:
        """
        【蓄積】会場別自動最適化プロトコル設定値 (SimulationConfig) を保存
        保存先: data/protocols/logic_{会場}.json
        """
        rel_path = Path("protocols") / f"logic_{venue_name}.json"
        return self.save_json_data(protocol_data, rel_path, is_test=is_test)

    def save_bias_json(
        self,
        target_date: str,
        venue_name: str,
        bias_data: Dict[str, Any],
        is_test: bool = False,
    ) -> Path:
        """
        【蓄積】トラックバイアス・環境分析結果を保存
        保存先: data/analysis/bias_{YYYYMMDD}_{会場}.json
        """
        rel_path = Path("analysis") / f"bias_{target_date}_{venue_name}.json"
        return self.save_json_data(bias_data, rel_path, is_test=is_test)

    # =========================================================================
    # 3. 生データ蓄積系メソッド（既存の処理）
    # =========================================================================
    def save_horse_to_json(
        self,
        horse_id: str = "",
        horse_data: Optional[Dict[str, Any]] = None,
        target_date: str = "",
        is_test: bool = False,
        **kwargs,
    ) -> Path:
        """
        【蓄積】競走馬個別マスターデータ保存 
        (旧LLMテキスト削除 / 欠損補填マージ / updated_at・missing_fields自動管理)
        """
        if horse_data is None:
            horse_data = {}

        h_id = horse_id or kwargs.get("h_id", "") or horse_data.get("horse_id", "")
        if not h_id:
            return Path()

        base_dir = Path("data_test") if is_test else Path("data")
        file_path = base_dir / "horses" / f"{h_id}.json"

        # 1. 既存データのロード
        existing_data = {}
        if file_path.exists():
            try:
                with open(file_path, "r", encoding="utf-8") as fp:
                    existing_data = json.load(fp)
            except Exception:
                existing_data = {}

        # 2. 不要な旧LLM用テキストフィールドの除去
        for legacy_key in ["analyzed_data", "refine_history"]:
            horse_data.pop(legacy_key, None)
            existing_data.pop(legacy_key, None)

        # 3. プロフィール情報（血統・所属等）の差分マージ
        raw_ex_prof = existing_data.get("horse_prof", {}) if isinstance(existing_data.get("horse_prof"), dict) else {}
        raw_new_prof = horse_data.get("horse_prof", {}) if isinstance(horse_data.get("horse_prof"), dict) else {}

        # 日本語キー（「生年月日」等）を標準英字キー（"birth_date"等）へ変換
        ex_prof = normalize_horse_prof_keys(raw_ex_prof)
        new_prof = normalize_horse_prof_keys(raw_new_prof)
        
        merged_prof = dict(ex_prof)
        is_updated = False

        # 新データで非空の値が得られていれば、欠損していた（あるいは古い）値を更新
        for k, new_v in new_prof.items():
            new_v_str = str(new_v).strip()
            old_v_str = str(ex_prof.get(k, "")).strip()

            if new_v_str and new_v_str not in ["-", "データなし", "不明", "None"]:
                if not old_v_str or old_v_str in ["-", "データなし", "不明", "None"] or old_v_str != new_v_str:
                    merged_prof[k] = new_v
                    is_updated = True

        # 4. 過去戦績 (horse_history) の統合
        ex_history = existing_data.get("horse_history", []) if isinstance(existing_data.get("horse_history"), list) else []
        new_history = horse_data.get("horse_history", []) if isinstance(horse_data.get("horse_history"), list) else []
        
        merged_history = new_history if new_history else ex_history
        if new_history and new_history != ex_history:
            is_updated = True

        # 5. 欠損項目の再判定
        missing_list = detect_missing_fields(merged_prof)

        # 6. 統合オブジェクト作成
        now_iso = get_now_jst_iso()
        final_horse_data = {
            "horse_id": h_id,
            "horse_name": horse_data.get("horse_name") or existing_data.get("horse_name", ""),
            "updated_at": now_iso if (is_updated or not file_path.exists()) else existing_data.get("updated_at", now_iso),
            "missing_fields": missing_list,
            "horse_prof": merged_prof,
            "horse_history": merged_history,
        }

        # 7. JSON保存
        return self.save_json_data(final_horse_data, Path("horses") / f"{h_id}.json", is_test=is_test)
    
    def save_shutuba_to_json(
        self,
        race_data: Optional[Dict[str, Any]] = None,
        race_id: str = "",
        race_track: str = "",
        race_num: Any = "",
        target_date: str = "",
        is_test: bool = False,
        race_info_dict: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> Path:
        """【蓄積】原典出馬表JSONデータ保存 (data/shutuba/YYYY/MM/)"""
        raw_data = race_data if race_data is not None else race_info_dict
        if raw_data is None:
            raw_data = {}

        # 辞書のコピーを作成し、race_info のキーをトップレベルへ補填
        data = dict(raw_data)
        r_info = data.get("race_info", {}) if isinstance(data.get("race_info"), dict) else {}

        d_str = str(target_date or data.get("target_date") or r_info.get("target_date", "")).replace("-", "")
        yyyy = d_str[:4] if len(d_str) >= 4 else "2026"
        mm = d_str[4:6] if len(d_str) >= 6 else "01"

        track_str = race_track or data.get("race_track") or r_info.get("race_track", "")
        r_num_str = str(race_num or data.get("race_num") or r_info.get("race_num", "")).zfill(2)

        # トップレベル属性の平坦化（どのモジュールから読んでもエラーにならないようにする）
        data["target_date"] = d_str
        data["race_track"] = track_str
        data["race_num"] = r_num_str
        data["race_id"] = race_id or data.get("race_id") or r_info.get("race_id", "")

        rel_path = Path("shutuba") / yyyy / mm / f"{d_str}-{track_str}{r_num_str}R.json"
        return self.save_json_data(data, rel_path, is_test=is_test)
    
    def save_race_result_to_json(
        self,
        result_data: Union[Dict[str, Any], List[Any]],
        race_id: str,
        race_track: str,
        race_num: Any,
        target_date: str,
        filename: Optional[str] = None,
        is_test: bool = False,
    ) -> Path:
        """【蓄積】確定レース結果JSONデータ保存"""
        d_str = str(target_date).replace("-", "")
        yyyy = d_str[:4] if len(d_str) >= 4 else "2026"
        mm = d_str[4:6] if len(d_str) >= 6 else "01"

        r_num_str = str(race_num).zfill(2)
        fname = filename or f"{race_id}-result-{race_track}{r_num_str}R.json"

        # 1. 不要な .md や .md.json 拡張子のクリーニング
        if fname.endswith(".md.json"):
            fname = fname[:-8] + ".json"
        elif fname.endswith(".md"):
            fname = fname[:-3] + ".json"
        if not fname.endswith(".json"):
            fname += ".json"

        # 2. List 形式 (fetch_race_result の戻り値) だった場合、標準Dict構造へ安全変換
        if isinstance(result_data, list):
            r_info = result_data[0] if len(result_data) > 0 and isinstance(result_data[0], dict) else {}
            p_info = result_data[1] if len(result_data) > 1 and isinstance(result_data[1], dict) else {}
            h_results = result_data[2:] if len(result_data) > 2 else []

            formatted_dict = {
                "race_id": race_id or r_info.get("race_id", ""),
                "target_date": d_str or r_info.get("target_date", ""),
                "race_track": race_track or r_info.get("race_track", ""),
                "race_num": str(race_num) or str(r_info.get("race_num", "")),
                "race_name": r_info.get("race_name", ""),
                "race_type": r_info.get("race_type", ""),
                "race_distance": r_info.get("race_distance", ""),
                "condition": r_info.get("condition", ""),
                "payouts": p_info,
                "results": h_results,
            }
            for k, v in r_info.items():
                if k not in formatted_dict:
                    formatted_dict[k] = v
            final_data = formatted_dict
        else:
            final_data = result_data

        rel_path = Path("results") / yyyy / mm / fname
        return self.save_json_data(final_data, rel_path, is_test=is_test)

    # =========================================================================
    # 4. 後方互換用ラッパーメソッド（過渡期用）
    # =========================================================================

    def save_as_markdown(
        self,
        target_date: str,
        category_dir: str,
        filename: str,
        content: str,
        is_test: bool = False,
    ) -> Path:
        """旧 save_as_markdown 互換ラッパー（自動で save_note_article へリダイレクト）"""
        return self.save_note_article(target_date, filename, content, is_test=is_test)

    def save_shutuba_summary_markdown(
        self,
        target_date: str,
        venue_name: str,
        content: str,
        is_test: bool = False,
    ) -> Path:
        """原典照合用出馬サマリーの保存ラッパー"""
        filename = f"{target_date}_{venue_name}_全レース出馬表.md"
        return self.save_note_article(target_date, filename, content, is_test=is_test)