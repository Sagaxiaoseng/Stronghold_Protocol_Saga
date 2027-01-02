"""按 BP、持牌和出牌重排候选路线。只读取当前快照，路线优先级是经验值。"""
from collections import Counter

from stronghold.strategy.miracle import market, offer_name
from stronghold.strategy.miracle_opening import opening
from stronghold.strategy.operator_traits import BONDS, CORE, affiliations, equipment_names, extra_bond, member_bonds
from stronghold.core.board import shop
from stronghold.strategy.opening_roster import recommend, with_opening
from stronghold.strategy.finishers import (ALIASES as FINISHER_ALIASES, CHEN, COURTYARD,
    MAGE, MAGE_LINES, FIRE_LINES, TRIO, mage_plan, swift_plan)

# 每项依次是主要盟约、主要成员、可协助成型的其他牌。
LINES = {
    "炎灵巧": (("炎","灵巧"), ("风絮","仇白",CHEN), ("黍","截云","老鲤","华法琳","夕","余")),
    "叙拉古迅捷": (("叙拉古","迅捷"), ("拉普兰德","忍冬","荒芜拉普兰德","伺夜"), ("安洁莉娜","W","铃兰","斥罪","焰尾")),
    "四合院": (("精准","奥术","灵巧"), ("华法琳","霍尔海雅","阿米娅（医疗）","空弦"),
             ("佩佩","Mon3tr","薇薇安娜","帕拉斯","凛御银灰","奥尔佳")),
    "四家锏": (("卡西米尔","谢拉格","莱塔尼亚"), ("锏","薇薇安娜","焰尾","魔王"),
             ("车尔尼","初雪","野鬃","凛御银灰","卡涅利安","砾")),
    "奇迹倒转": (("奇迹","投资人"), ("云迹","可露希尔","逻各斯","艾雅法拉"),
               ("锡人","老鲤","星源","阿米娅（医疗）","华法琳","空弦","锏")),
    "伊比利亚": (("伊比利亚",), ("旅骨","海沫","蓝毒","流明","温蒂"),
                ("深靛","瑰盐","艾丽妮","棘刺","引星棘刺")),
    "卡西米尔": (("卡西米尔",), ("砾","瑕光","历阵锐枪芬","远牙"),
                ("野鬃","玛恩纳","薇薇安娜","焰尾","耀骑士临光","锏")),
}
SOLO_LINES = {"伊比利亚","卡西米尔"}
ALIASES = {**FINISHER_ALIASES,"炎":"炎灵巧","砾叠层":"卡西米尔","卡西米尔砾":"卡西米尔"}
MILESTONES = {"奇迹":328,"投资人":100}
# 两名干员同时持有后产生的后续布阵价值，不当作本轮实际增加的层数。
PAIRS = {
    "霍尔海雅":{"阿米娅（医疗）":11,"空弦":9,"薇薇安娜":11,"Mon3tr":8,"佩佩":7},
    "风絮":{"赤刃明霄陈":8,"塞雷娅":8},
    "夕":{"塞雷娅":10},
    "凛御银灰":{"仇白":10},
    "锏":{"薇薇安娜":10,"焰尾":9,"魔王":11,"可露希尔":7},
    "忍冬":{"拉普兰德":7,"荒芜拉普兰德":8,"伺夜":6},
    "云迹":{"阿米娅（医疗）":11,"Mon3tr":7,"可露希尔":6},
    "逻各斯":{"艾雅法拉":10,"可露希尔":9},
}
LINKS = {}
for a,group in PAIRS.items():
    for b,points in group.items():
        LINKS.setdefault(a,{})[b]=points
        LINKS.setdefault(b,{})[a]=points


def partnerships(n,field,bench,*,reserve=False,duplicate=False,danger=False,last=False):
    if n not in LINKS or danger:
        return 0.,[]
    choices = LINKS[n]
    found = {u["name"]:choices[u["name"]]*.45 for u in bench if u["name"] in choices}
    found.update({u["name"]:choices[u["name"]] for u in field if u["name"] in choices})
    if not found:
        return 0.,[]
    ordered = sorted(found,key=lambda a:(-found[a],a))
    total = found[ordered[0]] + .35*sum(found[m] for m in ordered[1:])
    strength = (.45 if reserve else 1)*(.25 if duplicate else 1)*(.2 if last else 1)
    return round(min(20,total)*strength,1),ordered


