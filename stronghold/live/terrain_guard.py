"""实战点击准备前，在当前帧重新找站位角标。不把计划当成实际落格。"""
import json
import re
from stronghold.core.board import Board, TILES, RULES, OPS, wall_warnings
from stronghold.core.terrain import blast_zone


def review_tiles(profile, r, occupied, stable=()):
    board = Board(profile["map"],profile.get("closed",()),profile.get("opened",()))
    blast = blast_zone(profile,board)
    exposed = sorted(occupied & blast)
    ore = sorted(p for p in occupied if board.grid[p]=="!")
    hidden = sorted(p for p in occupied if board.grid[p]=="g")
    issues = []
    if exposed and r <= 4:
        issues.append("前四回合优先全部移出炮击区")
    if set(ore).difference(stable):
        issues.append("核实活性源石每秒70真伤的治疗余量")
    if exposed and r > 4 and r < 9:
        issues.append("复核炮击区医疗覆盖与多人同时承伤")
    if r >= 9 and set(exposed).difference(stable):
        issues.append("炮击区未确认具备足够生存余量，需复核治疗与血量")
    return dict(round=r,map=board.key,artillery=exposed,bleed=ore,hidden=hidden,issues=issues)


def layout(pilot):
    """独立重排时可以提供含最新阵容的快照，无需重新启动或消费 D 牌单。"""
    from stronghold.strategy.end_turn import closing
    source = pilot.work / "state.json"
    if not source.is_file():
        raise ValueError("排阵需要当前局目录下的 state.json")
    s = json.loads(source.read_text(encoding="utf-8-sig"))
    s = s.get("state",s)
    result = closing(s)
    if not result or "review" in result:
        raise ValueError((result or {}).get("review","缺少可用阵容"))
    pilot.map_profile = map_profile(s)
    pilot.layout_hint = result
    return result


def map_profile(state):
    if state.get("map") not in TILES:
        raise ValueError("请先核对地图编号，例如 map m10")
    return {k:state[k] for k in ("map","closed","opened","artilleryCenters","maxBoard") if k in state}


def wall_review(board,r,occupied,expected):
    """角标只证明占格。仅用同图同回合的排阵提示角色风险，不将计划当成实测姓名。"""
    planned={}
    if expected.get("map")==board.key and expected.get("round")==r:
        planned={tuple(row[:2]):dict(pos=row[:2],name=row[2],elite=row[3])
                 for row in expected.get("field",[]) if len(row)>=4 and row[2] in OPS}
    issues=[]
    for p in sorted(board.walls & occupied):
        if p in planned:
            issues.extend("计划中的"+msg for msg in wall_warnings(board,[planned[p]]))
        elif board.key=="m05" and r<=5:
            issues.append(f"围墙{p}已占用，未确认姓名。此格不能阻挡，请核对镜匠等前排")
    return issues


