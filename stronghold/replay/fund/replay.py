"""本局离线复算。输入为决策.json，脚本从牌库、地图和波次表重新生成整局，不读实机。"""
from collections import Counter,defaultdict
from copy import deepcopy
import sys, json, math, random
from stronghold.paths import AMIYA_MODEL
from stronghold.replay.storage import ReplayFiles
from stronghold.core.board import Board, RULES, OPS, shop, planner as pl, DIRECTIONS, role, reach
from stronghold.strategy.operator_traits import member_bonds, BONDS, ACQUIRE, CAST, END, DEPLOY, LINK
from stronghold.strategy.ratings import activated,counts
from stronghold.strategy.miracle import fee
from stronghold.combat.estimate import plan, fighter
from stronghold.combat.combat_rules import PARAMS, hurt
from stronghold.strategy.miracle_opening import START_HP
from stronghold.combat import bounty
from stronghold.replay.fund.battle import fight

seed=20261226
def rng(label): return random.Random(str(seed)+"/"+label)
files = ReplayFiles("N20_小贾斯汀_20261226", sort_keys=False)
read, save = files.read, files.save

def join(v):return "、".join(v) or "无"
def label(u):return u["name"]+("★" if u["elite"] else "")+"#"+str(u["uid"])
def pt(u):return "".join(map(str,u["pos"])) if u["pos"] else "-"
def scale(u):return 1+int(u['elite'])
def names(units):return [label(u) for u in units]
def field():return [u for u in army if u['pos']]
def bench():return [u for u in army if not u['pos']]
def one(k):
    us=[u for u in army if k in (str(u['uid']),label(u),u['name'])]
    assert len(us)==1,(k,names(us))
    return us[0]
def active():
    return {b:v for b,v in activated(counts(army)).items() if b not in bans}
def front(u,behind=False):
    dx,dy=DIRECTIONS[u['facing']]
    x,y=u["pos"]; t=-1 if behind else 1
    return next((a for a in field() if tuple(a["pos"])==(x+t*dx,y+t*dy)),None)
old=json.loads(AMIYA_MODEL.read_bytes())
# 只复用配置中的地图权重、基础收入和可抽取事件，不读旧局阵容和决策。
config=old["inputs"]
stage=rng('map').choices(*zip(*old['maps']))[0]
board=Board(stage)
core=[b for b,v in BONDS.items() if v["type"]=="核心"]
rng('core').shuffle(core)
bans=core[5:]+rng('bans').sample(config['aux'],5)
m='mode_single_20'
protocol='小贾斯汀'
custom={'阿斯卡纶':5,'早露':5,'维什戴尔':6,'提丰':6}
types=rng('types').sample([k for k in pl.TYPES if k!='SPECIAL'],2)
boss={}
for r in (14,15):
    opts=[(k,v["weight"]) for k,v in pl.BOSS.items() if v["round"]==r]
    boss[r]=rng('boss'+str(r)).choices(*zip(*opts))[0]
planner=pl.Planner('个人20',types=[pl.TYPES[t] for t in types],boss=boss[14],hidden=boss[15])

def wave(r):
    wr=rng('waves')
    seq=[types[0]]*4+[types[1]]*4+['SPECIAL']*7
    wr.shuffle(seq)
    for i,typ in enumerate(seq[:r],1):
        options=[g for g in pl.DB['groups'] if g[0]==typ and g[1]==1+(i>pl.RULE['firstHalfEnd']) and g[2]>0]
        g=wr.choices(options,[a[2] for a in options])[0]
    w=next(planner.waves(r))[0]
    return w,pl.TYPES[typ],list(pl.instantiate(w,g))
