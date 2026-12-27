"""只用本轮的商店操作、持牌和预览做布阵比较。没有访问后续商店或波次。"""
from collections import Counter
from copy import deepcopy
from stronghold.replay.agile import replay as g
from stronghold.core.board import is_healer,role,reach,blocker
from stronghold.strategy.operator_traits import member_bonds
from stronghold.strategy.lineup_value import agility_sources

def describe(layout):
    return ' '.join(f"{k}/{x}{y}{f if f!='右' else ''}" for k,(x,y,f) in layout.items())

def arrange_best(initial,reserves=()):
    seed={}
    for z in initial.split():
        k,pt=z.split("/")
        seed[g.one(k)['uid']]=(int(pt[0]),int(pt[1]),pt[2:] or "右")
    state=deepcopy((g.army,g.layers,g.sources,g.money,g.bonus,g.life,g.logs))
    def restore():
        g.army,g.layers,g.sources,g.money,g.bonus,g.life,g.logs=deepcopy(state)
    by={u["uid"]:u for u in g.army}
    seen=set()
    tests=[]
    blocks=[k for k in seed if blocker(by[k])]
    def try_layout(layout):
        key=tuple(layout.items())
        if key in seen:return
        seen.add(key)
        if blocks and not any(layout[k][:2] in g.board.lanes["下"] for k in blocks):return
        if len(blocks)>1 and any(q['gate']=='上' for q in g.groups) and not any(layout[k][:2] in g.board.lanes['上'] for k in blocks):return
        restore()
        rule=dict(board=describe(layout),note="")
        o=g.finish(rule,trial=True)
        b=o['battle']
        # 先保命，接近时优先提供有效层、留住阻挡和治疗，再减少移动量。
        val=sum(d*({'灵巧':1.8,'精准':1.5,'远见':1.35,'炎':1.5}.get(k,1)) for k,d in o['delta'].items() if k in o['active'])
        covers=[reach(u,tuple(u['pos'])) for u in g.field() if is_healer(u)]
        missing=sum(bool(covers) and not any(tuple(u['pos']) in a for a in covers) for u in g.field())
        for u in g.field():
            if u['name'] in ('空弦','青枳') and g.r!=15:
                v=g.front(u,u['name']=='青枳')
                if v:val+=sum(3*g.scale(u)*(1.5 if k in ("精准","远见") else 1) for k in member_bonds(v) if k in o['active'] and g.BONDS[k]['canStack'])
        down=sum(a["deaths"] for a in b["individual"].values())
        changes=sum(t!=seed[k] for k,t in layout.items())
        # 新能在场时，把攻速覆盖和主力生存纳入布阵比较。
        for u in g.field():
            if u["name"]=="新约能天使" and (not any(agility_sources(u["pos"],o["active"],o["start"],g.field()))):
                val-=50
        quality=(int(o.get("qualify",True)),int(b["bossWin"] is not False),o['hpOut'],-b['remaining'] if not o['hpOut'] else 0,
                 -(b.get("bossLeft") or 0),-b["seconds"] if g.r>=14 else 0,
                 round(val+o['reward']*5-down*2-1.5*missing-.3*changes,3),-b["seconds"])
        tests.append((quality,layout,b["loss"],o["effective"],b["killed"],b["seconds"]))
    try_layout(seed)
    for repeat in range(2):
        base=max(tests,key=lambda x:x[0])[1]
        if repeat and base==seed:break
        taken={v[:2]:k for k,v in base.items()}
        for k,(x,y,f) in base.items():
            for pt in sorted(g.board.grid):
                if not g.board.legal(by[k],pt) or pt[0]>6:continue
                if pt in taken and not g.board.legal(by[taken[pt]],(x,y)):continue
                if blocker(by[k]) and not any(pt in lane for lane in g.board.lanes.values()):continue
                if pt in taken and blocker(by[taken[pt]]) and not any((x,y) in lane for lane in g.board.lanes.values()):continue
                if pt not in taken and abs(x-pt[0])+abs(y-pt[1])>3:continue
                faces=[f]
                if pt==(x,y) and (is_healer(by[k]) or by[k]["name"] in ("空弦","渡桥","华法琳","青枳")):faces=list(g.DIRECTIONS)
                for face in faces:
                    v=base.copy()
                    if pt in taken:
                        other=taken[pt]
                        v[other]=(x,y,base[other][2])
                    v[k]=(*pt,face)
                    try_layout(v)
    restore()
    best=max(tests,key=lambda x:x[0])
    result=dict(board=describe(best[1]),initial=initial,tested=len(tests),originalLoss=tests[0][2],
                originalLayers=tests[0][3],selectedLoss=best[2],selectedLayers=best[3],rating=list(best[0]))
    if reserves:
        attempts=[result]+[arrange_best(layout) for layout in reserves]
        chosen=max(attempts,key=lambda x:x["rating"])
        result=dict(result,**{k:chosen[k] for k in ("board","selectedLoss","selectedLayers","rating")})
        result.update(tested=sum(a['tested'] for a in attempts),
                      candidateLosses=[a["selectedLoss"] for a in attempts])
    result["rating"]=list(result["rating"])
    return result

def solve(instructions):
    g.init()
    out=[]
    for i,z in enumerate(instructions,1):
        g.start(i,z.get("pick"))
        for x in z['act'].split():g.action(x)
        c=arrange_best(z.get('initial',z['board']),z.get("reserves",()))
        v=dict(z,**c)
        o=g.finish(v)
        assert o["battle"]["loss"]==c["selectedLoss"]
        out.append(v)
        print(i,o['hpOut'],c['originalLoss'],c['selectedLoss'],o['effective'],c['tested'],c['board'],o['moneyIn'],o["unused"],flush=True)
        if o['hpOut']==0 or not o.get("qualify",True):break
    return out
if __name__=="__main__":
    print("对比每轮初排与最终站位。输入中的商店动作保持不变。")
    calculated=solve(g.read('决策.json'))
    assert all(c[k]==o[k] for c,o in zip(calculated,g.read('决策.json')) for k in ("board","tested","selectedLoss","selectedLayers"))
    print("站位复核通过")
