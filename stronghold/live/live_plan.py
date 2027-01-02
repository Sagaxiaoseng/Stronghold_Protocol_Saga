"""把已识别的备战画面转换成分层推演状态。缺失的动态读数不能从示例局补。"""
from stronghold.core.board import OPS, TILES, planner, shop
from stronghold.market.coin_budget import amounts, budget
from stronghold.demo import decide
from stronghold.strategy.miracle import V, fee
from stronghold.strategy.ratings import counts, activated
from stronghold.strategy.opening_roster import recommend, with_opening

KEYS = ("protocol", "map", "types", "layers", "previous", "bans", "banned", "custom",
        "boss", "hidden", "others", "closed", "scale", "free", "target", "goal",
        "strategy", "players", "guarantee", "upgradeCost", "upgradeReserve",
        "remainingSeconds", "setupPending", "maxBoard", "benchFull", "hires",
        "openingProtocol", "currentCommand", "commandReady", "commandCooldown", "commandUsed",
        "doubleFrom","waveSeconds","twoPrecisionSeconds","bossCenter","bossSize","largeBoss","slowWave","targets","bounties","capabilities",
        "eliteChoices","gearChoices","stops","sellPlan","openingRolled","events","rateNames",
        "bondGoals","transferTargets","gearHeld","brief","route","previousRoute","inventory","opened","speedKill",
        "recruitTargets","laneLoads","avoidTiles","endTurn","bossStop","bossBindable",
        "artilleryCenters","autoFreeze","expectedFormation","victoriaPurchases","victoriaPending","ironTurrets")


def infer_active(roster):
    return activated(counts(roster))


def wave_summary(s):
    r = s["round"]
    game = planner.from_state(s)
    report = game.forecast(r, s.get("seen",{}), s.get("extras",{}), full=False)
    top = max(report["cases"], key=lambda a: a["p"])
    return {"round":r, "types":report["types"], "cases":len(report["cases"]),
            "mostLikely":{"weight":round(top["p"],6), "type":top["type"], "wave":top["wave"],
                          "enemies":[{"id":u["id"],"name":u["name"],"count":u["count"],
                                      "hp":u["hp"],"atk":u["atk"]} for u in top["units"]]}}


