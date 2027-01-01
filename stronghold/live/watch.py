"""出战后的只读观察。任何识别结果都不会触发输入或切换窗口。"""
from __future__ import annotations

import math
import re
import time


def _result(reader, frame):
    from stronghold.live.live_vision import crop, norm, numeric

    title, quality = reader.line(crop(frame, 123, 221, 319, 282))
    title = norm(title)
    if quality < .9 or title not in {"模拟完成", "模拟中断", "模拟失败"}:
        return
    button, score = reader.line(crop(frame, 961, 651, 1100, 690))
    if score < .9 or norm(button) != "返回主页":
        return
    result = dict(screen="result", outcome=title)
    # 只记结算页实际数字。两位数的失败画面在旧裁剪框里会丢失个位。
    box=(28,312,125,382) if title=="模拟完成" else (78,311,180,381)
    passed = numeric(reader.line(crop(frame,*box)),0,15,.9)
    if passed is not None:
        result["passed"] = passed
    return result


def _battle(reader, frame, obs, round_no):
    if obs.get("screen") == "battle":
        return obs.get("round") == round_no
    if obs.get("screen") or not obs.get("actualDifficulty") or obs.get("round") is not None:
        return False
    # 首领血条替代回合标记。击杀数达到总数时仍等待转场，不当作结算。
    from stronghold.live.live_vision import crop
    text, score = reader.line(crop(frame, 448, 11, 508, 40))
    ratio = re.fullmatch(r"(\d{1,3})\s*/\s*(\d{1,3})", text.strip())
    return bool(score >= .85 and ratio and 0 <= int(ratio[1]) <= int(ratio[2]) > 0)


def _battle_life(reader, frame, obs, round_no):
    """仅在击杀数已证实开战后使用核心的宽横幅坐标。无法读清就跳过本帧。"""
    if round_no == 15 and obs.get("round") is None:
        from stronghold.live.live_vision import crop, life_value
        if obs.get("life") is None:
            # 常规生命框可能完全漏读。先核实核心横幅的青色生命图标，再补一次窄框识别。
            import numpy as np
            b, g, r = crop(frame,708,16,723,39).astype(np.int16).transpose(2,0,1)
            if np.count_nonzero((b>150) & (g>140) & (b-r>50)) < 24:
                return None
        box = (724,16,749,38)
        return life_value(frame, box, reader.line(crop(frame,*box)))
    return obs.get("life")


def _transition(pilot, frame, obs, r):
    screen = obs.get("screen")
    if screen in ("shop", "shopClosed") and r < 15 and obs.get("round") == r + 1:
        from stronghold.market.roll_policy import names
        info = {k: obs[k] for k in ("screen", "actualDifficulty", "round", "life", "level",
                                    "coins", "remaining", "protocolSkill", "issues") if k in obs}
        if screen == "shop":
            info["store"] = names(obs.get("store") or [])
        return info
    if screen == "unspent":
        return dict(screen=screen, why="仍有资金，准备确认框待处理。未确认、未重试")
    if screen in ("bounty", "decision", "secretShop") and r < 15 and obs.get("round") in (None, r+1):
        return dict(screen=screen)
    if not screen and not obs.get("actualDifficulty") and frame is not None:
        return _result(pilot.reader, frame)


def _save(records, stem, frames):
    """只保存开战、战中、第一处生命下降前后、结束和结算的有限证据。"""
    from stronghold.live._cv import cv2
    from stronghold.live.live_vision import normalized

    photos = {}
    for key, frame in frames.items():
        ok, image = cv2.imencode(".jpg", normalized(frame), [cv2.IMWRITE_JPEG_QUALITY, 94])
        if ok:
            name = f"{stem}_{key}.jpg"
            (records / name).write_bytes(image.tobytes())
            photos[key] = name
    return photos


def watch(pilot, round_no, timeout=160, *, entered=False):
    """每秒约一帧，连续两次确认相同落点后退出。timeout 以秒计，返回值可直接序列化。"""
    if type(round_no) is not int or not 1 <= round_no <= 15:
        raise ValueError("观察需传入刚开战的回合数 1 至 15")
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("观察超时必须为正数")
    start = time.monotonic()
    deadline = start + timeout
    scans = 0
    previous = None
    old_shop = None
    unchanged = 0
    result = dict(screen="timeout")
    frames = {}
    previous_life = None
    before = None
    late_sample = None
    next_sample = 30
    records = getattr(pilot, "records", None)
    while time.monotonic() < deadline:
        tick = time.monotonic()
        try:
            frame, obs = pilot.shop.scan()
            scans += 1
            candidate = _transition(pilot, frame, obs, round_no)
            battle = frame is not None and _battle(pilot.reader, frame, obs, round_no)
            entered |= battle
            # 点击成功提交不等于开战。给加载留出时间，只在同轮备战画面稳定时提前返回。
            if (obs.get("screen") in ("shop", "shopClosed")
                    and obs.get("round")==round_no and obs.get("actualDifficulty")
                    and obs.get("coins") is not None and not obs.get("issues")):
                from stronghold.market.roll_policy import names
                key=(obs["screen"], obs["coins"], obs.get("level"), obs.get("life"),
                     obs["actualDifficulty"], names(obs.get("store") or []))
                unchanged = unchanged+1 if key==old_shop else 1
                old_shop = key
                if (not entered and unchanged>=3 and tick-start>=4) or unchanged>=10:
                    result=dict(screen="review", round=round_no, coins=obs["coins"],
                                why="未确认开战，仍在同一回合休整。检查前台与准备按钮，未重复点击")
                    break
            else:
                unchanged=0
            if records is not None and battle:
                current = frame.copy()
                if tick - start >= 23:
                    frames.setdefault("mid", current)
                # 扣血可能等到角色消失后的结算帧才显示。滚动保留一个较早样本，
                # 避免仅有开局与已经清场的画面。只在回合结束写盘。
                if tick - start >= next_sample:
                    if late_sample is not None:
                        frames["late"] = late_sample
                    late_sample = current
                    next_sample += 5
                life = _battle_life(pilot.reader,frame,obs,round_no)
                if isinstance(life, int) and 0 <= life <= 99:
                    if previous_life is not None and life < previous_life and "loss" not in frames:
                        frames["before_loss"] = before if before is not None else frames["last"]
                        frames["loss"] = current
                    previous_life = life
                before = frames.get("last")
                frames["last"] = current
                frames.setdefault("first", current)
        except (RuntimeError, ValueError, OSError) as exc:
            result = dict(screen="review", why=str(exc))
            break
        if candidate:
            # 不要求每格牌名都能识别。这里只报告休整，买入前仍需独立核对。
            key = tuple(candidate.get(k) for k in ("screen", "round", "actualDifficulty",
                                                   "life", "coins", "level", "outcome", "passed"))
            if key == previous:
                result = candidate
                if result["screen"] in ("result","unspent","secretShop"):
                    frames[result["screen"]] = frame
                break
            previous = key
        else:
            previous = None
        if not entered and not candidate and time.monotonic()-start>=8:
            result=dict(screen="review",why="持续未确认开战、结算或下一轮，结束观察以免空等")
            break
        time.sleep(max(0, min(tick + 1, deadline) - time.monotonic()))
    if records is not None and frames:
        try:
            result["photos"] = _save(records, f"watch_R{round_no:02d}_{time.time_ns()}", frames)
        except (OSError, ValueError) as exc:
            result["photoError"] = str(exc)
    result.update(watchedRound=round_no, scans=scans, seconds=round(time.monotonic() - start, 3))
    return result
