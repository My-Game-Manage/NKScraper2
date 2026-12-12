import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.client.horse_index import HorseIndex, build_index_from_data, normalize_date, parse_updated_at


def make_horse(tmp_path, horse_id="2023100400", history_date="20261201",
               updated_at="2026-12-10T09:00:00+09:00", missing=None):
    return {
        "horse_id": horse_id,
        "horse_name": "テスト馬",
        "updated_at": updated_at,
        "missing_fields": missing or [],
        "horse_prof": {"sire": "父"},
        "horse_history": [{"日付": history_date, "着順": "1"}],
    }


def test_normalize_and_parse():
    assert normalize_date("2026-12-12") == "20261212"
    assert normalize_date("20261212") == "20261212"
    assert normalize_date("不明") == ""
    assert parse_updated_at("2026-12-12T13:00:00+09:00").isoformat() == "2026-12-12"
    assert parse_updated_at("20261212").isoformat() == "2026-12-12"


def test_decide_skip_when_up_to_date(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    idx = HorseIndex(base_dir="data")
    horse = make_horse(tmp_path)
    idx.update_from_result(horse["horse_id"], "20261201")
    decision, _ = idx.decide(horse["horse_id"], horse, target_date="20261212")
    assert decision == "skip"


def test_decide_fetch_when_history_stale(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    idx = HorseIndex(base_dir="data")
    horse = make_horse(tmp_path, history_date="20261120")
    idx.update_from_result(horse["horse_id"], "20261201")  # 結果追記取りこぼし
    decision, reason = idx.decide(horse["horse_id"], horse, target_date="20261212")
    assert decision == "fetch"
    assert "取りこぼし" in reason


def test_decide_defer_when_prof_missing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    idx = HorseIndex(base_dir="data")
    horse = make_horse(tmp_path, missing=["sire", "dam"])
    idx.update_from_result(horse["horse_id"], "20261201")
    decision, _ = idx.decide(horse["horse_id"], horse, target_date="20261212")
    assert decision == "defer"


def test_decide_fetch_when_cache_too_old(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    idx = HorseIndex(base_dir="data")
    horse = make_horse(tmp_path, updated_at="2026-11-01T09:00:00+09:00")
    idx.update_from_result(horse["horse_id"], "20261201")
    decision, _ = idx.decide(horse["horse_id"], horse, target_date="20261212")
    assert decision == "fetch"


def test_decide_fetch_when_no_cache(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    idx = HorseIndex(base_dir="data")
    decision, _ = idx.decide("9999999999", None, target_date="20261212")
    assert decision == "fetch"


def test_build_index_from_data(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    horses = tmp_path / "data" / "horses"
    results = tmp_path / "data" / "results" / "2026" / "12"
    horses.mkdir(parents=True)
    results.mkdir(parents=True)
    horse = make_horse(tmp_path)
    (horses / f"{horse['horse_id']}.json").write_text(
        json.dumps(horse, ensure_ascii=False), encoding="utf-8")
    result = [{"target_date": "20261205"}, {}, {"horse_id": horse["horse_id"], "rank": "2"}]
    (results / "r.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")

    idx = build_index_from_data(base_dir="data")
    entry = idx.horses[horse["horse_id"]]
    assert entry["history_latest_date"] == "20261201"  # 戦績最新は馬マスター由来
    assert entry["last_known_race_date"] == "20261205"
    assert entry["prof_complete"] is True