def integrate(obs, profile=None, budget_ms=0):
    """假设队伍不变，分开估计即将交战的本轮与下一轮。"""
    profile = profile or {}
    mode = obs.get("mode") or profile.get("mode","个人20")
    if planner.personal_difficulty(obs.get("actualDifficulty")):
        mode="个人20"
    result = {"model":mode, "issues":list(obs.get("issues", []))}
    issues = result["issues"]
    if obs.get("screen")=="bp":
        if not issues:
            result["opening"]=recommend(obs)
            issues.extend(result["opening"].get("review",[]))
        return result
    if profile.get("expectedFormation") and profile["expectedFormation"].get("round")!=obs.get("round"):
        profile={k:v for k,v in profile.items() if k!="expectedFormation"}
    r = obs.get("round")
    if not isinstance(r,int) or not 1 <= r <= 15:
        issues.append("回合未确认，停止推演")
        return result
    s = {k:profile[k] for k in KEYS if k in profile}
    if "coinSlots" in obs:
        s["coinSlots"]=obs["coinSlots"]
    s.update({k:obs[k] for k in ("bans","banned","custom") if obs.get(k) is not None})
    s=with_opening(s)
    seen = {str(k):v for k,v in profile.get("seen",{}).items() if 1 <= int(k) <= r}
    for hint in obs.get("previews",[]):
        n = hint.get("round")
        if n in (r, r+1) and hint.get("seen"):
            seen[str(n)] = hint["seen"]
    s.update(mode=mode,round=r,seen=seen,extras=profile.get("extras",{}))
    # 指定的波次/各组入口只用于当前回合，避免把上一轮的路线带入下一轮。
    if obs.get("groups"):
        s.update({k:obs[k] for k in ("groups","wave","kind") if k in obs})
    if obs.get("actualDifficulty") is not None:
        s["actualDifficulty"]=obs["actualDifficulty"]
    for k in ("free","upgradeCost","remainingSeconds","setupPending","benchFull","maxBoard","hires",
              "protocol","openingProtocol","currentCommand","commandReady","commandCooldown","commandUsed",
              "waveSeconds","twoPrecisionSeconds","bossCenter","bossSize","largeBoss","slowWave","targets","bounties","capabilities","eliteChoices","gearChoices",
              "stops","sellPlan","openingRolled","events","rateNames","bondGoals","transferTargets","gearHeld","brief",
              "route","previousRoute","inventory","opened","recruitTargets","laneLoads","avoidTiles","endTurn","speedKill",
              "bossStop","bossBindable","artilleryCenters","autoFreeze","frozen","expectedFormation","postMoveVerified","confirmedSurplus",
              "victoriaPurchases","victoriaPending","ironTurrets"):
        if obs.get(k) is not None:
            s[k] = obs[k]
    for k in ("boss","hidden"):
        if obs.get(k):
            s[k]=obs[k]
    if obs.get("map") in TILES:
        s["map"] = obs["map"]
    for n in (r,r+1):
        if n > 15: continue
        key = "current" if n == r else "next"
        try:
            result[key] = wave_summary(dict(s,round=n))
            result[key]["observation"] = seen.get(str(n))
            if n==15: result[key]["conditional"] = "仅在触发隐秘核心时"
        except (ValueError,KeyError) as exc:
            issues.append(f"R{n} 敌情冲突，{exc}")
    if "current" not in result:
        return result
    need = [k for k in ("life","level","coins","board","bench") if obs.get(k) is None]
    if s.get("map") not in TILES:
        need.append("map")
    if need:
        issues.append("缺少 " + "、".join(need) + "，仅推算敌情")
        return result
    if not (1 <= obs["level"] <= 6 and obs["coins"] >= 0 and obs["life"] > 0):
        issues.append("等级、费用或生命异常，跳过阵容推演")
        return result
    roster = []
    for field in ("board","bench"):
        for item in obs[field]:
            if item.get("name") not in OPS or (field=="board" and not item.get("pos")):
                issues.append("有未确认的干员或站位，跳过阵容推演")
                return result
            u = {k:item[k] for k in ("name","elite","copies","equipment","extraBond","facing","keep","sell","currentAtk","currentHp","currentDef",
                                     "sellPrice","salePrice","fixed","benchOnly","unavailable","slot","primary") if k in item}
            u.update(uid=len(roster)+1, pos=item.get("pos") if field=="board" else None)
            roster.append(u)
    s.update(life=obs["life"], level=obs["level"], coins=obs["coins"], roster=roster,
             active=obs.get("active") if obs.get("active") is not None else profile.get("active", infer_active(roster)),
             layers=obs.get("layers") if obs.get("layers") is not None else profile.get("layers",{}),
             store=obs.get("store"))
    if any(b not in s["layers"] for b in s["active"]):
        issues.append("未录入的已激活盟约层数按 0 估算")
    if "protocol" not in s and "openingProtocol" not in s:
        issues.append("未指定协议，未计入协议加成")
    offers = []
    for index,card in enumerate(obs.get("store") or [],1):
        if isinstance(card,str):
            card = {"name":card}
        name = card.get("name")
        if name not in OPS:
            continue
        price = card.get("price", card.get("cost"))
        if price is None:
            base_price = OPS[name].get("price")
            if base_price is None and name in (s.get("custom") or {}):
                base_price = shop.RULES["customPool"]["price"][str(s["custom"][name])]
            if base_price is not None:
                price = fee(name, base_price, s["layers"].get(V, 0))
        offers.append(dict(slot=card.get("slot",index),name=name,price=price,
                           affordable=price<=s["coins"] if price is not None else None,
                           owned=sum(u.get("copies",(OPS[name].get("upgradeCopies") or 3) if u.get("elite") else 1)
                                     for u in roster if u["name"]==name)))
    result["offers"] = offers
    wallet=budget(s["coins"],amounts(s),s.get("upgradeReserve",0))
    if wallet:
        result["coinBudget"]=wallet
        for offer in offers:
            if offer["price"] is not None:
                offer["affordableAfterRedeem"]=offer["price"]<=wallet["spendableAfter"]
    if s.get("target") and any(a["name"] == s["target"] for a in offers):
        result["targetVisible"] = s.pop("target")
        more = s.get("targets") or []
        s["targets"] = [result["targetVisible"], *([more] if isinstance(more,str) else more)]
    result["state"] = s
    try:
        result["decision"] = decide(s,budget_ms)
        if s.get("brief") or s.get("bondGoals") or result["decision"].get("economy",{}).get("routePlan"):
            from stronghold.market.market_plan import compact
            result["brief"] = compact(result["decision"])
        if "next" in result:
            future = dict(s, round=r+1, previous=result["decision"]["effective"], store=None)
            for k in ("groups","wave","kind"):
                future.pop(k,None)
            for k in ("target", "free", "upgradeCost", "remainingSeconds","coins","upgradeReserve",
                      "hires","setupPending","benchFull","commandReady","commandCooldown","commandUsed",
                      "waveSeconds","twoPrecisionSeconds","bossCenter","bossSize","largeBoss","slowWave","targets","bounties","capabilities","eliteChoices","gearChoices",
                      "stops","sellPlan","openingRolled","events","rateNames","endTurn","laneLoads","avoidTiles","recruitTargets",
                      "bossStop","bossBindable","frozen","expectedFormation","postMoveVerified","confirmedSurplus","coinSlots"):
                future.pop(k, None)
            future["roster"]=[{k:v for k,v in u.items() if k not in ("currentAtk","currentHp","currentDef")} for u in roster]
            result["nextIfUnchanged"] = decide(future,0)
    except (ValueError,KeyError,IndexError) as exc:
        issues.append("需核对局面，" + str(exc))
    return result
