"""纯评分状态机。观察和执行由端口提供，控制器本身不依赖 Maa 或语言模型。"""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from time import monotonic, time
from typing import Protocol

from stronghold.autonomous.game_state import Conflict, GameState, new_round, require
from stronghold.autonomous.decision import Decision, review, score_shop, shop_view
from stronghold.core.planner import from_state
from stronghold.live.identity import deployment_checks, verifiable
from stronghold.live.local_turn import atomic, pack
from stronghold.strategy.end_turn import closing, wave
from stronghold.strategy.opening_roster import recommend
from stronghold.strategy.position_guard import ready_check


class Port(Protocol):
    def observe(self, game: GameState) -> tuple[dict, dict]: ...
    def execute(self, game: GameState, decision: Decision) -> dict: ...


def opening_plan(profile):
    """BP 已确认后的自带干员和优先路线。未点选前不可当作持牌。"""
    from stronghold.strategy.team_routes import select
    picks = recommend(profile)
    if picks["op"] == "check":
        return review("opening", "、".join(picks["review"]))
    state = dict(profile, mode="个人20", custom=picks["custom"], round=1, level=1,
                 life=profile.get("life", 23), coins=0, roster=[], active={}, layers={}, store=[])
    routes = select(state)
    action = dict(op="opening", custom=picks["custom"], routes=routes["picks"][:2],
                  why="按可用盟约和自带干员重算本局路线")
    if "莫菲丝" in picks["custom"]:
        from stronghold.strategy.miracle import market
        from stronghold.strategy.victoria import candidates
        action["victoria"] = candidates(state,market(state))
    return Decision(action)


def _overlay(game, first, obs):
    """悬赏和随机弹窗独立处理。看不清选项时保留整个界面，不点穿到商店。"""
    screen = obs.get("screen")
    if screen in ("bounty", "decision", "secretShop", "reward", "unspent", "upgradePending"):
        if screen == "bounty" and game.phase == "transition" and obs.get("bounties"):
            from stronghold.autonomous.bounties import select
            s = game.data
            r = s["round"] + 1
            require(first.get("bounties") == obs["bounties"] and
                    all(f.get("round") in (None, r) for f in (first, obs)), "两帧悬赏信息不一致")
            require(not s.get("selectedBounty"), "本次悬赏已提交，不能重复选择")
            # 入口处生命值和资金被遮挡，沿用上一轮的已知生命，绝不预支悬赏奖金。
            before = new_round(s, dict(round=r, coins=0, life=s["life"], level=s["level"],
                                       actualDifficulty=s["actualDifficulty"]))
            return select(before, obs["bounties"])
        return review("overlay", f"{screen} 需要核实选项和结算")


def coverage_gaps(s, formation):
    """只拦截可在当前落格上确定的缺口。未预览时的候选波次只提示，不代替实测。"""
    coverage = formation.get("laneSupport") or {}
    air, ground = coverage.get("air"), coverage.get("ground")
    gaps = []
    if any(not p.get("shooters") for p in coverage.get("flightPaths", ())):
        if coverage.get("uncertainAir"):
            gaps.append("飞行特训预览未能核实且候选空路缺少火力，开战前复核")
        else:
            gaps.append("已查明空路缺少对空火力，先换上能命中航线的干员")
    if air and not ground and not air.get("end") and (
            s.get("groups") or s.get("seen", {}).get(str(s["round"]))):
        gaps.append("已知空路，蓝门前最后一格没有独立对空火力")
    if ground and ground.get("observed") and s["life"] <= 3:
        if not ground.get("rear"):
            gaps.append("生命见底，缺少能独立接敌的尾防，检查整备区二挡")
        elif not ground.get("rearFire"):
            gaps.append(f"尾防{tuple(ground['rear'])}迎敌格缺少其他输出覆盖")
    for item in (formation.get("survival") or {}).get("web", ()):
        if item["core"] and not item["rescuers"]:
            gaps.append(f"{item['name']}{tuple(item['pos'])}被捆后没有其他攻击手能解网")
    return gaps


