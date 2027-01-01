"""中期复核后的同回合接续。仅保存未花的额度和可核实状态，不重放上一笔命令。"""
from __future__ import annotations
from dataclasses import dataclass
import json
import re
import time

from stronghold.market.midgame import live_order
from stronghold.market.roll_policy import names, purchase_state
from stronghold.strategy.ratings import activated, counts


@dataclass
class Review:
    state: dict
    order: dict
    shop: dict
    table: dict
    source: str
    paused: float
    invalid: bool = False
    reward: dict | None = None


def checkpoint(key, state, plan, view, rolls, buys):
    """只能从未发送下一笔输入的策略复核创建。成交不明时没有续跑授权。"""
    order=plan["orders"]
    if (not order.get("batch") or not order.get("autoMidgame") or not order.get("autoResume",True)
            or not order.get("dynamicTargets",True) or not 7<=state["round"]<=13
            or order.get("lastShop") or plan.get("pendingFreeze") or plan.get("lockOnly")
            or plan.get("closing") or state.get("endTurn") or state.get("setupPending")
            or buys>=order["maxBuys"] or rolls>order["rolls"]):
        return
    stock=max(0,order["maxTrades"]-plan.get("trades",0)-plan.get("retainedHires",0))
    left=dict(order,rolls=order["rolls"]-rolls,maxBuys=order["maxBuys"]-buys,
              maxTrades=stock,free=plan["free"])
    if not stock:
        left.pop("cycleTargets",None)
    now=dict(state,coins=plan["coins"],free=plan["free"],store=view["store"])
    if "coinSlots" in view:
        now["coinSlots"]=view["coinSlots"]
    return Review(now,left,view,plan["table"],key,time.monotonic())


def clean(view, *, skill=False):
    """冻结、弹窗、未确认的卡名、旧图和过渡帧均不可用。"""
    if (view.get("screen")!="shop" or view.get("issues") or view.get("frozen") is not False
            or any(type(view.get(k)) is not int for k in ("round","actualDifficulty","level","life","coins","remaining"))
            or view.get("protocolSkill") not in ((None,"lit") if skill else (None,))):
        return False
    cards=view.get("store") or []
    return len(cards) in (4,5,6) and all(
        isinstance(c,dict) and c.get("slot")==i and (c.get("kind")=="empty" or
        c.get("name") and c.get("score",0)>=.80) for i,c in enumerate(cards,1))


def same_view(a,b):
    keys=("screen","round","life","actualDifficulty","level","remaining","coins","coinSlots","protocolSkill","frozen")
    return (all(a.get(k)==b.get(k) for k in keys) and
            [(c["kind"],c.get("name")) for c in a["store"]]==[(c["kind"],c.get("name")) for c in b["store"]])


def field(state):
    from stronghold.strategy.reconstruction import observed
    return ({tuple(u["pos"]) for u in state["roster"] if u.get("pos")} |
            {tuple(p) for p in state.get("birdcages",[])} |
            {tuple(p) for p in observed(state).values() if isinstance(p,(tuple,list))})


def geometry(frame,state):
    from stronghold.live.live_vision import markers,marker_layout,normalized
    from stronghold.live.trade_receipt import open_slots
    from stronghold.live.reward_vision import reward_state
    if reward_state(frame)!="shop":
        raise ValueError("等待奖励选择完毕并回到普通商店")
    seen={tuple(u["pos"]) for _,_,where,u in markers(normalized(frame),marker_layout(state)) if where=="board"}
    if seen!=field(state):
        raise ValueError("场上占格变化，需更新阵容")
    if state.get("birdcages") and birdcages(frame,state)!=state["birdcages"]:
        raise ValueError("夜莺鸟笼位置或外观发生变化")
    return open_slots(frame,state["round"])


