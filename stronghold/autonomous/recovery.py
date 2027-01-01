"""重读窗口只接收一次输入之后的观察。分歧时整帧核对，不拼接余额和其他商店。"""
from copy import deepcopy

from stronghold.autonomous.game_state import Conflict, require
from stronghold.live.review_resume import clean, same_view


def _card_key(row):
    return row.get("slot"), row.get("kind"), row.get("name")


def _same_scene(a, b):
    return all(a.get(k) == b.get(k) for k in ("screen", "round", "actualDifficulty", "life",
               "remaining", "level", "protocolSkill", "frozen","reconstructions")) and a.get("screen") == "shop"


def _clean(v):
    return type(v.get("frozen")) is bool and clean(dict(v, frozen=False), skill=True)


def _cards_compatible(views):
    """已经读到别的姓名或槽位结构不同，都不能用后两次读数覆盖。"""
    return len({tuple(map(_card_key, v.get("store") or [])) for v in views}) == 1


def consensus(frames, *, expected=None):
    """选择两次不同采集的读数。最新一帧必须参与，正常双帧不调整分数。

    低置信度只在三次店面、卡名和金额相同，最新一次有高置信度支持时才可补证。
    余额矛盾只接受最新值等于已核实账面且另有两次独立读数相符的情形。
    """
    require(len(frames) >= 2, "等待第二次读数")
    tail = list(frames[-6:])
    a, b = tail[-2:]
    require(a is not b and isinstance(a,dict) and isinstance(b,dict), "需要两张独立的商店观察")
    if _clean(a) and _clean(b) and _same_scene(a,b) and same_view(a, b):
        return (a, b), []
    require(_clean(b), "最新一帧仍未可靠识别")
    seq = []
    for v in reversed(tail):
        if (not isinstance(v, dict) or not _same_scene(v,b)
                or not _cards_compatible((v,b)) or any(k is v for k in seq)):
            break
        seq.append(v)
    require(len(seq) >= 2, "重读期间换店、回合或画面发生变化")
    # 余额一帧缺字时可跳过。已经出现另一笔可信金额时，必须有足够的账面和画面证据。
    valid = [v for v in seq if _clean(v) and same_view(b,v)]
    if len(valid) >= 2:
        idx = next(i for i,v in enumerate(seq) if v is valid[1])
        skipped = seq[1:idx]
        soft = all(v.get("coins") in (None,b["coins"]) and
                   set(v.get("issues",[])) <= {"费用未确认"} and v.get("coinSlots")==b.get("coinSlots")
                   for v in skipped)
        if soft:
            return (valid[1],b), ["跳过缺字或低置信度帧，前后完整店面一致"]
        # 不将另一种币面、兑换或任何不明支出算作识别噪声。
        if ((len(valid) >= 3 or b.get("amountChecked") is True) and b["coins"] == expected and len(skipped)==1
                and not skipped[0].get("issues") and skipped[0].get("coinSlots")==b.get("coinSlots")
                and type(skipped[0].get("coins")) is int and skipped[0]["coins"] > expected
                and expected>0 and skipped[0]["coins"]//10==expected and not b.get("protocolSkill")):
            return (valid[1], b), ["账面与独立复读一致，排除一帧金额尾部误读"]
    # 不把两张低分观测相互当作强证据。只给较弱那一帧补上可追溯的旁证。
    require(len(seq) >= 3 and all(same_view(v,b) and not v.get("issues") for v in seq[:3]),
            "未获得同店独立一致的完整读数")
    corrected = deepcopy(a)
    evidence = []
    for x, y, z in zip(corrected["store"], b["store"], seq[2]["store"]):
        if x.get("kind") == "empty" or x.get("score",0) >= .80:
            continue
        require(min(x.get("score",0),z.get("score",0)) >= .73 and y.get("score",0) >= .90
                and x.get("name") and _card_key(x)==_card_key(y)==_card_key(z), "卡名缺少独立强证据")
        x.update(rawScore=x["score"],score=y["score"],confirmedBy="sameShop3")
        evidence.append(f"第{x['slot']}格{x['name']}连续三次同名，末帧高置信度")
    require(evidence and _clean(corrected), "卡名未通过重读")
    return (corrected,b), evidence


def stable_pair(history, *, expected=None):
    """复核未点击的参考商店。禁止用旧画面掩盖最新帧出现的费用或柜台变化。"""
    try:
        return consensus(history,expected=expected)
    except (Conflict, KeyError, IndexError, TypeError):
        return None
