"""按当前实测阵容执行可核验的最短调位前缀，永不代点准备。"""
from stronghold.live.identity import ambiguous_copies, ambiguous_moves, deployment_checks, position, reconcile, verifiable
import time

from stronghold.core.board import Board, DIRECTIONS, RULES
from stronghold.core.planner import from_state, personal_difficulty
from stronghold.live.local_turn import atomic
from stronghold.live.maa_session import SessionError
from stronghold.live.placement import Verified, marker, face, occluded_arrow, local_blocker, UnclearLanding
from stronghold.live.deploy_recovery import DeploymentGuard
from stronghold.live.live_vision import Vision, normalized
from stronghold.live.terrain_guard import map_profile
from stronghold.live.trade_receipt import slots, same_round, open_slots
from stronghold.market.roll_policy import names
from stronghold.strategy.end_turn import closing
from stronghold.strategy.move_plan import mechanic_slot, reserve_last, space_ok
from stronghold.strategy.reconstruction import observed


def validate(state, profile):
    if not personal_difficulty(state.get("actualDifficulty")) or state.get("uncertain"):
        raise ValueError("需要校验过的个人难度和阵容")
    if profile and map_profile(state)!=map_profile(profile):
        raise ValueError("与本局已确认的地图或障碍不符")
    if state["round"] in (14,15) and state["round"] not in from_state(state).leaders:
        raise ValueError("请核对当前回合的首领编号，不能沿用上回合首领")
    slots(state)
    units=state["roster"]
    if not units or len({u["uid"] for u in units})!=len(units):
        raise ValueError("缺少阵容或编号重复")
    locations={u["uid"]:tuple(u["pos"]) if u.get("pos") else u["slot"] for u in units}
    if len(set(locations.values()))!=len(units):
        raise ValueError("站位重叠")
    return locations


def require_view(obs,state,opened):
    if (obs.get("screen")!=("shop" if opened else "shopClosed") or obs.get("issues")
            or not same_round(obs,state,state["coins"])):
        raise ValueError("未确认同回合、费用、生命或备战视角")


class ShopStillOpen(ValueError):
    """连续四帧原店，未发生收店动画。只有刚执行收店的调用方可使用该证据。"""


def check_view(pilot,state,opened):
    # 只有刚刚亲自收店、且等待期间每一帧仍是原店时，才允许补一次开关。
    unchanged=not opened and bool(state.get("store"))
    if unchanged:
        baseline=dict(state,remaining=state.get("maxBoard",RULES["maxBoard"])-
                      sum(bool(u.get("pos")) for u in state["roster"]))
    for attempt in range(4):
        frame,obs=pilot.shop.scan()
        if obs.get("screen")==("shop" if opened else "shopClosed") and not obs.get("issues") and same_round(obs,state,state["coins"]):
            break
        if unchanged:
            from stronghold.live.roll_runner import same_shop
            unchanged=(obs.get("screen")=="shop" and same_shop(baseline,obs)
                       and pilot.shop.freeze_state(frame) is state.get("frozen",False)
                       and open_slots(frame,state["round"])==slots(state))
        # 收店动画、光标遮挡时先等画面稳定。回合、费用或界面改变时不点第二次。
        if (obs.get("screen") not in (None,"shop","shopClosed")
                or any(obs.get(k) not in (None,state[k]) for k in ("actualDifficulty","round","life","coins"))):
            break
        if attempt<3:
            time.sleep(.19)
    if (unchanged and obs.get("screen")=="shop" and state.get("remainingSeconds",99)>=8):
        raise ShopStillOpen("收店后仍为原店")
    require_view(obs,state,opened)
    if opened and (obs.get("level")!=state["level"] or not state.get("store")
                   or pilot.shop.freeze_state(frame) is not state.get("frozen",False)
                   or obs.get("protocolSkill")=="lit"
                   or names(obs["store"])!=names(state["store"])
                   or open_slots(frame,state["round"])!=slots(state)):
        raise ValueError("商店或整备区已变化")
    return frame


