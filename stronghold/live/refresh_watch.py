"""只读检测同一备战回合内的一次付费换牌。未确认时不返回新商店。"""
import math
from time import perf_counter, sleep

from stronghold.live._cv import cv2
import numpy as np

from stronghold.live.live_vision import crop


def _strip(frame, slots):
    """沿用展开商店的右对齐布局。只比较卡名笔画，降低立绘和高亮呼吸动画的影响。"""
    if frame.ndim != 3 or frame.shape[2] != 3 or abs(frame.shape[1]/frame.shape[0] - 1.6) > .006:
        raise ValueError("刷新检测需要 16:10 的游戏窗口")

    def gray(box, width):
        a = cv2.cvtColor(crop(frame, *box), cv2.COLOR_BGR2GRAY)
        return cv2.resize(a, (width, 20), interpolation=cv2.INTER_AREA)

    xs = [899 - 131*i for i in range(slots)]
    cards = np.stack([cv2.Canny(gray((x,675,x+89,695),89),32,70) for x in xs])
    return cards, gray((1075,555,1103,575),28)


def _delta(a, b):
    # 逐格取最大差值，避免只有一个卡槽变化时被其他卡槽稀释。
    cards = float(np.abs(a[0].astype(np.int16)-b[0]).mean(axis=(1,2)).max())
    coins = float(cv2.absdiff(a[1], b[1]).mean())
    return cards, coins


def baseline(obs):
    if obs.get("screen") != "shop" or not all(obs.get(k) for k in (
        "actualDifficulty", "round", "life", "level")) or obs.get("remaining") is None:
        raise ValueError("刷新前请展开商店并确认备战读数")
    if not isinstance(obs.get("coins"), int) or obs["coins"] < 1:
        raise ValueError("本入口只检测消耗 1 金的刷新，当前余额不足或无法识别")
    cards = obs.get("store") or []
    if len(cards) not in (4,5,6) or any(c.get("kind")!="empty" and not c.get("name") for c in cards):
        raise ValueError("刷新前的卡槽或名称未识别完整")
    return len(cards)


def reject_reason(old, new):
    for key in ("screen","actualDifficulty","round","life","level","remaining"):
        if new.get(key) != old.get(key):
            return "changed_" + key
    if new.get("coins") != old["coins"] - 1:
        return "wrong_balance"
    cards = new.get("store") or []
    if len(cards) != len(old["store"]):
        return "slot_count"
    if any(not c.get("name") or c.get("slot") != j+1 or
           c.get("kind") != ("operator" if j else "equipment") for j,c in enumerate(cards)):
        return "incomplete_cards"
    if [c.get("name") for c in cards] == [c.get("name") for c in old["store"]]:
        return "unchanged_cards"
    return None


class RefreshTimeout(TimeoutError):
    def __init__(self, trace):
        self.trace = trace
        super().__init__("未确认新商店，保留原数据。请检查换牌、余额与识别结果")


def wait_refresh(capture, scan, previous_frame, previous, *, timeout=4.0, period=.045,
                 click_times=None, clock=perf_counter, pause=sleep):
    """由调用方提供截图、识别函数和刷新前同一帧的读数。函数不会点击或重复扣费。

    click_times 可传同一 perf_counter 时基下的 (提交点击, 点击完成)，缺省时只计观察耗时。
    成功返回最终帧、识别和相对观察起点的毫秒明细。超时的明细在异常的 trace 属性。
    """
    slots = baseline(previous)
    if not math.isfinite(timeout) or timeout<=0 or not .02 <= period <= .25:
        raise ValueError("需要正超时和 20 至 250 毫秒的轮询周期")
    start = clock()
    if click_times is not None and not (click_times[0] <= click_times[1] <= start):
        raise ValueError("点击时间与观测时钟不一致")
    rows = []
    log = {"periodMs":round(period*1000,3), "polls":rows, "firstChangeMs":None,
           "firstStableMs":None, "clickToResultMs":None}
    if click_times is not None:
        log["clickMs"] = round((click_times[1]-click_times[0])*1000,3)
        log["handoffMs"] = round((start-click_times[1])*1000,3)
    before = _strip(previous_frame, slots)
    prior = None
    due = start
    deadline = start + timeout
    while clock() < deadline:
        wake = clock()
        if due > wake:
            pause(min(due,deadline)-wake)
        t0 = clock()
        if t0 >= deadline:
            break
        due = t0 + period  # 截图本身占用的时间计入周期
        frame = capture()
        t1 = clock()
        if frame.shape != previous_frame.shape:
            raise ValueError("游戏尺寸改变，已停止等待")
        current = _strip(frame, slots)
        changed, gold = _delta(current,before)
        row = dict(atMs=round((t1-start)*1000,3),sleepMs=round((t0-wake)*1000,3),
                   captureMs=round((t1-t0)*1000,3),nameDiff=round(changed,2),
                   coinDiff=round(gold,2),state="previous")
        rows.append(row)
        if changed < 9 or gold < 3:
            prior = None
            continue
        if log["firstChangeMs"] is None:
            log["firstChangeMs"] = row["atMs"]
        last,prior = prior,current
        row["state"] = "changing"
        if last is None:
            continue
        motion,coins = _delta(current,last)
        row.update(nameMotion=round(motion,2),coinMotion=round(coins,2))
        if motion > 7 or coins > 3.5 or clock() >= deadline:
            continue
        if log["firstStableMs"] is None:
            log["firstStableMs"] = row["atMs"]
        read_start = clock()
        obs = scan(frame)  # 复用通过稳定性检查的原图，避免再截一帧
        reason = reject_reason(previous,obs)
        end = clock()
        row.update(readMs=round((end-read_start)*1000,3),state=reason or "accepted")
        if end > deadline:
            row["state"] = "deadline"
            break
        if reason:
            prior = None
            continue
        log["observeMs"] = round((end-start)*1000,3)
        log["changeToResultMs"] = round(log["observeMs"]-log["firstChangeMs"],3)
        if click_times is not None:
            log["clickToResultMs"] = round((end-click_times[0])*1000,3)
        return frame,obs,log
    log["observeMs"] = round((clock()-start)*1000,3)
    raise RefreshTimeout(log)
