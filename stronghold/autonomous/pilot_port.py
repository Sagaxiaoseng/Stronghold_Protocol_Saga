"""Pilot 的可选本地控制口。只通过原有 Maa 会话、商店事务和实名调位执行。"""
from __future__ import annotations

from copy import deepcopy
import time

from stronghold.autonomous.controller import Controller
from stronghold.autonomous.decision import score_shop, shop_view
from stronghold.autonomous.game_state import GameState, Conflict, new_round, require
from stronghold.core.board import RULES
from stronghold.live.local_turn import read
from stronghold.live.review_resume import geometry, same_view
from stronghold.live.terrain_guard import map_profile
from stronghold.market.roll_policy import names

COMMANDS = ("solo status", "solo preview", "solo step", "solo round", "solo run", "solo sync")


def load_profile(path):
    """先从明确给出的文件预载。跨进程断点不能自动控制新的窗口。"""
    raw = read(path)
    require(isinstance(raw, dict), "开局文件应为 JSON 对象")
    if "schema" in raw and "data" in raw:
        game = GameState.restore(path)
        require(game.phase != "finished", "旧局已结束，不能导入为进行中的断点")
        game.pause = dict(category="manual", why="跨会话导入，需要核对新画面和完整名单")
        return game
    state = raw.get("state", raw)
    require(isinstance(state,dict) and all(k in state for k in ("map","protocol","bans","types","custom")),
            "开局文件缺少地图、协议、禁用、特训或自带名单")
    if "roster" in state:
        GameState.start(state)
    else:
        require(state.get("round",1) == 1, "只有首轮可使用空场配置")
        map_profile(state)
        from stronghold.autonomous.controller import opening_plan
        proposal = opening_plan(state)
        require(proposal.action["op"] != "review", proposal.action["why"])
    return state


class Single:
    """同一事务的最后一次复核。禁止从文件直接指定购买坐标或跳过双帧。"""
    def __init__(self, game, decision):
        self.game = game
        self.max_uid = game.max_uid
        self.action = decision.action

    def verify(self, plan, first, second):
        new = score_shop(self.game, first, second)
        for key in ("op", "slot", "name", "cost", "promotion", "cycle", "spaceSale", "freezeAfter"):
            require(new.action.get(key) == self.action.get(key), "提交前统一评分变化")
        return new.payload["card"]

    def after_space(self, plan, first, second):
        """预演与真实腾位共用原来的单步评分。无法复现目标就停，不接着卖。"""
        from stronghold.autonomous.decision import _score
        state=shop_view(plan["economyState"], first, second)
        turn=dict(self.game.turn,sales=self.game.turn["sales"]+1)
        result=_score(state,plan,first,second,turn)
        if result.action.get("op")!="buy" or result.action.get("spaceSale"):
            return dict(op="review",why="腾位后原目标不再单独领先")
        return result.payload["card"]


def _observation(pilot, state, *, transition=False):
    from stronghold.live.trade_receipt import slots
    from stronghold.live.upgrade import _price, column
    pilot.before_input()
    frame, obs = pilot.shop.scan()
    obs = dict(obs)
    if transition and obs.get("screen") == "bounty":
        from stronghold.autonomous.bounties import read_options
        obs["bounties"] = read_options(pilot.reader, frame)
    if obs.get("screen") != "shop":
        return obs
    obs["frozen"] = pilot.shop.freeze_state(frame)
    if obs.get("round") and obs.get("level") and not obs.get("issues"):
        current = dict(state, round=obs["round"])
        try:
            seen = geometry(frame, current)
        except ValueError:
            from stronghold.live.review_resume import missing_summon,birdcages
            candidate = missing_summon(frame,current,obs)
            if candidate:
                obs["reconstructions"] = candidate
            elif not current.get("birdcages") and (cages:=birdcages(frame,current)):
                obs["birdcages"]=cages
            else:
                raise
            seen = geometry(frame,dict(current,**{k:obs[k] for k in ("reconstructions","birdcages") if k in obs}))
        require(seen == slots(state), "整备区与断点不符，需重新核对实名名单")
        if obs["level"] < 6:
            obs["upgradeCost"] = _price(pilot, frame, column(obs["level"]))
        if hasattr(frame, "shape") and callable(getattr(type(pilot.shop), "refresh_quote", None)):
            cost, free = pilot.shop.refresh_quote(frame)
        else:
            cost = pilot.shop.price(frame, dict(op="roll"), len(obs["store"]))
            free = 0 if cost else max(1, state.get("free", 0))
        if cost is not None:
            obs["free"] = free
        if transition and obs["round"] == state["round"] + 1:
            from stronghold.autonomous.observations import read_layers
            obs["layers"] = read_layers(pilot.reader, frame)
    return obs


