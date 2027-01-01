"""离线交叉检查观战结束帧与随后的 Pilot 留图。静态控制器拒绝任何输入。"""
from pathlib import Path
import re

from stronghold.autonomous.bounties import read_options, select
from stronghold.autonomous.game_state import GameState, new_round
from stronghold.autonomous.observations import read_layers, agreed_layers
from stronghold.live.local_turn import read


def pairs(root):
    from stronghold.autonomous.replay import _lines
    ends = root / "记录" / "end.jsonl"
    stamps = {}
    if not ends.is_file():
        return
    for event in _lines(ends):
        match = re.fullmatch(r"(?:ready-reviewed (\d+) watch|watch (\d+)(?: \d+)?|fight (\d+))", event[2])
        if match and re.fullmatch(r"\d{6}_\d+", event[1]):
            r = int(next(x for x in match.groups() if x))
            stamps[r] = event[0], ends.parent / (event[1]+".jpg")
    for r, (t, following) in sorted(stamps.items()):
        files = list(ends.parent.glob(f"watch_R{r:02d}_*_last.jpg"))
        matched = [p for p in files if re.fullmatch(r"watch_R\d+_\d+_last.jpg", p.name)
                   and 0 <= t - int(p.name.split("_")[2])/1e9 <= 12]
        if len(matched) == 1 and following.is_file():
            yield r, matched[0], following


def inspect(reader, image, r):
    from stronghold.live.live_vision import Vision, normalized
    from stronghold.live.watch import _result
    if r == 15:
        return _result(reader, image) or dict(screen="unknown")
    vision = Vision(reader)
    screen = vision.decision_overlay(normalized(image))
    if screen == "bounty":
        return dict(screen=screen, bounties=read_options(reader, image))
    if screen:
        return dict(screen=screen)
    h = vision.header(image)
    if h.get("round") != r+1 or not h.get("life") or not h.get("actualDifficulty"):
        return dict(screen="unknown")
    return dict(screen="rest", layers=read_layers(reader,image), **h)


def verify_geometry(reader, image, state, r):
    """单张图只验证可见占格和基本读数，不生成购买许可。"""
    from stronghold.live.live_vision import Vision
    from stronghold.live.review_resume import geometry
    from stronghold.live.roll_runner import refine
    from stronghold.live.trade_receipt import slots
    from stronghold.core.board import RULES
    try:
        view = Vision(reader).scan(image, shop_only=True)
        refine(reader,image,view)
        occupied = geometry(image, dict(state,round=r))
        remaining = state.get("maxBoard",RULES["maxBoard"]) - sum(bool(u.get("pos")) for u in state["roster"])
        return dict(matches=bool(view.get("screen") == "shop" and view.get("round") == r
                    and view.get("actualDifficulty") == state.get("actualDifficulty") and not view.get("issues")
                    and occupied == slots(state) and view.get("remaining") == remaining),
                    slots=sorted(occupied), remaining=view.get("remaining"), issues=view.get("issues"))
    except (ValueError,KeyError) as exc:
        return dict(matches=False,issues=[str(exc)])


def scan(directory):
    from stronghold.live.maa_reader import MaaReader
    from stronghold.live._cv import cv2
    from stronghold.autonomous.replay import local_state
    import numpy as np
    root = Path(directory).resolve()
    sources = list(pairs(root))
    if not sources:
        return []
    def decode(p):
        return cv2.imdecode(np.frombuffer(p.read_bytes(),dtype=np.uint8), cv2.IMREAD_COLOR)
    snapshots = root / "逐轮阵容.json"
    rosters = read(snapshots) if snapshots.exists() else {}
    rows = []
    with MaaReader(live=False) as reader:
        for r, one, two in sources:
            # last.jpg 是上一轮战斗末帧，不可将它充作新商店的第二帧。
            image = decode(two)
            b = inspect(reader, image, r)
            screen = b["screen"]
            entry = dict(after=r, images=[one.name,two.name], screen=screen, observation=b)
            s = local_state(rosters[str(r)]) if str(r) in rosters else None
            if screen == "rest":
                a = dict(layers=read_layers(reader, decode(one)))
                entry["endBattleLayers"] = a["layers"]
                entry["consistentAcrossPhases"] = agreed_layers(a,b,{})
                if s:
                    entry["geometry"] = verify_geometry(reader,image,s,r+1)
            elif screen == "bounty":
                if all(b["bounties"]) and len(b["bounties"]) == 3:
                    from stronghold.combat.bounty import ACTIONS
                    from stronghold.core.board import planner
                    entry["names"] = [planner.ENEMY[ACTIONS[k][0]]["name"] for k in b["bounties"]]
                if s:
                    g = GameState.start(s)
                    state = new_round(g.data,dict(round=r+1,coins=0,life=s["life"],
                                      level=s["level"],actualDifficulty=s["actualDifficulty"]))
                    result = select(state,b["bounties"])
                    entry.update(decision=result.action, candidates=result.candidates)
            elif screen == "result":
                entry["outcome"] = b
            rows.append(entry)
    return rows
