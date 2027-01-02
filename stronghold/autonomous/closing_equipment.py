"""收店后按实体逐件核对。背包槽是待核对的位置，成功穿戴必须有详情回执。"""
from copy import deepcopy

from stronghold.market.closing_shop import PROJECT, equipment_step


def pending_projection(s):
    due = s.get("projectionDue", ())
    if due:
        u = next((x for x in s["roster"] if x["uid"] == due[0]), None)
        if not u or u["elite"] or PROJECT not in u["equipment"]:
            raise ValueError("博士投影待核对名单发生变化")
        return dict(op="verifyProjection", uid=u["uid"], name=u["name"], item=PROJECT,
                    why="双帧核对投影消耗和本体精锐，不以跨轮代替晋升回执")


def preview(s, action, formation=None):
    """只生成唯一允许的结果，实机读取前不写回对局。"""
    checking = action["op"] == "verifyProjection"
    proposal = pending_projection(s) if checking else equipment_step(s, formation or {})
    if not proposal or any(proposal.get(k) != action.get(k) for k in ("op","uid","name","item","index")):
        raise ValueError("穿装对象、装备或槽位与新局面不符")
    after = deepcopy(s)
    unit = next(u for u in after["roster"] if u["uid"] == action["uid"])
    if checking:
        after["projectionDue"].pop(0)
        if not after["projectionDue"]:
            after.pop("projectionDue")
        unit["equipment"].remove(PROJECT)
        unit["elite"] = True
        # 投影只有晋升效果，不额外消耗两张卡池库存，也不发三选一。
        unit.setdefault("copies",1)
    else:
        after["inventory"].remove(action["item"])
        unit["equipment"].append(action["item"])
    return after, unit


def confirm(s, action, receipt, formation):
    from stronghold.live.identity import identify, key
    from stronghold.autonomous.game_state import location, require
    after, unit = preview(s, action, formation)
    proof = receipt.get("equipmentProof") or {}
    at = proof.get("at")
    require((tuple(at) if isinstance(at,list) else at)==location(unit) and proof.get("uid")==unit["uid"],
            "穿戴回执未指向原实体和落格")
    candidate = dict(unit, panelTier=(s.get("custom") or {}).get(unit["name"]))
    require(identify([candidate], proof.get("reading", {})) == key(unit), "装备或精锐档位未确认")
    return after


def execute(pilot, game, action):
    """只允许原装数量未满的单件穿戴，或上回合投影的只读复核。失败不重拖。"""
    import time
    from stronghold.autonomous.game_state import require
    from stronghold.core.board import Board
    from stronghold.live.auto_place import check_view, occupied, validate
    from stronghold.live.deploy_recovery import DeploymentGuard
    from stronghold.live.identity import identify, key
    from stronghold.live.placement import Verified
    from stronghold.strategy.move_plan import mechanic_slot
    from stronghold.strategy.reconstruction import observed
    s = game.data
    after, unit = preview(s, action, game.formation)
    uid = unit["uid"]
    before = next(u for u in s["roster"] if u["uid"] == uid)
    checking = action["op"] == "verifyProjection"
    loc = validate(s, pilot.map_profile)
    loc.update(mechanic_slot(s))
    board = Board(s["map"], s.get("closed",()), s.get("opened",()))
    loc.update({("Mon3tr",k):v for k,v in observed(s,board).items()})
    loc.update({("鸟笼",k):tuple(v) for k,v in enumerate(s.get("birdcages",()))})
    at = loc[uid]
    mover = Verified(pilot, board, (s["actualDifficulty"],s["round"],s["life"]))
    deadline = time.monotonic() + s.get("remainingSeconds",180)
    if checking:
        check_view(pilot,s,True)
        mover.click(check_view(pilot,s,True),(1073,674),.75)
    check_view(pilot,s,False)
    mover.guard = DeploymentGuard(s,deadline)
    occupied(mover,loc)
    def read(*versions):
        peers=[dict(u, panelTier=(s.get("custom") or {}).get(u["name"])) for u in versions]
        value=mover.read_copy(at,peers)
        return identify(peers,value),value
    if not checking:
        # 重入只认同格、同档、同名及完整装备集合。已有目标装备时直接查验，不重复拖动。
        sig,_=read(before,unit)
        if sig==key(unit) and any(u["uid"]!=uid and u["name"]==unit["name"] and key(u)==sig
                                  for u in s["roster"]):
            raise ValueError("已有同名同装备干员，未能证明本次穿装目标")
    if not checking and sig==key(before):
        require(not (pilot.work/"solo"/"PAUSE").exists(),"已请求暂停")
        require(deadline-time.monotonic()>6,"没有足够时间核实穿戴")
        mover.equip(action["index"],at,unit["name"],action["item"],expected_before=before["equipment"])
    sig,result=read(unit)
    require(sig==key(unit),"装备目标精锐或装备冲突")
    occupied(mover,loc)
    mover.guard = None
    frame = check_view(pilot,after,False)
    if checking:
        mover.click(frame,(1073,674),.75)
        check_view(pilot,after,True)
        check_view(pilot,after,True)
    return dict(verified=True,equipmentProof=dict(uid=uid,at=at,reading=result))
