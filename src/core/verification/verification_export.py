"""検証結果を実績ページ向け構造化JSONとして出力・蓄積する。

配置先: src/core/verification/verification_export.py
スキーマ v1。率はいずれも %（小数1桁）。取れない項目は null / 空で明示し推測で埋めない。
"""
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone, timedelta
from pathlib import Path

SCHEMA_VERSION = 1
CENTRAL = {"東京", "中山", "京都", "阪神", "中京", "新潟", "福島", "小倉", "札幌", "函館"}
MARKS = ["◎", "○", "▲", "☆", "△"]
JST = timezone(timedelta(hours=9))

def _pct(n, d):
    return round(n / d * 100, 1) if d else None

def _group(records):
    bet = sum(r["bet"] for r in records); ret = sum(r["return"] for r in records)
    hon = [m for r in records for m in r["marks"] if m["mark"] == "◎"]
    return {
        "races": len(records),
        "honmei_win_rate": _pct(sum(m["is_1st"] for m in hon), len(hon)),
        "honmei_place_rate": _pct(sum(m["is_top3"] for m in hon), len(hon)),
        "bet": bet, "return": ret, "roi": _pct(ret, bet),
        "hit_races": sum(1 for r in records if r["return"] > 0),
        "hit_rate": _pct(sum(1 for r in records if r["return"] > 0), len(records)),
    }

def build(period_type, date_from, date_to, records, missing_dates=None):
    """records: [{date, venue, logic_version, axis_rank, bet, return, marks:[{mark,is_1st,is_top3}], bet_types:{券種:{bet,return,hit}}}]"""
    mark_stats = {}
    for mark in MARKS:
        ms = [m for r in records for m in r["marks"] if m["mark"] == mark]
        mark_stats[mark] = {"count": len(ms), "win_rate": _pct(sum(m["is_1st"] for m in ms), len(ms)),
                            "place_rate": _pct(sum(m["is_top3"] for m in ms), len(ms))}
    bet_types = {}
    for r in records:
        for name, b in (r.get("bet_types") or {}).items():
            s = bet_types.setdefault(name, {"races": 0, "hits": 0, "bet": 0.0, "return": 0.0})
            if b.get("bet", 0) > 0:
                s["races"] += 1; s["bet"] += b["bet"]; s["return"] += b["return"]; s["hits"] += bool(b.get("hit"))
    for s in bet_types.values():
        s["roi"] = _pct(s["return"], s["bet"]); s["hit_rate"] = _pct(s["hits"], s["races"])
    def grouped(keyfn):
        g = defaultdict(list)
        for r in records: g[keyfn(r)].append(r)
        return {k: _group(v) for k, v in sorted(g.items())}
    versions = Counter(r.get("logic_version") or "unknown" for r in records)
    return {
        "schema_version": SCHEMA_VERSION,
        "period_type": period_type,  # daily / weekly / range
        "date_from": date_from, "date_to": date_to,
        "generated_at": datetime.now(JST).isoformat(timespec="seconds"),
        "conditions": {
            "bet_plan": "Aプラン（手軽・少額プラン）を買った前提。Aプランが無い旧形式は推奨買い目全て",
            "unit_yen": 100,
            "missing_dates": missing_dates or [],
        },
        "logic_versions": dict(versions),
        "overall": _group(records),
        "by_category": {"中央": _group([r for r in records if r["venue"] in CENTRAL]),
                        "地方": _group([r for r in records if r["venue"] not in CENTRAL])},
        "by_venue": grouped(lambda r: r["venue"]),
        "by_mark": mark_stats,
        "by_axis_rank": grouped(lambda r: r.get("axis_rank") or "不明"),
        "by_bet_type": bet_types,
    }

def record_from_verify(date, venue, verify_result, logic_version=None, axis_rank=None):
    bs = verify_result.get("bet_summary", {})
    return {
        "date": date, "venue": venue, "logic_version": logic_version, "axis_rank": axis_rank,
        "bet": sum(b["bet"] for b in bs.values()), "return": sum(b["return"] for b in bs.values()),
        "marks": [{"mark": m["mark"], "is_1st": bool(m["is_1st"]), "is_top3": bool(m["is_top3"])}
                  for m in verify_result.get("mark_verification", [])],
        "bet_types": bs,
    }

def write_and_index(out_dir, filename, data):
    out = Path(out_dir); out.mkdir(parents=True, exist_ok=True)
    path = out / filename
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    entries = []
    for f in sorted(out.glob("*.json")):
        if f.name == "index.json": continue
        try:
            d = json.load(open(f, encoding="utf-8"))
            entries.append({"file": f.name, "period_type": d.get("period_type"),
                            "date_from": d.get("date_from"), "date_to": d.get("date_to"),
                            "races": (d.get("overall") or {}).get("races"),
                            "generated_at": d.get("generated_at")})
        except Exception:
            entries.append({"file": f.name, "error": "unreadable"})
    (out / "index.json").write_text(json.dumps(
        {"schema_version": SCHEMA_VERSION, "updated_at": datetime.now(JST).isoformat(timespec="seconds"),
         "entries": entries}, ensure_ascii=False, indent=2), encoding="utf-8")
    return path