def birdcages(frame,state):
    """只接受在场夜莺的三个同阶蓝鸟。普通干员、重构体和整备槽都必须原位存在。"""
    from stronghold.live.live_vision import markers,marker_layout,normalized,cv2
    from stronghold.live.trade_receipt import slots,open_slots
    import numpy as np
    owners=[u for u in state["roster"] if u["name"]=="夜莺" and u.get("pos")]
    if len(owners)!=1 or open_slots(frame,state["round"])!=slots(state):
        return
    img=normalized(frame)
    items=[(tuple(u["pos"]),(x,y)) for x,y,g,u in markers(img,marker_layout(state)) if g=="board"]
    points=dict(items)
    expected=field(dict(state,birdcages=[]))
    extra=sorted(points.keys()-expected)
    if len(points)!=len(items) or len(extra)!=3 or not expected<=points.keys():
        return
    def badge(p):
        x,y=points[p]
        b,g,r=img[y-8:y+9,x-8:x+9].astype(np.int16).transpose(2,0,1)
        return ((b-r>50)&(g-r>40)&(g>110)).astype(np.uint8)
    def alike(a,b,margin):
        if not (25<=int(a.sum())<=140 and 25<=int(b.sum())<=140):
            return False
        def corr(u,v):
            return float(cv2.matchTemplate(u,v[margin:-margin,margin:-margin],cv2.TM_CCOEFF_NORMED).max())
        score=corr(a,b)
        if score>=.69:
            return True
        if margin!=5 or score<.59:
            return False
        # R12 三只幻影的翅膀动画和远近透视使原图硬边相关降至 .62。
        # 仅在阶级角标已匹配时比较平滑轮廓，不放宽槽号、数量和格子检查。
        def shape(x):
            return cv2.GaussianBlur(x.astype(np.float32),(5,5),1.2)
        return corr(shape(a),shape(b))>=.82
    master=badge(tuple(owners[0]["pos"]))
    birds=[]
    for p in extra:
        if not alike(badge(p),master,2):
            return
        x,y=points[p]
        b,g,r=img[y+10:y+48,x+4:x+41].astype(np.int16).transpose(2,0,1)
        bird=((b-r>65)&(g-r>34)&(b>130)).astype(np.uint8)
        if not 37<=int(bird.sum())<=130 or not all(alike(bird,other,5) for other in birds):
            return
        birds.append(bird)
    return [list(p) for p in extra]


def missing_summon(frame, state, view, *, board_only=False):
    """仅生成一个待二次确认的重构体候选。不能借此补缺失干员、整备槽或错位。"""
    from stronghold.core.board import RULES
    from stronghold.live.live_vision import markers,marker_layout,normalized,cv2
    from stronghold.live.trade_receipt import slots,open_slots
    from stronghold.live.reward_vision import reward_state
    from stronghold.strategy.reconstruction import observed
    import numpy as np
    owners=[u for u in state["roster"] if u.get("pos") and u["name"]=="Mon3tr"]
    seen=field(state)
    if (len(owners)!=1 or state.get("reconstructions") or view.get("screen")!="shop"
            or view.get("remaining")!=state.get("maxBoard",RULES["maxBoard"])-len(seen)
            or reward_state(frame)!="shop" or (not board_only and open_slots(frame,state["round"])!=slots(state))):
        return
    img=normalized(frame)
    marks=[(tuple(u["pos"]),(x,y)) for x,y,wh,u in markers(img,marker_layout(state)) if wh=="board"]
    coords=dict(marks)
    if len(marks)!=len(coords) or not seen<=coords.keys() or len(coords)!=len(seen)+1:
        return
    extra,=coords.keys()-seen
    owner=owners[0]
    candidate=[dict(owner=owner["uid"],pos=list(extra))]
    try:
        observed(dict(state,reconstructions=candidate))
    except ValueError:
        return
    # 两枚相同的五本 V 角标。颜色和字形都需一致，不能把右侧敌人、地形或其它阶级当作召唤物。
    def glyph(pos):
        x,y=coords[pos]
        b,g,r=img[y-8:y+9,x-8:x+9].astype(np.int16).transpose(2,0,1)
        return ((r>=115)&(r>g)&(g>b+33)).astype(np.uint8)
    token,master=glyph(extra),glyph(tuple(owner["pos"]))
    if not all(24<=int(p.sum())<=100 for p in (token,master)):
        return
    score=cv2.matchTemplate(token,master[2:-2,2:-2],cv2.TM_CCOEFF_NORMED)
    if float(score.max())>=.78:
        return candidate


def double_read(shop,state):
    """复核前后不能把一次 OCR 当作双帧。这里只读，不产生命令。"""
    readings=[]
    for _ in range(2):
        if not shop.foreground():
            raise ValueError("游戏不在前台")
        frame,v=shop.scan()
        v=dict(v,frozen=shop.freeze_state(frame))
        if not clean(v):
            raise ValueError("商店未稳定、已锁店或仍有未处理的指令")
        readings.append((v,geometry(frame,state)))
    (a,old),(b,new)=readings
    if old!=new or not same_view(a,b):
        raise ValueError("两帧商店、余额或整备位不一致")
    return b,new