def preflight(pilot, frame, reviewed=None):
    from stronghold.live.live_vision import Vision, markers, normalized, norm, skill_lit, shop_tab
    from stronghold.live.placement import marker
    from stronghold.live.pilot import emit, last_shop_warning
    v=Vision(pilot.reader)
    img=normalized(frame)
    if v.decision_overlay(img):
        raise ValueError("悬赏或决策尚未结束，请处理后重新核对指令与资金")
    header=v.header(frame)
    r=header["round"]
    label,_=v.text(frame,(1027,78,1130,107))
    tab,score=v.text(frame,(1051,664,1094,692))
    tab=shop_tab(v,img,tab if score>=.80 else "")
    if norm(label)!="准备就绪" and norm(tab) not in ("展开","收起"):
        if reviewed is not None or (r and header["actualDifficulty"]):
            raise ValueError("未确认准备按钮或备战视角，取消点击")
        return  # BP、自选、奖励等也可能有同坐标按钮
    if not r or not header["actualDifficulty"] or not header["life"]:
        raise ValueError("当前回合、难度或生命未确认")
    if reviewed is not None:
        if reviewed!=r or norm(label)!="准备就绪":
            raise ValueError("已复核回合或按钮不符，取消准备")
        return
    skill_issue=f"协议指令仍亮着，请核对是否使用 skill {r}" if skill_lit(img) else None
    profile=map_profile(pilot.map_profile)
    # 手动 scan 后即使已经收起商店调整站位，也不能丢失末店的提醒。
    pending=getattr(pilot,"shop_warning",None)
    if norm(tab)=="收起" and hasattr(pilot,"shop"):
        from stronghold.live.roll_runner import refine
        obs=v.scan(frame,shop_only=True)
        if obs.get("screen")=="shop":
            refine(pilot.reader,frame,obs)
            frozen=pilot.shop.freeze_state(frame)
            note=last_shop_warning(obs,frozen)
            if note and r<=4:
                pending=pilot.shop_warning=(r,note)
            elif note:
                emit(dict(reviewFreeze=note))
                pending=pilot.shop_warning=None
            elif frozen is True or not obs.get("issues"):
                pending=pilot.shop_warning=None
    shop_issue=pending[1] if pending and pending[0]==r else None
    board=Board(profile["map"],profile.get("closed",()),profile.get("opened",()))
    hint=getattr(pilot,"layout_hint",None) or {}
    expected=hint.get("expectedFormation",{})
    same=(expected.get("map")==board.key and expected.get("round")==r)
    summons=(hint.get("survival") or {}).get("summons") if same else None
    crystals=hint.get("reconstructions",[]) if same else []
    cages=hint.get("birdcages",[]) if same else []
    if board.key not in ("m04","m09","m10") and not profile.get("artilleryCenters") and not summons and not crystals and not cages:
        issues=[issue for issue in (shop_issue,skill_issue) if issue]
        if board.walls and (same or (board.key=="m05" and r<=5)):
            if norm(tab)=="展开":
                walls={p for p in board.walls if marker(img,board,p)}
            elif norm(tab)=="收起":
                walls={tuple(item["pos"]) for _,_,where,item in markers(img,board) if where=="board"}
            else:
                raise ValueError("未确认商店视角，待画面稳定后再检查围墙")
            issues.extend(wall_review(board,r,walls,expected))
        if issues:
            raise ValueError("、".join(issues)+f"。请展开商店重新 scan，或复核后输入 ready-reviewed {r}")
        return
    if norm(tab)=="展开":
        occupied={p for p,t in board.grid.items() if t not in "#_X" and marker(img,board,p)}
        counter=(1013,500,1149,529)
    elif norm(tab)=="收起":
        occupied={tuple(item["pos"]) for _,_,where,item in markers(img,board) if where=="board"}
        counter=(1013,441,1149,466)
    else:
        raise ValueError("未确认商店视角，待画面稳定后再检查")
    # 只扣除相同回合中已核实且画面仍有角标的重构体。候选坐标不能证明部署成功。
    for cage in cages:
        if tuple(cage) not in occupied:
            raise ValueError("鸟笼位置变化，需要复核")
        occupied.remove(tuple(cage))
    for crystal in crystals:
        p=tuple(crystal.get("pos") or ())
        if crystal.get("status")!="placed" or p not in occupied:
            raise ValueError("Mon3tr 重构体尚未核实落格或占位变化，请复核后重新排阵")
        occupied.remove(p)
    matched=same and occupied=={tuple(row[:2]) for row in expected["field"]}
    stable={tuple(row["pos"]) for row in hint.get("terrain",{}).get("exposed",[])
            if matched and row["stable"] and not row["unsafe"]}
    report=review_tiles(profile,r,occupied,stable)
    report["issues"].extend(wall_review(board,r,occupied,expected))
    if matched and summons:
        # 角标只能核对占用，不能证明同格干员身份、朝向和装备正确。
        report["summonCheck"]={k:summons[k]["pos"] for k in ("normal","flood") if summons.get(k)}
        danger={tuple(cell["pos"]) for k in ("normal","flood")
                for cell in (summons.get(k) or {}).get("cells",[]) if cell["lethal"]}
        if danger:
            report["issues"].append(f"械的召唤格{sorted(danger)}有干员扛不住量变之械首击，请复核")
    if shop_issue:
        report["issues"].append(shop_issue+"，展开商店重新 scan 可更新状态")
    if skill_issue:
        report["issues"].append(skill_issue)
    remain,score=v.text(frame,counter)
    count=re.search(r"剩余可放置角色\D*([0-8])$",remain)
    if not count or score<.70 or len(occupied)+int(count[1])!=profile.get("maxBoard",RULES["maxBoard"]):
        report["issues"].append("角标人数与剩余部署位未核实，请收起商店并重新检查")
    if same and not matched:
        report["issues"].append("实际站位与本回合排阵目标不同，请核对落格")
    if not occupied:
        report["issues"].append("未能确认在场干员角标")
    emit(dict(preflight=report))
    if report["issues"]:
        raise ValueError("、".join(report["issues"])+f"。已取消点击，调整后再准备，人工复核后可单独输入 ready-reviewed {r}")