def can_start(state, hint, result):
    """只在明确请求一键收尾、末店已核验、无须处理风险时衔接准备。"""
    if (result.get("op")!="placed" or state["coins"]!=0 or state.get("free")
            or state.get("issues") or state.get("uncertain") or not hint
            or not hint.get("risk") or hint["risk"][-1]!="宽裕" or hint.get("flags")
            or hint.get("unblocked") or hint.get("uncoveredStops") or hint.get("backlineFirst")
            or hint.get("noAgility") or hint.get("unhealed") or hint.get("wallStranded")):
        return False
    if any(row.get("status")!="placed" for row in hint.get("reconstructions",())):
        return False
    if state["round"]>=14 and (not hint.get("finishers") or any(
            not row.get("hit") for row in hint["finishers"])):
        return False
    return True


def check_markers(img,board,locations):
    points={p:pt for p in (*board.grid,*range(1,11)) if (pt:=marker(img,board,p))}
    mismatch=set(points)^set(locations.values())
    if mismatch:
        raise ValueError(f"场上或整备区角标不符，核对{sorted(map(str,mismatch))}")
    return points


def occupied(mover,locations):
    # 移动动画可能短暂遮挡角标。只补读，不补拖，视角或回合变化立即退出。
    _,img=mover.stable()
    try:
        return img,check_markers(img,mover.board,locations)
    except ValueError:
        if isinstance(getattr(mover,"guard",None),DeploymentGuard):
            return mover.guard.recheck_occupancy(mover,img,locations)
        time.sleep(.20)
        _,img=mover.stable()
        return img,check_markers(img,mover.board,locations)


def confirm_reserve(mover, locations, owner):
    """已确认机械师换入后，仅接受最后一个空槽连续两次出现橙色角标。"""
    import cv2
    slots=set(range(1,11))-set(locations.values())
    if len(slots)!=1 or not isinstance(locations.get(owner),tuple):
        raise ValueError("无法唯一确定换入后的额外整备位")
    slot=slots.pop()
    expected={**locations,("机械师",owner):slot}
    for _ in range(2):
        _,img=mover.stable()
        points=check_markers(img,mover.board,expected)
        # 只读取原本空的整备格。姓名由换位的落格回执确认，不能凭颜色认干员。
        x,y=points[slot]
        tag=img[y-55:y-41,x-34:x-20]
        orange=cv2.inRange(cv2.cvtColor(tag,cv2.COLOR_BGR2HSV),(6,130,110),(22,255,255))
        if cv2.countNonZero(orange)<32:
            raise ValueError("换入后新增槽的角标未确认，保留已完成换位")
    return dict(owner=owner,slot=slot), (img,points)


def preflight_frame(state,frame,reader):
    """单帧离线核对收店入口。仅检查状态和占格，不能代替实机实名、朝向与动作回执。"""
    loc=validate(state,{})
    board=Board(state["map"],state.get("closed",()),state.get("opened",()))
    occupied_locs={**loc,**mechanic_slot(state),**{("Mon3tr",uid):pos for uid,pos in observed(state,board).items()}}
    require_view(Vision(reader).scan(frame,shop_only=True),state,False)
    img=normalized(frame)
    points=check_markers(img,board,occupied_locs)
    return dict(round=state["round"],occupied=len(points),
                facing={uid:face(img,points[pos]) for uid,pos in loc.items() if isinstance(pos,tuple)})