def classify(cmd, count):
    """仅识别完整的一笔人工处理。按槽位核对实际回执，不用点击本身推定成交。"""
    from stronghold.live.roll_runner import center
    steps=[v.strip().split() for v in cmd.split(";") if v.strip() and
           not re.fullmatch(r"(?:look|scan|state|status|ocr|w[\d.]+)",v.strip())]
    if not steps:
        return
    if len(steps)==1 and steps[0][0] in ("skill","upgrade"):
        return tuple(steps[0])
    if all(len(x)==2 and all(n.isdigit() for n in x) for x in steps):
        xy=[tuple(map(int,x)) for x in steps]
        if len(xy)==1 and 1068<=xy[0][0]<=1121 and 496<=xy[0][1]<=522:
            return ("refresh",)
        if len(xy)==2 and 585<=xy[0][1]<=635 and 662<=xy[1][1]<=689:
            for i in range(1,count+1):
                if all(abs(x-center(count,i))<=18 for x,y in xy):
                    return ("buy",i)
    return ("sync",)


def split_refresh(parts,count):
    """原指令含买牌后刷新时，在刷新之前读取售空格和新增槽，避免跨店猜成交。"""
    for i,item in enumerate(parts):
        if classify(item,count)==("refresh",) and classify(";".join(parts[i:]),count)==("refresh",):
            first=classify(";".join(parts[:i]),count)
            if first and first[0] in ("buy","skill","upgrade"):
                return i,first
    return None,None


def verify(state,view,occupied):
    from stronghold.live.trade_receipt import slots
    ids=[u.get("uid") for u in state["roster"]]
    if (any(type(i) is not int for i in ids) or len(set(ids))!=len(ids)
            or len({tuple(u["pos"]) for u in state["roster"] if u.get("pos")})
            !=sum(bool(u.get("pos")) for u in state["roster"])):
        raise ValueError("阵容编号或场上位置不唯一")
    if (not clean(view) or not 7<=state["round"]<=13 or
            any(state.get(k)!=view[k] for k in ("round","life","actualDifficulty","level","coins"))
            or state.get("maxBoard",8)-sum(bool(u.get("pos")) for u in state["roster"])!=view["remaining"]
            or slots(state)!=occupied):
        raise ValueError("回合、难度、等级、余额、部署或整备区与局面不符")


def refreshed(state,order,view,occupied):
    verify(state,view,occupied)
    if state["coins"]<order.get("reserve",0) or order.get("maxBuys",1)<1:
        raise ValueError("本批可用余额或购买额度已用完")
    if state.get("remainingSeconds",99)<4:
        raise ValueError("剩余时间不足")
    state=dict(state,store=view["store"],frozen=False,active=activated(counts(state["roster"])))
    if "coinSlots" in view:
        state["coinSlots"]=view["coinSlots"]
    for k in ("_routes","postMoveVerified","expectedFormation","benchFull","sellPlan","eliteChoices","gearChoices"):
        state.pop(k,None)
    return state,live_order(state,order)


