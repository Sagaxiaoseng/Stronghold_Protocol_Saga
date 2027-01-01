"""炎队四本碰五阶。区分已持有对子、当前第三张和三选一中能实际用到的奖励。"""
from stronghold.core.board import shop
from stronghold.market.market_guards import investment, INVESTORS
from stronghold.market.yan_trade import yan_line
from stronghold.strategy.finishers import CHEN


def rewards(q, pool=None):
    """按剩余实体数计算单次三选一的并集概率，不把几张目标的概率相加。"""
    s=q.s
    if (s["level"]!=4 or not 5<=s["round"]<=13 or s.get("target") or s.get("targets")
            or s.get("strategy") in ("奇迹","miracle") or not yan_line(q)):
        return
    if hasattr(q,"yanRewards"):
        return q.yanRewards
    if pool is None:
        from stronghold.strategy.miracle import market
        pool=market(dict(s,active=q.active,layers=q.layers))
    rule=shop.RULES["refresh"]["eliteReward"]
    tier=min(rule["maxTier"],s["level"]+rule["extraTier"])
    total=pool.counts[tier-1]
    if tier!=5 or not total:
        return
    def live(name):
        c=pool.cards.get(name)
        return c and c.remaining and not c.banned and c.tier==tier and not q.held[name]

    core=[]
    if live(CHEN):
        core.append(CHEN)
    wind=any(u["name"]=="风絮" and not (u.get("benchOnly") or u.get("unavailable"))
             for u in q.roster)
    if live("塞雷娅") and wind and ("炎" in q.active or "聚合" in q.active):
        core.append("塞雷娅")
    inv=investment(s)
    possible=[n for n in sorted(INVESTORS-set(inv["names"])) if n in pool.cards
              and not pool.cards[n].banned and pool.cards[n].remaining and pool.cards[n].tier<=5]
    investors=[]
    if (0<inv["need"]<=len(possible)
            and (s["round"]<=11 or inv["need"]==1 and s["round"]<=12)):
        investors=[n for n in possible if live(n)]
    targets=core+investors
    if not targets:
        q.yanRewards=None
        return
    def chance(names):
        return shop.at_least_one(total,sum(pool.cards[n].remaining for n in names),
                                 min(rule["choices"],total))
    # 缺两三家时只给过渡价值。低生命时更不能把尚未成型的经济收益当作战力。
    weight={0:0.,1:.85,2:.45,3:.2}.get(inv["need"],0.)
    if q.danger:
        weight*=.25
    q.yanRewards=dict(targets=targets,core=core,investors=investors,need=inv["need"],
                      ifMerged=round(chance(targets),6),coreChance=round(chance(core),6),
                      investorWeight=weight)
    return q.yanRewards


def third_bonus(q, name, cost):
    """只为已有普通对子加分，不为零张起追三连垫付收益。"""
    if cost>3 or q.plain[name]!=2 or q.danger:
        return 0
    info=rewards(q)
    if not info:
        return 0
    core=info["coreChance"]
    prob=core+info["investorWeight"]*(info["ifMerged"]-core)
    return min(15,round(33*prob))


def reward_bonus(info, name):
    if not info:
        return 0
    if name in info["core"]:
        return 13 if name=="塞雷娅" else 9
    if name in info["investors"]:
        return round(20*info["investorWeight"])
    return 0
