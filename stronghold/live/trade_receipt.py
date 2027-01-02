"""逐笔核实新购周转牌和满整备区换牌。所有出售只发一次输入。"""
import time
import numpy as np
from stronghold.live.live_vision import Vision, normalized
from stronghold.live.placement import marker, read_label, in_detail, detail
from stronghold.market.roll_policy import names
from stronghold.strategy.operator_traits import sale_refund
from stronghold.strategy.reconstruction import observed
from stronghold.core.board import OPS
from stronghold.core.shop import promotion_tier


def open_slots(frame,r):
    """商店展开时常规首领和隐秘核心两轮的镜头均向右平移半格。角标、名称和格号须分别核实。"""
    img=normalized(frame)
    result=set()
    for slot in range(1,11):
        x=round(131+76.8*(slot-1)+(38 if r in (14, 15) else 0))
        icon=img[403:418,x-7:x+8]
        if (np.mean(icon.max(axis=2)<99)>.51 and
                np.max((icon[:,2:-2].max(axis=2)>110).sum(axis=0))>=6):
            # 装备下沿会在角标采样窗形成竖线。只排除下方仍是完整木台的假角标，
            # 低对比度、遮挡或无法辨色时继续视为占位，不能据此腾出格子。
            base=img[446:486,x+7:x+47].astype(np.int16)
            blue,green,red=base.transpose(2,0,1)
            wood=(red>160)&(green>118)&(red-green>15)&(green-blue>12)
            if wood.mean()>.92 and base.std(axis=(0,1)).mean()<28:
                continue
            # 冰面左缘在第一格右上角形成斜亮边。只有暗底连续、没有居中
            # 等级数字且脚下确认为完整蓝冰时才滤掉，其他疑似角标仍按占用处理。
            if slot==1:
                light=icon.max(axis=2)
                ice=((blue>120)&(blue>green+10)&(green>red+10)).mean()
                if r in (14,15):
                    # 首领镜头右移半格，此处露出冰面阴影的右上角。真角标中间
                    # 有亮色等级笔画，或下方有干员遮挡，任一不确定均保留占位。
                    if (ice>.92 and base.std(axis=(0,1)).mean()<39
                            and light.max()<132 and light[:4,:5].mean()<88
                            and (light[:8,10:]>=100).mean()>.90
                            and light[-4:].max()<100):
                        continue
                elif (light[:,:6].max()<104 and light[8:,3:10].max()<104
                        and (light[:5,11:]>145).mean()>.80 and light[-3:,11:14].mean()<115
                        and ice>.82
                        and base.std(axis=(0,1)).mean()<33):
                    continue
            result.add(slot)
    return result


def slots(state):
    from stronghold.strategy.move_plan import mechanic_slot
    occupied=[u.get("slot") for u in state["roster"] if not u.get("pos")]
    occupied.extend(p for p in observed(state).values() if isinstance(p,int))
    occupied.extend(mechanic_slot(state).values())
    if any(type(x) is not int or not 1<=x<=10 for x in occupied) or len(set(occupied))!=len(occupied):
        raise ValueError("整备区槽号缺失或重复，先核实 b1～b10")
    return set(occupied)


def same_round(obs,expected,coins):
    return (all(obs.get(k)==expected[k] for k in ("round","life","actualDifficulty"))
            and obs.get("coins")==coins)


def new_slot(before,observed):
    added=observed-before
    if len(added)!=1 or not before<=observed:
        raise ValueError("买入后没有唯一新增的整备位")
    return next(iter(added))


def _sold_view(before, post, card, balance):
    """目标已售空，只允许非目标卡名被商店浮字临时遮挡。"""
    if (card.get("kind")!="unit" or card.get("merge")
            or post.get("screen")!="shop" or post.get("coins")!=balance
            or post.get("protocolSkill") in ("lit","blocked")
            or any(post.get(k)!=before.get(k) for k in
                   ("round","level","life","actualDifficulty","coinSlots","remaining"))):
        return False
    original=before.get("store",[])
    actual=post.get("store") or []
    if len(actual)!=len(original) or not 1<=card["slot"]<=len(original):
        return False
    unknown=set()
    for i,(a,b) in enumerate(zip(original,actual),1):
        if not isinstance(b,dict) or b.get("slot",i)!=i:
            return False
        if i==card["slot"]:
            if b.get("kind")!="empty":
                return False
        elif b.get("kind")!=a.get("kind"):
            return False
        elif b["kind"]!="empty" and not b.get("name"):
            unknown.add(f"商店第 {i} 格未确认")
        elif b.get("name")!=a.get("name"):
            return False
    return set(post.get("issues") or ())==unknown