def advance(ticket,action,view,occupied,*,elapsed=0):
    """从回执还原一次人工刷新、买入、升本或小贾指令。复杂交易需要本轮新名单。"""
    from stronghold.live.trade_receipt import slots,new_slot
    state,order,before=dict(ticket.state),dict(ticket.order),ticket.shop
    if ticket.invalid or not clean(view) or not clean(before,skill=True):
        raise ValueError("必须先确认新的局面")
    if any(view[k]!=before[k] for k in ("round","life","actualDifficulty","remaining")):
        raise ValueError("已经换轮或场上人数发生变化")
    if "remainingSeconds" in state:
        state["remainingSeconds"]=max(0,int(state["remainingSeconds"]-elapsed))
        if state["remainingSeconds"]<4:
            raise ValueError("没有足够时间复核并完成交易")
    cards=names(before["store"])
    cost=before["coins"]-view["coins"]
    same=cards==names(view["store"])
    kind=action[0]
    if ticket.reward:
        if kind!="buy" or not 1<=action[1]<=len(cards):
            raise ValueError("三选一尚未确认")
        from stronghold.live.batch_resume import rebuild_state
        picked=ticket.reward["items"][action[1]-1]
        card=ticket.reward["card"]
        cards[card["slot"]-1]="-"
        if picked in ("-","?",None) or cards!=names(view["store"]) or view["level"]!=before["level"]:
            raise ValueError("三选一回店或奖励槽未确认")
        prior=ticket.reward["before"]
        reward=dict(name=picked,before=prior,slot=new_slot(set(prior),occupied))
        pre=dict(orders=order,round=state["round"],free=order["free"],coins=before["coins"])
        rebuilt=rebuild_state(state,pre,card,view,reward=reward)
        if not rebuilt:
            raise ValueError("合成、奖励槽或连锁三连待核实")
        return refreshed(*rebuilt,view,occupied)
    if before.get("protocolSkill")=="lit" and kind!="skill":
        raise ValueError("待处理指令与操作不符")
    if kind!="upgrade" and state["level"]!=view["level"]:
        raise ValueError("等级发生意外变化")
    if kind=="refresh":
        free=order["free"]
        if (same or len(cards)!=len(view["store"]) or cost!=int(not free) or order["rolls"]<1
                or before.get("coinSlots")!=view.get("coinSlots")):
            raise ValueError("未确认换店、扣款或剩余刷新额度")
        order.update(rolls=order["rolls"]-1,free=max(0,free-1))
        state.update(coins=view["coins"],free=order["free"])
    elif kind=="buy":
        slot=action[1]
        name=cards[slot-1]
        card=ticket.table.get(name)
        cards[slot-1]="-"
        if (not card or card["kind"]!="unit" or card.get("merge") or card.get("elite")
                or cost!=card["cost"] or cards!=names(view["store"]) or type(state.get("hires")) is not int):
            raise ValueError("需要核对成交、三连或招募数")
        added=new_slot(slots(state),occupied)
        # 复用普通成交的层数、替补降权和升级逻辑，人工买入不消耗脚本购牌额度。
        pre=dict(orders=order,free=order["free"],coins=before["coins"])
        state,order=purchase_state(state,pre,card,view,slot=added)
    elif kind=="skill" and action==("skill",str(state["round"])):
        if (not same or before.get("protocolSkill")!="lit" or state.get("protocol")!="小贾斯汀"
                or not 1<=-cost<=6):
            raise ValueError("协议使用及收入尚未确认")
        state.update(coins=view["coins"],commandReady=False,commandUsed=True)
    elif kind=="upgrade" and action==("upgrade",str(state["round"]),str(state["level"]),str(cost)):
        if view["level"]!=state["level"]+1 or cost<0 or names(view["store"])[-len(cards):]!=cards:
            raise ValueError("升级回执与商店不匹配")
        state.update(level=view["level"],coins=view["coins"],upgradeCost=None)
    else:
        raise ValueError("需要确认本轮阵容和装备")
    return refreshed(state,order,view,occupied)


def sync_requested(work,after):
    """复核时可提前填好本次操作完成后的局面。只在新文件显式声明时使用。"""
    path=work/"state.json"
    if not path.is_file() or path.stat().st_mtime_ns<=after:
        return False
    return json.loads(path.read_text(encoding="utf-8-sig")).get("resumeAfter") is True


def read_sync(work,pending):
    """复杂操作由上层确认真实姓名、装备和格号。不能只凭相同的占格猜阵容。"""
    path=work/"state.json"
    data=json.loads(path.read_text(encoding="utf-8-sig"))
    state=dict(data.get("state",data))
    state.pop("resumeAfter",None)
    if (not 7<=state["round"]<=13 or state.get("setupPending") or state.get("endTurn")
            or not state.get("map") or type(state.get("hires")) is not int
            or not isinstance(state.get("layers"),dict) or type(state.get("free")) is not int):
        raise ValueError("需要本轮的地图、名单、层数、招募数和免费次数")
    if pending:
        old=pending.state
        if any(state.get(k)!=old.get(k) for k in ("round","life","map","actualDifficulty","bans","custom")):
            raise ValueError("新名单与复核回合或 BP 不符")
        if state["hires"]<(old.get("hires") or 0):
            raise ValueError("招募次数回退")
        if "remainingSeconds" in old:
            left=max(0,int(old["remainingSeconds"]-(time.monotonic()-pending.paused)))
            state=dict(state,remainingSeconds=min(left,state.get("remainingSeconds",left)))
        order=dict(pending.order,free=state["free"])
    else:
        order=dict(round=state["round"],autoWeights=True)
    return state,order
