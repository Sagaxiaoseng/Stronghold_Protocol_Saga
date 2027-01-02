"""整局状态。只提交已核实回执，候选操作不得提前改变余额、层数或卡池。"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from math import ceil
from pathlib import Path
from time import time

from stronghold.core.board import OPS, RULES, TILES, shop
from stronghold.core.planner import personal_difficulty
from stronghold.live.local_turn import atomic, read
from stronghold.market.roll_policy import names
from stronghold.strategy.ratings import activated, counts


# 跨回合只保留长效数据。出怪、临时层数、开店、倒计时等都必须重新观察。
CARRY = ("map", "mode", "actualDifficulty", "protocol", "openingProtocol", "currentCommand",
         "bans", "banned", "custom", "types", "boss", "hidden", "players", "closed", "opened",
         "maxBoard", "roster", "inventory", "gearHeld", "layers", "seen", "route", "strategy", "courtyard",
         "bondGoals", "transferTargets", "artilleryCenters", "hornUses", "others", "previousRoute",
         "extras", "capabilities", "reconstructions", "autoScout", "birdcages",
         "victoriaPurchases", "victoriaPending")
IDENTITY = ("map", "actualDifficulty", "bans", "banned", "custom", "types", "openingProtocol")
PHASES = ("shop", "deploy", "ready", "battle", "transition", "finished")


class Conflict(ValueError):
    """观察不能解释为唯一的状态迁移。"""


def require(condition, message):
    if not condition:
        raise Conflict(message)


def number(value, low=0, high=None):
    return type(value) is int and value >= low and (high is None or value <= high)


def location(u):
    return tuple(u["pos"]) if u.get("pos") else u.get("slot")


def roster_key(state):
    return {u["uid"]: (u["name"], bool(u.get("elite")), location(u), tuple(u.get("equipment", ())),
                       u.get("extraBond"), u.get("facing")) for u in state["roster"]}


def normalized(raw):
    """完整输入来自本轮实名局面，不能用上一局示例或当前商店反填持牌。"""
    s = deepcopy(raw)
    require(isinstance(s, dict) and s.get("map") in TILES, "缺少已确认地图")
    require(personal_difficulty(s.get("actualDifficulty")), "未确认个人规程等级")
    for name, lo, hi in (("round", 1, 15), ("level", 1, 6), ("life", 1, None),
                         ("coins", 0, None), ("hires", 0, None), ("free", 0, None)):
        require(number(s.get(name), lo, hi), f"局面缺少有效的 {name}")
    require(not s.get("uncertain") and not s.get("issues"), "局面仍有未核实项")
    require(isinstance(s.get("layers"), dict) and all(number(n) for n in s["layers"].values()),
            "需要永久层数，临时层数请单列")
    require(isinstance(s.get("roster"), list), "缺少实名阵容")
    limit = s.get("maxBoard", RULES["maxBoard"])
    require(number(limit, 1, 28), "部署上限异常")
    ids, places = set(), set()
    for u in s["roster"]:
        require(isinstance(u, dict), "干员记录格式错误")
        uid, pos = u.get("uid"), u.get("pos")
        require(u.get("name") in OPS and number(uid) and uid not in ids, "未知干员或编号重复")
        ids.add(uid)
        if pos:
            require(isinstance(pos, (list, tuple)) and len(pos) == 2 and number(pos[0], 1, 7) and number(pos[1], 1, 4)
                    and u.get("slot") is None, "场上坐标无效或同时占用整备槽")
        else:
            require(number(u.get("slot"), 1, RULES["maxDeck"]), "缺少整备区槽位")
            require(not u.get("deploy"), "整备区干员不能计作已部署")
        require(location(u) not in places, "场上或整备区位置重复")
        places.add(location(u))
        u.setdefault("elite", False)
        u.setdefault("equipment", [])
        require(isinstance(u["elite"], bool) and isinstance(u["equipment"], list), "精锐或装备记录异常")
    require(sum(isinstance(x, tuple) for x in places) <= limit, "超过部署上限")
    if "birdcages" in s:
        cages=s["birdcages"]
        require(isinstance(cages,list) and len(cages)==3 and all(
            isinstance(p,list) and len(p)==2 and number(p[0],1,7) and number(p[1],1,4) for p in cages)
            and sum(1 for u in s["roster"] if u["name"]=="夜莺" and u.get("pos"))==1,
            "需唯一在场夜莺和三只已确认鸟笼")
        points={tuple(p) for p in cages}
        require(len(points)==3 and not points.intersection(places),"鸟笼与原位重叠")
    if "reconstructions" in s or "mechanicReserve" in s:
        from stronghold.strategy.move_plan import mechanic_slot
        from stronghold.strategy.reconstruction import observed
        try:
            recon=observed(s)
            require(not set(mechanic_slot(s).values()).intersection(recon.values()),
                    "额外占位与重构体重叠")
            if s.get("birdcages"):
                require(not points.intersection(recon.values()),"鸟笼与重构体重叠")
        except ValueError as exc:
            raise Conflict(str(exc)) from exc
    if "inventory" in s:
        require(isinstance(s["inventory"], list) and len(s["inventory"]) <= RULES["maxInventory"],
                "背包状态异常")
    if "remainingSeconds" in s:
        require(number(s["remainingSeconds"]), "剩余操作时间无效")
    s.update(mode="个人20", active=activated(counts(s["roster"])))
    for k in ("_routes", "postMoveVerified", "expectedFormation", "benchFull"):
        s.pop(k, None)
    return s


def compatible(old, new):
    for key in IDENTITY:
        if key in old and key in new:
            a, b = old[key], new[key]
            if isinstance(a, list) and isinstance(b, list):
                a, b = sorted(a), sorted(b)
            require(a == b, f"{key} 与原局不符，请勿混用对局")
    if old.get("protocol") and not old.get("openingProtocol"):
        require(new.get("protocol") == old["protocol"], "开局协议变化")


def lock_matches(target, current, store):
    """跨轮可补齐已购空槽。目标和其余原有商品必须逐格相同，回合内仍须整店一致。"""
    if not isinstance(target, dict) or target.get("round") not in (current, current - 1):
        return False
    previous, slot = target.get("store"), target.get("slot")
    if (not isinstance(previous, list) or not number(slot, 1, len(previous))
            or (target.get("name") not in OPS and target.get("name") not in shop.GEAR) or previous[slot - 1] != target["name"]):
        return False
    if not store:
        return True  # 商店尚未展开，实际交易仍需双帧核对
    actual = names(store)
    return len(previous) == len(actual) and all(
        old == new or (current == target["round"] + 1 and old == "-" and new not in (None, "", "?"))
        for old, new in zip(previous, actual))


def keep_lock(before, after):
    """冻结意图不能穿过刷新，不能要求上轮已买空的格子永远为空。"""
    target = before.get("lockIntent")
    after.pop("lockIntent", None)
    if lock_matches(target, after["round"], after.get("store")):
        after["lockIntent"] = deepcopy(target)


def new_round(s, obs):
    """只有从战斗返回才允许推进一轮。不从余额差推断获得牌或免费刷新。"""
    require(obs.get("round") == s["round"] + 1 and obs["round"] <= 15, "回合没有连续推进")
    require(obs.get("actualDifficulty") == s["actualDifficulty"], "跨回合难度变化")
    require(obs.get("level") == s["level"], "跨回合等级变化，需复核")
    require(number(obs.get("life"), 1) and number(obs.get("coins")), "新回合费用或生命未确认")
    base = {k: deepcopy(s[k]) for k in CARRY if k in s}
    from stronghold.market.closing_shop import PROJECT
    due=[u["uid"] for u in s["roster"] if not u.get("elite") and PROJECT in u.get("equipment",())]
    if due:
        base["projectionDue"]=due
    if obs["round"] == 15 and "hidden" in obs:
        base["hidden"] = obs["hidden"]
    if obs.get("birdcages"):
        base["birdcages"]=deepcopy(obs["birdcages"])
    if obs.get("reconstructions"):
        from stronghold.strategy.reconstruction import observed
        require(not s.get("reconstructions") or s["reconstructions"]==obs["reconstructions"],
                "重构体跨轮位置发生变化")
        base["reconstructions"] = deepcopy(obs["reconstructions"])
        observed(base)
    base.update(round=obs["round"], coins=obs["coins"], life=obs["life"], level=obs["level"],
                free=obs.get("free", 0), hires=0, frozen=False, store=[])
    if lock_matches(s.get("lockIntent"), obs["round"], obs.get("store")):
        keep_lock(s, base)
    if "layers" in obs:
        require(isinstance(obs["layers"], dict), "新回合永久层数格式异常")
        base["layers"].update(obs["layers"])
    return normalized(base)


def counters():
    return dict(actions=0, rolls=0, dry=0, buys=0, sales=0, upgrades=0, skills=0)


@dataclass
class GameState:
    data: dict
    phase: str = "shop"
    revision: int = 0
    turn: dict = field(default_factory=counters)
    past: list = field(default_factory=list)
    layers_at: int = 0
    layer_rounds: dict = field(default_factory=dict)
    pending: dict | None = None
    pause: dict | None = None
    result: dict | None = None
    formation: dict | None = None
    max_uid: int = 0
    deadline: float | None = None

    @classmethod
    def start(cls, state):
        s = normalized(state)
        deadline = time() + s["remainingSeconds"] if "remainingSeconds" in s else None
        return cls(s, layers_at=s["round"], layer_rounds=dict.fromkeys(s["layers"], s["round"]), deadline=deadline,
                   max_uid=max(roster_key(s), default=0))

    def save(self, path):
        atomic(Path(path), dict(schema=1, **asdict(self)))

    @classmethod
    def restore(cls, path):
        raw = read(path)
        require(raw.pop("schema", None) == 1, "断点版本不符")
        obj = cls(**raw)
        obj.data = normalized(obj.data)
        require(obj.phase in PHASES and number(obj.revision), "断点阶段或版本异常")
        if obj.pending:
            obj.pause = dict(category="receipt", why="中断前有未核实的操作，禁止重放")
        return obj

    def stats(self):
        return dict(round=self.data["round"], level=self.data["level"], life=self.data["life"],
                    balance=self.data["coins"], hires=self.data["hires"], layersAt=self.layers_at,
                    layers=dict(self.data["layers"]), layerRounds=dict(self.layer_rounds), **self.turn)

    def update_time(self):
        if self.deadline is not None and self.phase in ("shop","deploy","ready"):
            self.data["remainingSeconds"] = max(0, ceil(self.deadline-time()))

    def sync(self, raw):
        """人工接管后显式同步。原批次余量和空刷历史不会因为重新接入清零。"""
        require(self.phase != "finished", "本局已结束")
        require(isinstance(raw, dict), "同步需要实名局面")
        # 人工只需补回可变局面。已知首领、地形变化和持续悬赏不应因一次同步消失。
        retained = (*IDENTITY, "protocol", "currentCommand", "extras", "maxBoard", "players",
                    "boss", "hidden", "closed", "opened", "artilleryCenters", "hornUses", "capabilities",
                    "reconstructions")
        raw = {**{k: deepcopy(self.data[k]) for k in retained if k in self.data}, **raw}
        if self.data.get("previousRoute") and not any(k in raw for k in ("previousRoute", "route", "strategy")):
            raw = dict(raw, previousRoute=self.data["previousRoute"])
        s = normalized(raw)
        compatible(self.data, s)
        same = self.data["round"] == s["round"]
        require(same or s["round"] == self.data["round"] + 1, "需要相邻的实际回合")
        if same:
            require(s["hires"] >= self.data["hires"] and s["level"] >= self.data["level"],
                    "已确认招募数或等级倒退")
        else:
            self.past.append(self.stats())
            self.turn = counters()
            # 人工修正跨轮局面时可能沿用旧快照。历史敌人可保留，旧轮的已预览标记不能占用本轮。
            if (s.get("scouted") == self.data.get("scouted")
                    and not (s.get("seen") or {}).get(str(s["round"]))):
                s.pop("scouted", None)
        keep_lock(self.data, s)
        self.data = s
        self.max_uid = max(self.max_uid, max(roster_key(s), default=0))
        if not same or "remainingSeconds" in s:
            self.deadline = time()+s["remainingSeconds"] if "remainingSeconds" in s else None
        self.layers_at = s["round"]
        self.layer_rounds = dict.fromkeys(s["layers"], s["round"])
        self.phase = "shop"
        self.formation = self.pending = self.pause = None
        self.revision += 1

    def issue(self, action):
        require(not self.pending and not self.pause and self.phase != "finished", "仍在等待核对")
        require(action["revision"] == self.revision, "操作来自旧局面")
        require(action.get("round", self.data["round"]) == self.data["round"], "操作来自其他回合")
        allowed = dict(shop=("buy", "roll", "upgrade", "freeze", "skill", "close", "deploySource", "scout","verifyProjection"),
                       deploy=("place","recall"), ready=("ready","equip"), battle=("watch",), transition=("arrive", "bounty"))
        require(action["op"] in allowed[self.phase], "操作与阶段不符")
        self.pending = deepcopy(action)

    def commit(self, receipt):
        """先在副本验证整个事务，任何部分失败都保留原局面和未完成标记。"""
        require(self.pending and receipt.get("revision") == self.revision, "回执缺失或版本不符")
        require(receipt.get("verified") is True and receipt.get("op") == self.pending["op"],
                receipt.get("why") or "未收到本次操作的有效回执")
        trial = deepcopy(self)
        trial._apply(receipt)
        trial.pending = None
        trial.revision += 1
        self.__dict__.update(vars(trial))

    def _apply(self, receipt):
        action, before = self.pending, self.data
        op = action["op"]
        if action.get("route"):
            before["previousRoute"] = action["route"]
        if op == "watch":
            end = receipt["view"]
            require(end.get("watchedRound") == before["round"], "观战回合不符")
            if end.get("screen") == "result":
                require(end.get("outcome") in ("模拟完成", "模拟中断", "模拟失败"), "未识别结算")
                self.past.append(self.stats())
                self.result = {k: end.get(k) for k in ("outcome", "passed")}
                self.result["won"] = (before["round"] == 15 and end["outcome"] == "模拟完成"
                                      and end.get("passed") == 15)
                self.phase = "finished"
            else:
                require(before["round"] < 15 and end.get("screen") in
                        ("shop", "shopClosed", "bounty", "decision", "secretShop"), "未识别下一轮入口")
                self.phase = "transition"
            return
        if op == "scout":
            from stronghold.autonomous.scout import apply_preview
            require(before.get("autoScout") is True and receipt.get("round")==before["round"]
                    and not before.get("scouted"), "预览未授权、已读取或轮次不符")
            self.data=apply_preview(before,receipt["seen"])
            return
        if op == "bounty":
            from stronghold.autonomous.bounties import with_extra
            require(receipt.get("effect") == action["effect"] and not before.get("selectedBounty")
                    and action["targetRound"] == before["round"] + 1
                    and receipt.get("round") == action["targetRound"], "悬赏选择或结算回合不符")
            self.data = with_extra(before, action["effect"], action["targetRound"])
            self.data["selectedBounty"] = action["effect"]
            return
        if op == "arrive":
            view = receipt["view"]
            self.past.append(self.stats())
            self.data = new_round(before, view)
            self.deadline = time()+view["remainingSeconds"] if "remainingSeconds" in view else None
            if view.get("layers"):
                self.layers_at = self.data["round"]
                self.layer_rounds.update(dict.fromkeys(view["layers"], self.layers_at))
            self.turn = counters()
            self.phase, self.formation = "shop", None
            return
        if op == "ready":
            require(receipt.get("screen") == "battle", "未进入战斗")
            self.phase = "battle"
            return
        if op == "close":
            self.phase = "deploy"
            return
        if op == "recall":
            from stronghold.autonomous.recall import confirm
            self.data = normalized(confirm(before, action, receipt))
            self.formation = None
            self.turn["actions"] += 1
            return
        if op in ("equip","verifyProjection"):
            from stronghold.autonomous.closing_equipment import confirm
            self.data=normalized(confirm(before,action,receipt,self.formation))
            self.turn["actions"]+=1
            return
        after = normalized(receipt["state"])
        compatible(before, after)
        reserve = after.get("mechanicReserve")
        if reserve != before.get("mechanicReserve"):
            proof = receipt.get("reserveProof") or {}
            require(op == "place" and reserve and "mechanicReserve" not in before
                    and any(u["uid"] == reserve["owner"] and not u.get("pos") for u in before["roster"])
                    and proof == dict(reserve, checks=2), "整备区新增占位缺少对应的换入和双帧回执")
        require(all(before[k] == after[k] for k in ("round", "life", "actualDifficulty")), "操作跨回合")
        require(after["level"] == before["level"] + int(op == "upgrade"), "升本结果不符")
        require(before.get("reconstructions",[]) == after.get("reconstructions",[]),
                "本次操作不能改变重构体归属或位置")
        require(before.get("birdcages",[]) == after.get("birdcages",[]),"本次操作不能改变已核实的鸟笼")
        old, new = roster_key(before), roster_key(after)
        if op == "deploySource":
            uid = action["uid"]
            require(uid in old and old[uid][0] == action["name"] and old[uid][2] == action["slot"],
                    "叠层干员起始槽不符")
            expected = dict(old)
            expected[uid] = (*old[uid][:2], tuple(action["pos"]), *old[uid][3:5], action["facing"])
            require(expected == new, "叠层干员未落在指定空位或其他干员发生变化")
        elif op == "place":
            if action.get("checkCopies"):
                from stronghold.live.identity import reconcile, verifiable
                groups=verifiable(before["roster"],action["checkCopies"],before.get("custom"))
                proof=receipt.get("copyProof") or []
                records={tuple(x["at"]) if isinstance(x["at"],list) else x["at"]:x["reading"] for x in proof}
                require(groups and records and len(records)==len(proof),"缺少同名副本的逐格核验")
                targets={i:(x,y) for i,_,x,y,_ in action["units"]}
                _,corrected=reconcile(before["roster"],groups,records,targets)
                require(corrected==receipt.get("corrected",[]),"身份纠正与实际核验不符")
            require(old.keys() == new.keys() and all(old[k][:2]+old[k][3:5] == new[k][:2]+new[k][3:5]
                                                      for k in old), "调整站位时干员或装备变化")
            target = {i: (n, (x, y), face) for i, n, x, y, face in action["units"]}
            field_now = {u["uid"]: (u["name"], location(u), u.get("facing"))
                         for u in after["roster"] if u.get("pos")}
            require(field_now == target and field_now, "实际落点或朝向与方案不符")
            self.phase = "ready"
            self.formation = receipt.get("formation")
        elif op == "buy":
            self._check_purchase(before, after, action, receipt)
            for bond, count in after["layers"].items():
                if count != before["layers"].get(bond):
                    self.layer_rounds[bond] = before["round"]
                    self.layers_at = before["round"]
            self.turn["buys"] += 1
            self.turn["sales"] += len(receipt.get("sales", ())) + int(bool(action.get("cycle")))
            self.turn["dry"] = 0
        else:
            require(old == new, "非买卖操作改变了持牌")
        if op != "buy":
            require(after["hires"] == before["hires"] and after.get("inventory") == before.get("inventory"),
                    "招募或背包意外变化")
            expected = before["coins"] - action.get("cost", 0)
            if op == "skill":
                require(1 <= after["coins"] - before["coins"] <= 6, "私募基金到账异常")
                self.turn["skills"] += 1
            else:
                require(expected == after["coins"], "费用回执不一致")
            require(before["layers"] == after["layers"], "非招募操作不应改变永久层数")
        expected_free = before["free"] - int(op == "roll" and not action["cost"])
        require(after["free"] == expected_free, "免费刷新次数不符")
        if op not in ("roll", "buy"):
            a, b = names(before.get("store", [])), names(after.get("store", []))
            extra = len(b)-len(a) if op == "upgrade" else 0
            require(extra >= 0 and b == ["-"] * extra + a, "非买卖操作改变了原店商品")
        keep_lock(before, after)
        if op == "roll":
            after.pop("lockIntent", None)
            require(names(after["store"]) != names(before["store"]), "未确认新店")
            self.turn["rolls"] += 1
            self.turn["dry"] += int(action["cost"] > 0)
        elif op == "upgrade":
            self.turn["upgrades"] += 1
            self.turn["dry"] = 0
        elif op == "freeze":
            require(after.get("frozen") is True, "冻结未确认")
            store, slot = names(after.get("store", [])), action.get("slot")
            if (number(slot, 1, len(store)) and (action.get("name") in OPS or action.get("name") in shop.GEAR)
                    and store[slot - 1] == action["name"]):
                after["lockIntent"] = dict(round=before["round"], name=action["name"], slot=slot,
                                           store=store, why=action.get("why", ""))
            self.phase = "deploy"
        if action.get("route"):
            after["previousRoute"] = action["route"]
        self.max_uid = max(self.max_uid, max(new, default=0))
        self.data = after
        self.turn["actions"] += 1

    def _check_purchase(self, before, after, action, receipt):
        from stronghold.market.batch import acquisition
        from stronghold.strategy.operator_traits import sale_refund
        cards = names(before["store"])
        slot = action["slot"] - 1
        require(0 <= slot < len(cards) and cards[slot] == action["name"], "目标槽不符")
        cards[slot] = "-"
        require(names(after["store"]) == cards, "未售空或其他商品变化")
        sales = receipt.get("sales", [])
        cycle = bool(action.get("cycle"))
        planned = action.get("spaceSale")
        ids = [planned["uid"], *planned.get("remainingSales", [])] if planned else []
        require([x["uid"] for x in sales] == ids and len(set(ids)) == len(ids), "腾位对象和授权不符")
        original = {u["uid"]: u for u in before["roster"]}
        for sale in sales:
            u = original.get(sale["uid"])
            require(u and u["name"] == sale["name"] and not u.get("pos") and not u.get("elite")
                    and not u["equipment"] and sale_refund(u) == sale["refund"], "出售对象或售价有误")
        refund = sum(x["refund"] for x in sales)
        if cycle:
            refund += sale_refund(action)
        require(after["coins"] == before["coins"] + refund - action["cost"], "买卖差额不符")
        units = Counter((u["name"], u.get("elite", False)) for u in before["roster"])
        for sale in sales:
            units[(sale["name"], False)] -= 1
        gear = action["kind"] == "gear"
        events = [] if gear else [action["name"]]
        old, new = roster_key(before), roster_key(after)
        merged = set((action.get("promotion") or {}).get("ids", ()))
        for uid in old.keys() - set(ids) - merged:
            require(new.get(uid) == old[uid], "成交后无关干员的身份、位置或装备变化")
        require(not set(ids) & new.keys(), "已售出的编号仍在阵容中")
        for uid in new.keys() - old.keys():
            require(uid > self.max_uid and type(new[uid][2]) is int and not new[uid][3],
                    "新增干员未在整备槽或复用了旧编号")
        if gear:
            require(after["inventory"] == [*before["inventory"], action["name"]], "背包回执不符")
        elif action.get("promotion"):
            kept = merged & new.keys()
            required=OPS[action["name"]].get("upgradeCopies") or 3
            require(len(merged) == required-1 == len(action["promotion"]["ids"])
                    and len(kept) == 1 and merged <= old.keys()
                    and all(old[i][:2] == (action["name"], False) for i in merged), "合成对象不符")
            uid = next(iter(kept))
            on_board=sum(isinstance(old[i][2],tuple) for i in merged)
            require(on_board==action["promotion"]["field"],"三连对象的原始上场数不匹配")
            if on_board==2:
                require(receipt.get("mergeProof")==[uid,uid],"缺少奖励页和回店时对留场位置的共同确认")
            require(new[uid][:2] == (action["name"], True) and new[uid][2:] == old[uid][2:]
                    and receipt.get("reward") in OPS, "合成继承或奖励有误")
            reward = receipt["reward"]
            tier = OPS[reward].get("tier") or before.get("custom", {}).get(reward)
            require(tier == action["promotion"]["tier"] == shop.promotion_tier(before["level"]),
                    "三连奖励等级与调度中心或本次选择不符")
            events.append(reward)
            require(next(u for u in after["roster"] if u["uid"]==uid).get("copies",required)==required,
                    "精锐消耗份数与合成规则不符")
            units[(action["name"], False)] -= len(merged)
            units[(action["name"], True)] += 1
            units[(receipt["reward"], False)] += 1
        elif not cycle:
            units[(action["name"], False)] += 1
        if not gear:
            require(before.get("inventory") == after.get("inventory"), "买人时背包变化，核对脱下的装备")
        require(+units == Counter((u["name"], u["elite"]) for u in after["roster"]), "购买后持牌不符")
        require(after["hires"] == before["hires"] + int(not gear) + int(bool(action.get("promotion"))),
                "招募次数不符")
        # 只计获得瞬间触发的永久层数。三连先结算购买，再按合成后的在场阵容结算奖励。
        ctx = dict(before, layers=dict(before["layers"]), roster=[u for k,u in original.items() if k not in ids])
        for i, name in enumerate(events):
            if i:
                ctx["roster"] = [u for u in after["roster"] if u["uid"] in old]
            for bond, gain in acquisition(ctx, name).items():
                ctx["layers"][bond] = ctx["layers"].get(bond, 0) + gain
            if name == "角峰":
                ctx["hornUses"] = ctx.get("hornUses", 0) + 1
        require(after["layers"] == ctx["layers"] and after.get("hornUses",0) == ctx.get("hornUses",0),
                "获得时的永久层数或角峰次数不符")