def placement(s):
    if not s.get("roster"):
        return review("placement", "没有可部署的干员")
    if s["round"] >= 14 and s["round"] not in from_state(s).leaders:
        return review("boss", "没有核实本轮首领，禁止沿用上一轮领袖")
    layout = closing(s)
    if not layout or layout.get("review") or not layout.get("units"):
        return review("placement", (layout or {}).get("review", "未能排出可用阵容"))
    conflict = deployment_checks(s["roster"],layout["steps"],{u[0] for u in layout["units"]})
    gaps = coverage_gaps(s, layout)
    if conflict and not verifiable(s["roster"], conflict, s.get("custom")):
        choice = review("identity", "同名副本的精锐、装备或调位身份需核对，未调位", names=conflict)
    elif layout["risk"][-1] == "高危" or gaps:
        support = layout.get("laneSupport") or {}
        reasons = gaps or ["重新排阵后仍为高危，需补强或复核敌人路径"]
        if (ground := support.get("ground")) and ground.get("unhealedFront"):
            reasons.append("第一接敌点缺少直接治疗")
        choice = review("survival", "。".join(reasons), coverage=support, units=layout["units"])
    elif any(u.get("status") == "withdraw" for u in layout.get("reconstructions", ())):
        from stronghold.autonomous.recall import propose
        recall = propose(s, layout)
        choice = Decision(recall) if recall else review(
            "placement", "须先核实 Mon3tr 和重构体召回，再按实际空格重排，尚未调位",
            summons=layout["reconstructions"], units=layout["units"])
    else:
        choice = Decision(dict(op="place", units=layout["units"], why="按完整持牌计算站位和换位顺序"))
        if conflict:
            choice.action.update(checkCopies=conflict, why="先双帧核实同名详情，按实际身份重算调位并复核落点")
    choice.payload["formation"] = layout
    choice.context = dict(risk=layout["risk"], moves=layout["moves"], flags=layout.get("flags", []),
                          units=layout["units"])
    if layout.get("courtyard"):
        choice.context["courtyard"]=layout["courtyard"]
    if layout.get("victoria"):
        choice.context.update(victoria=layout["victoria"],gearPlan=layout.get("gearPlan",[]))
    return choice


def readiness(s, formation):
    """在经过实名、落格和朝向回执的阵容上复算，假想阵容的购买分不能替代核实。"""
    if not formation or not formation.get("expectedFormation"):
        return review("placement", "缺少本轮部署回执")
    from stronghold.strategy import victoria
    if formation.get("courtyard"):
        from stronghold.strategy.courtyard import ARCHER, ORB
        from stronghold.strategy.operator_traits import equipment_names, extra_bond
        goal=formation["courtyard"].get("transfer")
        if goal and (goal["ready"] or goal.get("verify")):
            actor=next((u for u in s["roster"] if u["name"]==ARCHER and u.get("uid")==goal["uid"]),None)
            if actor and extra_bond(actor)!=goal["bond"]:
                kit=equipment_names(actor.get("equipment"))+equipment_names(s.get("inventory"))
                from stronghold.market.closing_shop import transfer_step
                if ORB in kit and goal["material"] in kit and not transfer_step(s,formation):
                    return review("equipment",f"核对空弦#{goal['uid']}转{goal['bond']}的组件和落点",
                                  gearPlan=[goal])
    if victoria.enabled(s):
        toy=victoria.TOY in victoria.equipment_names(s.get("inventory"))
        if s.get("victoriaPending") or formation.get("gearPlan") or toy:
            why="核对洛洛制造、干员赠品及装备落点，未确认的装备不计入穿装人数"
            if toy:
                why+="。先确认使用见钱眼开玩偶，下轮以实收余额为准"
            return review("equipment",why,gearPlan=formation.get("gearPlan",[]),
                          gifts=s.get("victoriaPending",0),consume=[victoria.TOY] if toy else [])
    if s["coins"] or s["free"]:
        return review("funds", "仍有余额或免费刷新，先确认末店，不自动点击余款确认框")
    lanes, spec, *_ = wave(s)
    audit = ready_check(dict(s, postMoveVerified=True), formation["expectedFormation"], lanes, spec)
    issues = list(audit["issues"])
    issues.extend(coverage_gaps(s, formation))
    if not formation.get("risk") or formation["risk"][-1] == "高危":
        issues.append("阵容风险未通过")
    if formation.get("unblocked") or formation.get("backlineFirst") or formation.get("wallStranded"):
        issues.append("存在漏路、后排接敌或围墙阻挡问题")
    if any(v.get("status") != "placed" for v in formation.get("reconstructions", [])):
        issues.append("重构体尚未确认")
    if s["round"] >= 14:
        if s["round"] not in from_state(s).leaders:
            issues.append("首领编号待确认")
        mobile=formation.get("movingBoss")
        if mobile:
            stop=(formation.get("contacts") or {}).get(mobile.get("lane"))
            if (not mobile.get("estimatedContact") or not stop or not stop[2]
                    or stop[0]!=mobile.get("blocker")):
                issues.append("移动首领的第一阻挡位与预计接敌点不符")
        from stronghold.market.closing_shop import established
        if established(s):
            for u in formation.get("finishers",()):
                if u["name"]=="维什戴尔" and (not u.get("agile") or u["uid"] not in formation.get("precisionTargets",())):
                    issues.append("维什戴尔未同时吃到灵巧与三精准")
        if not formation.get("finishers") or not all(v.get("hit") for v in formation["finishers"]):
            issues.append("首领不在终端输出范围内或未确认终端")
        summons = (formation.get("survival") or {}).get("summons") or {}
        if any(c.get("lethal") for key in ("normal", "flood") for c in (summons.get(key) or {}).get("cells", [])):
            issues.append("械的召唤可能击杀关键干员")
    if issues:
        return review("placement", "、".join(dict.fromkeys(issues)))
    from stronghold.market.closing_shop import equipment_step
    equip=equipment_step(s,formation)
    if equip:
        if s.get("remainingSeconds",99)<12:
            return review("equipment","核验穿戴剩余时间不足",gearPlan=[equip])
        return Decision(equip)
    return Decision(dict(op="ready", why="费用、落格、前排与首领覆盖已核对，仍需实机战前检查"))


