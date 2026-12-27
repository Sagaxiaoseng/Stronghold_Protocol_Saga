"""0.25 秒步进的近似战斗。仅供本局决策复盘，不代表客户端实现。"""
from collections import Counter
from math import dist, floor
from stronghold.core.board import planner as pl, role
from stronghold.combat.estimate import fighter
from stronghold.combat.combat_rules import PARAMS, hurt
from stronghold.strategy.ratings import AREA
from stronghold.strategy.operator_traits import member_bonds
import json,random
from stronghold.paths import NOTES
AUX=json.loads(NOTES.read_bytes())["enemies"]

# h08_02_s 的原始巡逻节点（列、行），起点取波次原始坐标。
PATROL={
    "enemy_9017_achunt_2":[(7,1),(1,1)],
    "enemy_9018_actrpa":[(7,1),(7,4),(1,1)],
    "enemy_9019_actrpb":[(7,4),(1,1),(7,1)],
    "enemy_9020_actrpc":[(1,1),(7,1),(7,4)],
}
LINK_RATIO=1.0

def patrol(e,t):
    pts=PATROL[e["z"]["id"]]
    length=(t-e["at"])*e["z"]["speed"]
    start=e["spawn"]
    i=0
    while True:
        end=pts[i%len(pts)]
        step=dist(start,end)
        if length<=step:
            return tuple(round(a+(b-a)*length/step) for a,b in zip(start,end))
        length-=step;start=end;i+=1

