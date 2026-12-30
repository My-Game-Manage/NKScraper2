#!/usr/bin/env python3
"""地方競馬情報サイト月次CSV(zip展開後) -> NKScraper2結果JSON変換。

使い方:
  python3 tools/convert_nar_csv.py <csvのあるフォルダ> --out data/results_nar
  python3 tools/convert_nar_csv.py <zipファイル> --out data/results_nar

- 帯広ば(ばんえい)は除外
- horse_id/jockey_id/stable_idは提供されていないため空。名前+生年月日+父名で同定する前提
- race_idは netkeiba形式に寄せた合成ID: YYYY + 会場コード2桁 + MMDD + RR
  (netkeibaの実race_idとは一致しない。source='nar_official' を付ける)
- 既存ファイルは上書きしない(--forceで上書き)
"""
import argparse, csv, json, os, re, sys, zipfile, tempfile
from collections import defaultdict

VENUE_CODE = {'門別':'30','盛岡':'35','水沢':'36','浦和':'42','船橋':'43','大井':'44',
              '川崎':'45','金沢':'46','笠松':'47','名古屋':'48','園田':'50','姫路':'51',
              '高知':'54','佐賀':'55'}
SKIP_VENUES = {'帯広ば'}

def read_csv(path):
    with open(path, encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))

def fmt_time(t):
    """1184 -> 1:58.4 / 584 -> 58.4"""
    t = (t or '').strip()
    if not t.isdigit():
        return ''
    v = int(t)
    sec10 = v % 1000  # 下3桁 = 秒*10
    minutes = v // 1000
    s = sec10 / 10
    return f"{minutes}:{s:04.1f}"

def passing_orders(race):
    """コーナー通過順文字列 -> {馬番: '3-4-5'}"""
    per_horse = defaultdict(list)
    for i in range(1, 9):
        s = (race.get(f'コーナー通過順{i}') or '').strip()
        if not s:
            continue
        nums = re.findall(r'\d+', s)
        for pos, num in enumerate(nums, 1):
            per_horse[num].append(str(pos))
    return {k: '-'.join(v) for k, v in per_horse.items()}

def payouts(pay):
    def g(*keys):
        return [(pay.get(k) or '').strip() for k in keys]
    out = {}
    def add(name, results, amounts, pops):
        results = [r for r in results if r]
        amounts = [a for a in amounts if a]
        pops = [p for p in pops if p]
        if results and amounts:
            out[name] = {'results': results, 'payouts': amounts, 'popularity': pops}
    add('単勝', g('単勝組番'), g('単勝払戻金（円）'), g('単勝人気'))
    add('複勝', g('複勝組番1','複勝組番2','複勝組番3'),
        g('複勝払戻金1（円）','複勝払戻金2（円）','複勝払戻金3（円）'),
        g('複勝人気1','複勝人気2','複勝人気3'))
    add('枠連', g('枠複組番1','枠複組番2'), g('枠複払戻金（円）'), g('枠複人気'))
    add('枠単', g('枠単組番1','枠単組番2'), g('枠単払戻金（円）'), g('枠単人気'))
    add('馬連', g('馬複組番1','馬複組番2'), g('馬複払戻金（円）'), g('馬複人気1'))
    add('馬単', g('馬単組番1','馬単組番2'), g('馬単払戻金（円）'), g('馬単人気1'))
    wide_r, wide_a, wide_p = [], [], []
    for i in (1,2,3):
        a, b = g(f'ワイド組番{i}馬番1', f'ワイド組番{i}馬番2')
        amt, = g(f'ワイド払戻金{i}（円）'); pop, = g(f'ワイド人気{i}')
        if a and b and amt:
            wide_r += [a, b]; wide_a.append(amt); wide_p.append(pop)
    if wide_a:
        out['ワイド'] = {'results': wide_r, 'payouts': wide_a, 'popularity': wide_p}
    add('3連複', g('３連複組番馬番1','３連複組番馬番2','３連複組番馬番3'),
        g('３連複払戻金（円）'), g('３連複人気'))
    add('3連単', g('３連単組番馬番1','３連単組番馬番2','３連単組番馬番3'),
        g('３連単払戻金（円）'), g('３連単人気'))
    return out

