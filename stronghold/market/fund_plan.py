"""小贾开局。持牌变化后重建候选，每次翻店只读现货、余额和免费次数。"""
from collections import Counter

from stronghold.combat.early_bounty import TWO, preparation, target_pool
from stronghold.core.board import shop
from stronghold.strategy.miracle import fee
from stronghold.strategy.miracle_opening import FUND, opening
from stronghold.strategy.ratings import OPENING, role

# 只在小贾本轮比较中使用，保留干员通用战力和实机自动买入的原有门槛。
USEFUL = 53
LOCK = 64
PRIORITY = 70


def opening_pairs(s, q, pool):
    """一、二本首发强卡的可用对子。只计已有一张且池中仍有机会凑三连的情况。"""
    if (opening(s)!=FUND or s["round"]>4 or s["level"]>2 or s.get("target")
            or s.get("targets") or s.get("sellPlan")):
        return set()
    result=set()
    for name in OPENING:
        if q.plain[name]!=1 or name not in pool.cards or pool.cards[name].remaining<2:
            continue
        row=q.next_copy(name)
        if (not row.get("excluded") and not row.get("defer") and not row["breaks"]
                and row["lineup"]["usable"] and not row["lineup"]["rewardOnly"]):
            result.add(name)
    return result


def applies(s):
    return (opening(s)==FUND and s.get("round") in (2,3,4) and s.get("level") in (1,2,3)
            and not (s.get("target") or s.get("targets") or s.get("sellPlan")))


def prepare(s, combat, pool, q, *, weights=None):
    """投影普通干员的下一张。只有允许备战的 R2 才计入 R3 的目标悬赏。"""
    if not applies(s):
        return
    r,lv=s["round"],s["level"]
    merge_only=lv==3 or (r>=3 and lv==2)
    # 升二保留整店时，不因升级把仍可用的开局对子从候选里删掉。
    strong=opening_pairs(s,q,pool) if merge_only else set()
    if merge_only and not strong and 2 not in q.plain.values():
        return
    lanes=combat.get("coverage") or {}
    danger=q.danger or bool(lanes.get("unguarded"))
    base=preparation(s,combat) if r==2 and lv<=2 else None
    if base is not None:
        base["tier"]="两金" if target_pool(s) is TWO else "三金"
    if base and not base["total"]:
        base=None
    needed=max(1,len(set(lanes.get("stops",())) | set(lanes.get("unguarded",()))))
    pool_cards={}
    weights=weights or {}
    for n,c in pool.cards.items():
        if c.tier>2 or not c.remaining or weights.get(n)==0:
            continue
        if merge_only and q.plain[n]!=2 and n not in strong:
            continue
        row=q.next_copy(n)
        if row.get("excluded") or row.get("defer") or row["breaks"]:
            continue
        pair=q.plain[n]==1 and c.remaining>=2
        third=q.plain[n]==2
        block=role(n,third)[4]
        front=block>=2
        after=preparation(s,combat,n) if base else None
        gain=round(after["score"]-base["score"],1) if base else 0
        light="灵巧" in row["unlocks"]
        # 可用的普通对子兼具当轮上场与下轮碰牌价值。弱挂件只凭同名不抢。
        good_pair=pair and (n in OPENING or front or light or gain>=8)
        core=bool(row.get("openingPick"))
        fill=bool(base and not base["front"] and front)
        score=row["buyScore"]
        reasons=[]
        if core:
            reasons.append("开局强牌")
        if third:
            score=max(score,84)
            reasons.append("可三连")
        elif good_pair:
            score=max(score,65 if n in OPENING else 54)
            reasons.append("留对子")
        if light:
            score=max(score,72)
            reasons.append("点亮灵巧")
        if fill or (danger and "补前排" in row["reasons"]):
            score=max(score,75)
            reasons.append("补阻挡")
        if base and not base["ready"] and gain>0:
            # 战力基本够时停止叠加悬赏奖励，不能把 3 金提前当余额。
            # 挡一近战在单目标实验里容易高估，沿用原战力评分的守线折扣。
            impact=gain*(.35 if block==1 else 1)
            score=max(score,min(62,32+1.5*impact))+min(12,impact*.75)
            reasons.append(f"{base['tier']}准备度 +{gain:g}")
        dynamic=min(100,score)
        if n in weights:
            score=.65*dynamic+.35*weights[n]
        if c.tier==2 and lv==1 and n in ("云迹","承曦格雷伊") and not q.held[n]:
            score=max(score,58)
        loses_front=third and front and q.frontline==needed and sum(
            u["name"]==n and not u.get("elite") for u in q.field)==2
        pool_cards[n]=dict(score=round(min(100,score),1),dynamic=round(dynamic,1),cost=fee(n,c.price,q.layers.get("远见",0)),
                           tier=c.tier,remaining=c.remaining,third=third,pair=good_pair,core=core,
                           light=light,fill=fill,gain=gain,losesFront=loses_front,
                           reason="、".join(reasons) or "补战力或叠层")
    return dict(round=r,level=lv,upgrade=s.get("upgradeCost"),bounty=base,danger=danger,
                uncertain=combat.get("mass",{}).get("高危",0)>=.2, units=pool_cards,
                seen=bool(s.get("openingRolled") or (s.get("events") or {}).get("rolls")),
                counts=list(pool.counts[:2]),slots=[x["charChessCount"] for x in pool.rows[:2]])


