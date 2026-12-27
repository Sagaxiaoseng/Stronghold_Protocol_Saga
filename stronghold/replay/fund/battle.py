"""0.25 秒步进的近似战斗。仅供本局决策复盘，不代表客户端实现。"""
from collections import Counter
from math import dist, floor
from stronghold.core.board import planner as pl, role
from stronghold.combat.estimate import fighter
from stronghold.combat.combat_rules import PARAMS, hurt
from stronghold.strategy.ratings import AREA
from stronghold.strategy.operator_traits import member_bonds

def fight(s,board,p,groups,limit):
    r=s["round"];layers=s["layers"];active=s["active"]
    team=[u for u in s["roster"] if u["pos"]]
    dt=.25
    fighters=[]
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
        a.update(gear=u['equipment'],buffHp=0,hurt=False,cd=cd,rec=sk.get("recovery"),dur=stat("duration"),
                 buffs=PARAMS.get(n,[{},{}])[i],sp=stat("initSp")+15*a['solo'],shots=0,
                 ammo=stat("ammo"),maxuses=sk.get("uses") or 999,end=0,next=0,damage=0,
                 heal=0,casts=0,hpMax=a["hp"],deaths=0,back=0,branch=branch,uid=str(u["uid"]),
                 near=0,kills=0,arts=a["arts"] or branch in ("凝滞师","削弱者","炼金师","护佑者"),
                 stun=0,skill=sk.get('name'),ready=0)
        if sk.get("recovery")=="被动":a["end"]=a["dur"] or 999
        if '助力' in active:a['defense']*=1.15+.012*layers.get("助力",0)
        if "协防干员" in active and "协防干员" in member_bonds(u):a["atk"]*=1.4 if i else 1.2
        fighters.append(a)
    enemies=[]
    for g in groups:
        e=p.stats(g['id'],r,s['wave'])
        shard=g['id'].startswith(('enemy_9018','enemy_9019','enemy_9020'))
        path=board.paths.get(g["gate"],board.paths["下"])
        if e["boss"] and r==14:path=[(8,2),(7,2),(6,2),(5,2)]+board.paths["下"][3:]
        for i in range(g['count']):
            time=g['first']+g['spacing']*i
            enemies.append(dict(z=e,path=path,at=time,progress=0,pt=path[0],hp=e["hp"],gate=g["gate"],state="待入场",reward=g['source']=="赏",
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
    def damage(e,a,raw):
        nonlocal bridge,direct
        if e["state"]!="在场":return
        if e is boss:
            if r==14:raw*=.65 if e["block"] else .1
            direct+=min(e["hp"],raw)
        amount=min(e["hp"],raw)
        a["damage"]+=amount;e["hp"]-=amount
        if e["shard"] and boss and boss["state"]=="在场":
            shared=min(boss["hp"],amount*.75)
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
    def recover(a,b,amt):
        actual=min(b["hpMax"]-b["hp"],amt)
        b["hp"]+=actual;a["heal"]+=actual
    healing={u['name'] for u in team if "聚合" in member_bonds(u) and "聚合" in active}
    def can_hit(a,e):
        if not alive(e):return False
        if e['z']['fly'] and not a['air']:return False
        if a["name"]=="艾雅法拉" and a['end']>t and dist(a["pos"],e['pt'])<=3:return True
        if e is boss and r==14:
            return any(max(abs(x-e["pt"][0]),abs(y-e["pt"][1]))<=1 for x,y in a["box"])
        return e["pt"] in a["box"] or e["block"] is a
    hpIn=s['life'];tick=0;esc=0
    while tick*dt<=(limit or 300):
        t=tick*dt;tick+=1
        for a in fighters:
            if a["buffHp"] and t>=a["end"]:
                a["hpMax"]-=a["buffHp"];a["buffHp"]=0;a["hp"]=min(a["hp"],a["hpMax"])
            if not alive(a) and t>=a["back"]:a["hp"]=a["hpMax"];a["hurt"]=False
        present=[a for a in fighters if alive(a)]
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
            if e['shard']:
                off=e["seq"]%3
                e["pt"]=[(6,3),(6,2),(6,1)][off]
            elif e is boss and r==15:
                e["pt"]=(round(4+abs((t*.4+3)%6-3)),2 if t%20<10 else 3)
            else:
                path=e["path"];need=max(1,z["block"])+int(e is boss and e['hp']<z['hp']/2)
                e["pt"]=path[int(e["progress"])]
                a=next((a for a in present if not z['fly'] and a["pos"]==e["pt"] and a["block"]>=blocks[a['uid']]+need),None)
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
                for a in present:
                    if dist(a["pos"],e["pt"])<=1.6:take(a,z["atk"]*(1.5 if e["hp"]<z["hp"]/2 else 1))
                e['next']=t+2.5;continue
            if e is boss and r==15:target=max(present,key=lambda a:a['defense'])
            elif not target and pl.ENEMY[z["id"]].get("attack") in ("RANGED","BOTH"):
                target=next((a for a in reversed(present) if dist(a['pos'],e["pt"])<=max(1,z["radius"])),None)
            if target:
                take(target,z["atk"],"MAGIC" in z["damage"])
                e["next"]=t+(pl.attack_interval(z) or (2 if e is boss else 3))
        for a in fighters:
            if not alive(a):continue
            n=a["name"];f=a['buffs'];cd=a["cd"];br=a["branch"]
            if n in healing:
                for b in fighters:
                    if alive(b) and b['pos'] in a['box']:recover(a,b,a['atk']*(.16+.0012*layers.get("聚合",0))*dt)
            if a['end']<=t and not a["shots"] and a["rec"]=="自动":
                a["sp"]+=dt*(1+(.02*(layers.get("莱塔尼亚",0)//(1 if a["elite"] else 2)) if n=="艾雅法拉" else 0))
            targets=[e for e in live if e['state']=="在场" and can_hit(a,e)]
            targets.sort(key=lambda e:(e["block"] is not a,e['shard'],e is boss and r!=14,-e["progress"],e["at"]))
            if a["med"]:
                targets=sorted((b for b in fighters if alive(b) and b['hp']<b['hpMax'] and b['pos'] in a['box']),key=lambda b:b['hp']/b['hpMax'])
            cast=bool(cd and a['sp']>=cd and a["casts"]<a["maxuses"] and not a["shots"] and a["end"]<=t and
                      (a["dur"] or (targets and t>=a['next'])))
            if cast:
                a["casts"]+=1;a["sp"]=0;a['end']=t+a["dur"];a['shots']=a["ammo"]
                if f.get("max_hp") and 0<f["max_hp"]<5 and a["dur"]>0:
                    a['buffHp']=a['hpMax']*f['max_hp'];a['hpMax']+=a['buffHp'];a['hp']+=a['buffHp']
            if not targets or t<a["next"]:continue
            skill=cast or a["end"]>t or a["shots"]>0
            mods=f if skill else {}
            if br in ("吟游者","解放者","阵法术师") and not skill:continue
            asp=mods.get("attack_speed",0)
            if "灵巧涡轮手套" in a["gear"] and not a["hurt"]:asp+=min(40,t*2)
            if n=='新约能天使' and skill:asp+=100
            a["next"]=t+max(.25,1/a["rate"]+mods.get("base_attack_time",0))/(1+asp/100)
            if not skill and a["rec"]=="攻击":a["sp"]+=1
            if a["shots"]:a["shots"]-=1
            power=a["atk"]+a["baseAtk"]*mods.get("atk",0)
            if a["med"]:
                for b in targets[:3 if br=='群愈师' else 1]:recover(a,b,power)
                continue
            hits=max(int(mods.get("hits",1)),2 if br=="剑豪" else 1)
            if n=="灰喉" and skill:hits=3
            mx=int(mods.get("attack@max_target",mods.get("max_target",1)))
            if br in AREA or br=="强攻手" or (n=="镜匠" and skill):mx=max(mx,2)
            for e in targets[:mx]:
                z=e["z"]
                kind='true' if mods.get("true") else 'arts' if a['arts'] or mods.get('arts') else 'physical'
                hit=power*mods.get("attack@atk_scale",mods.get("atk_scale",1) if not a["dur"] else 1)
                if "精准狙击镜" in a["gear"] and dist(a["pos"],e["pt"])>3:hit*=1.3
                adjusted=dict(z,res=z['res']*a['pierce'],**{'def':z['def']*a['pierce']})
                value=hurt(hit,kind,adjusted,mods.get("magic_resist_penetrate_fixed",0))*hits
                if br=="投掷手":value+=hurt(hit*.5,kind,adjusted)
                if br=="凝滞师" or n=="承曦格雷伊":e["slow"]=t+.8
                if n=="承曦格雷伊" and skill:value+=hurt(hit,"arts",adjusted)*5
                if n=="镜匠" and skill and t>=e['burst']+15:
                    e["ep"]+=power*mods.get('attack@ep_damage_ratio',0)
                    if e["ep"]>=(2000 if e is boss else 1000):e.update(ep=0,burst=t,source=a)
                damage(e,a,value)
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
    return dict(seconds=t,limit=limit,loss=loss,timeout=timed,leaks=sum(e["state"]=="漏过" for e in enemies),killed=sum(e["state"]=="击倒" for e in enemies),
                cleared=sum(e["state"]=="退场" for e in enemies),total=len(enemies),remaining=pending,
                bossWin=(boss["state"]=="击倒") if boss else None,bossLeft=round(boss["hp"]) if boss else None,
                transferred=round(bridge),direct=round(direct),rewarded=sum(e["state"]=="击倒" and e["reward"] for e in enemies),
                individual={a['uid']:dict(name=a["name"],damage=round(a["damage"]),heal=round(a["heal"]),casts=a["casts"],near=a["near"],
                    kills=a["kills"],alive=alive(a),deaths=a["deaths"]) for a in fighters},
                enemies=[dict(name=e["z"]["name"],time=e["at"],gate=e["gate"],state=e["state"],end=e.get("when"),hpLeft=max(0,round(e["hp"]))) for e in enemies])

