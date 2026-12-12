"""
horse_index.py - 馬ID確認用インデックス

馬DB (db.netkeiba.com) へのアクセスを最小化するための判定材料を保持する。

保持項目 (馬ごと):
  history_latest_date : 馬マスター戦績に入っている最新走の日付 (YYYYMMDD)
  last_known_race_date: 自分たちが把握している直近出走日 (結果取得で更新)
  prof_complete       : 血統など不変情報が揃っているか
  last_fetched_at     : 馬DBを最後に取得した日時 (ISO8601)

判定 (decide):
  "skip"  : 戦績が最新でプロフィールも揃っている。再取得不要。
  "fetch" : 戦績に取りこぼしがある / キャッシュが古すぎる / 新規馬。
  "defer" : 戦績は最新だがプロフィール欠損。血統補完は後回しキューへ。
"""

import json
import logging
import re
from datetime import datetime, date
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger(__name__)

# インデックス照合が一致していても、この日数を超えたら念のため再取得する上限。
# 取得対象外の会場で走っていた場合の安全弁 (地方の毎週出走を考慮し14日)。
DEFAULT_MAX_CACHE_AGE_DAYS = 14


def normalize_date(value: Any) -> str:
    """各種日付表記を YYYYMMDD 文字列に正規化する。不正なら空文字。"""
    s = str(value or "").strip()
    digits = re.sub(r"\D", "", s)
    if len(digits) >= 8:
        candidate = digits[:8]
        try:
            datetime.strptime(candidate, "%Y%m%d")
            return candidate
        except ValueError:
            return ""
    return ""


def parse_updated_at(value: Any) -> Optional[date]:
    """updated_at (ISO8601 / YYYYMMDD どちらでも) を date に変換する。"""
    s = str(value or "").strip()
    if not s:
        return None
    # ISO8601 (例: 2026-12-12T13:00:00+09:00)
    try:
        return datetime.fromisoformat(s).date()
    except ValueError:
        pass
    normalized = normalize_date(s)
    if normalized:
        return datetime.strptime(normalized, "%Y%m%d").date()
    return None


def history_latest_date(horse_data: Dict[str, Any]) -> str:
    """馬マスターの戦績から最新走の日付 (YYYYMMDD) を返す。"""
    latest = ""
    for row in horse_data.get("horse_history", []) or []:
        if not isinstance(row, dict):
            continue
        d = normalize_date(row.get("日付") or row.get("target_date") or row.get("date"))
        if d and d > latest:
            latest = d
    return latest


def prof_is_complete(horse_data: Dict[str, Any]) -> bool:
    missing = horse_data.get("missing_fields")
    if isinstance(missing, list):
        return len(missing) == 0
    return bool(horse_data.get("horse_prof"))