class PilotPort:
    def __init__(self, pilot):
        self.pilot = pilot
        self.placement_review = None

    def observe(self, game):
        from stronghold.autonomous.recovery import consensus
        last = None
        history = []
        for attempt in range(3):
            try:
                state = dict(game.data, free=0) if game.phase == "transition" else game.data
                frames = tuple(_observation(self.pilot, state, transition=game.phase=="transition")
                               for _ in range(2))
                a, b = frames
                if a.get("screen") == b.get("screen") and b.get("screen") in (
                        "bounty", "decision", "secretShop", "reward", "unspent", "upgradePending"):
                    return frames
                history.extend(frames)
                (a,b), evidence = consensus(history, expected=None if game.phase=="transition" else state["coins"])
                expected = new_round(game.data, b) if game.phase == "transition" else game.data
                shop_view(expected, a, b)
                if attempt or evidence or b.get("reconstructions"):
                    b = dict(b, recovery=dict(rechecks=attempt, evidence=evidence,
                                              summons=b.get("reconstructions", [])))
                return a,b
            except (ValueError, KeyError) as exc:
                # 占格或详情读取中断后，不跨越未确认画面复用之前的观察。
                if len(history)<2*(attempt+1):
                    history.clear()
                last = exc
                if attempt < 2:
                    time.sleep(.22)
        raise Conflict(f"三次只读重扫后仍有分歧，{last}")

    def _shop(self, game, choice):
        pilot, s = self.pilot, game.data
        key = choice.action["op"]
        ref = choice.payload["reference"]
        report = pilot.shop.run(s, choice.payload["order"], reference=ref, single=Single(game, choice))
        after = pilot.shop.latest
        require(report.get("verified") is True and report.get("op") == key and after,
                report.get("why") or "交易回执不完整")
        if report.get("pendingFreeze"):
            after["pendingFreeze"] = report["pendingFreeze"]
        return dict(verified=True, state=after, sales=report.get("spaceSales", []),
                    reward=report.get("rewardName"),mergeProof=report.get("mergeProof"))

    def _income(self, game, action):
        from stronghold.live.upgrade import upgrade
        from stronghold.live.pilot import append
        pilot, s = self.pilot, game.data
        r = s["round"]
        expected = dict(s)
        if action["op"] == "skill":
            pilot.use_skill(pilot.reader.capture(), 1111, 189, r)
            time.sleep(1.4)
            expected.update(commandUsed=True, commandReady=False)
        else:
            receipt = upgrade(pilot, r, s["level"], action["cost"])
            require(receipt.get("verified"), "升本未确认")
            append(pilot.records / "upgrades.jsonl", dict(receipt, time=time.time()))
            expected.update(level=receipt["level"], coins=receipt["coins"], upgradeCost=None)
        a, b = (_observation(pilot, expected) for _ in range(2))
        if action["op"] == "skill":
            expected["coins"] = b.get("coins")
        expected["store"] = []
        post = shop_view(expected, a, b)
        old, now = names(s["store"]), names(post["store"])
        require(now == ["-"] * (len(now)-len(old)) + old and len(now) >= len(old), "升本或技能改变了原店商品")
        return dict(verified=True, state=post)

    def _deploy_source(self, game, act):
        from stronghold.core.board import Board
        from stronghold.live.auto_place import check_view, validate, occupied
        from stronghold.live.deploy_recovery import DeploymentGuard
        from stronghold.live.placement import UnclearLanding, Verified
        pilot, s = self.pilot, game.data
        deadline = time.monotonic() + s.get("remainingSeconds",180)
        board = Board(s["map"], s.get("closed",()), s.get("opened",()))
        loc = validate(s,pilot.map_profile)
        target = tuple(act["pos"])
        require(loc[act["uid"]] == act["slot"] and target not in loc.values(), "调入前占格已变化")
        mover = Verified(pilot, board, (s["actualDifficulty"], s["round"], s["life"]))
        check_view(pilot,s,True)
        mover.click(check_view(pilot,s,True),(1073,674),.75)
        check_view(pilot,s,False)
        mover.guard=DeploymentGuard(s,deadline)
        occupied(mover,loc)
        require(not (pilot.work / "solo" / "PAUSE").exists(), "已请求暂停")
        try:
            result = mover.move(act["slot"],target,act["name"],act["facing"])
        except UnclearLanding:
            if not mover.guard.attempted:
                raise
            result = mover.guard.recover(mover, loc, act["uid"], target, None,
                                         {u["uid"]:u for u in s["roster"]}, set(), act["facing"])
        require(result.get("verified") and result.get("facing") == act["facing"]
                and result.get("at") == target, "调入未核实")
        loc[act["uid"]] = target
        occupied(mover,loc)
        after = deepcopy(s)
        u = next(u for u in after["roster"] if u["uid"] == act["uid"])
        u.update(pos=list(target),facing=act["facing"])
        u.pop("slot")
        mover.guard=None
        mover.click(check_view(pilot,after,False),(1073,674),.75)
        frames = self.observe(GameState.start(after))
        return dict(verified=True,state=shop_view(after,*frames))

    def _bounty(self, game, choice):
        from stronghold.autonomous.bounties import COLUMNS, read_options, selected
        pilot, act = self.pilot, choice.action
        slot, key = act["slot"], act["effect"]
        frame, header = pilot.shop.scan()
        require(header.get("screen") == "bounty" and read_options(pilot.reader, frame) == choice.payload["options"]
                and choice.payload["options"][slot-1] == key, "悬赏原位确认失败")
        pilot.before_input()
        x = COLUMNS[slot-1]
        pilot.click(frame, x+45, 312)
        time.sleep(.6)
        for _ in range(2):
            frame, hdr = pilot.shop.scan()
            require(hdr.get("screen") == "bounty" and selected(pilot.reader, frame, slot, key),
                    "未确认所选悬赏的敌人和确认按钮，停止提交")
        pilot.before_input()
        require(not (pilot.work / "solo" / "PAUSE").exists(), "已请求暂停")
        pilot.click(frame, x+115, 460)
        # 切换战场、悬赏收起和商店展开可能相差数秒。提交后只读，不再点击第二次。
        deadline = time.monotonic() + 7
        last = None
        for delay in (.74,.18,.22,.28,.32,.4,.5,.55,.65,.7,.74,.8,.84):
            if time.monotonic() >= deadline:
                break
            time.sleep(delay)
            pilot.before_input()
            require(not (pilot.work / "solo" / "PAUSE").exists(), "已请求暂停")
            _, view = pilot.shop.scan()
            if view.get("screen") not in ("shop", "bounty", "shopClosed", None):
                break
            if view.get("screen") != "shop" or view.get("issues"):
                last = None
                continue
            require(view.get("round") == act["targetRound"]
                    and view.get("actualDifficulty") == game.data["actualDifficulty"],
                    "悬赏后回合或难度变化，禁止再次提交")
            if last is not None and same_view(last,view):
                return dict(verified=True, effect=key, round=act["targetRound"])
            last = view
        raise Conflict("未确认悬赏后的普通商店，禁止再次提交")

    def execute(self, game, decision):
        self.placement_review = None
        pilot = self.pilot
        pilot.before_input()
        s = game.data
        action, op = decision.action, decision.action["op"]
        require(game.pending == action, "没有对应的待执行操作")
        require(not (pilot.work / "plan.json").exists(), "检测到新外部计划，停止本地控制")
        require(not (pilot.work / "solo" / "PAUSE").exists(), "已请求暂停")
        if op in ("roll", "buy", "freeze"):
            return self._shop(game, decision)
        if op in ("equip", "verifyProjection"):
            from stronghold.autonomous.closing_equipment import execute
            return execute(pilot, game, action)
        if op == "recall":
            from stronghold.autonomous.recall import execute
            return execute(pilot, game, decision)
        if op == "scout":
            from stronghold.autonomous.scout import observe_preview
            return observe_preview(pilot, game.data, decision.payload["reference"])
        if op == "bounty":
            return self._bounty(game, decision)
        if op == "deploySource":
            return self._deploy_source(game, action)
        if op in ("skill", "upgrade"):
            return self._income(game, action)
        if op == "place":
            from stronghold.live.auto_place import execute
            hint = decision.payload["formation"]
            pilot.layout_hint = hint
            pilot.placement_report = {}
            reply = None
            try:
                reply = execute(pilot, s, from_shop=True, repair_turns=True,check_names=action.get("checkCopies",()))
            except (RuntimeError,ValueError,OSError,KeyError,IndexError,TypeError) as exc:
                # 即使最后一次扫描或输入守卫中止，也留下前缀证据，不能用未完成的状态提交。
                reply = dict(pilot.placement_report, op="review", why=str(exc))
                raise
            finally:
                if reply is not None and reply.get("target") == action.get("units") and action.get("units"):
                    # 供接管者只读核对。最终事务提交前，不改动 checkpoint 中的名单。
                    fields = ("progress", "inFlight", "pendingCheck", "corrected", "uncertain", "turns",
                              "rangeFacing", "occludedFacing", "equivalentFacing", "reserveProof")
                    self.placement_review = dict(revision=game.revision, round=s["round"], checkOnly=True,
                                                 **{k:deepcopy(reply[k]) for k in fields if k in reply})
                if hasattr(pilot,"records") and reply is not None:
                    from stronghold.live.pilot import append
                    append(pilot.records / "solo_placement.jsonl",dict(time=time.time(),round=s["round"],
                           revision=game.revision,**reply))
            require(reply.get("op") == "placed", reply.get("why") or "未完成实名排阵")
            return dict(verified=True, state=read(pilot.work / "placed_state.json"), formation=hint,
                        reserveProof=reply.get("reserveProof"), copyProof=reply.get("copyProof"),
                        corrected=reply.get("corrected",[]))
        if op == "ready":
            from stronghold.live.ready import ready
            pilot.layout_hint = game.formation
            out = ready(pilot, s["round"], reviewed=False)
            require(out["screen"] == "battle", out.get("why") or "开战未确认")
            return dict(verified=True, screen="battle")
        if op == "watch":
            from stronghold.live.watch import watch
            from stronghold.live.pilot import append
            begin = time.time()
            out = watch(pilot, s["round"], entered=True)
            append(pilot.records / "watch.jsonl", [begin, time.time(), "solo", out])
            pilot.completed_watch = s["round"]
            return dict(verified=True, view=out)
        raise Conflict(f"本地执行器不支持 {op}")


