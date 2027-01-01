"""单次调度中心升级。预览和成交是两次独立校验，不消费下一步的购买指令。"""
import time


def column(level):
    return 430 if level == 1 else 299 if level in (2, 3) else 168


def guard_raw(pilot, frame, x, y):
    """商品、部署格和升级按钮在不同画面有重叠，仅拦截商店实际的升级卡。"""
    if not 550 <= y <= 710 or min(abs(x-p) for p in (430, 299, 168)) > 51:
        return
    obs = pilot.shop.vision.scan(frame, shop_only=True)
    if obs.get("screen") == "upgradePending":
        raise ValueError("尚在预览升级，请用 upgrade 回合 旧等级 费用 核验")
    level = obs.get("level")
    if obs.get("screen") == "shop" and (not level or abs(x-column(level)) <= 51):
        raise ValueError("已取消裸坐标升级及后续操作，请用 upgrade 回合 旧等级 费用")


def _cards(obs):
    values = []
    for i, card in enumerate(obs.get("store") or (), 1):
        if card.get("slot") != i:
            return None
        if card.get("kind") == "empty":
            values.append("-")
        elif card.get("name") and card.get("score", 0) >= .80:
            values.append(card["name"])
        else:
            return None
    return tuple(values)


def _price(pilot, frame, x):
    from stronghold.live.live_vision import numeric
    return numeric(pilot.shop.vision.text(frame, (x-12, 557, x+12, 579)), 0, 99, .90)


def upgrade(pilot, r, level, cost):
    """返回成功回执或抛出异常取消整行。只在仍保持原始店面时有限补点。"""
    if not (1 <= r <= 15 and 1 <= level <= 5 and 0 <= cost <= 99):
        raise ValueError("用法 upgrade 回合 旧等级 本次费用")
    pilot.before_input()
    x = column(level)
    size = {430:4, 299:5, 168:6}[x]
    target_size = {430:4, 299:5, 168:6}[column(level+1)]
    start = time.monotonic()
    baseline = None
    clicks = {"preview":0, "confirm":0}

    def read():
        nonlocal baseline
        if not pilot.foreground():
            raise ValueError("升级核验时游戏失焦，停止输入")
        frame, obs = pilot.shop.scan()
        screen = obs.get("screen")
        if screen in ("shop","upgradePending") and pilot.shop.reward_screen(frame,obs)=="reward":
            raise ValueError("先领取三选一奖励，当前不能当作普通商店升级")
        if screen not in ("shop", "upgradePending"):
            if screen is None and baseline is not None:
                return frame, "unclear"
            raise ValueError("不在升级商店，停止输入")
        header = tuple(obs.get(k) for k in ("round","actualDifficulty","life","remaining"))
        if baseline and None in header and all(v in (None,old) for v,old in zip(header,baseline[0])):
            return frame, "unclear"
        if (header[0] != r or not all(type(v) is int for v in header)
                or not header[1] or not header[2] or obs.get("protocolSkill") == "blocked"
                or baseline is not None and header != baseline[0]):
            raise ValueError("升级前后回合、难度、生命或部署数不符")
        pending = screen == "upgradePending"
        cards = _cards(obs)
        coins = obs.get("coins")
        if not cards or type(coins) is not int or len(obs.get("issues", ())) > int(pending):
            return frame, "unclear"
        if not pending and obs.get("level") == level+1:
            if not baseline or not clicks["confirm"]:
                raise ValueError("当前已经是目标等级，未重复升级")
            expected = ("-",)*(target_size-size) + baseline[2]
            if cards == expected and coins == baseline[1]-cost:
                return frame, "done"
            # 扣款和扩容可以在不同帧到达，只等待，不重发。
            return frame, "unclear"
        if obs.get("level") != level or len(cards) != size:
            raise ValueError("本次升级的起始等级或商店槽数不符")
        if pending and (obs.get("upgradeX") != x or obs.get("upgradeTo") != level+1):
            raise ValueError("升级预览的按钮位置或目标等级不符")
        key = (header, coins, cards)
        if baseline is not None and key != baseline:
            if coins == baseline[1]-cost and cards == baseline[2] and clicks["confirm"]:
                return frame, "unclear"
            raise ValueError("原商店或资金出现额外变化，停止升级")
        if coins < cost or _price(pilot, frame, x) != cost:
            if clicks["confirm"]:
                return frame, "unclear"
            raise ValueError("余额不足或费用与画面不符，未确认升级")
        if not pending:
            from stronghold.live.live_vision import norm
            label,confidence=pilot.shop.vision.text(frame,(x-39,655,x+39,684))
            if confidence<.85 or norm(label)!="升级":
                return frame, "unclear"
        baseline = key
        return frame, "confirm" if pending else "preview"

    previous = None
    for _ in range(4):
        frame, phase = read()
        if phase != "unclear" and previous == phase:
            break
        previous = phase
        time.sleep(.12)
    else:
        raise ValueError("未确认连续两帧原店与升级价格")

    while True:
        if not pilot.foreground():
            raise ValueError("升级前游戏失焦")
        pilot.shop.click(frame, x, 668)
        clicks[phase] += 1
        last = None
        can_retry = clicks[phase] == 1
        # 只有所有观测都保持原状态才补一次。任何扣款、动画或新店会永久取消该阶段补点。
        for delay in (.26, .18, .23, .30, .40, .56, .65, .8):
            time.sleep(delay)
            frame, now = read()
            if now != phase:
                can_retry = False
            if last == now == "done":
                pilot.shop_warning = None
                pilot.layout_hint = None
                return dict(round=r, level=level+1, cost=cost, coins=baseline[1]-cost,
                            clicks=clicks, verified=True, seconds=round(time.monotonic()-start,3))
            if last == now == "confirm" and phase == "preview":
                phase = "confirm"
                break
            if can_retry and last == now == phase and delay >= (.56 if phase=="confirm" else .30):
                break
            last = now
        else:
            raise ValueError("未核实升级回执，已停止后续购买，请 scan 核对等级和余额")