def events():
    er=rng("events")
    ev={}
    for r in config['spRounds']:
        typ='悬赏' if r==3 else er.choice(['悬赏','高难悬赏','装备补给','战术决策'])
        if '悬赏' in typ:
            valid=[k for k,v in pl.DB['rewardActions'].items() if v[3]==(2 if r==3 else 1)
                   and v[-1]=='add_enemy_kill_gain_coin' and (config['effects'][k].startswith('悬赏·') if typ=='悬赏' else '·悬赏' in config['effects'][k])]
            choices=er.sample(valid,3 if typ=='悬赏' else 2)
            if typ!='悬赏':
                choices.append('虫');er.shuffle(choices)
        elif typ=='装备补给':
            valid=[n for n,v in shop.GEAR.items() if v['basePrice'] and shop.gear_capacity(n)]
            choices=er.choices(valid,[shop.GEAR[n]['tier']**2 for n in valid],k=3)
        else:
            choices=er.sample(['随机核心干员','两件一阶装备','下一名干员免费','下一件装备免费','本回合额外资金'],3)
        ev[r]=(typ,choices)
    return ev
special=events()
def pool():
    own=Counter()
    for u in army:own[u['name']]+=u['copies']
    return shop.Shop("个人20",level,own=own,banned_bonds=bans,custom=custom,gear_held=dict(held))
def price(n):
    return shop.GEAR[n]['basePrice'] if n in shop.GEAR else fee(n,cards[n].price,layers["远见"])
def log(a,d=0,**kw):
    global money
    money+=d
    assert money>=0,(r,a,d,money)
    logs.append(dict(action=a,delta=d,balance=money,**kw))