def mark_manual(pilot):
    """旧接口一旦改变局面，本地模式丢弃旧计划，等待实名同步。"""
    pilot.up_receipts={}
    checkpoint = pilot.work / "solo" / "checkpoint.json"
    if checkpoint.is_file():
        game = GameState.restore(checkpoint)
        if game.phase != "finished":
            game.pause = dict(category="manual", why="Pilot 已接管，更新 state.json 后用 solo sync")
            game.save(checkpoint)


def _seed(pilot):
    path = pilot.work / "state.json"
    require(path.is_file(), "请提供本局 state.json（首轮空场可只写 BP、协议、地图和特训）")
    raw = read(path)
    require(isinstance(raw,dict), "state.json 格式异常")
    s = deepcopy(raw.get("state", raw))
    require(all(k in s for k in ("protocol", "map", "bans", "types", "custom")), "缺少协议、地图、禁用、特训或自带名单")
    if "roster" not in s:
        require("round" not in s or s["round"] == 1, "仅首轮空场可以省略名单")
        header = dict(s, round=1, roster=[])
        a, b = (_observation(pilot, header) for _ in range(2))
        require(a.get("screen") == b.get("screen") == "shop" and b.get("round") == 1 and
                b.get("remaining") == RULES["maxBoard"] and same_view(a, b), "未确认首轮空场")
        for k in ("life", "coins", "level", "actualDifficulty"):
            if k in s:
                require(s[k] == b[k], f"{k} 与首轮不符")
        s.update(round=1, roster=[], level=b["level"], life=b["life"], coins=b["coins"],
                 actualDifficulty=b["actualDifficulty"], free=b.get("free", 0), hires=0,
                 layers={}, inventory=[], store=[])
        if not s.get("previousRoute") and not (s.get("route") or s.get("strategy")):
            from stronghold.strategy.team_routes import select
            first = select(dict(s,mode="个人20",active={})).get("picks")
            if first:
                s["previousRoute"] = first[0]["name"]
        shop_view(s,a,b)
    return GameState.start(s)