def paid_but_unclear(before, post, card):
    return bool(post.get("issues")) and _sold_view(before,post,card,before["coins"]-card["cost"])


def awaiting_debit(before, post, card):
    return card["cost"]>0 and _sold_view(before,post,card,before["coins"])


def uncertain_balance(before,post,card):
    """只授权重读已售空的交易。金额漏字或 1 金读成两位数都不允许重买。"""
    cash=post.get("coins")
    expected=before["coins"]-card["cost"]
    if cash is not None and not (expected==1 and type(cash) is int and 10<=cash<=19):
        return False
    issues=[s for s in post.get("issues",()) if s!="费用未确认"]
    return _sold_view(before,dict(post,issues=issues),card,cash)


def reread_paid(session,state,before,card,frame,post):
    """仅读屏。连续两帧恢复同一店面和唯一新增槽才接受，否则保留原始失败回执。"""
    from stronghold.live.roll_runner import same_shop
    after=list(before["store"])
    after[card["slot"]-1]=dict(kind="empty",slot=card["slot"])
    expected=dict(before,store=after,coins=before["coins"]-card["cost"])
    pending=awaiting_debit(before,post,card)
    old=slots(state)
    last=None
    delays=(.16,.20,.30,.40,.50,.55,.60) if pending else (.16,.18,.24,.28)
    for delay in delays:
        time.sleep(delay)
        view,obs=session.scan()
        if pending and awaiting_debit(before,obs,card):
            continue
        pending=False
        if paid_but_unclear(before,obs,card) or uncertain_balance(before,obs,card):
            last=None
            continue
        if not same_shop(expected,obs) or session.freeze_state(view) is not False:
            break
        try:
            slot=new_slot(old,open_slots(view,state["round"]))
        except ValueError:
            break
        if last==slot:
            session.log(receiptRecovered=card["name"],slot=slot,verified=True)
            return view,obs
        if last is not None:
            break
        last=slot
    return frame,post


def check_detail(reader,frame,expected,unit,*,refund=None):
    img=normalized(frame)
    v=Vision(reader)
    header=v.header(frame)
    coins=v.coins(frame,img)
    price=f"+{sale_refund({'name':unit}) if refund is None else refund}"
    if (not same_round(dict(header,coins=coins),expected,expected["coins"])
            or not in_detail(img) or v.detail_name(frame)!=unit
            or read_label(reader,img,(548,282,605,310))!="出售"
            or read_label(reader,img,(609,232,644,255))!=price):
        raise ValueError(f"无法确认干员详情、同一回合、资金或售价 {price}，不出售")


def sell_fresh(session,state,d,slot,post_frame,post):
    name=d["name"]
    before=slots(state)
    refund=sale_refund({"name":name})
    store=names(post.get("store") or [])
    pos=d.get("slot")
    if (not d.get("cycle") or d.get("merge") or d.get("kind")!="unit"
            or d.get("retainHire") or d.get("hireTrade",{}).get("hold")
            or d.get("elite") or d.get("cycleRefund",refund)!=refund
            or type(d.get("cost")) is not int or d["cost"]-refund not in (0,1)
            or post.get("screen")!="shop" or post.get("issues") or state["coins"]<d["cost"]
            or not same_round(post,state,state["coins"]-d["cost"]) or post.get("level")!=state["level"]
            or type(pos) is not int or not 1<=pos<=len(store) or store[pos-1]!="-" or "?" in store
            or name in store and not (name=="温蒂" and d["cost"]==refund==3)
            or any(u["name"]==name for u in state["roster"]) or slot in before
            or slot!=new_slot(before,open_slots(post_frame,state["round"]))):
        raise ValueError("只允许出售本次新获得的唯一周转牌")
    return _sell(session,state,name,slot,post_frame,post,before,refund)