def convert(folder, out_dir, force=False):
    files = os.listdir(folder)
    race_f = next((f for f in files if f.endswith('_racelist.csv')), None)
    horse_f = next((f for f in files if f.endswith('_horselist.csv')), None)
    pay_f = next((f for f in files if f.endswith('_payback.csv')), None)
    if not (race_f and horse_f):
        sys.exit('racelist/horselist CSVが見つかりません')
    races = read_csv(os.path.join(folder, race_f))
    horses = read_csv(os.path.join(folder, horse_f))
    pays = read_csv(os.path.join(folder, pay_f)) if pay_f else []

    horses_by = defaultdict(list)
    for h in horses:
        horses_by[(h['競馬場'], h['競走年月日'], h['レース番号'])].append(h)
    pay_by = {(p['競馬場'], p['競走年月日'], p['レース番号']): p for p in pays}

    written = skipped = 0
    for r in races:
        venue = r['競馬場'].strip()
        if venue in SKIP_VENUES or venue not in VENUE_CODE:
            skipped += 1; continue
        date = r['競走年月日'].strip()          # YYYYMMDD
        rnum = int(r['レース番号'])
        race_id = f"{date[:4]}{VENUE_CODE[venue]}{date[4:]}{rnum:02d}"
        hs = horses_by.get((venue, date, r['レース番号']), [])
        if not hs:
            skipped += 1; continue
        po = passing_orders(r)
        results = []
        for h in sorted(hs, key=lambda x: int(x['馬番'] or 0)):
            sex = h['性'].strip()
            sex_mark = {'牡':'牡','牝':'牝','セン':'セ'}.get(sex, sex)
            results.append({
                'rank': h['着順'].strip(),
                'bracket_num': h['枠番'].strip(),
                'horse_num': h['馬番'].strip(),
                'horse_name': h['馬名'].strip(),
                'horse_age': f"{sex_mark}{h['齢'].strip()}",
                'weight_carried': re.sub(r'[^\d.]', '', h['負担重量']),
                'jockey': h['騎手名'].strip(),
                'jockey_id': '',
                'stable': h['調教師'].strip(),
                'stable_id': '',
                'time': fmt_time(h['タイム']),
                'margin': h['着差'].strip(),
                'popularity': h['人気'].strip(),
                'odds': '',
                'last3f': h['上がり3F'].strip(),
                'passing_order': po.get(h['馬番'].strip(), ''),
                'horse_weight': h['馬体重'].strip(),
                'weight_diff': h['馬体重増減'].strip(),
                'horse_id': '',
                'horse_url': '',
                # 公式CSV固有(血統・同定用)
                'birth_date': h['生年月日'].strip(),
                'sire': h['父馬名'].strip(),
                'dam': h['母馬名'].strip(),
                'damsire': h['母父馬名'].strip(),
                'jockey_affiliation': h['騎手所属'].strip(),
                'stable_affiliation': h['調教師所属'].strip(),
            })
        lap = [r[f'ハロンタイム{i}'].strip() for i in range(1, 16)]
        doc = {
            'race_id': race_id,
            'race_track': venue,
            'race_num': f"{rnum:02d}",
            'target_date': date,
            'race_name': r['レース名'].strip(),
            'race_grade': r['競走種類名称'].strip(),
            'race_type': 'ダ' if r['芝ダート区分'].strip() == 'ダート' else r['芝ダート区分'].strip(),
            'race_distance': f"{r['距離'].strip()}m",
            'weather': r['天候'].strip(),
            'condition': r['馬場'].strip(),
            'race_class': r['条件'].strip(),
            'turn': r['回り'].strip(),
            'prize_1st': r['1着賞金(円)'].strip(),
            'lap_times': [x for x in lap if x],
            'source': 'nar_official',
            'results': results,
            'payouts': payouts(pay_by.get((venue, date, r['レース番号']), {})),
        }
        out_path = os.path.join(out_dir, date[:4], date[4:6],
                                f"{race_id}-result-{venue}{rnum:02d}R.json")
        if os.path.exists(out_path) and not force:
            skipped += 1; continue
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        with open(out_path, 'w', encoding='utf-8') as f:
            json.dump(doc, f, ensure_ascii=False, indent=1)
        written += 1
    print(f"written={written} skipped={skipped}")

if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('src', help='zipファイルまたはCSVフォルダ')
    ap.add_argument('--out', default='data/results_nar')
    ap.add_argument('--force', action='store_true')
    a = ap.parse_args()
    if a.src.endswith('.zip'):
        with tempfile.TemporaryDirectory() as td:
            with zipfile.ZipFile(a.src) as z:
                z.extractall(td)
            convert(td, a.out, a.force)
    else:
        convert(a.src, a.out, a.force)
