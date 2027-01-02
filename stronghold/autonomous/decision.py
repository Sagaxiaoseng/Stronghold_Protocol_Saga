"""本地商店评分。单次只决定一个动作，成交后重读并重新建表。"""
from __future__ import annotations

from dataclasses import dataclass, field

from stronghold.autonomous.game_state import require, number, lock_matches
from stronghold.core.board import Board, OPS, RULES, blocker, planner, shop
from stronghold.live.review_resume import clean, same_view
from stronghold.market.auto_purchase import space_options
from stronghold.market.closing_shop import established, late_use
from stronghold.market.economy import evaluate
from stronghold.market.hire_budget import fresh_refund, gift_quote
from stronghold.market.midgame import live_order
from stronghold.market.offer_value import GOLD, value
from stronghold.market.promotion import promotion
from stronghold.market.roll_policy import confirmed, freeze_target, names, prepare, split_offer
from stronghold.strategy.courtyard import enabled as courtyard_enabled
from stronghold.strategy.miracle_opening import FUND, canonical, opening
from stronghold.strategy.ratings import activated, counts

# 一金折算与 market.offer_value 一致。限制只约束本地循环，不影响旧订单。
MAX_REFRESH = 30
MAX_STEPS = 80
MIN_SECONDS = 4
RISK = {"宽裕": 0, "临界": 1, "高危": 2}


@dataclass
class Decision:
    action: dict
    candidates: list = field(default_factory=list)
    context: dict = field(default_factory=dict)
    # 仅在内存中传给执行器，磁盘上的建议永远不直接触发输入。
    payload: dict = field(default_factory=dict)

    def public(self):
        return dict(action=self.action, candidates=self.candidates, **self.context)


def review(kind, why, **details):
    return Decision(dict(op="review", category=kind, why=why, **details))


def shop_view(state, first, second):
    """双帧必须独立获得。锁店画面只能收尾，不能再发一次锁定。"""
    require(first is not second and isinstance(first, dict) and isinstance(second, dict), "需要两帧独立商店观察")
    for frame in (first, second):
        require(type(frame.get("frozen")) is bool and clean(dict(frame, frozen=False), skill=True),
                "商店界面、卡名置信度或冻结状态未确认")
        require(all(frame[k] == state[k] for k in ("round", "level", "life", "coins", "actualDifficulty")),
                "画面与已确认的回合、难度、等级、生命或余额不符")
        require(frame["remaining"] == state.get("maxBoard", RULES["maxBoard"]) -
                sum(bool(u.get("pos")) for u in state["roster"]), "场上人数与部署余量不符")
    require(same_view(first, second), "两帧店面或资金不一致")
    require(first.get("upgradeCost") == second.get("upgradeCost"), "两帧升级标价不一致")
    require(first.get("free") == second.get("free"), "两帧刷新价格不一致")
    store = names(second["store"])
    if state.get("store"):
        require(store == names(state["store"]), "店面与已确认的快照不同")
    rule = planner.DB["staticRules"]["shop"][planner.SOLO][state["level"]-1]
    require(len(store) == rule["charChessCount"] + rule["itemCount"], "商店槽数与等级不符")
    padded = len(store) > 4 and store[0] == "-" and store[1] in shop.GEAR
    ceiling = {5: 1, 6: 3}[len(store)] if padded else state["level"]
    for i, name in enumerate(store):
        if name == "-":
            continue
        gear = i < rule["itemCount"] + int(padded)
        require((name in shop.GEAR if gear else name in OPS)
                and second["store"][i]["kind"] == ("equipment" if gear else "operator"),
                f"第 {i+1} 格种类与普通商店不符")
        if not gear:
            tier = OPS[name].get("tier") or state.get("custom", {}).get(name)
            require(tier and tier <= ceiling, "商品阶级超出卡池，需核对三连奖励")
    s = dict(state, store=second["store"], frozen=second["frozen"])
    require(first.get("birdcages")==second.get("birdcages"),"夜莺鸟笼占位未通过双帧核对")
    if second.get("birdcages"):
        require(not state.get("birdcages") or state["birdcages"]==second["birdcages"],"鸟笼位置变化")
        s["birdcages"]=second["birdcages"]
    require(first.get("reconstructions") == second.get("reconstructions"),"重构体占位未通过双帧核对")
    if second.get("reconstructions"):
        from stronghold.strategy.reconstruction import observed
        require(not state.get("reconstructions") or state["reconstructions"]==second["reconstructions"],
                "已核实重构体发生变化")
        s["reconstructions"] = second["reconstructions"]
        observed(s)
    for k in ("coinSlots", "upgradeCost", "free", "remainingSeconds"):
        if k in second:
            require(first.get(k) == second[k], f"两帧 {k} 不一致")
            s[k] = second[k]
    return s


def local_order(state, turn):
    """不消费 plan.json，所有剩余额度均从已确认的当前状态推导。"""
    room = max(0, MAX_REFRESH - turn["rolls"])
    cash = state["coins"] - state.get("upgradeReserve", 0)
    rolls = min(room, max(0, cash) + state["free"])
    return live_order(state, dict(autoWeights=True, autoResume=False, rolls=rolls,
                                floor=2 if state["round"] <= 4 or established(state) else 3, maxBuys=1,
                                reserve=state.get("upgradeReserve", 0),
                                maxTrades=max(0, min(2, 8 - turn["sales"]))))


def fit_trial(s, card):
    """仅为需要马上补防的普通单卡做两次相同宽度的站位搜索。"""
    from stronghold.strategy.end_turn import formation_plan
    from stronghold.strategy.ratings import role
    owned = s["roster"]
    occupied = {u.get("slot") for u in owned}
    free_slot = next((i for i in range(1, RULES["maxDeck"]+1) if i not in occupied), None)
    if not free_slot or card.get("merge") or card.get("kind") != "unit":
        return dict(fits=False, why="非普通单卡或无整备位")
    uid = max((u["uid"] for u in owned), default=0) + 1
    recruit = dict(name=card["name"], uid=uid, pos=None, slot=free_slot, elite=False,
                   equipment=[], facing="右")
    units = [*owned, recruit]
    after = dict(s, roster=units, active=activated(counts(units)), store=[],
                 coins=s["coins"] - card["cost"], hires=s["hires"] + 1)
    old = formation_plan(s, width=2, passes=1) if owned else None
    new = formation_plan(after, width=2, passes=1)
    used = next((x for x in new["units"] if x[0] == uid), None)
    if not used:
        return dict(fits=False, why="补入后仍坐整备区")
    pre, post = old["after"] if old else {}, new["after"]
    delta = round(post["score"] - pre.get("score", 0), 2)
    gains = len(pre.get("unblocked", [])) - len(post.get("unblocked", []))
    safer = RISK[new["risk"][-1]] < RISK[old["risk"][-1]] if old else True
    old_risk = old["risk"][-1] if old else "高危"
    contact = any(row and row[0] == uid for row in post.get("contacts", {}).values())
    if role(recruit["name"], False)[1] == "重装" and not contact:
        return dict(fits=False, why="重装不在接敌点", dest=used[2:4])
    ok = (not old or (gains >= 0 and RISK[new["risk"][-1]] <= RISK[old_risk]
                      and (delta > 0 or safer or gains > 0)))
    return dict(fits=ok, dest=used[2:4], delta=delta, lanes=gains, safer=safer,
                healed=max(0,len(pre.get("unhealed",[]))-len(post.get("unhealed",[]))),
                why="实际可上场并改善防线" if ok else "换人后未改善防线")


