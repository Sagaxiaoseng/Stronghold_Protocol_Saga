"""单人 20 三金悬赏对照实验。固定同一输出窗口，区分远程输出、近战守线与医疗辅助。"""
from stronghold.paths import CALIBRATION as CALIBRATION_DIR
import argparse
import csv
from functools import lru_cache
import json
from math import inf
from statistics import fmean

from stronghold.core.board import planner, shop
from stronghold.combat.combat_rules import PARAMS, hurt, leader
from stronghold.strategy.operator_traits import DATA, affiliations
from stronghold.strategy.ratings import role, AREA

WINDOW = 45
BENCHMARK = {k:v for k,v in planner.DB["rewardActions"].items() if v[2]==3 and v[-1]=="add_enemy_kill_gain_coin"}
FIXED = {"镜匠":100}
ARMED = {"阵法术师","解放者"}
NO_HIT = {"吟游者"}


def panel(n,elite):
    unit=DATA[n]["unit"]
    p=unit["elite" if elite else "normal"]
    flat=((unit.get("eliteModule") or {}).get("flat") or {}) if elite else {}
    return {k:v+flat.get(k,0) for k,v in p.items()}


@lru_cache(None)
def timeline(n,elite):
    """一次 45 秒接敌。每次攻击单独结算防御，不把多目标伤害叠给一个目标。"""
    i=int(elite)
    p=panel(n,elite)
    _,job,branch,heal,block,air,arts,radius,sk,_=role(n,elite)
    buff=PARAMS.get(n,({},{ }))[i]
    solo="独行" in affiliations(n)
    atk=p["atk"]*(1.6 if solo else 1)
    chen=n=="赤刃明霄陈"
    if chen:
        atk*=1.13
    init=(sk.get("initSp") or (0,0))[i]+(15 if solo else 0)
    duration=(sk.get("duration") or (0,0))[i] or 0
    cd=(sk.get("cd") or sk.get("spCost") or (0,0))[i]
    on_hit=sk.get("recovery")=="攻击"
    passive=sk.get("recovery")=="被动"
    span=max(0,cd-init)
    # 被动只按首次部署触发，未模拟受击回技力。
    next_skill=0 if passive else inf if not cd or sk.get("recovery")=="受击" else span
    uses=sk.get("uses") or (1 if passive else 100)
    t=0.
    attacks=[]
    healing=0
    count=0
    first=None
    end=-1
    clock=0.
    while t<WINDOW-1e-7:
        if count<uses and end<=t and ((on_hit and span<=0) or (not on_hit and next_skill<=t)):
            start=t if on_hit or not duration else next_skill
            first=start if first is None else first
            end=inf if duration<0 else start+duration
            next_skill=end+cd if cd else inf
            span=cd
            count+=1
            skill=True
            if chen:
                attacks.append((start,atk*buff["projectile_min_atk_scale"],"sword",1,0,0,1))
        else:
            skill=t<end
        f=buff if skill else {}
        hit=atk*(1+f.get("atk",0))
        step=max(.25,p["baseAttackTime"]+f.get("base_attack_time",0))*100/max(20,p["attackSpeed"]+f.get("attack_speed",0)+13*chen)
        # 第一击等一个出手间隔，自动技能就绪时刻保留在时间轴上。
        t=round(t+step,6)
        if t>WINDOW:
            break
        if not skill and on_hit:
            span-=1
        if heal and not (n=="Mon3tr" and skill):
            healing+=hit
            continue
        if branch in NO_HIT or (branch in ARMED and not skill) or (n=="蛇屠箱" and skill):
            continue
        kind="true" if f.get("true") or (n=="Mon3tr" and skill) else (
            "arts" if arts or f.get("arts") else "physical")
        repeat=2 if branch=="剑豪" else 1
        repeat=max(repeat,f.get("hits",1))
        mult=f.get("attack@atk_scale",1)
        if chen:
            kind="weak"
            repeat=3 if skill else 1
        if n=="圣聆初雪" and skill:
            mult=f["attack@atk_scale_s3"]
        if not duration and skill:
            mult=f.get("atk_scale",mult)
        if n=="薇薇安娜" and skill:
            repeat=2
        if n=="镜匠" and skill:
            hit=p["atk"]*(1+buff["atk"])
        ep=f.get("attack@ep_damage_ratio",0) if n=="镜匠" else 0
        pen=f.get("magic_resist_penetrate_fixed",0)
        targets=2 if n=="拉普兰德" and skill else (
            p["blockCnt"] if n=="镜匠" and skill else int(f.get("attack@max_target",1)))
        if branch in AREA:
            targets=max(2,targets)
        attacks.append((t,hit*mult,kind,repeat,ep*hit,pen,targets))
        if branch=="驭械术师":
            # 同目标浮游单元逐次增伤。额外无人机数量只用于已知的技能窗口。
            drones=int(f.get("attack@cnt",1)) if n=="荒芜拉普兰德" else 1
            attacks.append((t,hit*min(1.1,.2+clock*.15),"arts",drones,0,0,1))
            clock+=1
        if branch=="投掷手":
            attacks.append((t+.1,hit*.5,"physical",1,0,0,1))
        if n=="承曦格雷伊" and skill:
            for j in range(1,6):
                attacks.append((t+1.5*j,hit*buff["atk_scale"],"arts",1,0,0,2))
    return sorted(x for x in attacks if x[0]<=WINDOW),healing/WINDOW,first