def _choose(game, frames):
    if game.phase == "finished":
        return Decision(dict(op="finished", **game.result))
    if game.pause or game.pending:
        return review("handoff", (game.pause or {}).get("why", "有待确认操作，不能自动重发"))
    s = game.data
    if game.phase in ("deploy","ready") and s.get("remainingSeconds", 99) < 4:
        return review("timeout", "剩余时间不足，先复核当前阶段")
    if game.phase in ("shop", "transition"):
        require(frames and len(frames) == 2, "未获得完整的双帧")
        a, b = frames
        require(isinstance(a, dict) and isinstance(b, dict) and a is not b,
                "需要两帧独立的有效观察")
        require(a.get("screen") == b.get("screen"), "两帧界面不一致")
        panel = _overlay(game, a, b)
        if panel:
            return panel
        if game.phase == "transition":
            from stronghold.autonomous.observations import agreed_layers
            b = dict(b, layers=agreed_layers(a, b, s["layers"]))
            fresh = new_round(s, b)
            shop_view(fresh, a, b)
            return Decision(dict(op="arrive", why="本轮敌情和店面作废，新一轮休整已确认"),
                            context=dict(observedLayers=b["layers"]), payload=dict(view=b))
        if (s.get("autoScout") is True and (s["round"]>=5 or "飞行" in s.get("types",()))
                and not s.get("scouted")
                and not s.get("seen",{}).get(str(s["round"])) and not b.get("protocolSkill")
                and not b.get("frozen") and s.get("remainingSeconds",99)>=12):
            shop_view(s,a,b)
            return Decision(dict(op="scout",why="核对当轮敌人预览，按实际可出波次排阵"),
                            payload=dict(reference=b))
        if s["round"] >= 14 and s["round"] not in from_state(s).leaders:
            return review("boss", "未确认本回合首领，先读取预览")
        if s.get("projectionDue"):
            from stronghold.autonomous.closing_equipment import pending_projection
            shop_view(s,a,b)
            if s.get("remainingSeconds",99)<10:
                return review("equipment","核对投影晋升的时间不足")
            return Decision(pending_projection(s))
        return score_shop(game, a, b)
    if game.phase == "deploy":
        return placement(s)
    if game.phase == "ready":
        return readiness(s, game.formation)
    if game.phase == "battle":
        return Decision(dict(op="watch", why="已核实进入战斗，只读等待下一轮或结算"))
    return review("phase", "未知阶段，保留当前画面")


def choose(game, frames=()):
    """供回放、AI 或本地控制器调用。无输入副作用，不写断点。"""
    try:
        decision = _choose(game, frames)
    except Conflict as exc:
        decision = review("recognition", str(exc))
    except (ValueError, KeyError, IndexError) as exc:
        decision = review("data", f"局面或规则不完整，{exc}")
    decision.action.update(revision=game.revision, round=game.data["round"])
    return decision


