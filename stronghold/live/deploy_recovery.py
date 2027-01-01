"""自动部署的局部恢复。只接受已证明未发送的手势，或已在新画面核实的落点。"""
from dataclasses import dataclass, field
import time

from stronghold.live import maa_session as maa
from stronghold.live.live_vision import Vision, normalized
from stronghold.live.trade_receipt import same_round


def footprint(img, board):
    from stronghold.live.placement import marker
    return {p: point for p in (*board.grid, *range(1, 11))
            if (point := marker(img, board, p))}


def landing(before, uid, dst, other=None):
    """同时更新互换两端。占格集合不能用来判定一次互换是否成功。"""
    if (uid not in before or before[uid] == dst or len(set(before.values())) != len(before)
            or (other is None and dst in before.values())
            or (other is not None and (other not in before or before[other] != dst))):
        raise ValueError("部署源、目标或被换者变化，停止本次移动")
    after = dict(before)
    if other is not None:
        after[other] = before[uid]
    after[uid] = dst
    return after


def check_destination(before, uid, dst, other, markers, reserved=()):
    """占格只作必要条件。下游还须核实名字，互换须核实两端。"""
    after = landing(before, uid, dst, other)
    reserved = set(reserved)
    occupied = set(after.values())
    if occupied & reserved or occupied | reserved != set(markers):
        raise ValueError("未取得完整落格证据，保留已完成动作，不重拖")
    return after


def bench_probe(first, second, slot, p, q):
    """撤回光效遮住人物时，在同一个整备槽内选择稳定的详情点。不能用于拖动。"""
    from stronghold.live.placement import near
    if type(slot) is not int or not 1<=slot<=10 or not near(p,q,3):
        return None
    # 只用角标反推的角色中心和身体下部。两处都在同一张整备卡内，不涉及出售区。
    for offset in (0,14):
        a,b=(p[0],p[1]+offset),(q[0],q[1]+offset)
        if maa._matches(maa._stamp(first,a),maa._stamp(second,b)):
            return offset
    return None


