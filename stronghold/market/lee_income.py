"""老鲤在场或整备区均于下一次休整给钱。R15 结束后没有可用的休整期。"""

DISCOUNT = .90


def _income(round_no, rate):
    # offer_value 依赖评分模块，等计算时再取商店统一的每金分值。
    from stronghold.market.offer_value import GOLD

    rounds=max(0,15-round_no)
    present=rate*sum(DISCOUNT**i for i in range(1,rounds+1))
    return dict(rounds=rounds, income=rate*rounds, present=round(present,6),
                bonus=round(GOLD*present,1))


def lee_value(s,price=4):
    """下一张的边际收益。普通每轮 1 金、金卡 2 金，同名叠加未经实测。

    买第二张时不假定可叠加，买第三张时不假定原对子只能产 1 金。
    两种情形都取保守增量 0。三连使原有两张变一张，残值从 2 降至 1。
    评分只加未来收入，实付价由商店统一扣，残值仅用于名义净收益。
    """
    held=[u for u in s.get("roster",()) if u["name"]=="老鲤"]
    merge=sum(not u.get("elite") for u in held)==2
    resale=-1 if merge else 1
    flow=_income(s["round"],int(not held))
    return dict(flow,merge=merge,resaleDelta=resale,net=flow["income"]+resale-price)


def lee_loss(round_no,roster,removed):
    """卖牌只计确认会损失的未来资金。按出售前后的最高单张产出，整组一起重算。"""
    before=after=0
    for i,u in enumerate(roster):
        if u["name"]=="老鲤":
            rate=2 if u.get("elite") else 1
            before=max(before,rate)
            if i not in removed:
                after=max(after,rate)
    return _income(round_no,before-after)