def fourth_core(s,usable,held,seen):
    fixed = LINES["四家锏"][0]
    candidates = [b for b in CORE if b not in fixed]
    carrier = next((u for u in s["roster"] if u["name"]=="锏"),{})
    actual = extra_bond(carrier)
    if actual in candidates:
        return dict(name=actual,status="已转职",missing=[])
    bag = set(equipment_names(s.get("inventory"))+equipment_names(carrier.get("equipment")))
    orb = "变形同构体"
    gear = {x["mimicBond"]:n for n,x in shop.GEAR.items() if x.get("mimicBond") in candidates}
    def fit(b):
        return (20*(gear[b] in bag) + 3*(gear[b] in seen) + 7*(b in s["active"])
                + 3*min(3,held[b]) + min(6,s["layers"].get(b,0)*.06))
    options = [b for b in candidates if usable(b) and b in gear]
    if not options:
        return None
    best = max(options,key=fit)
    missing = [n for n in (orb,gear[best]) if n not in bag]
    return dict(name=best,status="待找材料" if missing else "材料已齐",missing=missing)


def faction_plan(s,pool,line,live,seen,requested,previous):
    """单阵营只靠自己的成员成型。重复牌能叠层，不能凑人数。"""
    _,main,extra=LINES[line]
    order=main+extra
    owned=set()
    deployed=Counter()
    for u in s["roster"]:
        if u.get("benchOnly") or u.get("unavailable") or line not in member_bonds(u):
            continue
        owned.add(u["name"])
        if u.get("pos") or u.get("deploy"):
            deployed[u["name"]]+=1
    active=s["active"].get(line,0)
    harmony=int(bool(s["active"].get("调和")))
    on_board=max(active,len(deployed)+harmony)
    obtainable={n for n in order if n in live}
    available=owned|obtainable
    # 在场调和贡献一个人数，但占用一个部署位；已核实激活的盟约优先于灰标。
    limit=s.get("maxBoard",8)
    possible=min(limit,max(on_board,len(available)+harmony))
    if (line in pool.bonds and active<3) or possible<3:
        return None,"本局无法凑齐三名"+line+"干员"
    if line=="卡西米尔" and "砾" not in available:
        return None,"本局无砾，无法反复部署叠层"
    if line=="伊比利亚" and not ({"旅骨","流明","深靛","引星棘刺"}&available):
        return None,"缺少伊比利亚叠层来源"
    have=[n for n in order if n in owned]+sorted(owned-set(order))
    present=[n for n in order if n in seen and n in obtainable-owned]
    layers=s["layers"].get(line,0)
    # 不让全开 BP 或一张通用过渡牌挤掉原有双盟约路线。
    if not requested and previous!=line:
        if len(owned)<2 and active<3:
            return None,None
        if line=="卡西米尔" and "砾" not in owned and "砾" not in present:
            return None,None
    peak=6 if possible>=6 else 3
    prepared=min(possible,max(on_board,len(owned)+harmony))
    next_at=next((k for k in (3,6) if prepared<k<=peak),None)
    # 转型价值优先给有实际配合的组合，单独持有普通低本挂件不预支配合。
    pairs=(("旅骨","海沫"),("旅骨","温蒂"),("流明","温蒂")) if line=="伊比利亚" else (
        ("砾","瑕光"),("砾","远牙"),("砾","历阵锐枪芬"))
    paired=any(a in owned and b in owned for a,b in pairs)
    bp=18+2*len(set(main)&available)+(4 if peak==6 else 0)
    fit=sum((8 if n in main else 4)*(1 if n in deployed else .65) for n in have)
    fit+=12*paired+8*(on_board>=3)+min(12,layers*.12)+4*(previous==line)
    fit+=min(5,sum(3 if n in main else 1 for n in present))
    # 重复在场是已经投入这一打法的证据，不能据此把人数或真实触发次数翻倍。
    if limit>=4 and deployed["砾" if line=="卡西米尔" else "旅骨"]>1:
        fit+=8
    if line=="卡西米尔" and "砾" in owned:
        fit+=6
    if requested:
        fit+=8
    # 只给搭档和紧缺补位加路线分；同名第二张能否工作交给购买和站位层核验。
    priorities=[]
    if line=="伊比利亚":
        priorities.extend(("旅骨","海沫","蓝毒"))
    for a,b in pairs:
        if a in owned:
            priorities.append(b)
        if b in owned:
            priorities.append(a)
    if next_at==prepared+1:
        priorities.extend(n for n in present if n in main)
    if next_at:
        priorities.extend(main)
    seek=[n for n in dict.fromkeys(priorities) if n in obtainable-owned][:3]
    return dict(name=line,score=round(bp+fit,1),bp=bp,goals={line:None},
                held=have,seen=present,seek=seek,depth=len(owned)+int(on_board>=3),
                deployed=sorted(deployed),nextAt=next_at,maxStage=peak),None