class HorseIndex:
    """data/horse_index.json に永続化する馬IDインデックス。"""

    def __init__(self, base_dir: str = "data", is_test: bool = False):
        root = Path("data_test") if is_test else Path(base_dir)
        self.path = root / "horse_index.json"
        self.horses: Dict[str, Dict[str, Any]] = {}
        self._dirty = False
        self.load()

    def load(self) -> None:
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self.horses = data.get("horses", {}) or {}
            except Exception as e:
                logger.warning(f"馬インデックス読み込み失敗 ({self.path}): {e}")
                self.horses = {}

    def save(self) -> None:
        if not self._dirty:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"horses": self.horses}
        self.path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        self._dirty = False

    def _entry(self, horse_id: str) -> Dict[str, Any]:
        return self.horses.setdefault(
            horse_id,
            {
                "history_latest_date": "",
                "last_known_race_date": "",
                "prof_complete": False,
                "last_fetched_at": "",
            },
        )

    def update_from_cache(self, horse_id: str, horse_data: Dict[str, Any]) -> None:
        """馬マスターの内容からインデックスを同期する。"""
        entry = self._entry(horse_id)
        latest = history_latest_date(horse_data)
        if latest and latest > entry.get("history_latest_date", ""):
            entry["history_latest_date"] = latest
            self._dirty = True
        complete = prof_is_complete(horse_data)
        if complete != entry.get("prof_complete"):
            entry["prof_complete"] = complete
            self._dirty = True

    def update_from_result(self, horse_id: str, race_date: str) -> None:
        """結果取得時に直近出走日と戦績最新日を更新する。"""
        d = normalize_date(race_date)
        if not horse_id or not d:
            return
        entry = self._entry(horse_id)
        # history_latest_date は馬マスター側の実績なのでここでは更新しない。
        # 結果追記が済んだ側で update_from_cache を呼んで同期すること。
        # (両方更新すると追記取りこぼしを検知できなくなる)
        if d > entry.get("last_known_race_date", ""):
            entry["last_known_race_date"] = d
            self._dirty = True

    def update_from_fetch(self, horse_id: str, horse_data: Dict[str, Any]) -> None:
        """馬DB取得成功時に記録する。"""
        entry = self._entry(horse_id)
        entry["last_fetched_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
        self._dirty = True
        self.update_from_cache(horse_id, horse_data)

    def decide(
        self,
        horse_id: str,
        cached_horse: Optional[Dict[str, Any]],
        target_date: str = "",
        max_age_days: int = DEFAULT_MAX_CACHE_AGE_DAYS,
    ) -> Tuple[str, str]:
        """馬DB取得の要否を判定する。戻り値は (判定, 理由)。"""
        if not cached_horse:
            return "fetch", "キャッシュ無し (新規馬)"

        self.update_from_cache(horse_id, cached_horse)
        entry = self._entry(horse_id)

        hist_latest = entry.get("history_latest_date", "")
        known_latest = entry.get("last_known_race_date", "")
        if known_latest and hist_latest and hist_latest < known_latest:
            return "fetch", f"戦績取りこぼし (戦績最新 {hist_latest} < 直近出走 {known_latest})"
        if known_latest and not hist_latest:
            return "fetch", "戦績が空だが出走記録あり"

        # 安全弁: 照合一致でも古すぎるキャッシュは再取得
        ref = parse_updated_at(target_date) or date.today()
        updated = parse_updated_at(cached_horse.get("updated_at"))
        if updated is not None and (ref - updated).days >= max_age_days:
            return "fetch", f"キャッシュが{max_age_days}日以上古い"

        if not entry.get("prof_complete"):
            return "defer", "プロフィール欠損 (血統補完は後回し)"

        return "skip", "戦績最新・プロフィール完全"


def build_index_from_data(base_dir: str = "data", is_test: bool = False) -> HorseIndex:
    """既存の data/horses と data/results からインデックスを初期構築する。"""
    root = Path("data_test") if is_test else Path(base_dir)
    index = HorseIndex(base_dir=base_dir, is_test=is_test)

    horses_dir = root / "horses"
    if horses_dir.exists():
        for path in horses_dir.glob("*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            horse_id = str(data.get("horse_id") or path.stem)
            index.update_from_cache(horse_id, data)

    results_dir = root / "results"
    if results_dir.exists():
        for path in results_dir.rglob("*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            for horse_id, race_date in _iter_result_horses(data):
                index.update_from_result(horse_id, race_date)

    index.save()
    logger.info(f"馬インデックス構築完了: {len(index.horses)}頭 ({index.path})")
    return index


def _iter_result_horses(node: Any, inherited_date: str = ""):
    """結果JSONを再帰走査し (horse_id, race_date) を列挙する。"""
    if isinstance(node, dict):
        race_date = normalize_date(
            node.get("target_date") or node.get("date") or inherited_date
        )
        horse_id = str(node.get("horse_id") or "").strip()
        if horse_id and race_date:
            yield horse_id, race_date
        for value in node.values():
            yield from _iter_result_horses(value, race_date)
    elif isinstance(node, list):
        # 結果JSONは [レース情報, 払戻, 馬結果...] 形式のため、
        # 先頭要素の日付を後続要素へ引き継ぐ
        list_date = inherited_date
        for item in node:
            if isinstance(item, dict):
                d = normalize_date(item.get("target_date") or item.get("date"))
                if d:
                    list_date = d
            yield from _iter_result_horses(item, list_date)