def _window(s, plan, dry):
    from stronghold.market.refresh_choice import bench_pair
    order = plan["orders"]
    skip = {n for n, v in plan["table"].items() if v.get("model") == 0
            or v.get("excluded") or bench_pair(plan, n, v)}
    offers = [dict(kind="empty") if n == "-" or n in skip else
              dict(slot=i, name=n, cost=plan["table"][n]["cost"])
              for i, n in enumerate(names(s["store"]), 1)]
    limit = 2 if (plan.get("hireProgress") or {}).get("stackFirst") else 3
    if established(s):
        limit = 8 if s["round"]==15 and s["coins"]-order["reserve"]>=5 else 6
    elif (4 <= s["round"] <= 12 and courtyard_enabled(s) and s["life"]>3
          and not (plan.get("hireProgress") or {}).get("stackFirst")
          and s.get("remainingSeconds",99) >= 12
          and (s["coins"]-order["reserve"] == order["floor"]+1
               or s["round"]==4 and s["level"]==2 and "灵巧" in s.get("active",{})
               and any(u.get("pos") and u["name"]=="镜匠" for u in s["roster"])
               or plan["bench"] >= RULES["maxDeck"] and space_options(plan)
               and plan["combat"]["verdict"]=="高危" and s["coins"]-order["reserve"]>=6)):
        # 最多多看一店，是否值得刷仍由该店的期望、买牌、升本和锁牌共同决定。
        limit = 4
    if (courtyard_enabled(s) and 6<=s["round"]<=13 and s["life"]>3
            and s.get("remainingSeconds",99)>=14 and not s.get("sellPlan")
            and not (plan.get("hireProgress") or {}).get("stackFirst")
            and (plan["bench"]<RULES["maxDeck"] or space_options(plan))):
        # 每次仍要重算期望，最多追加三家。资金接近购牌底线时不放宽。
        spare=s["coins"]-order["reserve"]-order["floor"]
        limit=max(limit,3+min(3,max(0,spare//2)))
    budget = dict(left=order["rolls"], floor=order["floor"], skip=skip, lock=set(),
                  streakLeft=max(0, limit-dry) + plan["free"], canMakeSpace=bool(space_options(plan)),
                  scoreVisible=True)
    state = dict(plan["economyState"], store=offers, frozen=False)
    return evaluate(state, plan["combat"], refresh=budget), limit


def _ration_fit(state,card):
    """仅在末轮商店确有作战粮、铃兰待上场时试排。不得把背包当成已穿戴。"""
    from stronghold.strategy.end_turn import closing
    if state.get("remainingSeconds",99)<16 or state["round"]!=15:
        return False
    layout=closing(dict(state,inventory=[*state.get("inventory",()),card["name"]]))
    return bool(layout and not layout.get("review") and (layout.get("risk") or ["高危"])[-1]!="高危"
                and not layout.get("unblocked") and not layout.get("backlineFirst")
                and any(row.get("uid")==card["targetUid"] and row.get("skill3Hit")
                        for row in layout.get("suzuran",())))


def _offer(plan, item, legacy):
    """保留已有的保护标记。需要已知卖价、奖励或装备回执的动作不得按普通购买发送。"""
    from stronghold.market.batch import acquisition, local_trade
    name, slot = item["name"], item["slot"]
    same = legacy.get("slot") == slot and legacy.get("name") == name
    card = dict(plan["table"][name], slot=slot, op="buy")
    approved = same and legacy["op"] == "buy"
    if approved:
        card.update(legacy)
    elif card.get("hireTrade") and not card.get("merge"):
        card = local_trade(plan, card, plan["coins"]-plan["orders"]["reserve"],
                           names(plan["economyState"].get("store") or []))
    row = item.get("rating", {})
    lineup = card.get("lineup", {})
    reason = item.get("defer") or card.get("reason")
    blocked = None
    if card.get("excluded") or card.get("model") == 0 or row.get("excluded"):
        reason = "禁买或不在本局卡池"
    # 换上场可能断盟约，买入放整备区不会。周转也只动新买的一张。
    keep_finisher = (lineup.get("routePriority") and lineup.get("role") == "输出核心"
                     and not lineup.get("ownedCopies"))
    trade = item.get("hireTrade") or card.get("hireTrade") or {}
    # 决定能否直接留第二张时，只计现有一名场上核心，绝不预支双人叠层。
    owned = [u for u in plan["economyState"]["roster"] if u["name"] == name]
    court=card.get("courtyard",{})
    # 入备不预支上场收益。金卡不占普通副本计数，金+白再来一张才是第二组对子。
    if (card["kind"]=="unit" and courtyard_enabled(plan["economyState"]) and 6<=plan["round"]<=13
            and not any(card.get(k) for k in ("merge","cycle","opportunity","excluded","spaceSale"))
            and not row.get("excluded") and not trade and not item.get("avoidSale")
            and plan["coins"]-plan["orders"]["reserve"]>=card["cost"]+plan["orders"]["floor"]
            and not any(u.get("unavailable") or u.get("fixed") for u in owned)):
        plain=sum(not u.get("elite") for u in owned)
        part=name=="承曦格雷伊" and bool(court.get("priority")) and not plan.get("orbReview")
        strategic=(name in ("空弦","华法琳","佩佩","阿米娅（医疗）","圣聆初雪") or part)
        pair_reason=reason in (None,"","核对叠层位置、换人代价和触发次数","先上整备区同名干员，再核对留对预算")
        if (plain==1 and strategic and pair_reason and not lineup.get("rewardOnly")
                and not row.get("breaks") and (not row.get("checkFit") or
                    court.get("reserve") and row.get("checkFit")=="核对叠层位置、换人代价和触发次数")):
            card.update(keepPair=True,courtPair=True)
            reason=None
        if (not owned and court.get("reserve") and (row.get("investor") or {}).get("staging")
                and not reason and not row.get("checkFit")):
            card["holdInvestor"]=True
    if (not trade and not approved and not reason and not row.get("excluded")
            and (refund := fresh_refund(plan, card))):
        trade=refund
        card.update(cycle=True,cycleRefund=card["cost"],hireTrade=refund)
        reason=None
    pair = (len(owned) == 1 and not owned[0].get("elite") and owned[0].get("pos")
            and not card.get("merge") and not card.get("spaceSale") and not card.get("cycle")
            and not row.get("checkFit") and not card.get("opportunity")
            and plan["bench"] < RULES["maxDeck"]-1 and not lineup.get("rewardOnly"))
    if (pair and card.get("reviewOnly") == lineup.get("why") and lineup.get("routePriority")
            and lineup.get("role") == "叠层核心" and not card.get("stackFit")):
        card["keepPair"] = True
    if (pair and not approved and trade.get("acquire") and not card.get("reviewOnly")
            and not trade.get("hold") and not trade.get("tokenRefund") and not trade.get("nextRefund")
            and plan["coins"]-plan["orders"]["reserve"]-card["cost"] >= plan["orders"]["floor"]
            and acquisition(plan["economyState"],name) == trade["acquire"]):
        card["retainHire"] = True
        card["keepPair"] = True
        card["lostRefund"] = max(0, card["cost"] - trade["net"])
    # 第一张前后排都能用的仇白留场。只有双盟约获得收益可核实时，才把买卖报价改成全价持有。
    if (name == "仇白" and not owned and trade.get("yanTrade") and not reason
            and not any(trade.get(k) for k in ("hold", "tokenRefund", "nextRefund", "candidates"))
            and not any(card.get(k) for k in ("merge", "reviewOnly", "spaceSale", "opportunity"))
            and not row.get("checkFit") and not legacy.get("salePlan")
            and lineup.get("seek") and lineup.get("usable") and not lineup.get("filler")
            and {"炎", "灵巧"}.issubset(lineup.get("main", ()))
            and all(trade.get("acquire", {}).get(b, 0) > 0 for b in ("炎", "灵巧"))
            and plan["bench"] < RULES["maxDeck"]
            and plan["coins"]-plan["orders"]["reserve"]-card["cost"] >= plan["orders"]["floor"]
            and acquisition(plan["economyState"], name) == trade["acquire"]):
        lost_refund = max(0, card["cost"]-trade["net"])
        trade = dict(trade, hold=True, spend=card["cost"], net=card["cost"],
                     why="首张仇白留作输出和灵巧支点，按全价持有，不计卖回")
        card.update(cycle=False, retainHire=True, firstCarry=True, hireTrade=trade,
                    lostRefund=lost_refund)
        card.pop("cycleRefund", None)
    bench_only = (plan["bench"] < RULES["maxDeck"] and not card.get("merge") and
                  (keep_finisher or card.get("courtPair") or card.get("copyTarget") or card.get("cycle") or
                   card.get("courtyard",{}).get("reserve") or
                   card.get("retainHire") or trade.get("hold")))
    if item.get("avoidSale") or (not bench_only and (row.get("breaks") or row.get("lineup", {}).get("filler"))):
        reason = "拆关键联动或仅补低价值羁绊"
        if (row.get("lineup",{}).get("triple") or {}).get("benchOnly"):
            reason = "素材限整备区，本体无法出战，随机奖励不足以占用余款"
    if card["cost"] != item["cost"]:
        blocked = "标价与评分表不一致"
    if card["cost"] > plan["coins"] - plan["orders"]["reserve"] and not card.get("spaceSale"):
        reason = "余额不足"
    if card["kind"] == "gear":
        from stronghold.live.batch_resume import can_track_gear
        if not can_track_gear(plan["economyState"], plan, card):
            blocked = "背包、定向检索或装备结算需要核对"
        if card.get("mimicReview"):
            blocked = card["basis"]
    elif card.get("merge"):
        info = card.get("promotion") or promotion(plan, card)
        from stronghold.live.batch_resume import eligible
        if not info or not eligible(plan, standalone=True):
            blocked = "三连继承或奖励无法唯一还原"
            if (len(owned)==2 and all(u.get("pos") for u in owned) and not plan["bench"]):
                blocked = "同名两张都在场，缺替补，需评估三连后少一人的战力和奖励"
        elif info["field"]==2:
            from stronghold.live.identity import ambiguous_copies
            if (len(owned)!=2 or ambiguous_copies(owned) or plan["economyState"].get("reconstructions")
                    or not all(u.get("pos") for u in owned)):
                blocked = "双上场三连缺少可单独核实的原格"
            else:
                card["promotion"] = info
        else:
            card["promotion"] = info
    elif plan["bench"] >= RULES["maxDeck"] and not card.get("spaceSale"):
        blocked = "整备区已满，需确认腾位损失"
    elif (card.get("reviewOnly") or row.get("checkFit")) and not approved:
        # 首发对子与首张终端可以先入整备区。其他依赖指定格或技能的联动保留复核。
        if not (card.get("openingPair") or keep_finisher or card.get("keepPair") or card.get("holdInvestor")):
            blocked = "需要指定站位或特质联动"
    if card.get("firstPart") or card.get("recruit"):
        blocked = "特殊装备或多步招募"
    if trade and not approved and not any(card.get(k) for k in ("copyTarget","retainHire","cycle")):
        if not trade.get("hold"):
            blocked = "买入收益依赖后续卖出回执"
    if (same and legacy.get("salePlan") and not approved) or card.get("spaceSale") and not approved:
        blocked = "卖牌计划需要核对"
    return card, reason, blocked, approved


def _opening_shortfall(state, plan, candidates, actions):
    """开局末店差一金，先试排卖一买一。场上出售仍需确认，不签发卖牌动作。"""
    from collections import Counter
    from stronghold.strategy.end_turn import formation_plan
    book = plan["saleBook"]
    cash = state["coins"]
    if (not 0 < cash <= 2 or state["round"] > 4 or plan["orders"]["reserve"]
            or plan["bench"] >= RULES["maxDeck"] or state.get("remainingSeconds", 99) < 10
            or state.get("sellPlan") or state.get("coinSlots") or plan.get("saleWarning")):
        return
    goal = next((row for row in candidates if row.get("skip") == "余额不足"
                 and not row.get("check") and row.get("cost") == cash + 1
                 and row["op"] == "buy" and row["net"] >= 3 * GOLD), None)
    if not goal:
        return
    card = actions[goal["index"]]
    lineup = card.get("lineup", {})
    if (card.get("kind") != "unit" or lineup.get("ownedCopies") or not lineup.get("usable")
            or not (lineup.get("main") or lineup.get("routePriority"))
            or any(card.get(k) for k in ("excluded", "reason", "merge", "cycle", "reviewOnly"))):
        return
    roster = state["roster"]
    copies = Counter(u["name"] for u in roster)
    slots = {u.get("slot") for u in roster}
    slot = next((i for i in range(1, RULES["maxDeck"] + 1) if i not in slots), None)
    if not slot or not roster:
        return
    uid = max(u["uid"] for u in roster) + 1
    new = dict(name=card["name"], uid=uid, slot=slot, elite=False, equipment=[], facing="右")
    protected = set(book["protect"]) | set(plan["orders"].get("lockTargets", ()))
    protected.update(state.get("targets") or ())
    protected.update((state.get("target"), book.get("stackCore")))
    for group in plan["orders"].get("alternatives", ()):
        protected.update(group)
    for row in sorted(book["rows"], key=lambda a: (a["field"], a["use"])):
        u = roster[row["index"]]
        name = u["name"]
        old = plan["table"].get(name, {}).get("lineup", {})
        if (copies[name] != 1 or name in protected or row["refund"] != 1 or row["keep"]
                or old.get("role") not in ("羁绊补位", "临时补位", "过渡")
                or old.get("main") or old.get("seek") or old.get("routePriority")
                or any(u.get(k) for k in ("elite", "fixed", "keep", "primary", "equipment",
                                          "extraBond", "unavailable", "benchOnly"))):
            continue
        after = [v for v in roster if v is not u] + [new]
        trial = formation_plan(dict(state, roster=after, coins=0, store=[],
                                    hires=state["hires"]+1), width=2, passes=1)
        audit = trial["after"]
        dest = next((v[2:] for v in trial["units"] if v[0] == uid), None)
        if (not dest or audit["unblocked"] or audit["backlineFirst"] or audit["terrain"]["unsafe"]
                or RISK[trial["risk"][-1]] > RISK[plan["combat"]["verdict"]]
                or state["active"].keys() - audit["active"].keys()
                or not set(lineup.get("main", ())).intersection(audit["active"])):
            continue
        proposal = dict(buy=card["name"], slot=card["slot"], sell=name, uid=u["uid"],
                        pos=u.get("pos"), refund=1, dest=dest, risk=trial["risk"][-1])
        return review("funds", f"本店差一金，建议核对卖{name}买{card['name']}，"
                      f"试排后{proposal['risk']}，确认到账后重读本店", name=card["name"], proposal=proposal)


def _deploy_source(state, target):
    """休整期先调入空位，只记录实际占位，潜在叠层到下一轮再读。"""
    from stronghold.strategy.reconstruction import observed
    board = Board(state["map"], state.get("closed", ()), state.get("opened", ()))
    occupied = {tuple(u["pos"]) for u in state["roster"] if u.get("pos")}
    pos = tuple(target["pos"])
    units = [u for u in state["roster"] if u["name"] == target["name"]]
    if (len(units) == 1 and not units[0].get("pos") and units[0].get("slot") == target.get("slot")
            and target.get("replace") is None and not observed(state,board)
            and pos not in occupied and board.legal(units[0],pos) and sum(target["ifDeployed"].values()) > 0
            and not units[0].get("fixed") and state.get("remainingSeconds",99) >= 14
            and len(occupied) < state.get("maxBoard", RULES["maxBoard"])):
        return Decision(dict(op="deploySource", name=target["name"], uid=units[0]["uid"],
                             slot=target["slot"], pos=list(pos), facing="右", cost=0,
                             why="有可用空格，调入招募叠层干员后重新评分"),
                        context=dict(potential=target["ifDeployed"]))
    return review("placement", target["why"], name=target["name"], proposal=target)


def _make_hire_space(state, plan):
    """满整备但场上少一人，先把收尾方案中能直上的队员调到空格，再重新读店。"""
    from stronghold.live.identity import ambiguous_copies
    from stronghold.strategy.end_turn import formation_plan
    if (plan["bench"] != RULES["maxDeck"] or plan["occupied"] + 1 != plan["maxBoard"]
            or not (plan.get("hireProgress") or {}).get("nextGain")
            or state.get("remainingSeconds", 99)<25 or state.get("reconstructions") or state.get("birdcages")
            or state.get("uncertain") or state.get("avoidTiles") or plan["combat"]["verdict"] == "高危"):
        return
    target = next((n for n in names(state["store"]) if n in plan["table"]
                   and fresh_refund(plan, plan["table"][n], make_room=True)), None)
    if not target:
        return
    trial = formation_plan(state, width=2, passes=1)
    if trial["risk"][-1] == "高危" or trial["after"]["unblocked"] or trial["after"]["terrain"]["unsafe"]:
        return
    roster = state["roster"]
    conflict = ambiguous_copies(roster)
    occupied = {tuple(u["pos"]) for u in roster if u.get("pos")}
    for uid, name, x, y, face in trial["units"]:
        u = next(v for v in roster if v["uid"] == uid)
        if (name in conflict or u.get("pos") or not u.get("slot") or u.get("fixed")
                or name in ("Mon3tr", "夜莺") or (x,y) in occupied):
            continue
        team = [dict(v,pos=[x,y],facing=face) if v is u else v for v in roster]
        active = activated(counts(team))
        if active.get("炎", 0) >= 6 or state["active"].keys() - active.keys():
            continue
        return Decision(dict(op="deploySource", name=name, uid=uid, slot=u["slot"],
                             pos=[x,y], facing=face, cost=0,
                             why=f"场上有空位，先调入{name}，重读本店后再决定是否拿{target}"))


def _affordable_pair(state, plan):
    """没有合适现货时，用不结转的尾款再找一次在场白卡的对子或三连。"""
    if (not courtyard_enabled(state) or not 6 <= state["round"] <= 12
            or state["level"] not in (4, 5) or state["life"] <= 3
            or state.get("uncertain") or plan["combat"].get("coverage", {}).get("unguarded")):
        return
    from stronghold.market.economy import pool_hit
    from stronghold.strategy.miracle import market
    left = state["coins"] - 1
    pool = market(state)
    targets = {}
    for u in state["roster"]:
        name = u["name"]
        if (not u.get("pos") or u.get("elite") or u.get("unavailable") or name not in pool.cards):
            continue
        card = plan["table"].get(name, {})
        role = card.get("lineup") or {}
        triple = role.get("triple") or {}
        if (card.get("reason") or card.get("excluded") or card.get("model") == 0
                or card.get("cost", left+1) > left or not role.get("usable") or role.get("filler")
                or triple.get("missing") not in (1, 2) or triple.get("rewardOnly")):
            continue
        gain = value(card["dynamic"], card["cost"])
        if gain > 0:
            targets[name] = gain
    if targets:
        # 只计一店至少一张的保守下界，不把两个可能同时发生的收益相加。
        chance = pool_hit(pool, state["level"], list(targets))
        if chance > 0:
            return chance * min(targets.values()), sorted(targets)


def _last_roll(state, plan, focus):
    """退回 0 的余款没有跨轮价值。仅在无现货成交时，为下一轮找可冻结的核心或对子。"""
    from stronghold.market.economy import pool_hit
    from stronghold.strategy.miracle import market
    pool = market(state)
    target = {}
    for row in focus:
        name = row["name"]
        card = plan["table"].get(name, {})
        lineup = card.get("lineup", {})
        if (name not in pool.cards or card.get("excluded") or card.get("reason") or card.get("model")==0
                or row["value"] <= 0 or lineup.get("filler") or lineup.get("rewardOnly")):
            continue
        if card.get("merge") or lineup.get("seek") or lineup.get("routePriority") or card.get("copyTarget"):
            target[name] = row["value"]*.5
    if not target:
        return
    # E[max] 按阈值积分，同一商店同时出多目标时只计一次最高锁店价值。
    score = prev = 0.
    for threshold in sorted(set(target.values())):
        keep = [name for name,net in target.items() if net >= threshold]
        score += (threshold-prev) * pool_hit(pool,state["level"],keep)
        prev = threshold
    return score, sorted(target)


def _opening_followup(s, plan, refresh, card):
    """开局点亮灵巧后仍能再刷一店。只取还能买的首张强牌，不重复计点亮和同名收益。"""
    from stronghold.market.fund_plan import OPENING
    from stronghold.market.market_plan import search_value
    from stronghold.strategy.miracle import count_held, market
    order = plan["orders"]
    cash = s["coins"] - order["reserve"] - card["cost"]
    fee = int(not s["free"])
    if (not order["rolls"] or cash - fee < order["floor"]
            or plan["occupied"] + 1 >= plan["maxBoard"] or plan["bench"] + 1 >= RULES["maxDeck"]
            or s.get("remainingSeconds", 99) < 10 or refresh.get("net") is None):
        return 0
    # 此处保持实际余额、阵容不变。下次成交必须重读，不能把估算的第二张也下单。
    owned = {u["name"] for u in s["roster"]} | {card["name"]}
    items = [dict(x, value=x["value"]-max(0, x.get("delta", 0))) for x in refresh["cards"]
             if x["name"] in OPENING and x["name"] not in owned and x["cost"] <= cash-fee
             and not x.get("hireTrade") and not x.get("replace")]
    if not items:
        return 0
    items.sort(key=lambda x: -x["value"])
    held = count_held(s["roster"])
    held[card["name"]] += 1
    return max(0, search_value(market(s, held), s["level"], items, cash, s["free"], 1) or 0)


def _score(state, plan, first, second, turn):
    """现货、刷新、升级均按净收益比较。特殊交易保留原执行器需要的完整元数据。"""
    order = plan["orders"]
    plan["dryRolls"] = turn["dry"]
    legacy = confirmed(plan, first, second, 0)
    if legacy.get("coinBudget"):
        return review("funds", legacy["why"], coinBudget=legacy["coinBudget"], name=legacy.get("name"))
    if plan["vision"].get("reject") or plan.get("saleWarning"):
        return review("strategy", legacy.get("why") or "出售或远见缺口待核对")
    if plan.get("pendingHire"):
        return _deploy_source(state, plan["pendingHire"])
    if plan.get("openingStep") and plan["openingStep"]["op"] != "upgrade":
        return review("protocol", "先核实协议指令状态")
    if legacy.get("why") == "二次核对不一致":
        return review("recognition", "同店二次决策不一致")
    eco, limit = _window(state, plan, turn["dry"])
    advice = eco["next"]
    primary = ((eco.get("routePlan") or {}).get("picks") or [{}])[0]
    r, lv, cash = state["round"], state["level"], state["coins"]
    final_team = established(state)
    orb_pending = plan.get("orbReview") and "缪尔赛思" in names(state["store"])
    candidates = []
    actions = {}
    lock = state.get("lockIntent") or {}
    carry = (lock.get("round") == r - 1 and lock_matches(lock, r, state["store"]))

    def add(act, net, why, *, skip=None, check=None, fit=None):
        idx = len(candidates)
        row = {k: act[k] for k in ("op", "name", "slot", "cost", "level") if k in act}
        row.update(index=idx, net=round(float(net), 2), why=why)
        if skip:
            row["skip"] = str(skip)
        if check:
            row["check"] = check
        if fit:
            row["fit"] = fit
        candidates.append(row)
        actions[idx] = act

    gifts = {}
    # 满备战时，未生成自动出售指令的现货也必须计腾位损失。这里只估价，绝不由报价发起出售。
    space = space_options(plan) if plan["bench"] >= RULES["maxDeck"] else []
    full_court = (plan["bench"] >= RULES["maxDeck"] and eco.get("courtPlan")
                  and 7<=r<=13 and order.get("autoSpace"))
    for item in eco["offers"]:
        card, skip, check, approved = _offer(plan, item, legacy)
        if final_team and not skip:
            skip = late_use(state, card)
        if (not skip and not check and card.get("endItem") and card["name"]=="迅捷作战粮"
                and not card.get("targetPos") and not _ration_fit(state,card)):
            skip="铃兰暂在整备区，未确认上场后能用狐火覆盖首领"
        name = card["name"]
        preferred = (advice.get("name") == name and advice.get("slot", card["slot"]) == card["slot"])
        why = advice["text"] if preferred else (card.get("basis") or card.get("lineup", {}).get("why") or "现货净收益")
        net = item["value"]
        if card.get("spaceSale"):
            net -= card["spaceSale"]["netLoss"]
        elif (not skip and (check == "整备区已满，需确认腾位损失"
                           or full_court and card.get("promotion") and not check)):
            quote = next((q for q in space if q["name"] != name), None)
            if quote:
                net -= max(0, quote["netLoss"])
                why += f"。计入腾位净损失 {max(0, quote['netLoss']):g} 分"
            if full_court and card["kind"]=="unit" and not card.get("cycle"):
                # 三连完成后释放的槽位，不能拿来保证买入按钮现在就能点。
                important=(card.get("promotion") or card.get("courtPair") or card.get("courtyard",{}).get("priority",0)>=84
                           or card.get("lineup",{}).get("role")=="输出核心")
                if (quote and important and turn["sales"]<8 and not state.get("sellPlan")
                        and not card.get("opportunity") and state.get("remainingSeconds",99)>=14
                        and net>=max(2*GOLD,(eco["comparison"][0]["net"] or 0)+GOLD)):
                    card["spaceSale"]=dict(quote,recheckSolo=True,reason="先预演腾位，出售后仍须双帧重算同一槽")
                    why=f"卖{quote['name']}腾位后重读，"+why
                    check=None
                elif (not important and card.get("lineup",{}).get("role")=="羁绊补位"
                      and not card.get("lineup",{}).get("seek") and not card.get("reviewOnly")
                      and not item.get("rating",{}).get("healTrial")
                      and (not item.get("rating",{}).get("unlocks") or
                       item["rating"]["unlocks"]==["精准"] and state["active"].get("精准",0)>=2
                       and card.get("score",100)<55 and not item["rating"].get("strong"))
                      and not card.get("merge") and not quote and not preferred):
                    skip="无低损失腾位方案，不拆关键牌追补位"
                elif card.get("promotion"):
                    check="三连前无低损失腾位方案，先核对整备区"
        if approved and net > 0:
            net += GOLD
        if preferred and advice["op"] in ("buy", "gear", "defend"):
            net += GOLD
        if card.get("openingPick") and r <= 2 and not card.get("merge") and not skip:
            net = max(net, value(card["score"], card["cost"]))
        if (r <= 3 and cash == card["cost"] == 2 and card["kind"] == "unit"
                and plan["occupied"] < plan["maxBoard"] and not (skip or check or order["reserve"])
                and not any(card.get(key) for key in ("merge", "spaceSale", "cycle"))
                and net > -GOLD and blocker(dict(name=name,elite=False))
                and sum(blocker(u) for u in state["roster"] if not u.get("unavailable")) < 2):
            # 一名挡位不足以接住第三轮追加的悬赏。只为可用的第二名前排计短期价值。
            net += GOLD
            why = "余款补第二名前排，避免悬赏与主波同时到达时漏人"
        fund = eco.get("fundPlan") or {}
        # 基金模块已经把点亮、悬赏和可用空位纳入选牌。不能拿单张裸分与三刷总期望比。
        if (r <= 3 and preferred and advice["op"] == "buy" and fund.get("pickScore")
                and not (skip or check or card.get("merge") or card.get("spaceSale") or card.get("cycle"))
                and plan["occupied"] < plan["maxBoard"] and plan["bench"] < RULES["maxDeck"]
                and "灵巧" in item.get("rating", {}).get("unlocks", ())
                and "灵巧" not in state["active"] and card["cost"] <= cash-order["reserve"]):
            extra = _opening_followup(state, plan, eco["comparison"][0], card)
            net = max(net, value(fund["pickScore"], card["cost"]) + extra)
            why = advice["text"] + (f"。余款可再刷一店，首张强牌期望 {extra:.1f}" if extra else "")
        if (preferred and advice["op"] == "buy" and r <= 2 and not skip and not check
                and card.get("lineup", {}).get("ownedCopies") == 1 and not card.get("merge")
                and fund.get("pickScore") and plan["bench"] < RULES["maxDeck"]):
            # 对子可以先放整备区，不能把占用场上名额的替换损失扣两次。
            net = max(net, value(fund["pickScore"], card["cost"]) + max(0, fund.get("bountyDelta", 0)))
        if card.get("lineup", {}).get("role") == "输出核心" and card["lineup"].get("routePriority") and not card["lineup"].get("ownedCopies"):
            net += 2 * GOLD
        if (name in primary.get("seek", ()) and not any(u["name"] == name for u in state["roster"])
                and not skip and card["kind"] == "unit" and net > 0):
            # 解除主线缺口后还可收益多轮，越晚出现越少加分。
            net += GOLD * min(4, (15 - r) / 2)
            why = f"{primary['name']}首张目标，" + why
        trade = card.get("hireTrade") or item.get("hireTrade")
        if trade and not skip and (card.get("cycle") or trade.get("hold")):
            # 对已点亮的招募叠层只算本次确定增量。同回合下一次刷新仍可在周转后进行。
            if trade.get("net") == 0 and (trade.get("gain") or trade.get("ifDeployed")) and card.get("cycle"):
                # 刷新之后的机会仍在。只计一次刷新延续价值，不能再扣上场替换损失。
                net = max(net, GOLD) + max(0, (eco["comparison"][0]["net"] or 0)) + GOLD
            if trade.get("hold") and trade.get("spend", card["cost"]) <= 1 and trade.get("gain"):
                net += 2 * GOLD
                if (card["cost"] == 1 and not check and not trade.get("pair")
                        and cash - order["reserve"] - 1 >= order["floor"] and not order.get("risk")
                        and trade["gain"].get("炎") and plan["bench"] < RULES["maxDeck"] - 1):
                    # 花一金确定增加一次招募，牌先留在整备区，不能同时计算出售回款。
                    # 保留可继续刷新的预算，扣掉实际占用的一金。叠层折价沿用交易估值。
                    from stronghold.market.offer_value import trade_value
                    continuation = (eco["comparison"][0]["net"] or 0)
                    net = max(net, continuation + trade_value(trade))
            why = trade.get("why", why)
        if card.get("keepPair") or card.get("firstCarry"):
            net -= GOLD * card.get("lostRefund", 0)
        if card.get("keepPair"):
            why = f"{name}保留对子，按买入全价计费，不计第二名上场收益"
        fit = None
        healing = item.get("rating", {}).get("healTrial")
        late_trial = (final_team and net>0 and card["kind"]=="unit" and name!="缪尔赛思"
                      and name != state.get("target") and name not in (state.get("targets") or ()))
        if (healing or late_trial or preferred and advice["op"] == "defend") and not (skip or check or card.get("courtPair") or card.get("holdInvestor") or card.get("merge")
                or card.get("cycle") or card.get("spaceSale")):
            fit = fit_trial(state, card)
            if not fit["fits"]:
                role=card.get("lineup", {})
                if (card.get("victoria") and role.get("role") in ("叠层核心","输出核心")
                        and role.get("routePriority") and not role.get("ownedCopies")
                        and plan["bench"]<RULES["maxDeck"] and not state.get("benchFull")):
                    # 杰西卡的持装叠层不要求首接敌。试排未补防时不计救场分，
                    # 仍以首张核心的整备价值和装备、刷新、其他补强现货比较。
                    net = value(item["rating"]["buyScore"], card["cost"])
                    why = f"{fit['why']}，只计首张{name}的主线价值，整队另排"
                else:
                    skip = fit["why"]
            else:
                net += GOLD * (1 + int(fit["safer"]) + max(fit["lanes"], 0))
                if healing and fit["healed"] >= 2:
                    why = f"试排减少{fit['healed']}个无治疗位，原有阻挡未减少"
                    net += GOLD * min(3, fit["healed"])
                if late_trial and not (fit["safer"] or fit["lanes"]>0 or fit["delta"]>=12):
                    skip = "首领试排收益不足，不挤占装备预算"
        if (carry and name == lock.get("name") and card["slot"] == lock.get("slot")
                and not (skip or check or card.get("cycle") or card.get("spaceSale")) and net > 0):
            # 确定能买到的正收益目标优先于临近的刷新期望，最多按一次付费刷新。
            # 免费刷、阵容变化后不再值钱、风险交易都不能靠旧意图强行买入。
            net += min(GOLD, net * .4) if not state["free"] else .01
            why = "上轮锁定目标，本轮重算仍为正收益。" + why
        if (card.get("spaceSale") or {}).get("funding") and card.get("salePlan"):
            # 同一笔筹资只能计一次总损失和实际退款。可锁时 trade 只报提前一轮
            # 的增量，补回留店基准以与现钱三连同尺度比较，不再叠加推荐/首张奖励。
            quote = card["salePlan"]
            net = quote.get("netNow", quote["net"])
            why = f"卖出{'、'.join(x['name'] for x in quote['sell'])}补差价，整组保留价值损失{quote['loss']:g}分"
        tempo=(eco.get("courtPlan") or {}).get("upgrade")
        if (check and check.startswith("同名两张都在场") and lv<=2 and r<=4 and not skip
                and courtyard_enabled(state) and not state.get("frozen")
                and state.get("upgradeCost") and cash-order["reserve"]>=state["upgradeCost"]+card["cost"]
                and plan["combat"]["verdict"]!="高危" and state.get("remainingSeconds",99)>=18):
            card["upgradeFirst"]=True
        if (tempo and lv==3 and card.get("merge") and not skip and not check
                and tempo["left"]>=card["cost"] and not card.get("spaceSale")
                and advice["op"]=="upgrade" and not state.get("frozen")):
            # 升本不刷新原店，余额足够时保留第三张，先把奖励从四本提到五本。
            skip="先升四再碰，原店留有第三张，升本后重读核价"
        add(card, net, why, skip=skip, check=check, fit=fit)
        # 买来上场和卖本体取赠牌是两种用途。后者只能作为复核建议，不能走普通卖回。
        if (name in ("伊桑", "吉星") and name not in gifts and not item.get("avoidSale")
                and not item.get("rating", {}).get("excluded") and not approved
                and not legacy.get("salePlan") and check in (None, "买入收益依赖后续卖出回执")
                and not card.get("cycle")):
            quote = gift_quote(plan, card)
            gifts[name] = quote
            if quote and (skip or quote["net"] > net):
                add(dict(op="review", name=name, slot=card["slot"], proposal=quote),
                    quote["net"], quote["why"], check=quote["why"])

    # 两笔都能付清，且买入第三位投资人能核实，才延后同店的三连。成交后重新识别。
    sequence=(eco.get("fivePlan") or {}).get("sequence")
    if eco.get("courtPlan") and sequence:
        first,third=sequence
        ready=next((a for a in candidates if a["op"]=="buy" and a.get("name")==first
                    and not (a.get("skip") or a.get("check")) and a["net"]>0),None)
        if ready:
            for row in candidates:
                if row["op"]=="buy" and row.get("name")==third and not row.get("skip"):
                    ready["net"]=max(ready["net"],row["net"])
                    row["skip"]="投资人到齐后重读三连和奖励"
    # 只发一级升级。经济模块的多级方案已扣总费用，实际升一级后读新价。
    rows = eco["comparison"]
    refresh = rows[0]
    roll_cost = int(not state["free"])
    can_roll = (order["rolls"] and (not roll_cost or turn["dry"] < limit)
                and cash - roll_cost >= order["reserve"] + (order["floor"] if roll_cost else 0))
    roll_net = (refresh["net"] or 0) + (GOLD if advice["op"] == "roll" else 0)
    if not roll_cost and r < 15:
        # 免费刷新可用来找下一回合要锁的牌。仍须先比较本店现货和锁店。
        roll_net = max(roll_net, GOLD)
    roll_why = "扣除费用后的短程发牌期望"
    allow_roll = can_roll and (refresh["net"] is not None or not roll_cost)
    if (allow_roll and roll_cost and courtyard_enabled(state) and r<=4 and lv<3
            and cash == order["floor"]+1 and not order["reserve"] and not state.get("coinSlots")
            and turn["dry"] == 0 and state.get("remainingSeconds",99)>=10
            and -GOLD < roll_net <= 0 and not legacy.get("salePlan")
            and not any(c["net"]>0 and not c.get("skip") for c in candidates)):
        # 已拿过牌、余款不结转。扣除刷新费前有收益且仍可买一张二费，允许看一店。
        roll_net,roll_why=.01,"剩余一金不结转，保留二费购牌预算，仅看一店"
    if (not allow_roll and r < 15 and order["rolls"] and roll_cost == 1 and 0 < cash <= order["floor"]
            and not order["reserve"] and turn["dry"] < limit and state.get("remainingSeconds", 99) >= 8
            and plan["bench"] < RULES["maxDeck"] and not plan.get("recruitGear") and not plan.get("orbReview")
            and not any(c["net"] > 0 and not c.get("skip") for c in candidates)
            and not legacy.get("salePlan") and not state.get("coinSlots")):
        tail = _last_roll(state, plan, refresh.get("focus", []))
        if tail and tail[0] >= 1:
            roll_net, targets = tail
            allow_roll = True
            roll_why = "余款无合适现货，按剩余卡池找下一轮可锁的" + "、".join(targets)
        elif cash == order["floor"] and (pair := _affordable_pair(state, plan)):
            roll_net, targets = pair
            allow_roll, roll_net = True, max(.01, round(roll_net, 2))
            roll_why = "无合适现货，保留低费牌预算再找一店" + "、".join(targets) + "的对子或三连"
        elif cash == 1:
            # 不给空刷赋虚构战力。仅打破与收店的平局，任何应锁的目标都排在前面。
            allow_roll, roll_net = True, .01
            roll_why = "最后一金不会结转，刷新后先查目标和锁店"
    if (final_team and not allow_roll and order["rolls"] and turn["dry"]<limit
            and not order["reserve"] and not state.get("coinSlots") and not legacy.get("salePlan")
            and not orb_pending and not plan.get("recruitGear")
            and (not roll_cost or r==14 and cash>0 or cash>=3)
            and not any(x["net"]>0 and not x.get("skip") for x in candidates)):
        allow_roll, roll_net, roll_why = True, .01, "主力齐备，余款再找可用装备，下一店重新比较"
    add(dict(op="roll", cost=roll_cost), roll_net, roll_why, skip=None if allow_roll else "预算或连续空刷上限")
    cost = state.get("upgradeCost")
    if lv < 6 and number(cost) and cost <= cash - order["reserve"]:
        options = [v for v in rows[1:] if v["net"] is not None and not v["defer"]]
        best = max((v["net"] for v in options), default=0)
        want = advice["op"] == "upgrade" and advice.get("cost") == cost
        # 升本会改变下轮自然发牌，给这项额外机会一个有上限的估值。
        # 不能把最高现货分直接当成升本收益，导致终端再高也被压过。
        if want:
            tempo=(eco.get("courtPlan") or {}).get("upgrade")
            if tempo:
                best=max(best,tempo["value"])
            fund = eco.get("fundPlan") or {}
            ready = (fund.get("bounty") or {}).get("ready")
            bonus = GOLD * (4 if r <= 2 and ready else 2 if lv < 4 else 1)
            best = max(best, 0) + bonus
        catch_up = (not want and ((lv == 2 and 5 <= r <= 7) or (lv == 3 and 7 <= r <= 9))
                    and plan["occupied"] == plan["maxBoard"] and plan["combat"]["verdict"] != "高危"
                    and not any(not x.get("skip") and x["net"] > 0 for x in candidates if x["op"] == "buy")
                    and not (order["reserve"] or state["free"] or plan.get("orbReview")
                             or plan.get("recruitGear") or legacy.get("salePlan"))
                    and sum(blocker(u) for u in state["roster"] if u.get("pos")) >= 2
                    and state.get("remainingSeconds",99) >= 10 and (turn["dry"] or lv == 2))
        reason = advice["text"] if want else "解锁高阶卡池的净期望"
        pair_upgrade=max((row["net"] for row in candidates if actions[row["index"]].get("upgradeFirst")),default=0)
        if pair_upgrade>0:
            best=max(best,pair_upgrade+GOLD)
            reason="升本后仍买得起原店第三张，先升级再复核三连少一人的防线"
            want=True
        if catch_up:
            # 低本已满员且本店没有正收益牌。只比较二升三、三升四，不把追赶补分带到五本。
            best = max(best, GOLD * (1 + min(2,turn["dry"])))
            reason = "满员且本店无补强，保留本轮可升本的机会，下一店重算"
        add(dict(op="upgrade", level=lv+1, cost=cost), best, reason,
            skip="终端已经到手，保留直接补强预算" if final_team and lv==5 and best<=max(roll_net,0)
            else None if want or options or catch_up else "留本收益更高")
    lock = freeze_target(plan, second, 0)
    if not lock and legacy["op"] == "freeze":
        lock = legacy
    if not lock and advice["op"] == "freeze" and r < 15:
        name = advice.get("name")
        table = plan["table"].get(name, {})
        store = names(state["store"])
        raw = next((c["net"] for c in candidates if c["op"] == "buy" and c.get("name") == name), 0)
        if (name in store and table.get("kind") == "unit" and not table.get("reason")
                and (raw > 0 or table.get("merge") or table.get("copyTarget") or store.count(name) >= 2
                     or name in order.get("lockTargets", ()))
                and not table.get("excluded") and table.get("model") != 0
                and table["cost"] > cash and order.get("autoFreeze", True)):
            lock = dict(op="freeze", name=name, slot=store.index(name)+1, why=advice["text"])
    if lock and final_team and late_use(state, plan["table"].get(lock.get("name"),{"name":""})):
        lock = None
    if lock and r < 15:
        # 经济模块有时返回目标标价，不是冻结支出。冻结动作本身不扣款。
        lock = dict(lock, cost=0)
        table = plan["table"].get(lock.get("name"), {})
        focus_value = max((f["value"] for f in refresh.get("focus", []) if f["name"] == lock.get("name")), default=0)
        bonus = max(1, focus_value*.5, value(table.get("score", 0), table.get("cost", 0)) * .5)
        add(lock, bonus, lock.get("why") or "保留下一轮目标")
    add(dict(op="close"), 0, "转入收尾排阵")
    candidates.sort(key=lambda x: (bool(x.get("skip")), -x["net"], x["op"] != "close", x["index"]))
    best = candidates[0]
    chosen = actions[best["index"]]
    route = primary.get("name")
    context = dict(risk=plan["combat"]["verdict"], route=route, advice=advice["op"],
                   dry=turn["dry"], legacy=legacy["op"])
    funding = _opening_shortfall(state, plan, candidates, actions) if chosen["op"] == "close" else None
    open_slot = _make_hire_space(state, plan) if chosen["op"] in ("close", "roll") and not funding else None
    if open_slot:
        result = open_slot
    elif funding:
        result = funding
    elif best.get("check"):
        result = review("transaction", best["check"], name=best.get("name"))
        if chosen.get("proposal"):
            result.action.update(proposal=chosen["proposal"], slot=chosen["slot"])
    elif chosen["op"] == "close" and not state["roster"]:
        result = review("strategy", "空场无法收尾，请核实开局牌和资金")
    elif chosen["op"] == "close" and cash > order["floor"]:
        result = review("funds", "仍有购牌预算，当前没有正收益交易，复核目标或资金用途")
    elif chosen["op"] == "close" and (legacy.get("salePlan") or plan.get("recruitGear") or orb_pending):
        result = review("strategy", legacy.get("why") or "尚有待处理的筹资、检索或转职")
    else:
        if (chosen["op"]=="buy" and not chosen.get("freezeAfter") and not chosen.get("spaceSale")
                and not chosen.get("cycle") and not chosen.get("merge")):
            split = split_offer(plan, chosen, names(state["store"]), cash-order["reserve"])
            if split:
                chosen = dict(chosen, freezeAfter=split)
        action = {k: chosen[k] for k in ("op", "name", "cost", "slot", "kind", "cycle", "promotion",
                                        "spaceSale", "level", "freezeAfter", "soloSwap") if k in chosen}
        if chosen.get("soloSwap"):
            swap=chosen["soloSwap"]
            best["why"] += f"。{swap['out']}留整备区" + (
                f"，先核对{swap['guard']}接防" if swap["guard"] else "，按整队重排")
        action.update(why=best["why"], net=best["net"], route=route)
        result = Decision(action, payload=dict(card=chosen, order=order, reference=second))
    result.context = context
    result.candidates = candidates
    return result


def score_shop(game, first, second):
    """入口既用于双帧回放，也用于 Pilot 的纯本地模式，不需要模型权重。"""
    s = shop_view(game.data, first, second)
    if s.get("remainingSeconds", 99) < MIN_SECONDS:
        return review("timeout", "剩余时间不足，停止商店输入")
    if game.turn["actions"] >= MAX_STEPS:
        return review("limit", "已达单回合操作上限")
    if second.get("protocolSkill") == "lit":
        if (opening(s) != FUND or (s.get("currentCommand") and canonical(s["currentCommand"]) != FUND)
                or game.turn["skills"] >= 3):
            return review("protocol", "核实指令、次数和目标")
        return Decision(dict(op="skill", why="先确认私募基金实际到账"))
    if s["frozen"]:
        return Decision(dict(op="close", why="本店已锁定，不重复点击"))
    order = local_order(s, game.turn)
    plan = prepare(s, order)
    if s.get("pendingFreeze"):
        target = s["pendingFreeze"]
        if names(s["store"]) != target["store"] or s["round"] == 15:
            return review("recognition", "购买后需冻结的原店或目标已变化")
        freeze = dict(op="freeze", name=target["name"], slot=target["slot"], why="已买一张，锁住剩余目标")
        return Decision(freeze, payload=dict(card=freeze, order=order, reference=second))
    return _score(s, plan, first, second, game.turn)
