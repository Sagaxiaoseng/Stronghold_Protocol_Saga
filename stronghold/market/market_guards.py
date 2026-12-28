"""调度中心的升级取舍和远见保护。只读局面，不改变卡池、资金或层数。"""
from collections import Counter

from stronghold.core.board import shop, OPS, RULES
from stronghold.strategy.operator_traits import (BONDS, LINK, member_bonds, faces, own_casts,
                                                warfarin_gain, trait_sale, ACQUIRE, extra_bond)

VISION = "远见"
MIN_NAMES = BONDS[VISION]["activeCount"]
GUARANTEED_AT = shop.RULES["miracle"]["guaranteedAt"]
INVESTORS = {n for n,v in OPS.items() if "投资人" in v.get("bonds",())}
INVESTOR_MIN = BONDS["投资人"]["activeCount"]
SUPPORTS = ("薇薇安娜","凛御银灰","Mon3tr")
MUE = "缪尔赛思"


def investment(s):
    """在获得奖励前数不同名字。点亮即执行两次，100 层才执行三次。"""
    names=sorted({u["name"] for u in s["roster"] if "投资人" in member_bonds(u)})
    count=max(len(names),s.get("active",{}).get("投资人",0))
    need=max(0,INVESTOR_MIN-count)
    times=3 if s.get("layers",{}).get("投资人",0)>=100 else 2
    return dict(names=names,need=need,orbs=1 if need else times,ifActive=times)


def five_window(s,pool,pairs):
    """仅评估本局能拿到的牌。不把尚未买到的投资人、转职球计作现有资源。"""
    if s["level"]!=5 or not 9<=s["round"]<15:
        return None
    def live(n):
        return n in pool.cards and pool.cards[n].remaining>0 and pool.cards[n].tier<=5
    made=sorted(n for n in pairs if live(n))
    support=[n for n in SUPPORTS if live(n) and not pool.own[n]]
    inv=investment(s)
    candidates=sorted(n for n in INVESTORS if live(n) and n not in inv["names"])
    mue=pool.cards.get(MUE)
    choice=0.
    if mue and mue.remaining and made:
        total=pool.counts[5]
        draws=min(total,shop.RULES["refresh"]["eliteReward"]["choices"])
        choice=shop.at_least_one(total,mue.remaining,draws)
    seek=candidates if choice and 0<inv["need"]<=len(candidates) else []
    return dict(support=support,pairs=made,investors=inv,seek=seek,ifMerged=round(choice,6))


def before_merge(plan,offers,cash,bench):
    """仅当同店可先开投资人、仍能买齐第三张并有整备空位时调整顺序。"""
    if not plan or plan["investors"]["need"]!=1 or not plan["seek"]:
        return None
    if bench+2>RULES["maxDeck"]:
        return None
    eligible=[a for a in offers if not a.get("defer") and not a.get("avoidSale")]
    options=[(a,b) for a in eligible if a["name"] in plan["seek"]
             for b in eligible if b["name"] in plan["pairs"] and a["cost"]+b["cost"]<=cash]
    return min(options,key=lambda ab:(ab[0]["cost"],-ab[0].get("value",0),-ab[1].get("value",0)),default=None)


def sale_units(s,sale):
    """每张场上或整备区实体回收 1 金。可用 uid 精确指定同名的不同实体。"""
    remaining=list(s["roster"])
    selected=[]
    for ref in sale:
        if isinstance(ref,str):
            matches=[u for u in remaining if u["name"]==ref]
            # 兼容旧的按名字出售普通卡。存在转职歧义时优先检查可能掉远见的一张。
            matches.sort(key=lambda u:(bool(u.get("elite")),VISION not in member_bonds(u)))
        else:
            uid=ref.get("uid") if isinstance(ref,dict) else ref
            matches=[u for u in remaining if uid is not None and u.get("uid")==uid]
            if len(matches)>1:
                raise ValueError("干员编号重复")
        if not matches:
            raise ValueError("卖单必须逐张指定还在场上或整备区的干员")
        remaining.remove(matches[0])
        selected.append(matches[0])
    return selected


