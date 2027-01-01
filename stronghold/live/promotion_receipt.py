"""购买第三张以后的独立流程。不重试点击，不用普通购牌的新增槽回执。"""
import time

from stronghold.live import trade_receipt as tr
from stronghold.market.promotion import reward_choice
from stronghold.market.roll_policy import names


def survivor_at(frame,state,card):
    from stronghold.live.live_vision import marker_layout, markers, normalized
    from stronghold.live.identity import promoted_uid
    points=[tuple(u["pos"]) for _,_,wh,u in markers(normalized(frame),marker_layout(state)) if wh=="board"]
    return promoted_uid(state,card,points)


def _read(session,plan,card,store,stage,prior=None):
    info=card["promotion"]
    remaining=plan["maxBoard"]-plan["occupied"]+max(0,info["field"]-1)
    before=tr.slots(plan["economyState"])
    cost=plan["coins"]-card["cost"]
    # 只等两次连续一致的回执，过场只重读，不重发指令。
    previous=None
    for delay in (.25,.17,.22,.28):
        time.sleep(delay)
        frame,obs=session.scan()
        if (session.reward_screen(frame,obs)!=stage or obs.get("screen")!="shop"
                or not tr.same_round(obs,plan,cost) or obs.get("issues")
                or obs.get("protocolSkill") in ("lit","blocked")
                or obs.get("remaining")!=remaining or obs.get("level")!=plan["level"]):
            previous=None
            continue
        cards=obs.get("store") or []
        if len(cards)!=len(store) or any(not isinstance(c,dict) or
                c.get("kind")!="empty" and c.get("score",0)<.80 for c in cards):
            previous=None
            continue
        items=names(cards)
        occupied=tr.open_slots(frame,plan["round"])
        if stage=="reward":
            if (any(n!="-" for n in items[:-3]) or any(n in ("-","?") for n in items[-3:])
                    or len(occupied)!=len(before)-info["freed"]):
                previous=None
                continue
            peers=[u for u in plan["economyState"]["roster"] if u["uid"] in info["ids"]]
            intact=before-{u["slot"] for u in peers if not u.get("pos")}
            if not intact<=occupied:
                raise ValueError("非合成对象的整备槽变化")
        else:
            expected=list(store)
            expected[card["slot"]-1]="-"
            if items!=expected or session.freeze_state(frame) is not False:
                previous=None
                continue
            tr.new_slot(prior,occupied)
        survivor=None
        if info["field"]==2:
            try:
                survivor=survivor_at(frame,plan["economyState"],card)
            except ValueError:
                previous=None
                continue
            if previous is not None and previous[2]!=survivor:
                raise ValueError("两帧三连后的留场干员不同，停止后续选择")
            obs=dict(obs,mergeSurvivor=survivor)
        current=(items,occupied,survivor)
        if current==previous:
            return frame,items,occupied,obs
        previous=current
    raise ValueError("未确认三选一、扣款或合成位置" if stage=="reward" else "未确认原店恢复或奖励入队")


def collect(session,plan,card,store,state,report,purchased):
    from stronghold.live.roll_runner import center
    report=dict(report,purchases=list(purchased),op="review",verified=False,target=card["name"],
                promotion=card["promotion"],reread=True)
    try:
        frame,items,before,reward_view=_read(session,plan,card,store,"reward")
        report["purchases"].append(card["name"])
        session.dry_rolls=0
        session.log(bought=card["name"],verified=True,promotion=card["promotion"],choices=items[-3:])
        survivor=reward_view.get("mergeSurvivor")
        reward=reward_choice(plan,card,items[-3:],survivor_uid=survivor)
        report.update(reward=reward,c=plan["coins"]-card["cost"])
        session.log(rewardChoice=reward)
        if reward["op"]!="reward":
            # 仅已核对扣款和合成位置、还未点任何奖励的分支可等上层选择。
            return dict(report,why=reward["why"],awaitChoice=dict(items=items,before=sorted(before)))
        if ("remainingSeconds" in state and
                state["remainingSeconds"]-(time.perf_counter()-session.batch_started)<4):
            raise ValueError("剩余时间不足，奖励待选")
        x=center(len(store),len(store)-2+reward["index"])
        session.click(frame,x,610)
        selected=session.select_purchase(x)
        if selected is None or not session.selected_target(selected,reward["name"]):
            raise ValueError("奖励详情与目标不符，未确认")
        session.click(selected,x,675)
        _,_,after,post=_read(session,plan,card,store,"shop",before)
        if card["promotion"]["field"]==2:
            if survivor is None or post.get("mergeSurvivor")!=survivor:
                raise ValueError("奖励页与恢复商店后的留场位置不一致")
            report["mergeProof"]=[survivor,post["mergeSurvivor"]]
        slot=tr.new_slot(before,after)
        session.log(rewardReceipt=reward["name"],slot=slot,verified=True)
        return dict(report,op="buy",verified=True,rewardSlot=slot,post=post,beforeReward=sorted(before),
                    why="合成与奖励已核实，重读精锐位置和阵容")
    except (ValueError,KeyError) as exc:
        session.log(promotionFailed=str(exc))
        return dict(report,why=f"{exc}，停止操作，不重复点击")