def check_copies(pilot, mover, state, groups, occupied_view, started, goal):
    """收起商店后逐个读详情。整组无缺失、无多余、可一一对应才更新移动索引。"""
    records={}
    for group in groups.values():
        for u in group:
            if ((pilot.work/"solo"/"PAUSE").exists() or (pilot.work/"plan.json").exists()
                    or time.monotonic()-started+6>state.get("remainingSeconds",180)):
                raise ValueError("身份核对暂停或剩余时间不足，未开始调位")
            p=position(u)
            actual=mover.read_copy(p,group)
            img,points=occupied_view()
            if isinstance(p,tuple):
                direction=face(img,points[p])
                img,points=occupied_view()
                again=face(img,points[p])
                proof=mover.range_proof
                actual["facing"]=(proof[2] if isinstance(proof,tuple) and proof[:2]==(p,u["name"])
                                  else direction if direction==again else None)
            records[p]=actual
    roster,corrected=reconcile(state["roster"],groups,records,{i:p for i,(p,_) in goal.items()})
    mover.groups=groups
    mover.identities={position(u):u for u in roster if u["name"] in groups}
    proof=[dict(at=p,reading=record) for p,record in records.items()]
    return roster,corrected,proof


def execute(pilot,state,*,from_shop=False,repair_turns=False,check_names=()):
    start=time.monotonic()
    pilot.before_input()
    loc=validate(state,pilot.map_profile)
    # 只有同一批的不可重用内存快照才能复用排阵，外部 state.json 一律重算。
    hint=(getattr(pilot,"layout_hint",None) if from_shop else None) or closing(state)
    if not hint or hint.get("review"):
        raise ValueError((hint or {}).get("review","未获得可核验的调位结果"))
    pilot.map_profile=map_profile(state)
    pilot.layout_hint=hint
    board=Board(state["map"],state.get("closed",()),state.get("opened",()))
    mover=Verified(pilot,board,(state["actualDifficulty"],state["round"],state["life"]))
    goal={uid:((x,y),d) for uid,_,x,y,d in hint["units"]}
    units={u["uid"]:u for u in state["roster"]}
    ambiguous=ambiguous_copies(units.values())
    dirs={i:u.get("facing") for i,u in units.items()}
    # 只信任同一 Pilot 连续执行的实名选向回执。换格、替换、跨局或手动接管即作废。
    upright={i:val for i,val in getattr(pilot,"up_receipts",{}).items()
             if i in units and val==(units[i]["name"],loc[i]) and dirs[i]=="上"}
    pilot.up_receipts={}
    range_proofs={}
    local_proofs={}
    def record_direction(uid,other,receipt):
        upright.pop(uid,None)
        upright.pop(other,None)
        range_proofs.pop(uid,None)
        range_proofs.pop(other,None)
        local_proofs.pop(uid,None)
        local_proofs.pop(other,None)
        # 只有同一批次的实名落格回执可以证明脚下阻挡位已就位。
        # 不能把缓存的规划方向、缺少姓名的回执或被换者当作实测。
        if (receipt.get("verified") and receipt.get("unit")==units[uid]["name"]
                and receipt.get("at")==loc[uid] and isinstance(loc[uid],tuple)
                and receipt.get("facing") in DIRECTIONS and local_blocker(units[uid]["name"])):
            local_proofs[uid]=(loc[uid],receipt["facing"])
        if receipt.get("facingProof")=="detailRange":
            range_proofs[uid]=(loc[uid],receipt["facing"])
        if (receipt.get("facingProof") in ("prompt+name+twoFrames","detailRange")
                and receipt.get("facing")=="上" and receipt.get("at")==loc[uid]
                and receipt.get("unit")==units[uid]["name"]):
            upright[uid]=(units[uid]["name"],loc[uid])
    steps=hint["steps"]
    certified=verifiable(state["roster"],check_names,state.get("custom")) if check_names else {}
    if check_names and (not certified or not from_shop or not repair_turns
                        or sorted(check_names)!=deployment_checks(state["roster"],steps,goal)):
        raise ValueError("同名预检与实际调位不符")
    summons=observed(state,board)
    reserved=set(summons.values())
    extra=mechanic_slot(state)
    reserved.update(extra.values())
    cages={("鸟笼",i):tuple(p) for i,p in enumerate(state.get("birdcages",[]))}
    reserved.update(cages.values())
    if cages:
        hint["birdcages"]=state["birdcages"]
    done=[]
    report=dict(op="review",completed=done,flags=hint.get("flags",[]),risk=hint["risk"],target=hint["units"])
    guard=None
    if repair_turns:
        guard=DeploymentGuard(state,start+state.get("remainingSeconds",180))
        report.update(recovery=guard.events,progress=[])
        pilot.placement_report=report
    if hint.get("reconstructions"):
        report["reconstructions"]=hint["reconstructions"]
    # 重构体仍在整备区时允许主人在场上调位。已经落格或主人将离场时先核实召回。
    protected={uid for uid,p in summons.items() if isinstance(p,tuple) or uid not in goal}
    protected.update(owner for _,owner in extra)
    if cages:
        protected.update(i for i,u in units.items() if u["name"]=="夜莺" and u.get("pos"))
    if any(step.get("uid") in protected or step.get("other") in protected
           or tuple(step.get("dest") or ()) in reserved for step in steps):
        return dict(report,why="调位涉及 Mon3tr 和重构体，请先单独核实占位与召回")
    if hint["risk"][-1]=="高危":
        return dict(report,why="调位后仍为高危，先复核目标阵型")
    def enough_space(roster, steps):
        return space_ok(roster,steps,reserved=sum(isinstance(p,int) for p in reserved),final=state["round"]==15)
    if not enough_space(state["roster"], steps):
        return dict(report,why="调位需要临时整备位，已在移动前暂停，请先确认可腾位的干员")
    if time.monotonic()-start+4>state.get("remainingSeconds",180):
        return dict(report,why="备战时间不足，停止调位")
    if from_shop:
        check_view(pilot,state,True)
        frame=check_view(pilot,state,True)
        mover.click(frame,(1073,674),.75)
    mover.guard=guard
    try:
        check_view(pilot,state,False)
    except ShopStillOpen:
        if not from_shop:
            raise
        frame=check_view(pilot,state,True)
        mover.click(frame,(1073,674),.75)
        guard.events.append(dict(event="closeShopRetry"))
        check_view(pilot,state,False)
    def expected_locations():
        # 临时编号只用于核对角标，不让召唤物进入干员换位表或计入出战位。
        return {**loc,**cages,**extra,**{("Mon3tr",uid):p for uid,p in summons.items()}}
    def verify_occupied():
        return occupied(mover,expected_locations())
    img,points=verify_occupied()
    if certified:
        from stronghold.strategy.move_plan import shortest
        roster,changed,proof=check_copies(pilot,mover,state,certified,verify_occupied,start,goal)
        report.update(copyProof=proof,corrected=changed)
        if changed:
            state=dict(state,roster=roster)
            loc=validate(state,pilot.map_profile)
            units={u["uid"]:u for u in roster}
            dirs={i:u.get("facing") for i,u in units.items()}
            # 目标仍是已评分的同一批 uid，纠正起点后旧路径立即作废。
            target=[dict(units[i],pos=p,facing=d) for i,(p,d) in goal.items()]
            steps=shortest(board,roster,target,state.get("maxBoard",8))
            if state["round"]==15:
                steps=reserve_last(board,roster,steps)
            if not enough_space(roster, steps):
                raise ValueError("核对身份后新路径缺少临时整备位，未拖动")
            if (set(ambiguous_moves(roster,steps))-set(certified) or any(
                    q["uid"] in protected or q.get("other") in protected
                    or tuple(q.get("dest") or ()) in reserved for q in steps)):
                raise ValueError("新路径涉及未经确认的副本或召唤物，未拖动")
            hint.update(steps=steps,moves=len(steps))
        ambiguous=ambiguous-set(certified)
        img,points=verify_occupied()
    def motion(uid, dst, other=None, *, turning=False):
        src=loc[uid]
        name=units[uid]["name"]
        # 为最后一次原位替换平移待下场成员时沿用已知朝向，不推测新朝向。
        direction=goal[uid][1] if isinstance(dst,tuple) and uid in goal else None
        if isinstance(dst,tuple) and uid not in goal:
            if not isinstance(src,tuple) or dirs[uid] not in DIRECTIONS:
                raise ValueError("临时平移成员缺少起始朝向")
            direction=dirs[uid]
        if guard:
            guard.begin()
            report["inFlight"]=dict(uid=uid,src=src,dest=dst,other=other)
        try:
            if isinstance(dst,int):
                receipt=mover.withdraw(src,dst,name)
            elif turning:
                receipt=mover.move(src,dst,name,direction)
            else:
                receipt=mover.move(src,dst,name,direction,units[other]["name"] if other is not None else None,
                                   previous_facing=dirs[uid])
        except UnclearLanding as exc:
            if not guard or not guard.attempted:
                raise
            guard.events.append(dict(event="rereadLanding",uid=uid,why=str(exc)))
            receipt=guard.recover(mover,loc,uid,dst,other,units,reserved,direction,
                                  previous_facing=dirs[uid])
        if (receipt.get("verified") is not True or receipt.get("at",dst)!=dst
                or receipt.get("unit",name)!=name
                or (guard and (receipt.get("unit")!=name or receipt.get("at")!=dst
                    or receipt.get("swapped")!=(units[other]["name"] if other is not None else None)))
                or (isinstance(dst,tuple) and receipt.get("facing") not in DIRECTIONS)
                or (turning and (receipt.get("at")!=dst or receipt.get("facing")!=direction))):
            raise ValueError(f"{name}调位回执与当前动作不匹配")
        loc[uid]=dst
        dirs[uid]=receipt.get("facing")
        if other is not None:
            loc[other]=src
        record_direction(uid,other,receipt)
        done.append(receipt)
        if guard:
            report["progress"].append(dict(report.pop("inFlight"),facing=dirs[uid]))
            report["pendingCheck"]=dict(uid=uid,at=dst,other=other)
        if (guard and state["round"]==15 and name=="机械师" and isinstance(src,int) and other is not None
                and not extra and sum(v["name"]==name for v in units.values())==1
                and len(set(range(1,11))-set(expected_locations().values()))==1):
            record,view=confirm_reserve(mover,expected_locations(),uid)
            extra[("机械师",uid)]=record["slot"]
            reserved.add(record["slot"])
            report["reserveProof"]=dict(record,checks=2)
        else:
            view=verify_occupied()
        report.pop("pendingCheck",None)
        return view

    def interrupted(message, step):
        if "pendingCheck" in report:
            return dict(report,why=f"{message}。本步已有实名落点，复核全场占格，禁止重拖")
        if guard and "inFlight" not in report:
            return dict(report,why=f"{message}。尚未开始下一步，先核对画面",next=step)
        return dict(report,why=f"{message}。核对新画面，禁止重试",uncertain=step)
    for step in steps:
        if repair_turns and (pilot.work/"solo"/"PAUSE").exists():
            return dict(report,why="收到暂停请求，核对已完成的调位")
        if step["op"]=="turn":
            continue  # 末帧统一核实。部署选向后可能已满足要求。
        uid=step["uid"]
        other=step.get("other")
        if step["op"] not in ("move","swap","deploy","replace","bench"):
            return dict(report,why="未知动作需单独确认",next=step)
        if time.monotonic()-start+10>state.get("remainingSeconds",180):
            return dict(report,why="时间余量不足",next=step)
        src=loc[uid]
        if step["op"]=="bench":
            dst=next((i for i in range(1,11) if i not in loc.values() and i not in reserved),None)
            if dst is None:
                return dict(report,why="没有空闲整备位，未撤回",next=step)
        else:
            dst=tuple(step["dest"])
        if (step["name"]!=units[uid]["name"] or step.get("otherName")!=units.get(other,{}).get("name")
                or (tuple(step["src"]) if step.get("src") else None)!=(None if isinstance(src,int) else src)
                or other!=next((i for i,p in loc.items() if p==dst),None)
                or (step["name"]==step.get("otherName") and step["name"] not in certified)
                or any(units[i]["name"] in ambiguous for i in (uid,other) if i is not None)):
            return dict(report,why="起止位置、同名副本或被换者需复核",next=step)
        try:
            check_view(pilot,state,False)
            img,points=motion(uid,dst,other)
        except (ValueError,SessionError) as exc:
            return interrupted(str(exc),step)
    if {i:p for i,p in loc.items() if not isinstance(p,int)}!={i:p for i,(p,d) in goal.items()}:
        return dict(report,why="调位后的落格不符")
    def heading_proven(uid,pos,direction,seen):
        """先用本次实名选向的回执。命中时绝不能因脚边箭头被遮挡而再撤一次。"""
        return (range_proofs.get(uid)==(pos,direction)
                or (seen is None and direction=="上" and upright.get(uid)==(units[uid]["name"],pos)
                    and occluded_arrow(img,points[pos]))
                or (seen is None and local_proofs.get(uid)==(pos,direction)
                    and not units[uid].get("extraBond") and not units[uid].get("equipment")))

    def inspect_facing(uid,pos,direction):
        nonlocal img,points
        name=units[uid]["name"]
        guard.gate(pilot,5)
        mover.inspect(pos,name)
        img,points=verify_occupied()
        if mover.range_proof==(pos,name,direction):
            range_proofs[uid]=(pos,direction)
            if direction=="上":
                upright[uid]=(name,pos)
            guard.events.append(dict(event="detailRange",uid=uid,at=pos,facing=direction))
            return True
        if (guard.equivalent(name) and face(img,points[pos]) in (direction,None)):
            img,points=verify_occupied()
            if face(img,points[pos]) in (direction,None):
                local_proofs[uid]=(pos,direction)
                guard.events.append(dict(event="equivalentRange",uid=uid,at=pos))
                return True
        return False

    if repair_turns:
        # 已在目标格但朝向仍错误时，复用有姓名和落点回执的撤回、部署流程。
        # 只处理排阵明确要求的转向，不在方向未知、同名混淆或有召唤物时试拖。
        for uid in dict.fromkeys(t["uid"] for t in steps if t["op"]=="turn"):
            pos, direction = goal[uid]
            seen = face(img,points[pos])
            if seen == direction or heading_proven(uid,pos,direction,seen):
                continue
            name = units[uid]["name"]
            range_checked = False
            if (guard and img is not None and name not in ambiguous
                    and (seen is None or (state["map"]=="m05" and pos in ((5,4),(5,3))))):
                # 气流地砖的反光可能看似朝右。确实需要转向也得先查明当前方向。
                try:
                    if inspect_facing(uid,pos,direction):
                        continue
                except (ValueError,SessionError) as exc:
                    return dict(report,why=f"转向前复读失败，{exc}")
                proof=mover.range_proof
                if (not proof or proof[:2]!=(pos,name) or proof[2] not in DIRECTIONS
                        or seen not in (None,proof[2])):
                    return dict(report,why=f"{name}转向前证据不足，保留原格")
                seen=proof[2]
                range_checked=True
            slot = next((j for j in range(1,11) if j not in loc.values() and j not in reserved),None)
            if (seen not in DIRECTIONS or direction not in DIRECTIONS or slot is None or name in ambiguous
                    or name=="Mon3tr" or units[uid].get("fixed") or (pilot.work/"solo"/"PAUSE").exists()
                    or time.monotonic()-start+16 > state.get("remainingSeconds",180)):
                return dict(report,why=f"{name}转向需要核对，未撤回")
            try:
                check_view(pilot,state,False)
                img,points=verify_occupied()
                latest=face(img,points[pos])
                if latest != seen and not (latest is None and range_checked):
                    raise ValueError("朝向两帧不一致，未撤回")
                motion(uid,slot,turning=True)
                check_view(pilot,state,False)
                if (pilot.work/"solo"/"PAUSE").exists():
                    raise ValueError("已暂停，干员在整备区")
                img,points=motion(uid,pos,turning=True)
            except (ValueError,SessionError) as exc:
                return interrupted(f"{name}转向中止，{exc}",dict(uid=uid,slot=slot,pos=pos))
    pending=[]
    hidden=[]
    for uid,(pos,direction) in goal.items():
        seen=face(img,points[pos])
        if (seen is None and local_proofs.get(uid)==(pos,direction)
                and not units[uid].get("extraBond") and not units[uid].get("equipment")):
            img,points=verify_occupied()
            if face(img,points[pos]) in (direction,None):
                report.setdefault("equivalentFacing",[]).append(uid)
                continue
        if seen!=direction and range_proofs.get(uid)==(pos,direction):
            report.setdefault("rangeFacing",[]).append(uid)
            continue
        if (seen is None and direction=="上" and upright.get(uid)==(units[uid]["name"],pos)
                and occluded_arrow(img,points[pos])):
            hidden.append(uid)
            continue
        if seen=="上" and direction=="上":
            upright[uid]=(units[uid]["name"],pos)
        if (seen!=direction and guard and img is not None and uid not in range_proofs
                and units[uid]["name"] not in ambiguous
                and time.monotonic()-start+5 < state.get("remainingSeconds",180)):
            # 先补读脚下，仍不清晰才选中该格查看射程，不为猜测的朝向重拖。
            try:
                if seen is None:
                    img,points=verify_occupied()
                    if face(img,points[pos])==direction:
                        img,points=verify_occupied()
                        if face(img,points[pos])==direction:
                            guard.events.append(dict(event="arrowReread",uid=uid,at=pos))
                            continue
                if (state["map"] in ("m05","m06") or guard.equivalent(units[uid]["name"])):
                    if inspect_facing(uid,pos,direction):
                        key="rangeFacing" if uid in range_proofs else "equivalentFacing"
                        report.setdefault(key,[]).append(uid)
                        continue
            except (ValueError,SessionError) as exc:
                return dict(report,why=f"朝向范围复读失败，{exc}")
        if seen not in DIRECTIONS or seen!=direction:
            pending.append([units[uid]["name"],*pos,seen,direction])
    if hidden:
        img,points=verify_occupied()
        for uid in hidden:
            pos=loc[uid]
            if face(img,points[pos])!="上" and not occluded_arrow(img,points[pos]):
                pending.append([units[uid]["name"],*pos,face(img,points[pos]),"上"])
        report["occludedFacing"]=hidden
    if pending:
        return dict(report,why="复核朝向，末两列为识别值、目标值",turns=pending)
    check_view(pilot,state,False)
    roster=[]
    for uid,u in units.items():
        updated=dict(u)
        if uid in goal:
            updated.update(pos=list(loc[uid]),facing=goal[uid][1])
            updated.pop("slot",None)
        else:
            updated.update(pos=None,slot=loc[uid])
        roster.append(updated)
    from stronghold.strategy.ratings import activated,counts
    after=dict(state,roster=roster,active=activated(counts(roster)))
    if report.get("reserveProof"):
        after["mechanicReserve"]={k:report["reserveProof"][k] for k in ("owner","slot")}
        slots(after)
    for k in ("_routes","expectedFormation","postMoveVerified","remainingSeconds"):
        after.pop(k,None)
    atomic(pilot.work/"placed_state.json",after)
    pilot.up_receipts=upright
    return dict(report,op="placed",checkpoint="placed_state.json",why="已核对占格和朝向，等待复核准备")
