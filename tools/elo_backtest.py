import zipfile, csv, io, glob, math, collections
races=[]
for z in sorted(glob.glob('/home/hatch/workspace/user/files/20*_race.zip')):
    with zipfile.ZipFile(z) as zz:
        names=zz.namelist()
        rf=[n for n in names if n.endswith('_racelist.csv')][0]
        hf=[n for n in names if n.endswith('_horselist.csv')][0]
        rlist=list(csv.DictReader(io.TextIOWrapper(zz.open(rf),encoding='utf-8-sig')))
        hlist=list(csv.DictReader(io.TextIOWrapper(zz.open(hf),encoding='utf-8-sig')))
    horses=collections.defaultdict(list)
    for h in hlist:
        if h['競馬場']=='帯広ば': continue
        horses[(h['競馬場'],h['競走年月日'],h['レース番号'])].append(h)
    for r in rlist:
        if r['競馬場']=='帯広ば': continue
        hs=horses.get((r['競馬場'],r['競走年月日'],r['レース番号']),[])
        entries=[]
        for h in hs:
            if h['着順'].strip().isdigit():
                entries.append((h['馬名'].strip()+'|'+h['生年月日'].strip(), int(h['着順']),
                                int(h['人気']) if h['人気'].strip().isdigit() else 99))
        if len(entries)>=5:
            races.append((r['競走年月日'],r['競馬場'],int(r['レース番号']),r['競走種類名称'].strip(),entries))
races.sort()
print('races',len(races),races[0][0],races[-1][0])

def run(K, eval_from='20250101'):
    rating={}
    stats=collections.Counter(); graded=collections.Counter()
    for date,venue,rnum,kind,entries in races:
        pre=[(rating.get(name,1500.0),name,rank,pop) for name,rank,pop in entries]
        if date>=eval_from:
            top=max(pre); fav=min(pre,key=lambda x:x[3])
            for st,pick in [(stats,top),(stats,fav)]:
                pass
            stats['n']+=1
            stats['elo_win']+= top[2]==1; stats['elo_place']+= top[2]<=3
            stats['fav_win']+= fav[2]==1; stats['fav_place']+= fav[2]<=3
            stats['agree']+= top[1]==fav[1]
            # rank correlation-ish: mean rank of elo top3
            top3=sorted(pre,reverse=True)[:3]
            stats['elo_top3_in3']+=sum(1 for x in top3 if x[2]<=3)
            if kind in ('重賞','準重賞'):
                graded['n']+=1; graded['elo_win']+=top[2]==1; graded['elo_place']+=top[2]<=3
                graded['fav_win']+=fav[2]==1; graded['fav_place']+=fav[2]<=3
        n=len(pre)
        deltas={}
        for i,(ri,name,rank,pop) in enumerate(pre):
            s=0.0
            for j,(rj,_,rankj,_) in enumerate(pre):
                if i==j: continue
                exp=1/(1+10**(-(ri-rj)/400))
                act=1.0 if rank<rankj else (0.5 if rank==rankj else 0.0)
                s+=act-exp
            deltas[name]=K*s/(n-1)
        for name,d in deltas.items():
            rating[name]=rating.get(name,1500.0)+d
    return stats,graded,rating

for K in [256,384,512]:
    s,g,_=run(K)
    n=s['n']
    print(f"K={K} eval2025-26 n={n} EloTop win{s['elo_win']/n:.1%} place{s['elo_place']/n:.1%} | Fav win{s['fav_win']/n:.1%} place{s['fav_place']/n:.1%} | agree{s['agree']/n:.1%} top3in3{s['elo_top3_in3']/n:.2f}")
    if g['n']:
        print(f"   graded n={g['n']} Elo win{g['elo_win']/g['n']:.1%} place{g['elo_place']/g['n']:.1%} Fav win{g['fav_win']/g['n']:.1%} place{g['fav_place']/g['n']:.1%}")
