"""奇迹玩法的开局策略和指令。开局身份在局内改选指令后不变。"""
import re

FUND, PROMOTE, COPY = "小贾斯汀", "缪尔赛思", "夕"
COMMANDS = {FUND: "私募基金", PROMOTE: "至纯凝结", COPY: "幻画为真"}
START_HP = {FUND: 23, PROMOTE: 28, COPY: 28}
IDS = {"band_fund": FUND, "band_upgrade": PROMOTE, "band_copy": COPY}
ALLOWED = "、".join(COMMANDS)


def canonical(value):
    """只接受明确的策略名或其指令，不用阵容中同名干员推断开局。"""
    if not isinstance(value, str):
        return None
    value = value.strip().replace("缪尔赛斯", PROMOTE)
    if value in IDS:
        return IDS[value]
    label = re.sub(r'[\s「」『』【】〖〗·（）()\-:：/]', '', value).removesuffix("协议")
    for name, skill in COMMANDS.items():
        if label in (name, skill, name+skill, skill+name):
            return name
    return None


def opening(state):
    return canonical(state.get("openingProtocol") or state.get("protocol"))


def fund_opening(s):
    """只处理读店前的指令和 R1 提前升级预算。R2 以后由 fund_plan 比较实际店面。"""
    if opening(s)!=FUND or s.get("level") not in (1,2) or s.get("round") not in (1,2,3,4):
        return None
    cash=s.get("coins")
    if type(cash) is int:
        command=command_action(s,command_info(s))
        if command:
            return dict(op="command",**command)
    cost=s.get("upgradeCost")
    if s["round"]!=1 or s["level"]!=1:
        return None
    if type(cost) is not int or cost<0 or type(cash) is not int:
        return None
    left=cash-cost-s.get("upgradeReserve",0)
    # R1 留一次刷新及两张 2 费首发的位置。已买的首发不再重复预留。
    need=1+2*max(0,2-len(s.get("roster",())))
    if left<need:
        return None
    return dict(op="upgrade",level=2,cost=cost,
                text=f"小贾 R{s['round']} 花 {cost} 费上二本，上本后余 {cash-cost} 费，重读商店再选牌")


def require_opening(state):
    name = opening(state)
    if name is None:
        raise ValueError("奇迹路线须指定开局策略，可选" + ALLOWED)
    return name


def command_info(s):
    name = require_opening(s)
    data = dict(name=name, skill=COMMANDS[name], initialLife=START_HP[name])
    current = s.get("currentCommand")
    if not current and s.get("openingProtocol") and s.get("protocol"):
        current = s["protocol"]
    cooldown = s.get("commandCooldown")
    if current and canonical(current) != name:
        return dict(data, state="changed", current=current)
    if name != FUND and s.get("commandUsed") is True:
        return dict(data, state="spent")
    if cooldown is not None and (type(cooldown) is not int or cooldown < 0):
        raise ValueError("指令冷却应为非负整数")
    if cooldown:
        return dict(data, state="cooldown", remaining=cooldown)
    if s.get("commandReady") is False:
        return dict(data, state="unavailable")
    if s.get("commandReady") is True or (name == FUND and cooldown == 0) or (
            name != FUND and s.get("commandUsed") is False):
        return dict(data, state="ready")
    return dict(data, state="unknown")


def command_action(s, info):
    """只建议已确认可用的指令。未实际获得的资金、晋升与复制不计入当前局面。"""
    if info["state"] != "ready":
        return None
    name = info["name"]
    if name == FUND:
        return dict(text="使用私募基金，读回实际资金和冷却再决策", skill=info["skill"],
                    goldRange=[1,6], expectedGold=3.5)
    if s["round"] >= 14:
        return None
    if name == COPY and s.get("benchFull"):
        return None
    for u in s["roster"]:
        if u["name"] != "云迹" or bool(u.get("elite")) != (name == COPY):
            continue
        desc = "复制精锐云迹及其装备" if name == COPY else "将普通云迹直接晋升为精锐"
        return dict(text=f"使用{info['skill']}，{desc}，全局限一次", skill=info["skill"],
                    name=u["name"], uid=u.get("uid"), pos=u.get("pos"))
    return None