def select(s,pool=None):
    """无 BP 不擅猜。显式指定目标层数时保留目标，不覆盖它。"""
    if pool is None:
        s=with_opening(s)
    route = s.get("route","自动")
    route=ALIASES.get(route,route)
    from stronghold.strategy import victoria
    if victoria.enabled(s):
        return victoria.route(s, pool or market(s))
    if route == victoria.ROUTE:
        # 选择其他协议后，旧路线不能误触发六维共享。
        route = "自动"
    previous = s.get("previousRoute")
    previous=ALIASES.get(previous,previous)
    if route not in (*LINES,*MAGE_LINES,"炎迅捷","自动","关闭"):
        raise ValueError("未知路线 "+str(route))
    if route=="关闭" or (route=="自动" and not (s.get("bans") or s.get("banned") or
                                           "route" in s or previous or
                                           any(u["name"] in ("风絮","旅骨","砾",CHEN,"烛煌","艾雅法拉","圣聆初雪") for u in s["roster"])
                                           or {"流明","温蒂"}<={u["name"] for u in s["roster"]}
                                           or SOLO_LINES.intersection(s.get("active",{})))):
        return None
    pool = pool or market(s)
    owned = set(u["name"] for u in s["roster"])
    field = set(u["name"] for u in s["roster"] if u.get("pos") or u.get("deploy"))
    seen = {offer_name(x) for x in s.get("store",[]) or [] if x}
    live = {n for n,c in pool.cards.items() if c.remaining}
    if any("独行" in affiliations(n) for n in owned):
        live={n for n in live if n in owned or "独行" not in affiliations(n)}
    available = owned|live
    counts = Counter(b for n in available for b in affiliations(n))
    held = Counter(b for n,b in {(u["name"],b) for u in s["roster"] if not u.get("benchOnly")
                                  and not u.get("unavailable") for b in member_bonds(u)})
    active,layers=s["active"],s["layers"]
    def usable(b):
        return (b in active or held[b]>=BONDS[b]["activeCount"] or
                (b not in pool.bonds and counts[b]>=BONDS[b]["activeCount"]))
    ranking,blocked = [],{}
    swift,why=swift_plan(s,available,owned,seen,live,previous)
    if swift:
        ranking.append(swift)
    else:
        blocked["炎迅捷"]=why
    mage=None
    for line,(bonds,main,extra) in LINES.items():
        if line in SOLO_LINES:
            candidate,why=faction_plan(s,pool,line,live,seen,route==line,previous)
            if why:
                blocked[line]=why
            if candidate:
                ranking.append(candidate)
            continue
        viable = [b for b in bonds if usable(b)]
        fourth = None
        if line=="四合院":
            # 围绕共同受益者安排辅助，可由精准、灵巧、奥术中的两条支撑。
            order = sorted(viable,key=lambda b:(b in active,held[b],layers.get(b,0),
                                      sum(b in affiliations(n) for n in main if n in available)),reverse=True)
            viable = order[:2]
            if len(order)==3:
                mage=mage_plan(s,route,previous,available,seen,usable)
                if mage and mage["name"]!=line:
                    viable=list(TRIO)
            if not available.intersection(("华法琳","佩佩","空弦","阿米娅（医疗）","帕拉斯")) or not (
                    available.intersection(("霍尔海雅","薇薇安娜","奥尔佳","凛御银灰","云迹"))):
                blocked[line]="缺少叠层辅助或受益者"
                continue
        if line=="奇迹倒转" and not opening(s):
            blocked[line]="开局策略不匹配"
            continue
        if line=="四家锏" and "锏" not in available:
            blocked[line]="本局无锏"
            continue
        if line=="四家锏" and len(viable)!=3:
            blocked[line]="固定三家不足，缺"+"、".join(b for b in bonds if b not in viable)
            continue
        wind_open = line=="炎灵巧" and "风絮" in owned and "炎" in viable
        if len(viable)<2 and not wind_open:
            blocked[line]="盟约不足，缺"+"、".join(b for b in bonds if b not in viable)
            continue
        main_live = [n for n in main if n in available]
        if len(main_live)<2:
            blocked[line]="关键干员不足"
            continue
        allies = [n for n in extra if n in available]
        # 持有和已激活远重于一张过路牌。剩余张数影响后续可追性。
        bp = 6*len(main_live) + 10*len(allies)/len(extra)
        bp += 6*sum(1 if n in owned else pool.cards[n].remaining/pool.cards[n].capacity
                    for n in main_live)/len(main)
        if line=="四家锏":
            fourth = fourth_core(s,usable,held,seen)
            if not fourth:
                blocked[line]="无可用的第四家"
                continue
            bp += {"已转职":12,"材料已齐":8,"待找材料":0}[fourth["status"]]
        if line=="奇迹倒转" and "云迹" not in available:
            bp -= 12
        if line=="四合院":
            if "华法琳" not in available:
                bp -= 7
            # 四本内的组合与谢拉格的双盟约成员都齐时，可先叠层再转输出。
            if all(usable(b) for b in bonds):
                bp+=3
                bp+=2*sum(n in available for n in ("空弦","霍尔海雅","华法琳"))
                if usable("谢拉格"):
                    bp+=2*sum(n in available for n in ("雪猎","凛御银灰","圣聆初雪"))
        pieces = main_live+allies
        have = [n for n in pieces if n in owned]
        present = [n for n in pieces if n in seen and n in live and n not in owned]
        fit = sum((9 if n in main else 4)*(1 if n in field else .65) for n in have)
        # 第一张低本通用战力不等于已经决定体系。
        if "拉普兰德" in have and len(have)==1:
            fit *= .35
        fit += sum(6*(b in active) + min(9,layers.get(b,0)*.09) for b in viable)
        fit += min(6,sum(3 if n in main else 1 for n in present))
        if line=="奇迹倒转":
            fit += min(14,layers.get("奇迹",0)/18)
            if s["round"]>=10 and layers.get("奇迹",0)<60:
                fit -= 14
        if line=="四家锏":
            fit += (7 if s["level"]>=5 else -5) + 12*("锏" in owned)
        if wind_open and route in ("自动","炎灵巧") and s["round"]<=9:
            # 二本碰出风絮可以先转炎。灵巧不可用时只追炎，不虚构第二条羁绊。
            fit += 12 + 5*min(2,held["炎"]-1)
        if line=="炎灵巧":
            if CHEN in available:
                fit+=10+9*(CHEN in owned)
            elif not wind_open and "炎" not in active:
                blocked[line]="没有携带火陈或已无库存"
                continue
            if "夕" in have and not (owned & {"风絮","仇白",CHEN}):
                fit-=4
            if "风絮" in owned and "仇白" in owned:
                fit+=8
        if previous==line:
            fit += 4
        if route==line:
            fit += 8
        goals = {b:MILESTONES.get(b) for b in viable}
        if fourth and fourth["status"]=="已转职":
            goals[fourth["name"]]=None
        label="炎" if wind_open and "灵巧" not in viable else line
        seek=[n for n in main_live if n not in owned and n in live]
        details={}
        if line=="炎灵巧":
            if "余" in live and "余" not in owned and ("炎" in active or wind_open):
                seek.append("余")
            if CHEN not in available:
                label="炎"
            elif label!="炎":
                details["finishers"]=[CHEN]
        if line=="四合院" and mage:
            label=mage["name"]
            fit+=mage["bonus"]
            if mage["branch"]:
                goals[mage["branch"]]=None
            details["finishers"]=mage["finishers"]
            seek=list(dict.fromkeys(mage["seek"]+seek))
        ranking.append(dict(name=label,score=round(bp+fit,1),bp=round(bp,1),goals=goals,
                            held=have,seen=present,seek=seek,**details,
                            depth=len(have)+sum(b in active for b in viable)))
        if fourth:
            ranking[-1]["fourth"]=fourth
    ranking.sort(key=lambda x:-x["score"])
    # 不为凑齐两条路线保留明显落后的备选。
    picks = [r for r in ranking[:2] if ranking[0]["score"]-r["score"]<=25]
    # 指定单阵营时不因其他路线 BP 更齐，自动给另一套完全无关的组件加分。
    if route in SOLO_LINES and route not in blocked:
        picks=[r for r in ranking if r["name"]==route]
    elif (len(picks)>1 and picks[0]["name"] in SOLO_LINES and s["round"]>=5
          and not picks[1]["depth"]):
        # 道中已走单阵营时，不能只凭 BP 把完全没有组件的副线也列成抓牌目标。
        picks=picks[:1]
    if route in MAGE_LINES|FIRE_LINES|{"四合院"}:
        forced=[r for r in ranking if r["name"]==route or
                (route in COURTYARD and r["name"] in COURTYARD and (route=="四合院" or r.get("finishers")))]
        if forced:
            picks=forced
            if route in MAGE_LINES-{MAGE} and route!=forced[0]["name"]:
                blocked[route]="指定阵营或对应终端不可用，按可用终端重新选择"
        elif route not in blocked:
            blocked[route]="缺少该路线的盟约或终端"
    # 保留转型参照，但不把互斥终端的叠层、购买和上本需求混在一起。
    alternatives=[]
    if len(picks)>1:
        a,b=(p["name"] for p in picks)
        if ((a in FIRE_LINES and b in FIRE_LINES|COURTYARD) or
                (a in COURTYARD and b in FIRE_LINES)):
            alternatives=picks[1:]
            picks=picks[:1]
    preferred = previous or (route if route in LINES or route in MAGE_LINES|FIRE_LINES else None)
    return dict(picks=picks,blocked=blocked,previous=preferred,alternatives=alternatives,
                pivot=bool(preferred and picks and picks[0]["name"]!=preferred),
                applied="bondGoals" not in s and s.get("strategy") not in ("奇迹","miracle"))