def fight(s,board,p,groups,limit):
    r=s["round"];layers=s["layers"];active=s["active"]
    h,w=s.get("bossSize",(1,1))
    ex,ey=w//2,h//2
    team=[u for u in s["roster"] if u["pos"]]
    dt=.25
    fighters=[]
    net_at=15; roll=random.Random(79989099+r)
    for u in team:
        a=fighter(u,s,board,team)
        n=u['name'];i=int(u["elite"])
        info=role(u);sk=info.get("skill") or {}
        def stat(k):return (sk.get(k) or (0,0))[i] or 0
        if '卡西米尔' in active and '卡西米尔' in member_bonds(u):
            a['atk']+=a['baseAtk']*min(.2*len(team),.5+.01*layers.get('卡西米尔',0))
        branch=info['branch']
        cd=stat("cd") or stat("spCost")
        if active.get("绝技",0)>=5 and i:cd=int(cd*.7+.9999)
        a.update(gear=u['equipment'],erosion=0,buffHp=0,hurt=False,cd=cd,rec=sk.get("recovery"),dur=stat("duration"),
                 buffs=PARAMS.get(n,[{},{}])[i],sp=stat("initSp")+15*a['solo'],shots=0,
                 ammo=stat("ammo"),maxuses=sk.get("uses") or 999,end=0,next=0,damage=0,
                 heal=0,casts=0,hpMax=a["hp"],deaths=0,back=0,branch=branch,uid=str(u["uid"]),
                 bodyTime=0,shardTime=0,bodyDmg=0,shardDmg=0,near=0,kills=0,bursts=0,arts=a["arts"] or branch in ("凝滞师","削弱者","炼金师","护佑者"),
                 stun=0,skill=sk.get('name'),ready=0)
        if sk.get("recovery")=="被动":a["end"]=a["dur"] or 999
        if "坚守" in active:
            a["hp"]*=1.25+.012*layers.get("坚守",0);a["hpMax"]=a["hp"]
        if '助力' in active:a['defense']*=1.15+.012*layers.get("助力",0)
        if "协防干员" in active and "协防干员" in member_bonds(u):a["atk"]*=1.4 if i else 1.2
        fighters.append(a)
    enemies=[]
    for g in groups:
        e=p.stats(g['id'],r,s['wave'])
        shard=g['id'].startswith(('enemy_9018','enemy_9019','enemy_9020'))
        path=board.paths.get(g["gate"],board.paths["下"])
        traits=AUX.get(g["id"],{}).get("traits",[])
        hidden=any(t.startswith("隐匿") or t.startswith("隐形") for t in traits)
        e=dict(e,res=e["res"]+pl.ENEMY[g["id"]].get("talent",{}).get("refracting.magic_resistance",0))
        for i in range(g['count']):
            time=g['first']+g['spacing']*i
            enemies.append(dict(z=e,path=path,at=time,progress=0,pt=path[0],hp=e["hp"],hidden=hidden,hits=0,attacks=0,gate=g["gate"],spawn=tuple(g["raw"]),
                                shield=e["hp"]*.005,shieldDown=-1,shieldHits=0,state="待入场",reward=g['source']=="赏",
                                next=time+1,block=None,slow=0,shard=shard,ep=0,burst=-100,stack=0,root=0,seq=len(enemies)))
    boss=next((e for e in enemies if e['z']['boss']),None)
    bridge=direct=0
    def alive(a):return a["hp"]>0
    def defeat(e,a=None):
        if e['state']!='在场':return
        e.update(state="击倒",when=t)
        if a:a["kills"]+=1
        for b in fighters:
            if alive(b) and e["pt"] in b["box"]:b["near"]+=1
        if e is boss:
            for other in enemies:
                if other["state"] in ("在场","待入场") and (r==14 or other["shard"]):
                    other.update(state="退场",when=t)
    def damage(e,a,raw,kind="element",hits=1):
        nonlocal bridge,direct
        if e["state"]!="在场" or e.get("immune"):return
        if e is boss:
            if kind in ("physical","arts"):
                if r==14 and t<e.get("evadeEnd",0):raw*=.5
                if r==15 and any(o["shard"] and o["state"]=="在场" for o in enemies):raw*=.2
            direct+=min(e["hp"],raw);a["bodyDmg"]+=min(e["hp"],raw)
        if e["shard"] and kind in ("physical","arts") and t>=e["shieldDown"]:
            suffix=e["z"]["id"][-1]
            if suffix=="a":
                if kind=="physical":
                    raw*=.1
                    if alive(a):
                        take(a,e["z"]["atk"]*.2)
                        erode(a,e["z"]["atk"]*.05)
                else:
                    absorbed=min(raw,e["shield"]);e["shield"]-=absorbed;raw-=absorbed
                    if e["shield"]<=0:
                        e["shieldDown"]=t+25;e["shield"]=e["z"]["hp"]*.005
            elif suffix=="b":
                if t-e["burst"]<15:e["shieldDown"]=t+25
                else:raw*=.1
            else:
                e["shieldHits"]+=hits
                if e["shieldHits"]>=5:e["shieldDown"]=t+25;e["shieldHits"]=0
                raw=0
        amount=min(e["hp"],raw)
        a["damage"]+=amount;e["hp"]-=amount;e["hits"]+=1
        if "汲取者之喙" in a["gear"] and alive(a):recover(a,a,.05*amount)
        if e is boss and r==14 and int((e["hp"]+amount)*4/e["z"]["hp"]-.00001)>int(e["hp"]*4/e["z"]["hp"]-.00001):
            e["evadeEnd"]=t+15
        if e["shard"] and boss and boss["state"]=="在场":
            a["shardDmg"]+=amount
            shared=min(boss["hp"],amount*LINK_RATIO)
            boss["hp"]-=shared;bridge+=shared
            if boss["hp"]<=0:defeat(boss,a)
        if e["hp"]<=0:defeat(e,a)
    def take(a,amt,arts=False):
        if not alive(a):return
        defense=a['defense']*(1+(a['buffs'].get('def',0) if a['end']>t else 0))
        loss=.85*amt if arts else max(.05*amt,amt-defense)
        if "协防干员" in active:loss*=.8
        if active.get("聚合",0)>=3 and any(alive(h) and h['name'] in healing and a['pos'] in h['box'] for h in fighters):
            loss*=max(.05,.85-.0008*layers.get("聚合",0))
        if a['end']>t:loss*=1-a['buffs'].get('damage_resistance',0)
        a["hp"]-=loss;a["hurt"]=True
        if a['rec']=="受击" and a["end"]<=t:a["sp"]+=1
        if not alive(a):
            a["deaths"]+=1;a["back"]=t+70*(.7 if "助力" in active else 1);a["end"]=0;a["sp"]=0
    def erode(a,amt):
        if not alive(a):return
        a["erosion"]+=amt
        if a["erosion"]>=1000:
            a["erosion"]=0
            a["defense"]=max(0,a["defense"]-100)
            take(a,800)
    def recover(a,b,amt):
        actual=min(b["hpMax"]-b["hp"],amt)
        b["hp"]+=actual;a["heal"]+=actual
    healing={u['name'] for u in team if "聚合" in member_bonds(u) and "聚合" in active}
    def can_hit(a,e):
        if not alive(e) or e.get("immune"):return False
        if e["hidden"] and not e["block"]:
            if active.get("奥术",0)<3 or not any(b["extra_arts"] and alive(b) and e["pt"] in b["box"] for b in fighters):return False
        if e['z']['fly'] and not a['air']:return False
        if a["name"] in ("艾雅法拉","圣聆初雪") and a['end']>t:
            gap=dist(a["pos"],e["pt"])
            if e is boss:
                x,y=a["pos"];xx,yy=e["pt"]
                gap=dist((max(0,abs(x-xx)-ex),max(0,abs(y-yy)-ey)),(0,0))
            if gap<=3:return True
        if e is boss:
            return any(abs(x-e["pt"][0])<=ex and abs(y-e["pt"][1])<=ey for x,y in a["box"])
        return e["pt"] in a["box"] or e["block"] is a
    hpIn=s['life'];tick=0;esc=0
    while tick*dt<=(limit or 300):
        t=tick*dt;tick+=1
        for a in fighters:
            if a["buffHp"] and t>=a["end"]:
                a["hpMax"]-=a["buffHp"];a["buffHp"]=0;a["hp"]=min(a["hp"],a["hpMax"])
            if not alive(a) and t>=a["back"]:a["hp"]=a["hpMax"];a["hurt"]=False
        present=[a for a in fighters if alive(a) and a["stun"]<=t]
        if r==14 and boss and boss["state"]=="在场" and t>=net_at:
            # 茧的缠缚用固定失能窗口近似，未把召唤物算成需要额外击杀的小怪。
            for a in sorted(present,key=lambda a:-a["hp"])[:2]:a["stun"]=t+5
            net_at+=25
        live=[]
        for e in enemies:
            if e['state']=="待入场" and e["at"]<=t:e["state"]="在场"
            if e["state"]=="在场":live.append(e)
        if not live and not any(e["state"]=="待入场" for e in enemies):break
        if esc+(max(0,int(t-150)) if boss else 0)>=hpIn:break
        blocks=Counter()
        # 已被阻挡的敌人保留挡位，新入场的敌人不能将其挤掉。
        live.sort(key=lambda e:(not(e["block"] and alive(e["block"])),e["at"],e["seq"]))
        for e in live:
            z=e["z"]
            if e['shard'] or (e is boss and r==15):
                e["pt"]=patrol(e,t)
                if e["shard"]:
                    # 以初始冷却与再释放间隔近似追逐期，护盾和无敌分别计算。
                    e["immune"]=t>=20.25 and (t-20.25)%45<5
            elif e is boss and r==14:e["pt"]=tuple(s["bossCenter"])
            else:
                path=e["path"];need=max(1,z["block"])+int(e is boss and e['hp']<z['hp']/2)
                e["pt"]=path[int(e["progress"])]
                a=next((a for a in present if not z['fly'] and a["pos"]==e["pt"] and a["block"]+(a['buffs'].get('block_cnt',0) if a['end']>t else 0)>=blocks[a['uid']]+need),None)
                if a:
                    blocks[a['uid']]+=need
                    if e is boss and e['block'] is not a:
                        for b in present:
                            if dist(a['pos'],b['pos'])<=1.6:take(b,z['atk'])
                else:
                    speed=z["speed"]*(.4 if e["slow"]>t else 1)
                    if board.grid.get(e["pt"])=="m":speed*=.6
                    if e is boss and e["hp"]<z["hp"]/2:speed*=2
                    e["progress"]+=dt*speed
                    if e['progress']>=len(path)-1:
                        e.update(state="漏过",when=t);esc+=max(1,z['life']);continue
                e["block"]=a
            if not present or t<e["next"] or e["shard"]:continue
            target=e['block']
            if e is boss and r==14:
                for a in sorted(present,key=lambda a:-a["hp"])[:3]:take(a,z["atk"])
                e['next']=t+2.5;continue
            if e is boss and r==15:
                nearby=[a for a in present if alive(a) and dist(a["pos"],e["pt"])<=z["radius"]]
                if not nearby:continue
                target=max(nearby,key=lambda a:a["defense"])
            elif not target and pl.ENEMY[z["id"]].get("attack") in ("RANGED","BOTH"):
                target=next((a for a in reversed(present) if dist(a['pos'],e["pt"])<=max(1,z["radius"])),None)
            if target:
                take(target,z["atk"],"MAGIC" in z["damage"])
                e["attacks"]+=1
                if "hammer" in z["id"] and e["attacks"]%3==0:target["stun"]=t+5
                if e is boss and r==15:
                    erode(target,z["atk"]*.4)
                    e["stack"]=min(5,e["stack"]+1) if target["uid"]==e.get("priorTarget") else 1
                    e["priorTarget"]=target["uid"]
                    e["next"]=t+4.5/(.8*e["stack"])
                else:e["next"]=t+(pl.attack_interval(z) or (2 if e is boss else 3))
        for a in fighters:
            if not alive(a):continue
            if a["stun"]>t:continue
            if a["name"]=="烛煌" and a["shots"]:
                a["hp"]-=a["hpMax"]*.03*dt
                if a["hp"]<=0:
                    a["deaths"]+=1;a["back"]=t+70;a["shots"]=0;continue
            n=a["name"];f=a['buffs'];cd=a["cd"];br=a["branch"]
            if a.get("refund") and t>=a["end"] and not a["shots"]:
                a["refund"]=False
                if roll.random()<.20+.0035*layers.get("迅捷",0):a["sp"]+=a["quick"]
            if n in healing:
                for b in fighters:
                    if alive(b) and b['pos'] in a['box']:recover(a,b,a['atk']*(.16+.0012*layers.get("聚合",0))*dt)
            if a['end']<=t and not a["shots"] and a["rec"]=="自动":
                a["sp"]+=dt*(1+(.02*(layers.get("莱塔尼亚",0)//(1 if a["elite"] else 2)) if n=="艾雅法拉" else 0))
            targets=[e for e in live if e['state']=="在场" and can_hit(a,e)]
            targets.sort(key=lambda e:(e["block"] is not a,e is boss and r==15,
                                       e["shard"],-e["progress"],e["at"]))
            if boss and not a["med"] and (a["branch"]!="阵法术师" or a["end"]>t):
                if boss in targets:a["bodyTime"]+=dt
                if any(e["shard"] for e in targets):a["shardTime"]+=dt
            if n=="Mon3tr" and a["end"]>t:
                a["hp"]-=dt*80
                if a["hp"]<=0:
                    a["hp"]=1;a["end"]=t;continue
                targets=[e for e in targets if dist(e["pt"],a["pos"])<=1]
            elif a["med"]:
                targets=sorted((b for b in fighters if alive(b) and b['hp']<b['hpMax'] and b['pos'] in a['box']),key=lambda b:b['hp']/b['hpMax'])
            cast=bool(cd and a['sp']>=cd and a["casts"]<a["maxuses"] and not a["shots"] and a["end"]<=t and
                      (a["dur"] or (targets and t>=a['next'])))
            if cast:
                a["casts"]+=1;a["sp"]=0;a['end']=t+a["dur"];a['shots']=a["ammo"]
                if "迅捷" in active:
                    a["quick"]=12*int("迅捷" in member_bonds(next(u for u in team if str(u["uid"])==a["uid"])))+15*int(layers.get("迅捷",0)>=40)
                    a["refund"]=bool(a["quick"])
                if n=="圣聆初雪":
                    for e in live:
                        if can_hit(a,e):e["slow"]=max(e["slow"],t+10)
                if f.get("max_hp") and (0<f["max_hp"]<5 or n=="Mon3tr") and a["dur"]>0:
                    a['buffHp']=f['max_hp'] if n=='Mon3tr' else a['hpMax']*f['max_hp'];a['hpMax']+=a['buffHp'];a['hp']+=a['buffHp']
            if not targets or t<a["next"]:continue
            skill=cast or a["end"]>t or a["shots"]>0
            mods=f if skill else {}
            if br in ("吟游者","解放者","阵法术师") and not skill:continue
            asp=mods.get("attack_speed",0)
            if "灵巧涡轮手套" in a["gear"] and not a["hurt"]:asp+=min(40,t*2)

            a["next"]=t+max(.25,1/a["rate"]+mods.get("base_attack_time",0))/(1+asp/100)
            if not skill and a["rec"]=="攻击":a["sp"]+=1
            if a["shots"]:a["shots"]=max(0,a["shots"]-(5 if n=="新约能天使" else 1))
            power=a["atk"]+a["baseAtk"]*mods.get("atk",0)
            if n=="Mon3tr" and skill:
                if cast:continue
                for e in targets[:3]:damage(e,a,power)
                if targets:recover(a,a,power*.5)
                continue
            if a["med"]:
                if n=="风絮" and skill:
                    power+=a["baseAtk"]*(1.05 if a["elite"] else .8)
                    nearby=[b for b in targets[1:] if dist(b["pos"],targets[0]["pos"])<=1.5]
                    for b in nearby[:2]:recover(a,b,power*(.5 if a["elite"] else .4))
                for b in targets[:3 if br=='群愈师' else 1]:recover(a,b,power)
                continue
            hits=max(int(mods.get("hits",1)),2 if br=="剑豪" else 1)
            if n=="灰喉" and skill:hits=3
            if n=="新约能天使" and skill:hits=5
            mx=int(mods.get("attack@max_target",mods.get("max_target",1)))
            if br in AREA or br=="强攻手" or (n=="镜匠" and skill):mx=max(mx,2)
            overdrive=n=="维什戴尔" and skill and a["end"]-t<=a["dur"]/2
            if n=="维什戴尔" and skill:
                mx=4 if overdrive else 3
                if overdrive:targets=roll.choices(targets,k=mx)
            if n=="圣聆初雪" and skill:mx=len(targets)
            if n=="烛煌" and skill:
                targets=[e for e in targets if dist(e["pt"],targets[0]["pt"])<=1.5];mx=len(targets)
            for e in targets[:mx]:
                z=e["z"]
                kind='true' if mods.get("true") else 'arts' if a['arts'] or mods.get('arts') else 'physical'
                hit=power*mods.get("attack@atk_scale",mods.get("atk_scale",1) if not a["dur"] else 1)
                if overdrive:hit=power*(.7 if a["elite"] else .65)
                if n=="烛煌" and skill:hit=power
                if n=="圣聆初雪" and skill:hit=power*mods.get("attack@atk_scale_s3",1)
                if n=="余" and skill:kind="arts"
                if n=="空弦" and skill and e is not targets[0]:hit=power*(1.5 if a["elite"] else 1.35)
                if "卡西米尔竞技旗" in a["gear"]:hit*=1+.35*max(0,min(1,(30-t)/15))
                if "精准狙击镜" in a["gear"] and dist(a["pos"],e["pt"])>3:hit*=1.3
                weak=e["hits"] if "cbshld" in z["id"] else 0
                adjusted=dict(z,res=max(0,z["res"]-weak*2)*a["pierce"],**{"def":max(0,z["def"]-weak*50)*a["pierce"]})
                if "奥术法阵" in a["gear"]:e["silenced"]=t+5
                if e.get("silenced",0)>t:
                    adjusted["res"]=max(0,adjusted["res"]-pl.ENEMY[z["id"]].get("talent",{}).get("refracting.magic_resistance",0)*a["pierce"])
                if active.get("奥术",0)>=3:
                    adjusted["res"]=max(0,adjusted["res"]-min(e["hits"],30+.05*layers.get("奥术",0)))
                value=hurt(hit,kind,adjusted,mods.get("magic_resist_penetrate_fixed",0))*hits
                if a["extra_arts"]:value+=hurt(power*a["extra_arts"],"arts",adjusted)*hits
                if br=="投掷手":value+=hurt(hit*.5,kind,adjusted)
                if br=="凝滞师" or n=="承曦格雷伊":e["slow"]=t+.8
                if n=="承曦格雷伊" and skill:value+=hurt(hit,"arts",adjusted)*5
                if n=="镜匠" and skill and t>=e['burst']+15:
                    e["ep"]+=power*mods.get('attack@ep_damage_ratio',0)
                    if e["ep"]>=(2000 if e is boss else 1000):
                        e.update(ep=0,burst=t,source=a)
                        for v in present:
                            if dist(v["pos"],e["pt"])<=1.5:v["bursts"]+=1
                damage(e,a,value,kind,hits)
        for e in live:
            d=t-e["burst"]
            if 1<=d<=15 and d==int(d):damage(e,e["source"],160+130*d)
    pending=sum(e["state"] in ("待入场","在场") for e in enemies)
    timed=0
    if pending and t>=(limit or 300) and esc<hpIn:
        for e in enemies:
            if e["state"] in ("待入场","在场"):
                e.update(state="到时未击倒",when=t)
                timed+=1
        esc+=timed;pending=0
    loss=min(hpIn,(esc+max(0,int(t-150))) if boss else min(10,esc))
    return dict(seconds=t,limit=limit,loss=loss,escaped=esc-timed,overtime=max(0,int(t-150)) if boss else 0,timeout=timed,leaks=sum(e["state"]=="漏过" for e in enemies),killed=sum(e["state"]=="击倒" for e in enemies),
                cleared=sum(e["state"]=="退场" for e in enemies),total=len(enemies),remaining=pending,
                bossWin=(boss["state"]=="击倒") if boss else None,bossLeft=round(boss["hp"]) if boss else None,
                transferred=round(bridge),direct=round(direct),rewarded=sum(e["state"]=="击倒" and e["reward"] for e in enemies),
                bossShape=[w,h] if boss else None,bodyCenter=s.get("bossCenter"),
                linkRatio=LINK_RATIO if r==15 else None,
                individual={a['uid']:dict(name=a["name"],damage=round(a["damage"]),heal=round(a["heal"]),casts=a["casts"],near=a["near"],bursts=a["bursts"],
                    bodyTime=a["bodyTime"],shardTime=a["shardTime"],bodyDmg=round(a["bodyDmg"]),shardDmg=round(a["shardDmg"]),
                    kills=a["kills"],alive=alive(a),deaths=a["deaths"]) for a in fighters},
                enemies=[dict(name=e["z"]["name"],time=e["at"],gate=e["gate"],state=e["state"],end=e.get("when"),hpLeft=max(0,round(e["hp"]))) for e in enemies])