def sell_existing(session,state,d,post_frame,post):
    """仅为当前店面的一张已选干员腾位。售出后调用方仍需重算并复核买入。"""
    sale=d.get("spaceSale")
    if not isinstance(sale,dict):
        raise ValueError("缺少明确的腾位计划")
    uid,name,slot=(sale.get(k) for k in ("uid","name","slot"))
    roster=state["roster"]
    occupied=slots(state)
    ids=[u.get("uid") for u in roster]
    funding=sale.get("funding") is True
    if ((not funding and occupied!=set(range(1,11))) or type(slot) is not int or slot not in occupied
            or type(uid) not in (int,str) or uid not in ids
            or any(type(i) not in (int,str) for i in ids) or len(set(ids))!=len(ids)
            or name not in OPS or name in ("伊桑","吉星") or name==d.get("name")
            or sum(u.get("name")==name for u in roster)!=1):
        raise ValueError("没有腾位或筹资需求，或干员身份无法唯一确认")
    u=roster[ids.index(uid)]
    refund=sale_refund(u)
    if (u.get("name")!=name or u.get("slot")!=slot or u.get("elite") is not False
            or u.get("copies",1)!=1 or sale.get("keep") or sale.get("field") or sale.get("elite")
            or any(u.get(k) for k in ("pos","deploy","keep","fixed","primary","equipment",
                                       "extraBond","unavailable","benchOnly"))
            or name==state.get("target") or name in (state.get("targets") or ())
            or type(sale.get("refund")) is not int or sale["refund"]!=refund):
        raise ValueError("腾位对象、槽位、保护标记或售价不符")
    pos=d.get("slot")
    store=post.get("store") or []
    budget=state["coins"]+refund
    if funding:
        # 仅接受已整组预演的原目标和明确差价。第二笔亦须重新核价、读取槽号与姓名。
        proposal=d.get("salePlan") or {}
        rows=proposal.get("sell") or []
        rest=sale.get("remainingSales",[])
        reserve=sale.get("reserve",0)
        if (proposal.get("buy")!=d.get("name") or not proposal.get("worth") or proposal.get("lost")
                or not 1<=len(rows)<=2 or [r.get("uid") for r in rows]!=[uid,*rest]
                or len(set([uid,*rest]))!=len(rows) or rows[0].get("refund")!=refund
                or type(reserve) is not int or reserve<0 or type(d.get("cost")) is not int
                or not 1<=d["cost"]+reserve-state["coins"]<=2):
            raise ValueError("筹资金额或待卖名单不符")
        budget-=reserve
        if rest:
            if budget>=d["cost"] or rest[0] not in ids:
                raise ValueError("第二笔筹资无必要或未找到预排实体")
            budget+=sale_refund(roster[ids.index(rest[0])])
    if d.get("merge"):
        from stronghold.market.promotion import capacity
        cap=capacity(roster,d.get("name"))
        info=d.get("promotion") or {}
        ids_to_merge=[u.get("uid") for u in roster if u["name"]==d.get("name") and not u.get("elite")]
        if (funding or not sale.get("recheckSolo") or not cap or not ids_to_merge
                or ids_to_merge!=info.get("ids") or any(info.get(k)!=v for k,v in cap.items())
                or info.get("tier")!=promotion_tier(state["level"])):
            raise ValueError("三连腾位前合成对象或奖励档位不符")
    if (d.get("kind")!="unit" or d.get("cycle") or d.get("name") not in OPS
            or type(d.get("cost")) is not int or not 0<=d["cost"]<=budget
            or not same_round(post,state,state["coins"]) or post.get("level")!=state["level"]
            or type(pos) is not int or not 1<=pos<=len(store) or not isinstance(store[pos-1],dict)
            or store[pos-1].get("kind")!="operator" or store[pos-1].get("name")!=d["name"]
            or open_slots(post_frame,state["round"])!=occupied):
        raise ValueError("无法确认腾位后可买入原槽干员")
    return _sell(session,state,name,slot,post_frame,post,occupied-{slot},refund,replacement=d)