def command(pilot, token):
    from stronghold.live.pilot import append, emit
    require(token in COMMANDS, "用法 " + " / ".join(COMMANDS))
    folder = pilot.work / "solo"
    checkpoint = folder / "checkpoint.json"
    game = GameState.restore(checkpoint) if checkpoint.exists() else None
    if token == "solo status":
        return dict(active=bool(game), **(dict(phase=game.phase, revision=game.revision,
                                              pause=game.pause, pending=game.pending,
                                              result=game.result, **game.stats()) if game else {}))
    require(not (pilot.work / "plan.json").exists(), "还有未消费的 AI 计划，先完成或移走 plan.json")
    require(not pilot.gear_review, "先核对穿戴结果")
    provider = PilotPort(pilot)
    if game is None:
        game = _seed(pilot)
    if token == "solo sync":
        # 外部同步时即使同名同格，也不能带入接管前的方向证明。
        pilot.up_receipts = {}
        if checkpoint.exists():
            require((pilot.work / "state.json").stat().st_mtime_ns > checkpoint.stat().st_mtime_ns,
                    "需要在暂停之后更新 state.json")
            data = read(pilot.work / "state.json")
            game.sync(data.get("state", data))
        a, b = provider.observe(game)
        game.data = shop_view(game.data, a, b)
    if pilot.map_profile:
        require(map_profile(pilot.map_profile)["map"] == game.data["map"], "地图与 Pilot 登记不符")
    if token == "solo preview":
        return Controller(game).tick(provider, preview=True)
    if token != "solo sync":
        require(not game.pending and not game.pause, "有未完成事务或 AI 已接管，核实名单后使用 solo sync")
    pilot.auto_state = pilot.handoff = None
    pilot.map_profile = map_profile(game.data)
    game.save(checkpoint)
    if token == "solo sync":
        return dict(status="synced", phase=game.phase, **game.stats())
    def notify(entry):
        # 一条 solo run 可跨多轮。按每笔事务的实际输入计数切分，不能把整条命令算给首轮。
        if "started" in entry:
            append(pilot.records / "solo.jsonl", dict(start=entry["started"], end=time.time(),
                   command=token, round=entry["round"], phase=entry["phase"], status=entry["status"],
                   op=entry.get("action",{}).get("op"), inputs=pilot.status().get("inputs")))
        if token != "solo step":
            emit(dict(solo=entry.get("action"), status=entry["status"], phase=entry.get("nextPhase")))
    return Controller(game, folder).run(provider, steps=1 if token == "solo step" else 1500,
                                        until_round=game.data["round"] if token == "solo round" else None,
                                        notify=notify)
