"""调度中心的升级取舍和远见保护。只读局面，不改变卡池、资金或层数。"""
from collections import Counter

from stronghold.core.board import shop, OPS, RULES
from stronghold.strategy.operator_traits import BONDS, member_bonds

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
    guard = names if len(names)==MIN_NAMES or uncertain else []
    after = [n for n in names if n not in lost]
    reject = bool(sale) and (uncertain or active and len(after)<MIN_NAMES)
    restore = not active and not marked and s.get("layers",{}).get(VISION,0)>0
    message = ""
    if uncertain:
        message = "远见显示已亮，但名单不足两名，先核对场上和整备区再卖"
    elif reject:
        message = "禁止这笔出售，卖掉"+"、".join(lost)+"会熄灭远见。先补不同名成员"
    elif guard:
        message = "远见保留"+"、".join(guard)+"各至少一张，金卡与普通卡同名只计一次"
    elif restore:
        message = "远见已熄灭，补不同名的远见干员，整备区也计入"
    elif active:
        message = "远见至少保留两名不同干员，批量出售前重算"
    return dict(names=names, after=after, keep=guard, active=active, restore=restore,
                reject=reject, message=message)


def sixth_cost(s, price, pair_chance=0.):
    """以额外几次刷新表示上六的机会成本。是策略权重，不扣实际资金。"""
    if s["level"]>=6 or price==0:
        return 0.
    guaranteed = (s.get("active",{}).get("奇迹",0)>=BONDS["奇迹"]["activeCount"]
                  and s.get("layers",{}).get("奇迹",0)>=GUARANTEED_AT)
    return (1 if guaranteed else 4) + 2*pair_chance