def gain(src,delta,phase="休整末",force=False):
    global bonus
    act=active()
    add={k:int(v) for k,v in delta.items() if v and k not in bans and BONDS[k]["canStack"] and (force or k in act)}
    if not add:return
    before=layers["远见"]//10
    layers.update(add)
    sources.append(dict(phase=phase,source=src,add=add))
    diff=2*(layers["远见"]//10-before)
    if diff and "远见" in act:
        if phase in ("休整初","获得","刷新"):log("远见跨十层",diff)
        else:bonus+=diff
def own_gain(u,amount,phase="休整末",bonds=None,src=None,force=False):
    gain(src or label(u),{b:amount for b in (member_bonds(u) if bonds is None else bonds)},phase,force)
def links(u,amount,phase,back=False):
    v=front(u,back)
    own_gain(u,amount,phase)
    if v:own_gain(v,amount,phase,src=label(u)+"→"+label(v))
def draw(paid=False):
    global offers,lock,rolls
    p=pool()
    if paid:rolls+=1
    keep=not paid and lock
    if keep:
        old=Counter(x for x in offers[:-1] if x)
        qty={n:c.remaining-old[n] for n,c in p.cards.items() if c.tier<=level and c.remaining>old[n]}
        fill=iter(tr.sample(list(qty),counts=list(qty.values()),k=sr[level-1]["charChessCount"]-sum(old.values())))
        offers=[n or next(fill) for n in offers[:-1]+[None]*(sr[level-1]["charChessCount"]-len(offers)+1)]+[offers[-1] or tr.sample(list(p.gear),counts=list(p.gear.values()),k=1)[0]]
    else:
        v=p.draw(tr);offers=v["cards"]+v["equipment"]
    lock=False
    assert all(c<=p.cards[n].remaining and p.cards[n].tier<=level for n,c in Counter(offers[:-1]).items())
    log('D'+str(rolls) if paid else '解冻补牌' if keep else '首店',-int(paid),page=list(offers),costs=list(map(price,offers)),lv=level,
        stock={n:p.cards[n].remaining for n in offers[:-1]},own={n:k for n,k in p.own.items() if k})
    if paid and rolls==1:
        for u in army:
            if u["name"]=="复奏":own_gain(u,3*scale(u),"刷新",["莱塔尼亚","叙拉古"])
def getgear(n,paid=False):
    if paid:held[n]+=1
    inv.append(n)
    log("入包 "+n)
    assert len(inv)<=RULES["maxInventory"]
def add(n):
    global uid,bag
    uid+=1
    k=OPS[n].get('upgradeCopies',3)
    peers=sorted([u for u in army if u['name']==n and not u['elite']],key=lambda u:not u['pos'])
    elite=len(peers)==k-1
    pos=peers[0]['pos'] if elite else None
    u=dict(name=n,uid=uid,elite=elite,pos=pos,facing=peers[0]['facing'] if elite else '右',copies=k if elite else 1,equipment=[])
    if elite:
        for v in peers:
            inv.extend(v['equipment']);army.remove(v)
    army.append(u)
    log(("合成 "+join(names(peers))+" → " if elite else "入队 ")+label(u))
    assert len(bench())<=RULES['maxDeck']
    for _ in range(1+int("投资人" in active())*(1+int(layers["投资人"]>=100))):
        if n in ACQUIRE:
            a=ACQUIRE[n]
            a=a if isinstance(a,dict) else {b:a for b in member_bonds(u)}
            gain(label(u),{k:v*scale(u) for k,v in a.items()},"获得",True)
        if n in ("承曦格雷伊","车尔尼","卡涅利安"):
            for j in range(scale(u)):
                getgear(ar.choice(["灵巧涡轮手套","精准狙击镜","随身身份牌"]) if n=="承曦格雷伊" else "莱塔尼亚小鼓" if n=="车尔尼" else "迅捷作战粮")
    if elite:
        p=pool();mask=Counter(offers[:-1]);tier=min(6,level+1)
        qty={n:c.remaining-mask[n] for n,c in p.cards.items() if c.tier==tier and c.remaining>mask[n]}
        bag=ar.sample(list(qty),counts=list(qty.values()),k=3)
        log('晋升三选一 '+join(bag),choices=list(bag))
def action(x):
    global level,upgrade,lock,bonus,regular,bag,free,limit
    if bag:
        assert x.startswith('!') and x[1:] in bag,(bag,x)
        bag=[];log("奖励选 "+x[1:]);add(x[1:])
    elif x=='D':draw(True)
    elif x=='U':
        level+=1;log("升至"+str(level)+"本",-upgrade);upgrade=sr[level-1]["initialUpgradePrice"]
    elif x=='F':lock=True;log('冻结')
    elif x.startswith('-'):
        u=one(x[1:]);army.remove(u);inv.extend(u['equipment'])
        if u['name']=='波登可':bonus+=1
        log("卖 "+label(u),OPS[u['name']].get("sellBase",1))
    elif x.startswith('@'):
        n,_,k=x[1:].partition('>')
        inv.remove(n)
        if n=='见钱眼开玩偶':bonus+=2
        elif n=='精打细算玩偶':regular+=1
        elif n=='人事部文档':limit=9
        elif n=='盟约之币':log("兑换盟约之币",1);return
        elif n=='驮兽储蓄罐':log("打开储蓄罐",ar.randint(1,6));return
        elif n=='随身身份牌':own_gain(one(k),3,"获得",src=n+"→"+label(one(k)),force=True)
        else:
            u=one(k);assert len(u["equipment"])<2
            u["equipment"].append(n)
        log('使用 '+n+("→"+label(one(k)) if k else ""))
    elif x.startswith(':'):
        u=one(x[1:-2]); xy=list(map(int,x[-2:]))
        assert board.legal(u,tuple(xy)) and not any(v['pos']==xy for v in field())
        u.update(pos=xy);log("临时部署 "+label(u)+"@"+x[-2:]);assert len(field())<=limit
    else:
        i=offers.index(x);offers[i]=None
        waived=free==("干员" if x in OPS else "装备")
        log('买 '+x,0 if waived else -price(x),slot=i+1)
        if waived:free=None
        if x in OPS:add(x)
        else:getgear(x,True)

def start(i,pick=None):
    global r,upgrade,logs,sources,bonus,free,rolls,upfront,fundAt,kind,groups,waveid,choice,pre
    r=i;logs=[];sources=[];rolls=0;free=None;choice=None
    pre=dict(layers);upfront=life
    if r>1 and upgrade is not None:upgrade=max(0,upgrade-1)
    waveid,kind,actions=wave(r)
    if r in special:
        typ,candidates=special[r]
        options=[]
        for key in candidates:
            if key=="虫":
                options.append(dict(name="源石虫·特训",risk=0,gold=0));continue
            v=pl.DB['rewardActions'][key]
            risk=bounty.rank(planner,[key],r)["choices"][0]["risk"]
            options.append(dict(name=pl.ENEMY[v[0]]['name'],risk=risk,gold=v[2],rounds=v[3]))
        if pick is None:print("候选",options);pick=min(range(1,4),key=lambda i:options[i-1]['risk'])
        key=candidates[pick-1]
        choice=dict(event=typ,options=options,pick=pick)
        log("悬赏选 "+options[pick-1]["name"])
        if key!='虫':
            v=pl.DB['rewardActions'][key]
            for j in range(r,r+v[3]):extra[j]=v[:3]
        else:extra[r]=['enemy_1007_slime',1,0]
    if r in extra:
        k,n,pay=extra[r];actions.append((k,n,12,3 if n>1 else 0,-1,0,8,'赏'))
    groups=[]
    for k,n,t,dt,path,y,x,src in actions:
        panel=planner.stats(k,r,waveid)
        gate="中" if panel['boss'] or k.startswith(('enemy_9018','enemy_9019','enemy_9020')) else "上" if y==(4 if r>=14 else 3) else "下"
        groups.append(dict(id=k,name=panel['name'],count=n,first=t,spacing=dt,route=path,raw=[x,y],gate='中央' if gate=='中' else gate,source=src,
                           hp=panel['hp'],atk=panel['atk'],defense=panel['def'],res=panel['res']))
    log("基础收入",config['economy']['income'][r])
    if regular:log("固定额外收入",regular)
    if bonus:log("上回合奖励",bonus);bonus=0
    if r==fundAt:
        v=fr.randint(1,6);fundAt+=v
        log("私募基金",v,nextReady=fundAt)
    for u in army:
        if "博士投影" in u["equipment"]:
            u["equipment"].remove("博士投影");u["elite"]=True;log("博士投影晋升 "+label(u))
    for u in field():
        n=u['name']
        if n in ["空弦","青枳"]:links(u,3*scale(u),"休整初",n=="青枳")
        if n=='寒檀':own_gain(u,3*scale(u),"休整初")
    draw()
def arrange(spec):
    places=set();prior={u['uid']:(pt(u),u['facing']) for u in army}
    for u in army:u["pos"]=None
    for item in spec.split():
        key,xy=item.split("/")
        u=one(key); p=tuple(map(int,xy[:2]));face=xy[2:] or '右'
        assert face in DIRECTIONS and not u['pos'] and p not in places and board.legal(u,p),(u,p)
        places.add(p);u.update(pos=list(p),facing=face)
    assert len(field())<=limit and len(bench())<=RULES['maxDeck']
    changes=[]
    for u in army:
        bef,face=prior[u["uid"]]
        if (bef,face)!=(pt(u),u["facing"]):
            changes.append(label(u)+" "+bef+"→"+(pt(u)+u["facing"] if u["pos"] else "备"))
    if changes:log("布阵 "+join(changes))
def settle():
    act=active()
    if "助力" in act:gain("助力盟约",dict.fromkeys(act,4 if act["助力"]>=3 else 2))
    for u in army:
        n=u["name"];f=scale(u)
        if n=="镜匠" and (u["pos"] or u['elite']):
            gain(label(u),{b:1 for b in act if b not in core})
        if not u['pos']:continue
        if n in END:own_gain(u,END[n]*f)
        if n in ('渡桥','旅骨','帕拉斯'):links(u,LINK[n]*f,"休整末")
        if n=="罗比菈塔":own_gain(u,2*f*sum(v['pos'][1]==u['pos'][1] for v in field()))
        if n=="淬羽赫默":
            gain(label(u)+"·整备区",Counter(b for v in bench() for b in member_bonds(v) for _ in range(f)))
    for u in army:
        if u['name'] in ('星源','夏栎'):
            possible=[b for b in act if BONDS[b]["canStack"]]
            if possible:
                top=max(sorted(possible),key=lambda b:layers[b])
                own_gain(u,scale(u)*(2 if u['name']=='星源' else 1),bonds=[top])
    for u in field():
        n=u['name']
        if n in DEPLOY:own_gain(u,DEPLOY[n][0]*scale(u),"部署",["卡西米尔"] if n=="野鬃" else None)
def context():
    s=dict(mode="个人20",round=r,life=life,map=stage,level=level,coins=money,protocol=protocol,
           layers=dict(layers),active=active(),roster=deepcopy(army),custom=custom,bans=bans,maxBoard=limit,
           wave=waveid,groups=groups,kind=kind,boss=boss[14],hidden=boss[15],types=[pl.TYPES[t] for t in types])
    if r>=14:s.update(bossCenter=[7,2],bossSize=[3,3])
    return s
def finish(instruction):
    global life,bonus,money
    assert not bag
    arrange(instruction["board"])
    remaining=money
    settle()
    s=context()
    result,_=plan(s)
    sim=fight(s,board,planner,groups,config["combatTimeLimit"][str(r)])
    bonus+=sim["rewarded"]*extra.get(r,("",0,0))[2]
    paid=sim["rewarded"]*extra.get(r,("",0,0))[2]
    life=max(0,life-sim["loss"])
    seen=set()
    for u in field():
        n=u["name"];f=scale(u);a=sim["individual"][str(u['uid'])]
        if n in CAST:
            k,cap=CAST[n]
            own_gain(u,k*f*min(a["casts"],cap),"战斗",src=label(u)+"·开技能")
        if n=="华法琳":
            v=front(u)
            if v and (v["uid"],f) not in seen:
                seen.add((v["uid"],f))
                count=sim["individual"][str(v["uid"])]["casts"]
                own_gain(v,f*min(count,7),"战斗",src=label(u)+"→"+label(v))
        if n=="黑键":own_gain(u,min(14,a["near"])*f,"战斗")
    for u in field():
        n=u["name"];f=scale(u);a=sim["individual"][str(u["uid"])]
        if life>0 and n in ("流明","夜莺") and a["alive"]:
            own_gain(u,sum(v["alive"] for v in sim["individual"].values())*f,"战后")
    delta=dict(Counter(layers)-Counter(pre))
    eff=sum(layers[k] for k in active())
    log("未用资金清零",-money)
    out=dict(round=r,kind=kind,wave=waveid,groups=groups,stats=planner.growth()[r-1],event=choice,
             level=level,price=upgrade,maxBoard=limit,rolls=rolls,moneyIn=sum(v["delta"] for v in logs if v["delta"]>0),
             unused=remaining,reward=paid,pending=bonus,hpIn=upfront,hpOut=life,logs=logs,roster=deepcopy(army),
             inventory=list(inv),active=active(),before=pre,start=s['layers'],gains=sources,delta=delta,total=dict(layers),effective=eff,
             verdict=result["verdict"],flags=result["flags"],battle=sim,note=instruction['note'])
    if r==14:out['qualify']=life>1 and eff>350 and sim["bossWin"]
    assert sum(x['delta'] for x in logs)==0
    actual=Counter()
    for v in sources:actual.update(v['add'])
    assert actual==Counter(delta)
    return out
def init():
    global level,upgrade,money,life,army,layers,extra,uid,fr,tr,ar,lock,bag,held,inv,regular,bonus,fundAt,limit,sr,cards,offers
    level=1;money=uid=regular=bonus=0;life=START_HP[protocol];fundAt=1;limit=RULES['maxBoard']
    army=[];layers=Counter();extra={};held=Counter();bag=[];inv=[];offers=[];lock=False
    fr,tr,ar=(rng(k) for k in ("fund","shop","rewards"))
    sr=RULES["shop"][m];upgrade=sr[0]["initialUpgradePrice"]
    cards=pool().cards
def replay(inputs,preview=False):
    init(); rows=[]
    for i,instruction in enumerate(inputs,1):
        assert i<=15 and life>0 and (i!=15 or rows[-1]['qualify'])
        start(i,instruction.get('pick'))
        for x in instruction['act'].split():action(x)
        if preview and i==len(inputs) and not instruction.get("board"):
            print("R",r,kind,"HP",life,"钱",money,"本",level,"升",upgrade,"D",rolls,"库存",inv,"晋升",bag)
            print(join(dict.fromkeys(v['gate']+v["name"]+"×"+str(v['count']) for v in groups)))
            print(" ".join((n+str(price(n)) if n else "-") for n in offers))
            print(" ".join(label(u)+":"+pt(u) for u in army),active(),dict(layers));return
        row=finish(instruction)
        rows.append(row)
        if preview and i==len(inputs):
            print(i,life,row['verdict'],row['delta'],row['effective'],row['battle']['seconds'],row['battle']['leaks'],row['battle'].get("bossLeft"),"奖",row['pending'])
        if life==0 or (i==14 and not row['qualify']):break
    return rows

def validate(rows,steps):
    assert len(rows)==len(steps)
    last=START_HP[protocol]
    before=Counter()
    for row,dec in zip(rows,steps):
        b=row['battle']; budget=0
        assert row['hpIn']==last and last>0
        for logitem in row["logs"]:
            budget+=logitem['delta']
            assert budget==logitem["balance"] and budget>=0
        assert budget==0
        assert row["rolls"]==sum(x=="D" for x in dec["act"].split())
        assert b['total']==b['killed']+b['leaks']+b['cleared']+b['remaining']+b['timeout']==sum(x['count'] for x in row['groups'])
        assert b['loss']==min(last,10,b['leaks']+b['timeout'])
        assert row['hpOut']==last-b["loss"]
        assert not any(e['phase']=="战后" for e in row["gains"] if row["hpOut"]==0)
        last=row['hpOut']
        assert before==Counter(row['before'])
        before.update(row["delta"])
        assert before==Counter(row["total"])
        assert row['effective']==sum(before[k] for k in row['active'])
        assert not (set(row["active"])|set(before))&set(bans)
        assert row['effective']==dec['selectedLayers'] and row["battle"]["loss"]==dec['selectedLoss']
        assert len({tuple(u['pos']) for u in row['roster'] if u['pos']})==sum(bool(u["pos"]) for u in row['roster'])
        assert len([logitem for logitem in row["logs"] if 'page' in logitem])==row["rolls"]+1
        assert all(0<=len(u['equipment'])<=2 for u in row['roster'])
        assert not row['event'] or row['event']['pick']==dec.get("pick")
    assert last==0
def main():
    steps=read('决策.json')
    rows=replay(steps)
    validate(rows,steps)
    from stronghold.replay.fund.report import write_reports
    from stronghold.core.board import TILES
    doc=dict(seed=seed,mode="个人20",protocol=protocol,stage=stage,tiles=TILES[stage],paths=board.paths,
             coreBans=bans[:5],extraBans=bans[5:],custom=custom,training=[pl.TYPES[t] for t in types],
             startLife=START_HP[protocol],result="R11 生命耗尽",nBoards=sum(d["tested"] for d in steps),rounds=rows)
    for row,step in zip(rows,steps):
        row["positionTest"]={k:v for k,v in step.items() if k not in ("note","act","pick","rating")}
    save("本局数据.json",doc)
    write_reports(files.output,doc)
    print("完成复算，逐轮通过费用、卡池、层数、敌人数、站位与生命核对。")
    for z in rows:
        print("R%02d"%z["round"],"生命",z["hpOut"],"新增",z["delta"],"有效",z["effective"])
if __name__=='__main__':
    main()