def blocked_seconds(n,elite,e,trait,first,healer=0):
    """近战单守的存活时间。远程的前排为外部条件，不让被测输出承担扛伤。"""
    p=panel(n,elite)
    branch=DATA[n]["unit"]["branch"]
    hp=p["maxHp"]*(1.6 if "独行" in affiliations(n) else 1)
    interval=planner.attack_interval(e)
    if not interval or not set(e["damage"]).intersection(("PHYSIC","MAGIC")):
        return WINDOW
    count=int(e.get("talent",{}).get("Attack.attack@times",1))
    if "二连击" in trait:
        count=max(count,2)
    t=interval
    left=hp
    duration=((DATA[n]["unit"].get("skill") or {}).get("duration") or [0,0])[int(elite)]
    enhanced=False
    while t<=WINDOW:
        on=first is not None and first<=t<first+duration
        mod=PARAMS[n][int(elite)] if on and n in PARAMS else {}
        new=hp*(1+mod.get("max_hp",0)) if mod.get("max_hp",0)<10 else hp+mod["max_hp"]
        if on!=enhanced:
            left*=new/hp if on else hp/old
            enhanced=on
        old=new
        enemy_atk=e["atk"]
        incoming=(max(.05*enemy_atk,enemy_atk-p["def"]*(1+mod.get("def",0))) if "PHYSIC" in e["damage"]
                  else enemy_atk*max(.05,1-p["magicResistance"]/100))
        left=min(new,left+interval*healer)-count*incoming*(1-mod.get("damage_resistance",0))
        if left<=0:
            return t
        t+=interval
    return WINDOW


def duel(n,elite,e,trait=""):
    events,hps,first=timeline(n,elite)
    _,job,branch,heal,block,air,arts,_,_,_=role(n,elite)
    ranged=DATA[n]["unit"]["position"]=="远程"
    threshold=2000 if leader(e) else 1000
    rage=0
    lock=-1
    hits=[]
    multi=0
    # 固定前排接住可阻挡敌人。不可阻挡、升空和阻挡数不足按有限射程计算接触时长。
    need=4 if "四阻挡" in trait else 3 if "三阻挡" in trait else max(1,e["block"])
    passing="不可阻挡" in trait or "受阻升空" in trait or e["fly"] or need>(3 if ranged else block)
    can_hit=not (e["fly"] or "受阻升空" in trait) or air
    seconds=min(WINDOW,(5 if ranged else 2)/max(.4,e["speed"])) if passing else WINDOW
    tank=WINDOW if ranged or passing else blocked_seconds(n,elite,e,trait,first)
    until=min(tank,seconds)
    for t,raw,kind,repeat,ep,pen,targets in events:
        if not can_hit:
            break
        if kind=="sword":
            # 普通悬赏敌人可直接读剩余生命。领袖共享血池不能作为剑气的百分比基数。
            if not e.get("boss"):
                raw=max(raw,.06*max(0,e["hp"]-sum(x[1] for x in hits)))
            points=hurt(raw,"arts",e)
        elif kind=="weak":
            points=max(hurt(raw,"physical",e),hurt(raw,"arts",e))*repeat
        else:
            points=hurt(raw*.8 if n=="拉普兰德" and passing and kind=="physical" else raw,kind,e,pen)*repeat
        if "正面减伤" in trait:
            points*=1-e.get("talent",{}).get("Weakness.damage_resistance",.8)
        hits.append((t,points))
        multi+=points*(min(2,targets)-1)
        if ep and t>=lock and not passing:
            rage+=ep
            if rage>=threshold:
                lock=t+15
                rage=0
                hits.extend((t+i,160+130*i) for i in range(1,16) if t+i<=WINDOW)
    total=0
    effective=0
    kill=None
    for t,points in sorted(hits):
        total+=points
        if t<=until and kill is None:
            effective+=points
            if effective>=e["hp"]:
                kill=t
    # 不把外援的伤害算给远程。持续秒伤按同防抗的无限血目标计，不受低血量截断。
    return dict(dps=total/WINDOW,side=multi/WINDOW,hps=hps,
                fraction=min(1,effective/e["hp"]),kill=kill,window=until,
                fallen=int(not ranged and tank<WINDOW and kill is None),
                leak=int(kill is None),ranged=ranged,first=first)

def aggregate(rows):
    def avg(field):
        return fmean(x[field] for x in rows)
    return dict(dps=round(avg("dps"),1),side=round(avg("side"),1),hps=round(avg("hps"),1),
                progress=round(avg("fraction"),4),kills=sum(not v["leak"] for v in rows),
                lost=sum(v["fallen"] for v in rows),hold=round(fmean(v["window"] for v in rows),2))


