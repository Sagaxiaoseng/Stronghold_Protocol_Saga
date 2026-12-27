"""按 BP、持牌和出牌重排候选路线。只读取当前快照，路线优先级是经验值。"""
from collections import Counter

from stronghold.strategy.miracle import market, offer_name
from stronghold.strategy.miracle_opening import opening
from stronghold.strategy.operator_traits import BONDS, CORE, affiliations, equipment_names, extra_bond
from stronghold.core.board import shop
from stronghold.strategy.opening_roster import recommend, with_opening

# 每项依次是主要盟约、主要成员、可协助成型的其他牌。
LINES = {
    "炎灵巧": (("炎","灵巧"), ("风絮","夕","仇白","赤刃明霄陈"), ("黍","截云","老鲤","华法琳","烛煌")),
    "叙拉古迅捷": (("叙拉古","迅捷"), ("拉普兰德","忍冬","荒芜拉普兰德","伺夜"), ("安洁莉娜","W","铃兰","斥罪","焰尾")),
    "四合院": (("精准","奥术","灵巧"), ("华法琳","霍尔海雅","阿米娅（医疗）","空弦"),
             ("佩佩","Mon3tr","薇薇安娜","帕拉斯","凛御银灰","奥尔佳")),
    "四家锏": (("卡西米尔","谢拉格","莱塔尼亚"), ("锏","薇薇安娜","焰尾","魔王"),
             ("车尔尼","初雪","野鬃","凛御银灰","卡涅利安","砾")),
    "奇迹倒转": (("奇迹","投资人"), ("云迹","可露希尔","逻各斯","艾雅法拉"),
               ("锡人","老鲤","星源","阿米娅（医疗）","华法琳","空弦","锏")),
}
MILESTONES = {"奇迹":328,"投资人":100}
# 两名干员同时持有后产生的后续布阵价值，不当作本轮实际增加的层数。
PAIRS = {
    "霍尔海雅":{"阿米娅（医疗）":11,"空弦":9,"薇薇安娜":11,"Mon3tr":8,"佩佩":7},
    "风絮":{"赤刃明霄陈":8,"塞雷娅":8},
    "夕":{"塞雷娅":10,"赤刃明霄陈":8},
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


def select(s,pool=None):
    """无 BP 不擅猜。显式指定目标层数时保留目标，不覆盖它。"""
    if pool is None:
        s=with_opening(s)
    route = s.get("route","自动")
    if route=="炎":
        route="炎灵巧"
    previous = s.get("previousRoute")
    if route not in (*LINES,"自动","关闭"):
        raise ValueError("未知路线 "+str(route))
    if route=="关闭" or (route=="自动" and not (s.get("bans") or s.get("banned") or
                                           "route" in s or previous or
                                           any(u["name"]=="风絮" for u in s["roster"]))):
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
    held = Counter(b for n in owned for b in affiliations(n))
    active,layers=s["active"],s["layers"]
    def usable(b):
        return b in active or (b not in pool.bonds and counts[b]>=BONDS[b]["activeCount"])
    ranking,blocked = [],{}
    for line,(bonds,main,extra) in LINES.items():
        viable = [b for b in bonds if usable(b)]
        fourth = None
        if line=="四合院":
            # 围绕共同受益者安排辅助，可由精准、灵巧、奥术中的两条支撑。
            order = sorted(viable,key=lambda b:(b in active,held[b],layers.get(b,0),
                                      sum(b in affiliations(n) for n in main if n in available)),reverse=True)
            viable = order[:2]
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
        if line=="炎灵巧" and "赤刃明霄陈" in pool.custom:
            fit += 4
        if previous==line:
            fit += 4
        if route==line:
            fit += 8
        goals = {b:MILESTONES.get(b) for b in viable}
        if fourth and fourth["status"]=="已转职":
            goals[fourth["name"]]=None
        label="炎" if wind_open and "灵巧" not in viable else line
        ranking.append(dict(name=label,score=round(bp+fit,1),bp=round(bp,1),goals=goals,
                            held=have,seen=present,seek=[n for n in main_live if n not in owned and n in live],
                            depth=len(have)+sum(b in active for b in viable)))
        if fourth:
            ranking[-1]["fourth"]=fourth
    ranking.sort(key=lambda x:-x["score"])
    # 不为凑齐两条路线保留明显落后的备选。
    picks = [r for r in ranking[:2] if ranking[0]["score"]-r["score"]<=25]
    preferred = previous or (route if route in LINES else None)
    return dict(picks=picks,blocked=blocked,previous=preferred,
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