def _sell(session,state,name,slot,post_frame,post,before,refund,*,replacement=None):
    """before 是售后必须完整保留的槽位集合。卖旧牌时另核对目标店面和空装备栏。"""
    store=names(post.get("store") or [])

    def check_shop(frame,obs,gold):
        from stronghold.live.roll_runner import same_shop
        if (not same_shop(dict(post,coins=gold),obs) or obs.get("frozen",False) is not False
                or session.freeze_state(frame) is not False
                or session.price(frame,replacement,len(store))!=replacement["cost"]):
            raise ValueError("腾位前后店面、锁定状态或买入价格变化")

    def wait_view(screen,occupied,gold,*,after_sale=False):
        # 只在仍是本次切换前的完整画面或动画过渡时补读。开关和出售均不补点。
        for attempt in range(4):
            if attempt:
                time.sleep(.17)
            frame,obs=session.scan()
            seen=obs.get("screen")
            if any(obs.get(k) not in (None,post[k]) for k in ("round","life","actualDifficulty")):
                raise ValueError("周转时回合或耐久变化，停止输入")
            if seen is None:
                continue
            # 收起动画中费用可能暂时空白。只等待读数恢复，不重新点开关或出售。
            if (seen==screen=="shopClosed" and obs.get("coins") is None
                    and set(obs.get("issues") or ())=={"费用未确认"}):
                continue
            if seen not in ("shop","shopClosed") or obs.get("issues"):
                raise ValueError("周转时界面未确认，停止输入")
            points={}
            if seen=="shop":
                if replacement:
                    check_shop(frame,obs,gold)
                if (any(obs.get(k)!=post.get(k) for k in ("level","remaining","coinSlots"))
                        or names(obs.get("store") or [])!=store):
                    raise ValueError("周转期间商店内容变化，不再操作")
                present=open_slots(frame,state["round"])
            else:
                img=normalized(frame)
                points={x:marker(img,None,x) for x in range(1,11)}
                present={x for x,pt in points.items() if pt}
                if after_sale and present==before|{slot} and same_round(obs,post,post["coins"]):
                    continue
            if present!=occupied or not same_round(obs,post,gold):
                raise ValueError("整备区或余额与周转回执不符，不再操作")
            if screen==seen:
                return frame,points,obs
        raise ValueError("周转界面未稳定，已停止补读，不重复点击")

    if replacement:
        check_shop(post_frame,post,post["coins"])
        post_frame,_,_=wait_view("shop",before|{slot},post["coins"])
    session.click(post_frame,1073,674)
    time.sleep(.72)
    frame,points,_=wait_view("shopClosed",before|{slot},post["coins"])
    if replacement:
        frame,again,_=wait_view("shopClosed",before|{slot},post["coins"])
        if points[slot]!=again[slot]:
            raise ValueError("整备位角标未稳定，停止腾位")
    session.click(frame,*points[slot])
    time.sleep(.62)
    confirmed=0
    for _ in range(4):
        frame=session.reader.capture()
        if not in_detail(normalized(frame)):
            confirmed=0
            time.sleep(.16)
            continue
        check_detail(session.reader,frame,post,name,refund=refund)
        if replacement:
            actual,gear=detail(session.reader,normalized(frame))
            if actual!=name or any(gear):
                raise ValueError("待卖干员姓名或空装备栏未确认")
        confirmed+=1
        if confirmed==2:
            break
    if confirmed!=2:
        raise ValueError("未连续两帧确认干员详情，不出售")
    session.click(frame,575,286)
    time.sleep(.75)
    expected=post["coins"]+refund
    frame,_,_=wait_view("shopClosed",before,expected,after_sale=True)
    if replacement:
        frame,_,_=wait_view("shopClosed",before,expected)
    session.click(frame,1073,674)
    time.sleep(.72)
    for _ in range(2):
        _,_,obs=wait_view("shop",before,expected)
    extra=dict(uid=replacement["spaceSale"]["uid"],forBuy=replacement["name"]) if replacement else {}
    session.log(sold=name,slot=slot,refund=refund,verified=True,post=obs,**extra)
    return obs