def power(n,elite,stats):
    _,job,branch,heal,block,air,arts,*_=role(n,elite)
    ranged=DATA[n]["unit"]["position"]=="远程"
    # 实测强弱优先，其余以悬赏目标有效输出和近战守线贡献评估。上限保留给确定强卡。
    # 轻甲对照降低只用高防悬赏对速射手的偏差。远程不读 HP、防御和守线时间。
    light=sum(hurt(raw,kind,{"def":100,"res":10},pen)*hits
              for t,raw,kind,hits,ep,pen,targets in timeline(n,elite)[0])/WINDOW
    stats["lightDps"]=round(light,1)
    if n in FIXED:
        return FIXED[n]
    if heal and n!="Mon3tr":
        return round(min(88,25+stats["hps"]*.22+9*(branch in ("链愈师","群愈师"))),1)
    dps=.8*stats["dps"]+.2*light+.20*stats["side"]
    if n=="Mon3tr":
        dps+=stats["hps"]
    output=min(100,dps/5)
    if ranged:
        score=100*(output/100)**1.5
    else:
        score=.67*output+min(30,1.2*stats["hold"]+3*max(0,block-1))+3*air
        if block>=3:
            score=max(score,1.85*stats["hold"]+8*block+min(18,panel(n,elite)["def"]/36))
        # 单体悬赏高估挡一在多怪同路时的守线能力。保留原始 DPS 和击杀记录。
        if block<=1:
            score*={1:.82,2:.85,3:.92}.get(DATA[n].get("tier"),1)
    return round(min(100,score),1)


def simulate(folder=CALIBRATION_DIR):
    from stronghold.combat import bounty
    planner20=planner.Planner("个人20")
    foes=[(k,r,planner20.stats(eid,r),bounty.RULES[k][2])
          for k,(eid,c,g,z,_) in BENCHMARK.items() for r in range(3,3+z)]
    reference=[n for n,x in shop.PRESET.items() if x["tier"]<=2]
    reverse={k:[] for k in BENCHMARK}
    table={}
    with (folder/"三金悬赏对战.csv").open("w",encoding="utf-8-sig",newline="") as f:
        output=csv.writer(f)
        output.writerow(["干员","精锐","悬赏编号","敌人","回合","总场数","有效DPS","额外副目标DPS",
                         "治疗每秒","首次技能秒","接敌窗口秒","实际削血比例","击倒秒","倒下","漏怪"])
        for n in DATA:
            table[n]=[]
            for elite in (False,True):
                trials=[]
                for k,r,e,trait in foes:
                    x=duel(n,elite,e,trait)
                    output.writerow([n,int(elite),k,e["name"].strip(),r,BENCHMARK[k][3],round(x["dps"],2),
                                     round(x["side"],2),round(x["hps"],2),x["first"],round(x["window"],2),
                                     round(x["fraction"],4),x["kill"],x["fallen"],x["leak"]])
                    if r==3:
                        trials.append(x)
                    if n in reference and not elite and not role(n,False)[3]:
                        reverse[k].append(x)
                stats=aggregate(trials)
                stats["power"]=power(n,elite,stats)
                table[n].append(stats)
    with (folder/"三金悬赏战力.csv").open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.writer(f)
        w.writerow(["干员","等阶","位置","携带技能参数","战力","有效DPS","轻甲DPS","额外副目标DPS","治疗每秒",
                    "平均削血比例","击倒数/33","倒下数","精锐战力","精锐有效DPS"])
        for n,(a,b) in sorted(table.items(),key=lambda row:-row[1][0]["power"]):
            w.writerow([n,DATA[n].get("tier",""),DATA[n]["unit"]["position"],"已读" if n in PARAMS else "仅面板",
                        a["power"],a["dps"],a["lightDps"],
                        *[a[k] for k in ("side","hps","progress","kills","lost")],b["power"],b["dps"]])
    # 对各悬赏比较一、二阶非纯治疗初始干员的平均表现。保留原有机制风险，防止低估特殊能力。
    enemy={}
    for k,trials in reverse.items():
        q=aggregate(trials)
        danger=100*(.50*(1-q["progress"])+.25*(1-q["kills"]/len(trials))+.25*q["lost"]/len(trials))
        enemy[k]=dict(progress=q["progress"],kills=q["kills"],trials=len(trials),pressure=round(danger,1))
    def save(file,rows):
        lines=[json.dumps(n,ensure_ascii=False)+":"+json.dumps(a,ensure_ascii=False,separators=(",",":")) for n,a in rows.items()]
        (folder/file).write_text("{\n"+",\n".join(lines)+"\n}\n",encoding="utf8")
    save("对战战力.json",table)
    save("对战悬赏.json",enemy)
    print(f"{len(DATA)} 名干员，{len(BENCHMARK)} 项悬赏，{len(foes)*2*len(DATA)} 次主测试")
    return table,enemy


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out",type=type(CALIBRATION_DIR),default=CALIBRATION_DIR)
    args=cli.parse_args()
    args.out.mkdir(exist_ok=True,parents=True)
    simulate(args.out)
