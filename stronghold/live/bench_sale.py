"""按明确指定的 uid 出售低风险备战牌，既不从名单外选人，也不补点出售。"""
import time

from stronghold.core.board import Board
from stronghold.live.auto_place import validate
from stronghold.live.live_vision import Vision
from stronghold.live.local_turn import atomic
from stronghold.live.placement import Verified, detail, marker
from stronghold.live.trade_receipt import check_detail
from stronghold.market.sale_value import sale_values, group_loss, sale_warning
from stronghold.market.auto_purchase import CORE
from stronghold.strategy.operator_traits import member_bonds, sale_refund
from stronghold.strategy.ratings import activated, counts, Ratings
from stronghold.strategy.reconstruction import observed


def eligible(state,ids):
    if (not isinstance(ids,list) or not ids or any(type(i) is not int for i in ids)
            or len(ids)!=len(set(ids))):
        raise ValueError("需逐张指定不重复的整数 uid")
    roster=state["roster"]
    if any(type(u["uid"]) is not int for u in roster):
        raise ValueError("实体编号不明确")
    active=activated(counts(roster))
    if "active" in state and state["active"]!=active:
        raise ValueError("实际阵容与盟约名单不符")
    q=Ratings(dict(state,active=active),dict(verdict="临界"))
    book=sale_values(q)
    rows={v["uid"]:v for v in book["rows"]}
    by_uid={u["uid"]:u for u in roster}
    selected=[]
    for i in ids:
        if i not in by_uid:
            raise ValueError(f"未找到指定干员 #{i}")
        u=by_uid[i]
        n=u["name"]
        row=rows[i]
        if (n in CORE or n==book.get("stackCore") or q.held[n]!=1 or u.get("elite") is not False
                or u.get("copies",1)!=1 or row.get("lowPairBonus")
                or n=="海沫" and (q.held["旅骨"] or row["refund"]>1)
                or any(u.get(k) for k in ("pos","deploy","keep","fixed","primary","equipment",
                                           "extraBond","unavailable","benchOnly"))
                or row["field"] or row["keep"] or row["use"]>=30
                or n==state.get("target") or n in (state.get("targets") or ())
                or {"投资人","远见"}.intersection(member_bonds(u))):
            raise ValueError(f"{n}#{i} 不是可唯一核对的低风险备战牌")
        card=q.next_copy(n)
        plan=card["lineup"]
        if (plan["role"] not in ("过渡","羁绊补位","临时补位","叠层") or card.get("stackFit")
                or plan.get("routePriority") or plan.get("seek") or plan.get("jointSupport")):
            raise ValueError(f"{n}#{i} 仍有阵容用途")
        selected.append(row)
    reason=sale_warning(book,{r["index"] for r in selected})
    if reason or group_loss(book,selected)[1]:
        raise ValueError(reason or "出售组合会降低已激活盟约档位")
    return [by_uid[i] for i in ids]


def sell_plan(pilot,state,ids):
    done=[]
    result=dict(op="review",completed=done,coins=state.get("coins"))
    started=time.monotonic()
    try:
        loc=validate(state,pilot.map_profile)
        if type(state["coins"]) is not int or state["coins"]<0:
            raise ValueError("需核对实际余额")
        board=Board(state["map"],state.get("closed",()),state.get("opened",()))
        loc.update({("Mon3tr",owner):pt for owner,pt in observed(state,board).items()})
        mover=Verified(pilot,board,(state["actualDifficulty"],state["round"],state["life"]))
        units=eligible(state,ids)
        current=dict(state)
        for key in ("expectedFormation","postMoveVerified","_routes","sellPlan"):
            current.pop(key,None)

        def check(expected):
            # 每次读数同时检查已收店、无弹窗、回合、余额和所有角标。
            frame,img=mover.stable()
            if Vision(pilot.reader).coins(frame,img)!=current["coins"]:
                raise ValueError("备战区资金与预期不符")
            points={p:point for p in (*board.grid,*range(1,11)) if (point:=marker(img,board,p))}
            if set(points)!=set(expected.values()):
                raise ValueError("整备区或场上位置变化")
            return frame,points

        for u in units:
            if state.get("remainingSeconds",180)-time.monotonic()+started<6:
                raise ValueError("备战余量不足，停止出售")
            i,n=u["uid"],u["name"]
            pos=loc[i]
            if type(pos) is not int or pos!=u["slot"]:
                raise ValueError("只可出售已确认的整备位")
            _,first=check(loc)
            frame,points=check(loc)
            if first[pos]!=points[pos]:
                raise ValueError("目标位置已变化")
            mover.click(frame,points[pos])
            for _ in range(2):
                frame,img=mover.frame()
                check_detail(pilot.reader,frame,current,n)
                name,gear=detail(pilot.reader,img)
                if name!=n or any(gear):
                    raise ValueError("详情姓名或空装备栏无法确认")
            result["pending"]=i
            mover.click(frame,(575,286),.75)
            del loc[i]
            current["coins"]+=sale_refund(u)
            check(loc)
            check(loc)
            result.pop("pending")
            current["roster"]=[v for v in current["roster"] if v["uid"]!=i]
            current["active"]=activated(counts(current["roster"]))
            if "remainingSeconds" in state:
                current["remainingSeconds"]=max(0,int(state["remainingSeconds"]-time.monotonic()+started))
            done.append(dict(uid=i,name=n,slot=pos,refund=sale_refund(u),coins=current["coins"]))
            result.update(coins=current["coins"])
            atomic(pilot.work/"sell_state.json",current)
            result["checkpoint"]="sell_state.json"
        return dict(result,op="sold")
    except (ValueError,KeyError,IndexError,TypeError,RuntimeError,OSError) as exc:
        return dict(result,why=f"{exc}。仅列出已确认的成交，核对现场后再操作，不重复出售")
