"""騎手・厩舎のID⇔名前マスタ構築と、結果JSONへのID補完。

使い方:
  python tools/build_personnel_master.py --results data/results --shutuba data/shutuba --out data/personnel_id_master.json
  python tools/build_personnel_master.py --results data/results --apply --backup
既定はマスタ作成のみ。--apply で結果JSONの空IDを名前逆引きで補完する。
同名で複数IDがある場合は補完せず、候補としてマスタに残す。
"""
import argparse, collections, glob, json, os, shutil

def scan(dirs):
    jockeys, stables = collections.defaultdict(collections.Counter), collections.defaultdict(collections.Counter)
    files = []
    for d in dirs:
        files += glob.glob(os.path.join(d, "**", "*.json"), recursive=True)
    for f in files:
        try:
            data = json.load(open(f, encoding="utf-8"))
        except Exception:
            continue
        races = data if isinstance(data, list) else [data]
        for race in races:
            if not isinstance(race, dict):
                continue
            for key in ("results", "shutuba_horses", "horses"):
                for h in race.get(key, []) or []:
                    if h.get("jockey") and h.get("jockey_id"):
                        jockeys[str(h["jockey"]).strip()][str(h["jockey_id"]).strip()] += 1
                    if h.get("stable") and h.get("stable_id"):
                        stables[str(h["stable"]).strip()][str(h["stable_id"]).strip()] += 1
    return jockeys, stables

def to_master(counter_map):
    master = {}
    for name, ids in sorted(counter_map.items()):
        master[name] = [{"id": i, "count": c} for i, c in ids.most_common()]
    return master

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default="data/results")
    ap.add_argument("--shutuba", default="data/shutuba")
    ap.add_argument("--out", default="data/personnel_id_master.json")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--backup", action="store_true")
    args = ap.parse_args()

    jockeys, stables = scan([args.results, args.shutuba])
    master = {"jockeys": to_master(jockeys), "stables": to_master(stables)}
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(master, fh, ensure_ascii=False, indent=1)
    ambiguous_j = sum(1 for v in master["jockeys"].values() if len(v) > 1)
    ambiguous_s = sum(1 for v in master["stables"].values() if len(v) > 1)
    print(f"騎手 {len(master['jockeys'])}名 (同名複数ID {ambiguous_j}) / 厩舎 {len(master['stables'])}件 (同名複数ID {ambiguous_s})")
    print(f"マスタ: {args.out}")

    if not args.apply:
        print("結果JSONへの補完は --apply で実行")
        return
    def unique(m, name):
        cands = m.get(str(name).strip(), [])
        return cands[0]["id"] if len(cands) == 1 else None
    filled = skipped = 0
    for f in glob.glob(os.path.join(args.results, "**", "*.json"), recursive=True):
        try:
            data = json.load(open(f, encoding="utf-8"))
        except Exception:
            continue
        changed = False
        for h in data.get("results", []) or []:
            if not h.get("jockey_id"):
                uid = unique(master["jockeys"], h.get("jockey", ""))
                if uid:
                    h["jockey_id"] = uid; filled += 1; changed = True
                else:
                    skipped += 1
            if not h.get("stable_id"):
                uid = unique(master["stables"], h.get("stable", ""))
                if uid:
                    h["stable_id"] = uid; filled += 1; changed = True
                else:
                    skipped += 1
        if changed:
            if args.backup:
                shutil.copyfile(f, f + ".bak")
            with open(f, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=1)
    print(f"補完 {filled}件 / 候補なし・同名複数でスキップ {skipped}件")

if __name__ == "__main__":
    main()
