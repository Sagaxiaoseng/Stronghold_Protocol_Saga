"""辨别展开商店中的免费三选一。来源和是否可点击仍须由交易流程核对。"""
import numpy as np
from stronghold.core.shop import promotion_tier

from stronghold.live.live_vision import OPERATORS, OPS, crop, norm, normalized


def _free_price(small, x):
    """青色零的上下左右都有笔画，中心留黑。普通折扣价的颜色本身不能证明免费。"""
    b, g, r = small[559:571, x-5:x+6].astype(np.int16).transpose(2, 0, 1)
    ink = (g > 100) & (g > r + 24) & (b > 95)
    sides = (ink[:3, 3:8], ink[-3:, 3:8], ink[3:9, :3], ink[3:9, -3:])
    return (ink[3:8, 4:7].sum() <= 1 and all(side.sum() >= 5 for side in sides)
            and np.count_nonzero((g > 145) & (b > 135) & (r < 100)) >= 2)


def reward_state(frame):
    """只接受已校准的 BGR 帧。免费三选一也可能来自装备，不能据此推断发生三连。"""
    if not isinstance(frame, np.ndarray) or not frame.size or frame.dtype != np.uint8:
        return "unknown"
    try:
        small = normalized(frame)
    except ValueError:
        return "unknown"

    # 收店画面没有同位置的剩余部署人数。金额的金色菱形和字框排除过场及灰屏。
    b, g, r = small[550:578, 1035:1118].transpose(2, 0, 1)
    if (np.count_nonzero((r > 170) & (g > 100) & (b < 95)) < 100
            or np.count_nonzero(small[442:465, 1013:1149].min(axis=2) > 160) < 300):
        return "unknown"

    freeze = small[500:521, 961:997]
    refresh = small[497:517, 1080:1127]
    frost = small[488:519, 903:954].astype(np.int16)
    blue = (frost[:, :, 0] - frost[:, :, 2]).mean()
    saturation = np.ptp(freeze, axis=2).mean()
    free = all(_free_price(small, x) for x in (704, 835, 966))
    # 钱用光时刷新键也会变灰，此时仍能凭蓝色冻结键确认普通商店。
    if blue > 75 and saturation > 30 and not free:
        return "shop"
    if (not free or abs(blue) > 8 or saturation > 8 or np.ptp(refresh, axis=2).mean() > 8
            or np.ptp(freeze) < 110 or np.ptp(refresh) < 55):
        return "unknown"
    # 不同等级会改变左边的槽数，最右三格及紧邻的一个空槽位置始终固定。
    if (np.median(small[676:695, 506:593]) < 45
            and all(np.median(small[676:695, x:x+87]) > 100 for x in (637, 768, 899))):
        return "reward"
    return "unknown"


def _candidate(label):
    """仅处理光标遮住字尾、漏字或已实测的同形字，排除能读作其他完整干员名的情况。"""
    if label in OPERATORS:
        return None
    if label == "铜":
        return OPERATORS.get("锏")  # 还需三行盟约及两次读名都一致
    if len(label) < 2:
        return None
    matches = [name for key, name in OPERATORS.items()
               if key.startswith(label) or (key.startswith(label[:2]) and len(key) == len(label)+1
                   and any(key[:i] + key[i+1:] == label for i in range(2, len(key))))]
    return matches[0] if len(matches) == 1 else None


def covered_shop_name(reader, frame, item, x, level):
    """常规商店的遮字复核。只接受唯一前缀、复读全名和每一行盟约都吻合的未知卡。"""
    raw = norm(item.get("raw") or "")
    if (item.get("kind") != "operator" or item.get("name") or item.get("score", 0) < .90
            or len(raw) < 3 or raw in OPERATORS or type(level) is not int or not 1 <= level <= 6):
        return None
    name = OPERATORS.get("摆渡人") if raw == "摆渡入" else _candidate(raw)
    data = OPS.get(name, {})
    bonds = data.get("bonds", ())
    if (len(bonds) < 2 or data.get("tier", 7) > level
            or sum(k.startswith(raw[:2]) for k in OPERATORS) != 1 or reward_state(frame) != "shop"):
        return None
    full, confidence = reader.line(crop(frame, x-2, 673, x+80, 697))
    if confidence < .90 or norm(full) not in (raw, norm(name)):
        return None
    prefix, score = reader.line(crop(frame, x, 673, x+33, 697))
    if score < .94 or norm(prefix) != raw[:2]:
        return None
    scores = [item["score"], confidence, score]
    for j, bond in enumerate(reversed(bonds)):
        label, score = reader.line(crop(frame, x-5, 653-15*j, x+90, 675-15*j))
        if score < .94 or norm(label) != norm(bond):
            return None
        scores.append(score)
    return name, min(scores)


def refine_reward(reader, frame, obs):
    """普通商店复读之后，仅补充有独立盟约证据的奖励名。选中的确认框必须保持原样。"""
    store = obs.get("store") or []
    level = obs.get("level")
    if (obs.get("screen") != "shop" or type(level) is not int or not 1 <= level <= 6
            or len(store) not in (4, 5, 6) or reward_state(frame) != "reward"):
        return
    for x, item in zip((637, 768, 899), store[-3:]):
        if item.get("kind") != "operator" or item.get("name"):
            continue
        raw = norm(item.get("raw") or "")
        name = _candidate(raw)
        data = OPS.get(name, {})
        bonds = data.get("bonds")
        if not bonds or data.get("tier") != promotion_tier(level):
            continue
        # 首次读名来自 Vision.level_shop 的标准框。只在原分数不足时增加复读次数。
        scores = [item["score"]] if item.get("score", 0) >= .90 else []
        for box in ((x-7, 671, x+96, 699), (x, 674, x+87, 695), (x-2, 671, x+89, 699)):
            label, score = reader.line(crop(frame, *box))
            if score >= .80:
                if norm(label) not in (raw, norm(name)):
                    break
                scores.append(score)
                if len(scores) == 2:
                    break
        if len(scores) != 2:
            continue
        for j, bond in enumerate(reversed(bonds)):
            label, score = reader.line(crop(frame, x-5, 653-15*j, x+90, 675-15*j))
            if score < .94 or norm(label) != norm(bond):
                break
        else:
            item.update(name=name, score=min(scores), reread=True, bondVerified=True)
            issue = f"商店第 {item['slot']} 格未确认"
            obs["issues"] = [v for v in obs.get("issues", []) if v != issue]