@dataclass
class DeploymentGuard:
    state: dict
    deadline: float
    events: list = field(default_factory=list)
    refused: int = 0
    extra_checks: int = 0
    attempted: bool = False
    selected: bool = False
    inspected: bool = False
    slot_probe: tuple | None = None

    def gate(self, pilot, margin=0):
        if (pilot.work / "solo" / "PAUSE").exists() or (pilot.work / "plan.json").exists():
            raise ValueError("收到暂停或接管请求，保留当前落点")
        if time.monotonic() + margin >= self.deadline:
            raise ValueError("部署复核已达时间上限，不再输入")
        pilot.before_input()

    def begin(self):
        self.attempted = self.selected = self.inspected = False
        self.slot_probe = None

    def equivalent(self, name):
        from stronghold.live.placement import local_blocker
        copies = [u for u in self.state["roster"] if u["name"] == name]
        return (bool(copies) and local_blocker(name)
                and not any(u.get("equipment") or u.get("extraBond") or u.get("fixed") for u in copies))

    def view(self, mover, img):
        from stronghold.live.placement import facing_prompt, in_detail
        if in_detail(img) or facing_prompt(img):
            raise ValueError("非普通备战视角，不沿用旧手势")
        vision = Vision(mover.pilot.reader)
        obs = vision.scan(img, shop_only=True)
        if (obs.get("issues") or obs.get("screen") != "shopClosed"
                or not same_round(obs, self.state, self.state["coins"])
                or vision.decision_overlay(img)):
            raise ValueError("回合、生命、余额或弹窗变化，停止重读")
        return footprint(img, mover.board)

    def recheck_occupancy(self, mover, img, locations):
        """已取得实名回执但角标被动画暂时遮挡。只重扫，不把成功动作退回待执行。"""
        from stronghold.live.placement import near
        expected = set(locations.values())
        if not self.view(mover, img).keys() < expected:
            raise ValueError("出现意外占格，停止调位")
        previous = None
        for n in range(1, 5):
            self.gate(mover.pilot, 1)
            time.sleep(.16)
            _, img = mover.stable()
            points = self.view(mover, img)
            if points.keys() - expected:
                raise ValueError("复核时出现意外占格，停止调位")
            if points.keys() != expected:
                previous = None
                continue
            if previous and all(near(previous[p], point, 3) for p, point in points.items()):
                self.events.append(dict(event="markersReread", extra=n))
                return img, points
            previous = points
        raise ValueError("缺少连续两帧完整占格，停止调位")

    def fresh_request(self, mover, frame, action):
        """原请求明确被丢弃。重新定位普通备战页上的同一角标，不能重按按钮或选向。"""
        from stronghold.live.placement import near
        if self.refused >= 2:
            raise ValueError("本批已两次遇到画面变化，停止部署")
        self.refused += 1
        old = self.view(mover, normalized(frame))
        start = tuple(action[:2])
        src = [p for p, pt in old.items() if near(pt, start, 2) or
               (len(action)==2 and type(p) is int and near((pt[0],pt[1]+14),start,2))]
        if len(src) != 1:
            raise ValueError("被拒动作起点不是唯一干员角标，不补点")
        src = src[0]
        previous = None
        for _ in range(4):
            self.gate(mover.pilot, 1)
            time.sleep(.15)
            fresh, img = mover.frame()
            current = self.view(mover, img)
            if (current.keys() != old.keys() or
                    not all(near(p, current[k], 3) for k, p in old.items())):
                raise ValueError("补读时场上或整备区变化，停止部署")
            revised = [*current[src], *action[2:]]
            signature = maa._stamp(fresh, revised)
            if previous is not None and type(src) is int and len(action)==2:
                offset=bench_probe(previous[0],fresh,src,previous[1],current[src])
                if offset is not None:
                    return fresh,[current[src][0],current[src][1]+offset]
            elif previous is not None and maa._matches(previous[2], signature):
                # 详情点选本身不改动站位，之后仍会核实姓名。拖动还必须和输入前的两端相符。
                if len(action) == 5 and not maa._matches(maa._stamp(frame, action), signature):
                    raise ValueError("原拖动起点或终点外观变化，未发出新拖动")
                return fresh, revised
            previous = fresh,current[src],signature
        raise ValueError("重新定位后画面仍不稳定，停止部署")

    def send(self, mover, frame, action):
        self.gate(mover.pilot)
        try:
            maa.placement_input(frame, action, expected_session=mover.pilot.sid)
        except maa.FrameChanged:
            self.events.append(dict(event="refusedBeforeSend", point=action[:2]))
            frame, action = self.fresh_request(mover, frame, action)
            self.gate(mover.pilot, 1)
            # 第二次取消直接交回，不套用循环，不发 resume。
            maa.placement_input(frame, action, expected_session=mover.pilot.sid)
            self.events.append(dict(event="newRequest", point=action[:2]))

    def recover(self, mover, before, uid, dst, other, units, reserved, direction, *, previous_facing=None):
        """拖动确实发出，但读回未完成。只读两帧并查看详情，绝不在这里拖动。"""
        from stronghold.live.placement import face, near, occluded_arrow
        if not self.attempted or self.extra_checks >= 2:
            raise ValueError("缺少可安全复读的已发出动作")
        self.extra_checks += 1
        src = before[uid]
        name = units[uid]["name"]
        self.gate(mover.pilot, 6)
        readings = []
        expected = set(landing(before, uid, dst, other).values()) | set(reserved)
        for _ in range(4):
            time.sleep(.16)
            _, img = mover.stable()
            points = self.view(mover, img)
            # 动画只可能暂时遮住角标。不能越过额外占格、变更的余额或新面板。
            if points.keys() < expected:
                readings.clear()
                continue
            check_destination(before, uid, dst, other, points, reserved)
            if readings and any(not near(p, readings[0][0][k], 3) for k,p in points.items()):
                readings.clear()
            seen = face(img, points[dst]) if isinstance(dst, tuple) else None
            hidden = (self.selected and direction == "上" and seen is None
                      and occluded_arrow(img, points[dst]))
            readings.append((points, seen, hidden))
            if len(readings) == 2:
                break
        if len(readings) != 2:
            raise ValueError("落格复读不稳定，停止部署")
        if not self.inspected:
            mover._swap_checks(src, dst)
            self.inspected = True
        mover.inspect(dst, name)
        proof = mover.range_proof
        if other is not None:
            mover.inspect(src, units[other]["name"])
        seen = readings[0][1] if readings[0][1] == readings[1][1] else None
        basis = "namedLanding"
        if isinstance(dst, tuple):
            if proof and proof[:2] == (dst, name):
                seen, basis = proof[2], "detailRange"
            elif all(hidden for _, _, hidden in readings):
                # 仅限本次实际发出向上选向、方向框消失，且两帧都没有其他方向的像素。
                seen, basis = "上", "prompt+name+twoFrames"
            elif (seen is None and self.equivalent(name)
                  and all(v in (None, direction) for _, v, _ in readings)):
                seen, basis = direction, "equivalentRange"
            kept = (not self.selected and isinstance(src, tuple) and seen == previous_facing)
            if seen is None or (seen != direction and not kept):
                raise ValueError(f"{name}落格已确认，朝向仍有冲突，不重拖")
        self.events.append(dict(event="verifiedLanding", uid=uid, at=dst, method=basis))
        return dict(verified=True, unit=name, at=dst, facing=seen, facingProof=basis,
                    swapped=units[other]["name"] if other is not None else None, recovered=True)