def with_plan(s,pool=None):
    if pool is None:
        s=with_opening(s)
    if "_routes" in s:
        return s
    result = select(s,pool)
    if result is None:
        return s
    state = dict(s,_routes=result)
    if not result["applied"] or not result["picks"]:
        return state
    goals,weights = {},{}
    for i,option in enumerate(result["picks"]):
        w = min(.92,.36+.12*option["depth"]) * (.42 if i else 1)
        for b,goal in option["goals"].items():
            goals[b] = goal
            weights[b] = max(w,weights.get(b,0))
    return dict(state,bondGoals=goals,_goalWeights=weights)


def route_bonus(plan,n,held,bench,danger,last):
    if not plan or not plan["applied"] or danger or held:
        return 0.,None
    for i,option in enumerate(plan["picks"]):
        if n in option["seek"]:
            return round((4 if i else 8)*(.45 if bench else 1)*(.2 if last else 1),1),option["name"]
    return 0.,None


if __name__=="__main__":
    import argparse
    import json
    from pathlib import Path
    cli=argparse.ArgumentParser(description="开局仅有 BP 也可查主线、备选和受限原因")
    cli.add_argument("--state",type=Path,help="已有的备战 JSON")
    cli.add_argument("--bans",nargs="*",help="禁用盟约，以空格分隔")
    cli.add_argument("--banned",nargs="*",help="单独禁用的干员")
    cli.add_argument("--protocol",help="本局开局策略")
    cli.add_argument("--previous-route",help="上回合主线")
    args=cli.parse_args()
    s=dict(round=1,level=1,layers={},active={},roster=[])
    if args.state:
        s.update(json.loads(args.state.read_bytes()))
    s.setdefault("route","自动")
    for key in ("bans","banned","protocol","previous_route"):
        value=getattr(args,key)
        if value is not None:
            s["previousRoute" if key=="previous_route" else key]=value
    result=select(s) or {}
    if s.get("bans") is not None:
        selection=recommend(s)
        result=dict(custom=selection["custom"],customRoutes=selection["routes"],**result)
        if "custom" in s:
            result["confirmedCustom"]=s["custom"]
    print(json.dumps(result,ensure_ascii=False,indent=2))