def targets(ctx,lv,budget,*,new_only=False):
    """仅比较普通店单刷能买下的目标。未命中时不假设能卖掉任何干员。"""
    cards=ctx["units"]
    names=[n for n,c in cards.items() if c["tier"]<=lv and (not new_only or c["tier"]==lv)
           and c["cost"]<=budget and c["score"]>=USEFUL]
    names.sort(key=lambda n:(-cards[n]["score"],n))
    return names,round(shop.at_least_one(sum(ctx["counts"][:lv]),
                       sum(cards[n]["remaining"] for n in names),ctx["slots"][lv-1]),4)


def choose(ctx, offers, cash, free, *, rolls=0, frozen=False):
    """比较已核实店面与下一刷。返回动作和解释，单步执行，严禁预支下一回合收入。"""
    r,lv=ctx["round"],ctx["level"]
    cost,charge=ctx["upgrade"],0 if free else shop.PAY
    can_up=type(cost) is int and 0<=cost<=cash
    base=ctx["bounty"]
    ready=bool(base and base["ready"])
    danger=ctx["danger"]
    need=bool(base and not ready) or danger
    units=ctx["units"]
    seen=[dict(units[x["name"]],name=x["name"],slot=x["slot"],cost=x["cost"])
          for x in offers if x["name"] in units and not x.get("defer")]
    copies=Counter(a["name"] for a in seen)
    for a in seen:
        if a["pair"] and copies[a["name"]]>=2:
            # 已有一张，当前店又有两张。买完第一张必须重读，不能把两张都按对子算。
            a.update(score=max(80,a["score"]),reason="同店两张能凑三连，先成对再比较升级费")
    seen.sort(key=lambda a:(-a["score"],a["cost"],a["slot"]))
    third=next((a for a in seen if a["third"] and a["cost"]<=cash),None)
    buy=next((a for a in seen if a["cost"]<=cash and a["score"]>=USEFUL),None)
    info=dict(wallet=cash,upgrade=cost,bounty=base)
    def done(op,text,**kw):
        return dict(op=op,text=text,**kw),info
    def up(why,seek=None):
        return done("upgrade",f"{why}，花 {cost} 金上{('二','三')[lv-1]}本，余 {cash-cost} 金重读商店",
                    level=lv+1,cost=cost,seek=seek or [])
    def take(a):
        info.update(pickScore=a["score"],bountyDelta=a["gain"])
        return done("buy",f"买{a['name']}，{a['reason']}，按新持牌重算",name=a["name"],slot=a["slot"],cost=a["cost"])
    def keep(a):
        if frozen:
            return done("hold",f"已冻结，保留{a['name']}，不重复点锁")
        return done("freeze",f"预算不足，冻结整店留{a['name']}",name=a["name"],slot=a["slot"])

    # 先升级不会更换当前店。碰牌要求第三张在店，并且升完买得起。
    if third:
        if third["losesFront"]:
            if frozen:
                return done("hold","合成会少一路前排，保持冻结")
            return done("freeze",f"合成会少一路前排，先冻结{third['name']}",name=third["name"],slot=third["slot"])
        if lv<3 and can_up and not danger and cash>=cost+third["cost"]:
            return up(f"先升再碰{third['name']}，奖励升到{lv+2}阶",[third["name"]])
        if lv>=2 and not danger:
            return take(third)
    if lv==3 or (r>=3 and lv==2):
        return None,info
    if buy and (buy["core"] or buy["third"] or buy["light"] or buy["fill"] or
                (need and (buy["pair"] or buy["gain"]>=6))):
        return take(buy)
    if lv==2:
        return None,info
    if r>=3 and not danger:
        if can_up:
            return up("一本过渡已完成，尽早解锁二阶")
        return None,info
    seek,hit=targets(ctx,1,cash-charge)
    new,up_hit=targets(ctx,2,cash-cost-charge if can_up else -1,new_only=True)
    info.update(stayBuy=hit,upgradeBuyNew=up_hit,afterUpgrade=cash-cost if can_up else None,
                afterProbe=cash-charge if cash>=charge else None)
    # 试一次仍有升级和买一张一阶的退路。已能打且二阶有现买目标时可直接升。
    pursue=any(units[n]["pair"] or units[n]["third"] for n in seek)
    probe=(can_up and not rolls and not ctx["seen"] and cash-charge-cost>=2 and hit>0 and
           ((need and (not new or hit>=up_hit or danger)) or (pursue and not new)))
    if buy and (not can_up or need or cash>=cost+buy["cost"] or buy["score"]>=PRIORITY):
        return take(buy)
    if seen and seen[0]["cost"]>cash and seen[0]["score"]>=(USEFUL if frozen else LOCK):
        return keep(seen[0])
    if (can_up and (rolls or ctx["seen"]) and not danger and not ctx["uncertain"]
            and base and base["front"] and base["score"]>=50 and cash-cost>=2):
        return up("试刷未见有效补强，保留本店购买力",new)
    if can_up and not danger and not probe and (not need or (new and not ctx["uncertain"]) or cost==0):
        return up("有预算找二阶目标" if new else "防线够用，提前解锁二阶商店",new)
    if buy:
        return take(buy)
    if frozen:
        return done("hold","已冻结，先核对是否放弃整店")
    if seek:
        why=("试刷后还够升二和买 2 金牌" if probe else
             f"先补{base['tier']}悬赏所需战力" if base and need else "留一本找能买的目标")
        return done("roll",f"{why}，刷一次后重算",cost=charge,seek=seek[:4])
    if danger:
        return done("defend","先调整前排或补即时战力，再评估上本")
    if can_up:
        return up("继续搜一阶已没有可购目标")
    if cost is None and cash>=2:
        return done("check","没有合适现货，核对升级实价后重算")
    return done("hold","预算不足，核对站位与剩余装备")
