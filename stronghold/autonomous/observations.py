"""局内额外观察。离线评估只依赖 Python，视觉依赖延迟到实机观察时加载。"""
from stronghold.core.board import planner

STACKING = frozenset(b["name"] for b in planner.DB["bonds"] if b.get("canStack"))


def panel(frame, x, y, right, bottom, scale=3):
    from stronghold.live.live_vision import cv2, crop, normalized
    image = crop(normalized(frame), x, y, right, bottom)
    return cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)


def read_layers(reader, frame):
    """只在战斗结束后的新商店采集。少于八个盟约时栏位居中，不能用固定列号。"""
    from stronghold.live.live_vision import numeric
    detected = reader.read(panel(frame, 330, 93, 797, 111), True)
    found, repeated = {}, set()
    for name, score, (left, _, width, _) in detected:
        if name not in STACKING or score < .95 or width > 165:
            continue
        x = 330 + round((left + width/2)/3)
        if not 351 <= x <= 771:
            continue
        n = numeric(reader.line(panel(frame, x-14, 79, x+14, 94, 4)), min_score=.91)
        if n is None:
            continue
        if name in found:
            repeated.add(name)
        found[name] = n
    return {name:n for name,n in found.items() if name not in repeated}


def agreed_layers(first, second, previous):
    """临时加成单列。看不清、两次不同或低于已知常驻层时保留旧值及其时间戳。"""
    left, right = first.get("layers", {}), second.get("layers", {})
    result = {}
    for name, n in right.items():
        if (name not in STACKING or type(n) is not int or n < 0 or n > 999
                or type(left.get(name)) is not int or left[name] != n):
            continue
        extra = second.get("temporary", {}).get(name, 0)
        if (type(extra) is not int or extra < 0 or first.get("temporary", {}).get(name, 0) != extra
                or n - extra < previous.get(name, 0)):
            continue
        result[name] = n - extra
    return result