def vision_income(s, members):
    """按当前站位和空位估算下一档。已获得的黍、逻各斯不能再次贡献获得层。"""
    current=s.get("layers",{}).get(VISION,0)
    gap=10-current%10
    turns=max(0,15-s["round"])
    roster=s["roster"]
    field=[u for u in roster if u.get("pos") or u.get("deploy")]
    targets=[u for u in members if u in field]
    rank=lambda u:2 if u.get("elite") else 1
    def base(u):
        # 寒檀在结束和下次休整开始各给一次。
        return rank(u)*{"空弦":3,"渡桥":2,"寒檀":6}.get(u["name"],0)
    gain=sum(map(base,targets))
    seen=set()
    for u in field:
        n=u["name"]
        if n not in LINK and n!="华法琳":
            continue
        for t in targets:
            if not faces(u,t.get("pos")):
                continue
            if n=="华法琳":
                key=(tuple(t["pos"]),rank(u))
                if key not in seen:
                    uses=own_casts(t,s.get("waveSeconds") or 42,s.get("active",{}),s.get("layers",{}))
                    gain+=warfarin_gain(t,rank(u),uses,field)
                    seen.add(key)
            elif n!="青枳":  # 青枳按身后格，不以身前推断。
                gain+=rank(u)*(trait_sale(t) if n=="旅骨" else LINK[n])
    # 已满编时不假定会挤掉主力上空弦。空位可用的换入收益单独列出，不计入当前余额。
    slots=max(0,s.get("maxBoard",RULES["maxBoard"])-len(field))
    possible=sorted((base(u) for u in members if u not in field and not u.get("unavailable")
                     and not u.get("benchOnly")),reverse=True)
    reserve=sum(possible[:slots])
    goals=s.get("bondGoals") or {}
    explicit=isinstance(goals,dict) and VISION in goals and (goals[VISION] is None or goals[VISION]>current)
    # 已在店的黍、逻各斯可在最后一轮产生返款。未确认的未来商店不计。
    investors=investment(s)
    times=investors["ifActive"] if not investors["need"] else 1
    immediate=0
    for card in s.get("store") or ():
        card=card if isinstance(card,dict) else {"name":card}
        n=card.get("name")
        if n not in ("黍","逻各斯"):
            continue
        price=card.get("price",card.get("cost"))
        if price is None:
            price=max(1,OPS[n]["price"]-int(current>=80)-int(current>=150))
        if price<=s.get("coins",0):
            immediate=max(immediate,ACQUIRE[n][VISION]*times)
    # 不能从当前名单独立估出转职球的替代成本，保留复核。
    transfer=any(extra_bond(u)==VISION for u in members)
    return dict(gap=gap,turns=turns,perRound=gain,ifDeployed=reserve,storeGain=immediate,
                protect=bool(explicit or transfer or (gain+reserve)*turns+immediate>=gap))


def vision_guard(s, sale=()):
    """金卡和普通同名只计一个名字。逐张扣除，不预支之后才会买到的牌。"""
    members = [u for u in s["roster"] if VISION in member_bonds(u)]
    counts = Counter(u["name"] for u in members)
    remove = Counter(u["name"] for u in sale_units(s,sale) if VISION in member_bonds(u))
    lost = sorted(n for n,k in counts.items() if remove[n]>=k)
    names = sorted(counts)
    marked = s.get("active",{}).get(VISION,0) >= MIN_NAMES
    active = len(names) >= MIN_NAMES
    uncertain = marked and not active
    income=vision_income(s,members)
    protect=income["protect"]
    guard = names if (len(names)==MIN_NAMES and protect) or uncertain else []
    after = [n for n in names if n not in lost]
    reject = bool(sale) and (uncertain or active and protect and len(after)<MIN_NAMES)
    restore = protect and not active and not marked and s.get("layers",{}).get(VISION,0)>0
    message = ""
    if uncertain:
        message = "远见显示已亮，但名单不足两名，先核对场上和整备区再卖"
    elif reject:
        message = "禁止这笔出售，卖掉"+"、".join(lost)+"会熄灭远见。先补不同名成员"
    elif guard:
        message = "远见保留"+"、".join(guard)+"各至少一张，金卡与普通卡同名只计一次"
    elif restore:
        message = "远见已熄灭，补不同名的远见干员，整备区也计入"
    elif active and not protect:
        message = f"远见距返款还差{income['gap']}层，按现有站位和空位预计不够，按干员本身价值决定出售"
    elif active:
        message = "远见至少保留两名不同干员，批量出售前重算"
    return dict(names=names, after=after, keep=guard, active=active, restore=restore,
                reject=reject, message=message,income=income)


def sixth_cost(s, price, pair_chance=0.):
    """以额外几次刷新表示上六的机会成本。是策略权重，不扣实际资金。"""
    if s["level"]>=6 or price==0:
        return 0.
    guaranteed = (s.get("active",{}).get("奇迹",0)>=BONDS["奇迹"]["activeCount"]
                  and s.get("layers",{}).get("奇迹",0)>=GUARANTEED_AT)
    return (1 if guaranteed else 4) + 2*pair_chance
