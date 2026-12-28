"""盟约之币的面额与兑换后的条件预算。未经现金回执，不给自动动作加钱。"""
from stronghold.market.market_guards import INVESTORS


TOKEN = "盟约之币"


def amounts(state):
    """同一枚不重复计算。实机只看当前装备栏，旧 inventory 不得复活已兑的币。"""
    if state.get("coinSlots") is not None:
        slots = {}
        for item in state["coinSlots"]:
            num, value = item["slot"], item["value"]
            if type(num) is not int or not 1 <= num <= 5 or num in slots:
                raise ValueError("盟约之币装备栏编号无效或重复")
            if value is not None and (type(value) is not int or value not in (1, 2)):
                raise ValueError("盟约之币面额只能为 1、2 或 null")
            slots[num] = value
        return list(slots.values())
    raw = state.get("inventory") or []
    if isinstance(raw, str):
        raw = [raw]
    result = []
    for item in raw:
        obj = item if isinstance(item, dict) else {"name": item}
        name = obj.get("name")
        if name == TOKEN+"★" or name == TOKEN and (
                obj.get("upgraded") is True or obj.get("elite") is True):
            result.append(2)
        elif name == TOKEN:
            # 旧计划只有名称，无法区分 1 金与 2 金。
            value = obj.get("value")
            result.append(value if type(value) is int and value in (1, 2) else None)
    return result


def budget(cash, values, reserve=0):
    if not values or type(cash) is not int:
        return None
    credit = sum(v for v in values if v is not None)
    return dict(cash=cash, values=values, unconfirmed=values.count(None),
                redeemable=credit, afterRedeem=cash+credit, reserve=reserve,
                spendableAfter=max(0, cash+credit-reserve))


def review(plan, obs, store, available, low):
    """先提示可能免卖牌或同店多拿一张的机会。只返回复核，不代替确认、兑换和重读。"""
    values = amounts(obs) if "coinSlots" in obs else plan.get("coinAmounts")
    reserve = plan["orders"].get("reserve", 0)
    wallet = budget(obs["coins"], values, reserve)
    if not wallet:
        return
    cash, after = obs["coins"]-reserve, wallet["spendableAfter"]
    wanted = sorted((a for a in available if a["score"] >= low and a.get("model") != 0),
                    key=lambda a: -a["score"])
    choices = [[a] for a in wanted]
    # 高价装备和缺少的投资人同店时，单卡都买得起也要比较组合。
    held = {row["name"] for row in plan["saleBook"]["rows"]} & INVESTORS
    if 0 < len(held) < 3 and plan["round"] < 15:
        gear = [plan["table"][n] for n in store if n != "-" and plan["table"][n]["kind"] == "gear"
                and plan["table"][n]["cost"] >= 4 and plan["table"][n].get("model") != 0]
        choices += [[g,a] for g in gear for a in available
                    if a["name"] in INVESTORS-held and a.get("model") != 0]
    choices += [[a,b] for i,a in enumerate(wanted) for b in wanted[i+1:]]
    for cards in choices:
        price = sum(c["cost"] for c in cards)
        if price <= cash or price > after+2*wallet["unconfirmed"]:
            continue
        names = [c["name"] for c in cards]
        if price <= after:
            note = f"核对盟约之币面额，兑换后扣预留可用{after}金，确认到账再重新评估"
        else:
            note = "盟约之币品质不明，查看详情确认面额，未计入现金"
        return dict(op="review", name=names[0], coinBudget=wallet, possibleBundle=names,
                    why=f"{'＋'.join(names)}共{price}金，当前可用{cash}金。{note}")
