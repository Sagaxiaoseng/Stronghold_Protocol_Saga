"""招募和保本周转估算。只把已经收到的款项写回局面。"""
from stronghold.core.board import RULES
from stronghold.market.batch import EVEN_TRADES
from stronghold.market.offer_value import trade_value
from stronghold.strategy.lineup_value import hire_increment, hire_trade
from stronghold.strategy.operator_traits import sale_refund, member_bonds
from stronghold.strategy.ratings import Ratings, activated, counts


def _available(plan, card, *, make_room=False):
    s, order = plan["economyState"], plan["orders"]
    name = card["name"]
    profile = card.get("lineup", {})
    can_deploy=(make_room and plan["bench"] == RULES["maxDeck"]
                and plan["occupied"] + 1 == plan["maxBoard"] and name in EVEN_TRADES)
    if (order.get("risk") or not order.get("batch") or not order.get("maxTrades")
            or plan.get("trades", 0) + plan.get("retainedHires", 0) >= order["maxTrades"]
            or order.get("dynamicTargets") is False or not 5 <= s["round"] <= 13
            or type(s.get("hires")) is not int or s["hires"] < 0 or s["life"] <= 3
            or s.get("remainingSeconds", 99) < 15
            or (not can_deploy and (plan["bench"] >= RULES["maxDeck"]
                                    or plan["occupied"] < plan["maxBoard"] or s.get("benchFull")))
            or any(u["name"] == name for u in s["roster"])
            or any(card.get(k) for k in ("merge", "reviewOnly", "excluded", "reason",
                                         "spaceSale", "opportunity", "copyTarget"))
            or card.get("model") == 0 or order.get("weights", {}).get(name) is not None
            or name in order.get("lockTargets", []) or name == s.get("target")
            or name in (s.get("targets") or ())
            or any(name in group for group in order.get("alternatives", ()))
            or any(profile.get(k) for k in ("jointSupport", "routePriority", "seek"))
            or not 0 < card["cost"] <= plan["coins"] - order["reserve"]):
        return
    field = [u for u in s["roster"] if u.get("pos")]
    gain = hire_increment(field, activated(counts(field)), s["hires"])
    if gain:
        return {"gain":gain}
    # 先验证风絮和第三种炎能同时上场。不根据持有数直接推断点亮或写入永久层数。
    if (name in EVEN_TRADES and not make_room and s["hires"] < 8 and plan["combat"]["verdict"] != "高危"
            and any(u["name"]=="风絮" and not u.get("pos") for u in s["roster"])
            and len({u["name"] for u in s["roster"] if not u.get("unavailable")
                     and not u.get("benchOnly") and "炎" in member_bonds(u)})>=3):
        from stronghold.strategy.end_turn import formation_plan
        trial=formation_plan(dict(s,hires=s["hires"]+1),width=2,passes=1)
        after=trial["after"]
        estimate=(after.get("windSettlement") or {}).get("perHire",{})
        if (estimate.get("炎") and trial["risk"][-1] != "高危" and not after["unblocked"]
                and not after["backlineFirst"] and not after["terrain"]["unsafe"]):
            return {"ifDeployed":estimate}


def fresh_refund(plan, card, *, make_room=False):
    """只允许原价卖回本次新购的无同名卡。先付全价，独立核对新增格与退款。"""
    name = card["name"]
    if name not in EVEN_TRADES or card["cost"] != sale_refund(card):
        return
    projected = _available(plan, card, make_room=make_room)
    if projected:
        note="，须调入风絮并点亮炎才有收益" if "ifDeployed" in projected else ""
        return dict(net=0, **projected, why=f"{name}原价周转，核实新增槽和卖价后再出售"+note)


def gift_quote(plan, card):
    """只返回供复核的方案，不构造 buy 或 cycle。赠牌可能触发合成，卖价不能预支。"""
    name = card["name"]
    if name not in ("伊桑", "吉星") or not _available(plan, card):
        return
    s, order = plan["economyState"], plan["orders"]
    cost, cash = card["cost"], plan["coins"]
    available = cash - order["reserve"]
    # 末店余款即将清零。有两次有效触发且不挤占升级与硬预留时，可以比较赠牌。
    last_shop=(available==cost and not s.get("free") and s["hires"]<=6 and
               (plan.get("hireProgress") or {}).get("nextGain",{}).get("炎"))
    if available - cost < order["floor"] and not last_shop:
        return
    q = Ratings(s, plan["combat"])
    trade = hire_trade(q, name, cost, available, floor=order["floor"], review_gift=True)
    if not trade or not trade.get("ifRecruited"):
        return
    if name == "伊桑" and not any(trade.get("candidates", {}).values()):
        return
    # 只计本体卖出后、不卖赠牌的余款。不能为补差价而自动拆掉对子或卖三连。
    remain = cash - trade["net"]
    price = s.get("upgradeCost")
    if type(price) is int and 0 < price <= available and remain - order["reserve"] < price:
        return
    maybe = trade["ifRecruited"]
    extra = {b: inc + maybe.get(b, 0) for b, inc in trade["gain"].items()}
    stacks = "、".join(f"{b}+{v}" for b, v in extra.items())
    note = f"{name}先付{cost}金，卖本体后余{remain}金，若赠牌到账两次合计预计{stacks}"
    if trade.get("triples"):
        note += "，可能合成" + "、".join(trade["triples"])
    note += "。核对赠牌与合成后再决定留卖"
    return dict(name=name, cost=cost, net=trade_value(trade), why=note,
                afterBuy=cash-cost, afterSale=remain, gain=trade["gain"], ifGift=maybe,
                triples=trade.get("triples", []), pools=trade.get("candidates", {}))