class Controller:
    def __init__(self, game, directory=None):
        self.game = game
        self.directory = Path(directory) if directory else None

    def _save(self):
        if self.directory:
            self.game.save(self.directory / "checkpoint.json")

    def _log(self, entry):
        if self.directory:
            self.directory.mkdir(parents=True, exist_ok=True)
            with (self.directory / "decisions.jsonl").open("a", encoding="utf-8") as stream:
                print(pack(dict(entry, time=time())), file=stream)

    def _handoff(self, kind, why, entry):
        self.game.pause = dict(category=kind, why=why)
        self._save()
        entry.update(status="review", category=kind, why=why)
        if self.directory:
            # 断点仍只从 checkpoint.json 恢复。另存失败前的已核实状态供离线复测。
            if kind not in ("manual","handoff"):
                file = self.directory / "reviews" / f"R{self.game.data['round']:02d}_{self.game.revision:04d}.json"
                if not file.exists():
                    file.parent.mkdir(parents=True, exist_ok=True)
                    self.game.save(file)
            packet = dict(revision=self.game.revision, phase=self.game.phase, state=self.game.data,
                          pending=self.game.pending, review=self.game.pause,
                          decision=entry.get("action"), candidates=entry.get("candidates",[]))
            if "placement" in entry:
                packet["placement"] = entry["placement"]
            atomic(self.directory / "handoff.json", packet)
        self._log(entry)
        return entry

    def tick(self, port, *, preview=False):
        """一次核对、一次选择、至多一笔事务。写入未完成标记以后才允许调用执行器。"""
        g = deepcopy(self.game) if preview else self.game
        entry = dict(round=g.data["round"], phase=g.phase, revision=g.revision, started=time())
        start = monotonic()
        try:
            g.update_time()
            frames = ()
            if g.phase in ("shop", "transition") and not (g.pause or g.pending):
                frames = port.observe(g)
            g.update_time()
            choice = choose(g, frames)
            act = choice.action
            entry.update(choice.public(), decisionMs=round((monotonic() - start) * 1000, 2))
            if isinstance(frames,(tuple,list)) and frames and isinstance(frames[-1],dict) and frames[-1].get("recovery"):
                entry["recovery"] = frames[-1]["recovery"]
            if preview or act["op"] == "finished":
                return dict(entry, status="preview" if preview else "finished")
            if act["op"] == "review":
                return self._handoff(act["category"], act["why"], entry)
            if g.phase == "shop":
                # 只在验证通过后挂入本次双帧，防止用旧店评分、再对新店执行。
                g.data = shop_view(g.data, *frames)
                if "remainingSeconds" in g.data:
                    cutoff = time() + g.data["remainingSeconds"]
                    g.deadline = min(g.deadline, cutoff) if g.deadline is not None else cutoff
            g.update_time()
            if g.phase in ("shop","deploy","ready") and g.data.get("remainingSeconds",99)<4:
                return self._handoff("timeout","决策后剩余时间不足，本次不执行",entry)
            g.issue(act)
            self._save()
            if act["op"] in ("close", "arrive"):
                receipt = dict(verified=True, view=choice.payload.get("view"))
            else:
                receipt = port.execute(deepcopy(g), choice)
            require(isinstance(receipt, dict), "执行器未返回回执")
            receipt = dict(dict(revision=act["revision"], op=act["op"]), **receipt)
            g.commit(receipt)
            if act["op"]=="scout":
                entry["scout"]=dict(seen=receipt["seen"],accepted=g.data.get("scouted"),
                                    note=receipt.get("note"))
            if receipt.get("copyProof"):
                entry.update(copyProof=receipt["copyProof"], corrected=receipt.get("corrected",[]))
            if receipt.get("equipmentProof"):
                entry["equipmentProof"]=receipt["equipmentProof"]
            if receipt.get("recallProof"):
                entry["recallProof"]=receipt["recallProof"]
            if receipt.get("mergeProof"):
                entry["mergeProof"]=receipt["mergeProof"]
        except (RuntimeError, ValueError, OSError, KeyError, IndexError, TypeError) as exc:
            kind = "receipt" if g.pending else "recognition"
            if preview:
                return dict(entry, status="review", category=kind, why=str(exc))
            if (g.pending or {}).get("op") == "place":
                evidence = getattr(port,"placement_review",None)
                if (isinstance(evidence,dict) and evidence.get("revision")==g.revision
                        and evidence.get("round")==g.data["round"] and evidence.get("checkOnly") is True):
                    entry["placement"] = deepcopy(evidence)
            return self._handoff(kind, str(exc), entry)
        self._save()
        entry.update(status="finished" if g.result else "verified", after=g.stats(),
                     nextPhase=g.phase, elapsed=round(monotonic()-start, 3))
        if g.result:
            entry["result"] = g.result
        self._log(entry)
        return entry

    def run(self, port, *, steps=1500, until_round=None, notify=None):
        """自然终点为结果、复核或主动暂停。每次进入下一轮都重建商店观察。"""
        require(type(steps) is int and 1 <= steps <= 1500, "单次运行步数必须在 1 到 1500 之间")
        for _ in range(steps):
            if self.directory and (self.directory / "PAUSE").exists():
                return self._handoff("manual", "收到暂停标记，交回 Pilot", dict(phase=self.game.phase))
            last = self.tick(port)
            if notify:
                notify(last)
            if last["status"] in ("review", "finished"):
                return last
            if until_round and self.game.data["round"] > until_round:
                return dict(last, status="roundEnd")
        return dict(last, status="stepLimit")
