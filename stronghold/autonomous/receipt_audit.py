"""历史执行校验与新评分严格分开。只用当时确实发生的交易来检验状态迁移。"""
from collections import Counter
from copy import deepcopy

from stronghold.autonomous.decision import shop_view
from stronghold.autonomous.game_state import require
from stronghold.market.roll_policy import names


def _receipt(g, action, tail, following):
    op = action["op"]
    if op == "buy":
        sale = next((x for x in tail if "bought" in x), None)
        require(sale and sale.get("verified") and sale["bought"] == action["name"], "旧购买未确认")
        require(not any("saleFailed" in x for x in tail), "旧周转买入后未确认卖出")
        checkpoint = next((x for x in tail if "checkpoint" in x and "spaceSale" not in x), None)
        require(checkpoint, "旧购买缺少完整名单回执")
        state = checkpoint["checkpoint"]
        post = sale.get("post")
        if action.get("promotion") and post is None:
            # 连续接管模式的合成先记录三选一，再记录回店后的名单，没有普通购买的 post。
            picked = next((x["rewardChoice"] for x in tail if "rewardChoice" in x), {})
            proof = next((x for x in tail if "rewardReceipt" in x), {})
            reward, slot = checkpoint.get("reward"), proof.get("slot")
            choices, idx = sale.get("choices") or [], picked.get("index")
            require(sale.get("promotion") == action["promotion"] and type(idx) is int
                    and 0 <= idx < len(choices) and choices[idx] == picked.get("name") == reward
                    and proof.get("verified") is True and proof.get("rewardReceipt") == reward
                    and type(slot) is int and any(u.get("slot") == slot and u["name"] == reward
                        and u["uid"] > g.max_uid for u in state["roster"]),
                    "合成三选一、奖励回执或新增槽不一致")
            # 奖励尚未进入独立 post 时，余额、售空位置、晋升继承和获得次数由 commit 重验。
            post = state
        require(post, "旧购买缺少回店画面")
        require(names(post.get("store", [])) == names(state["store"])
                and all(post[k] == g.data[k] for k in ("round","level","life","actualDifficulty"))
                and post["coins"] == g.data["coins"] - action["cost"], "原始扣款与售空回执不一致")
        if action["kind"] == "unit" and not (action.get("promotion") or action.get("cycle")):
            require(any(u.get("slot") == sale["slot"] and u["name"] == action["name"]
                        and u["uid"] > g.max_uid for u in state["roster"]), "新干员槽位与旧图不符")
        return dict(verified=True, state=state, sales=[x["spaceSale"] for x in tail if "spaceSale" in x],
                    reward=checkpoint.get("reward"),mergeProof=checkpoint.get("mergeProof"))
    if op == "roll":
        proof = next((x for x in tail if "refreshReceipt" in x), None)
        cost = action["cost"]
        cash = g.data["coins"] - cost
        if proof:
            require(proof["refreshReceipt"] == "verified" and proof.get("observed") == cash,
                    "原刷新未确认")
        require(following, "缺少同批下一店的两帧")
        state = dict(g.data, coins=cash, store=[], free=g.data["free"] - int(not cost))
        return dict(verified=True, state=shop_view(state, following["first"], following["obs"]))
    if op == "freeze":
        lock = next((x for x in tail if "freeze" in x), None)
        require(lock and lock["freeze"] == action["name"] and lock.get("verified") and
                lock.get("checks", []).count(True) >= 2, "冻结缺少两帧确认")
        return dict(verified=True, state=dict(g.data, frozen=True))


def _adjacent_solo(events, solo, index):
    """单笔模式每个动作都有独立批次。只认连续版本，排除接管、重扫和其他动作间隔。"""
    if index + 1 >= len(events) or not solo:
        return
    first, second = events[index:index+2]
    if first["id"] == second["id"] or first["decision"]["op"] != "roll":
        return
    def matches(step, entry):
        stamp = entry.get("time")
        return (stamp is not None and step.get("phase") == "shop"
                and step.get("started", float("inf")) <= stamp <= step.get("time", 0)
                and step.get("round") == entry["obs"].get("round")
                and all(step["action"].get(k) == entry["decision"].get(k)
                        for k in ("op", "slot", "name", "cost")))
    matches_before = [i for i, e in enumerate(solo[:-1]) if matches(e, first)]
    if len(matches_before) != 1:
        return
    i = matches_before[0]
    a, b = solo[i:i+2]
    if (a.get("status") == "verified" and a.get("nextPhase") == "shop"
            and b.get("revision") == a.get("revision", -2) + 1 and a["round"] == b["round"]
            and matches(b, second) and a.get("after", {}).get("balance") == second["obs"].get("coins")):
        return second


def verify(root, rows=None, *, archive=None):
    from stronghold.autonomous.replay import _history, _lines
    events = list(_lines(root / "rolls.jsonl"))
    indices = [i for i,event in enumerate(events) if "decision" in event]
    decisions = [events[i] for i in indices]
    path = root / "solo" / "decisions.jsonl"
    solo = list(_lines(path)) if path.is_file() else []
    accepted, attempted, problems = Counter(), Counter(), []
    aligned = dict(attempted=Counter(), accepted=Counter(), problems=[])
    history = _history(root)
    for index, (old, event, _) in enumerate(history, 1):
        action = event["decision"]
        op = action["op"]
        if op not in ("roll","buy","freeze"):
            continue
        attempted[op] += 1
        offset = indices[index-1]
        nxt = indices[index] if index < len(indices) else len(events)
        tail = [x for x in events[offset+1:nxt] if x["id"] == event["id"]]
        following = events[nxt] if nxt < len(events) and events[nxt]["id"] == event["id"] else None
        if following is None and any(x.get("refreshReceipt") == "verified" for x in tail):
            following = _adjacent_solo(decisions, solo, index - 1)
        # 分别提交到两个副本。不能把原局第 N 笔回执套到不同槽位、不同周转方式的新建议上。
        checks = [(action, accepted, problems)]
        if rows is not None:
            row = rows[index-1]
            require(row["index"] == index and row["batch"] == event["id"], "回执与商店节点错位")
            if row["sameAction"]:
                aligned["attempted"][op] += 1
                checks.append((row["new"],aligned["accepted"],aligned["problems"]))
        for proposal, success, failures in checks:
            g = deepcopy(old)
            try:
                g.data = shop_view(g.data, event["first"], event["obs"])
                g.issue(dict(proposal, revision=g.revision))
                receipt = _receipt(g, proposal, tail, following)
                g.commit(dict(receipt, op=op, revision=g.revision))
            except (ValueError, KeyError, IndexError, TypeError) as e:
                problem=dict(index=index,round=g.data["round"],op=op,name=proposal.get("name"),why=str(e))
                if archive is not None and failures is aligned["problems"]:
                    try:
                        problem["supplement"]=archive.supplement(old,event,proposal,tail,following)
                    except (ValueError,KeyError,IndexError,TypeError,OSError) as extra:
                        problem["supplementError"]=str(extra)
                failures.append(problem)
            else:
                success[op] += 1
    return dict(attempted=attempted, accepted=accepted, problems=problems, aligned=aligned)
