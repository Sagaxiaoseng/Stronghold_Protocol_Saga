"""Maa 实机识别与分层推演。默认只读。只有显式指定 --session-refresh 才通过已授权会话刷新一次。"""
import argparse
import json
import math
from pathlib import Path
import statistics
from time import perf_counter
import sys

from stronghold.paths import LOCAL, MAA_MODELS, MAA_PACKAGES
from stronghold.live.live_plan import integrate


def load_image(path):
    from stronghold.live._cv import cv2
    import numpy as np

    im = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
    if im is None: raise ValueError(f"图片解码失败 {path}")
    return im


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--image", type=Path, help="用已有截图替代实机截图")
    p.add_argument("--save-frame", type=Path, help="将最后一帧另存为 PNG")
    p.add_argument("--learn", nargs=2, metavar=("位置","详情截图"), help="从 --image 的格子和详情页校准，位置用 3,3 或 bench9")
    p.add_argument("--preview", type=Path, help="同一轮 W 预览截图，每次迭代都重新识别")
    p.add_argument("--gallery", type=Path, default=LOCAL/"外观.npz")
    p.add_argument("--profile", type=Path, help="本局地图、协议和特训信息 JSON")
    p.add_argument("--bond", action="append",help="目标盟约，如 炎=100 或 炎，可重复，也可填 自动")
    p.add_argument("--route",help="自动、关闭，或一条优先考虑的路线")
    p.add_argument("--previous-route",help="上一轮主线，用于评估转型")
    p.add_argument("--brief", action="store_true",help="只打印本轮决策摘要和识别问题")
    p.add_argument("--local",metavar="局名",help="将完整状态和评分保存在本地，只返回一步建议")
    p.add_argument("--only-roll",action="store_true",help="仅当确认从上次局面到现在只刷新一次时，复用同回合阵容")
    p.add_argument("--free-now",type=int,help="刷新后画面确认的剩余免费次数，配合 --only-roll")
    p.add_argument("--out", type=Path, help="保存观察、推演结果与耗时的 JSON")
    p.add_argument("--state-out", type=Path, help="另存可用 python -m stronghold.demo --state 读取的局面")
    p.add_argument("--watch-refresh", type=float, metavar="SECONDS",
                   help="仅读取并等待手动付费刷新一次，按秒设置超时，程序不点击")
    p.add_argument("--session-refresh",action="store_true",
                   help="通过已授权的 Maa 会话花 1 金刷新一次，无会话时直接停止，不弹窗")
    p.add_argument("--trace", type=Path, help="单独保存刷新轮询计时，超时时也会写入")
    p.add_argument("--frames", type=int, default=1)
    p.add_argument("--warmup", type=int, default=0)
    p.add_argument("--budget-ms", type=int, default=0)
    p.add_argument("--packages", type=Path, default=MAA_PACKAGES)
    p.add_argument("--models", type=Path, default=MAA_MODELS)
    p.add_argument("--json", action="store_true")
    args = p.parse_args()
    try:
        from stronghold.live._cv import cv2
        from stronghold.live.maa_reader import MaaReader
        from stronghold.live.live_vision import Gallery, Vision
    except ModuleNotFoundError as exc:
        if exc.name not in ("cv2", "numpy"):
            raise
        p.error(f"缺少 {exc.name}。实机识别需要 numpy 和 opencv-python-headless，详见文档/实机识别.md。")

    if args.local:
        from stronghold.live.local_turn import Session,session_path,pack
        local=Session(session_path(args.local))
        if args.learn or args.session_refresh or args.brief or args.json:
            p.error("--local 是只读短输出模式，不与学习、主动刷新或其他输出模式合用")
    if args.only_roll and (not args.local or args.frames!=1 or args.watch_refresh is not None or args.preview or args.state_out or args.out):
        p.error("--only-roll 需配合 --local 仅读一帧，结果由局名保存，不可合并其他输出或预览")
    if args.free_now is not None and (not args.only_roll or args.free_now<0):
        p.error("--free-now 仅用于确认单次刷新后的非负免费次数")
    if args.frames < 1 or min(args.warmup, args.budget_ms) < 0:
        p.error("帧数须为正，预热次数和预算不能为负")
    if args.session_refresh:
        if args.watch_refresh is not None:
            p.error("主动刷新和只读观察不能同时启用")
        from stronghold.live import maa_session
        if maa_session.status().get("state")!="ready":
            p.error("会话未启动或已暂停。请从会话窗口检查，程序不会自动提权")
        args.watch_refresh = 5.0
    if args.watch_refresh is not None:
        if (not math.isfinite(args.watch_refresh) or args.watch_refresh<=0 or
                args.frames!=1 or args.image or args.learn or args.preview):
            p.error("刷新观察仅接受实时单次商店画面与正数超时，不合并预览")
    if args.trace:
        if args.watch_refresh is None:
            p.error("--trace 仅配合 --watch-refresh 或 --session-refresh 使用")
        args.trace = args.trace.resolve()
    profile = json.loads(args.profile.read_text(encoding="utf-8-sig")) if args.profile else {}
    if args.bond:
        from stronghold.strategy.bond_goals import parse_goals
        profile["bondGoals"] = parse_goals(args.bond)
    if args.route:
        profile["route"] = args.route
    if args.previous_route:
        profile["previousRoute"] = args.previous_route
    if args.brief or args.local:
        profile["brief"] = True
    if args.learn and not args.image:
        p.error("校准需要选择干员前的 --image 截图")
    image = load_image(args.image) if args.image else None
    detail = load_image(Path(args.learn[1])) if args.learn else None
    preview = load_image(args.preview) if args.preview else None
    gallery = Gallery(args.gallery.resolve())
    start = perf_counter()
    with MaaReader(image is None, args.packages, args.models) as reader:
        vision = Vision(reader, profile, gallery)
        if args.learn:
            loc = args.learn[0]
            area, point = ("bench",int(loc[5:])) if loc.startswith("bench") else ("board",list(map(int,loc.split(","))))
            name = vision.learn(image, detail, area, point)
            gallery.save()
            print(f"已按详情页校准 {name}，{area} {point}")
            return
        elapsed = (perf_counter()-start)*1000
        samples, warm, accepted = [], [], 0
        for i in range(args.warmup + args.frames):
            if args.watch_refresh is not None and i >= args.warmup:
                obj, ms, last_frame = watch_once(reader, vision, profile, args)
            else:
                obj, ms, last_frame = run_once(reader, image, vision, profile, args.budget_ms, preview,shop_only=args.only_roll)
            if i < args.warmup:
                warm.append(ms)
                continue
            samples.append(ms)
            accepted += int("decision" in obj["analysis"])
        obj["timingMs"] = dict(source="file" if args.image else "Maa.FramePool",
                               previewSource="file" if preview is not None else None,
                               maa=reader.version, init=round(elapsed,2),warmup=args.warmup,
                               frames=len(samples), decisions=accepted, stats=aggregate(samples),
                               warmupTimes=warm, samples=samples)
    if args.save_frame:
        if args.save_frame.suffix.lower()!=".png":
            raise ValueError("--save-frame 请使用 .png")
        args.save_frame.parent.mkdir(parents=True,exist_ok=True)
        cv2.imencode(".png",last_frame)[1].tofile(args.save_frame)
    if args.out:
        args.out.parent.mkdir(parents=True,exist_ok=True)
        args.out.write_text(json.dumps(obj, ensure_ascii=False, indent=2)+"\n",encoding="utf8")
    if args.state_out:
        if "state" not in obj["analysis"] or "decision" not in obj["analysis"]:
            raise ValueError("识别不完整，未覆盖已有局面，请检查当前画面和地图")
        args.state_out.parent.mkdir(parents=True,exist_ok=True)
        args.state_out.write_text(json.dumps(obj["analysis"]["state"], ensure_ascii=False, indent=2)+"\n", encoding="utf8")
    if args.local:
        if args.only_roll:
            obj["onlyRoll"]=True
            if args.free_now is not None:
                obj["observation"]["free"]=args.free_now
        try:
            reply=local.accept(obj)
        except (KeyError,ValueError,TypeError) as exc:
            reply=dict(op="check",review=[str(exc)[:96]])
        print(pack(reply or {"unchanged":True}))
    elif args.brief:
        result = obj["analysis"]
        summary = dict(result.get("brief",{}),issues=result.get("issues",[]))
        if "brief" not in result:
            summary["action"] = "识别不完整，先核对局面"
        print(json.dumps(summary,ensure_ascii=False,separators=(",",":")))
    elif args.json:
        print(json.dumps(obj,ensure_ascii=False,separators=(",",":")))
    else:
        print(json.dumps(obj["observation"],ensure_ascii=False))
        result = obj["analysis"]
        for key in ("current","next","decision","nextIfUnchanged","offers","issues"):
            if result.get(key):
                print(key,json.dumps(result[key],ensure_ascii=False))
        if "refresh" in obj:
            info = obj["refresh"]
            print(f"观察到卡名和余额变化后 {info['changeToResultMs']:.2f} ms 确认商店。"
                  f"共观察 {len(info['polls'])} 帧，下列耗时仅统计最后一帧及推演。")
        print(f"有效决策 {accepted}/{args.frames}，预热 {len(warm)} 次。各阶段平均耗时（毫秒）")
        print("  ".join(f"{key} {stats['mean']}" for key,stats in obj["timingMs"]["stats"].items()))


def same_shop(a,b):
    keys = ("screen","actualDifficulty","round","level","remaining","life","coins")
    def cards(obs):
        return [(c.get("slot"),c.get("kind"),c.get("name")) for c in obs.get("store") or ()]
    return all(a.get(k)==b.get(k) for k in keys) and cards(a)==cards(b)


def watch_once(reader, vision, profile, args):
    from stronghold.live.refresh_watch import baseline, wait_refresh, RefreshTimeout

    def save_trace(data):
        if args.trace:
            args.trace.parent.mkdir(parents=True,exist_ok=True)
            args.trace.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf8")

    before = reader.capture()
    initial = vision.scan(before)
    baseline(initial)
    click_times = None
    if args.session_refresh:
        from stronghold.live import maa_session
        from stronghold.live.live_vision import crop
        label, score = reader.line(crop(before,1082,496,1123,523))
        if label!="刷新" or score<.9:
            raise ValueError("未确认刷新按钮，未执行输入")
        # 冷启动 OCR 可能花几秒，发送前再读取一次最新画面。
        before = reader.capture()
        fresh = vision.scan(before)
        label, score = reader.line(crop(before,1082,496,1123,523))
        if not same_shop(initial,fresh) or label!="刷新" or score<.9:
            raise ValueError("商店或局面已变化，未执行输入")
        receipt = maa_session.click(before,1096,508)
        click_times = receipt["times"]
    else:
        print(f"当前 {initial['coins']} 金，准备观察一次手动刷新，程序不发送点击。", file=sys.stderr,flush=True)
    try:
        frame, obs, trace = wait_refresh(reader.capture,vision.scan,before,initial,
                                         timeout=args.watch_refresh,click_times=click_times)
    except RefreshTimeout as exc:
        if click_times:
            from stronghold.live import maa_session
            try:
                maa_session.command("pause")
            except RuntimeError:
                pass
        save_trace(exc.trace)
        raise
    save_trace(trace)
    t0 = perf_counter()
    result = integrate(obs,profile,args.budget_ms)
    plan_ms = (perf_counter()-t0)*1000
    last = trace["polls"][-1]
    capture,read = last["captureMs"],last["readMs"]
    ms = dict(capture=capture,boardOCR=read,previewOCR=0,recognize=read,plan=plan_ms,
              captureAndRecognize=capture+read,total=capture+read+plan_ms)
    return dict(observation=obs,analysis=result,refresh=trace), ms, frame


def aggregate(samples):
    """所有耗时用毫秒表示。p95 使用最近秩，按同一帧分别记录各阶段。"""
    if not samples:
        raise ValueError("没有测量帧")
    stats = {}
    for key in ("capture", "previewOCR", "boardOCR", "recognize", "plan", "captureAndRecognize", "total"):
        values = sorted(s[key] for s in samples)
        stats[key] = {"mean": round(statistics.mean(values),2),
                      "median": round(statistics.median(values),2),
                      "p95": round(values[math.ceil(len(values)*.95)-1],2),
                      "min": round(values[0],2), "max":round(values[-1],2)}
    return stats


def run_once(reader, image, vision, profile, budget, preview=None, *, shop_only=False):
    t0 = perf_counter()
    frame = reader.capture() if image is None else image
    t1 = perf_counter()
    hint = vision.read_preview(preview) if preview is not None else None
    tp = perf_counter()
    obs = vision.scan(frame, hint,shop_only=True) if shop_only else vision.scan(frame,hint)
    t2 = perf_counter()
    result = {} if shop_only else integrate(obs, profile, budget)
    t3 = perf_counter()
    timing = dict(previewOCR=(tp-t1)*1000, boardOCR=(t2-tp)*1000,
                  capture=(t1-t0)*1000, recognize=(t2-t1)*1000, plan=(t3-t2)*1000,
                  captureAndRecognize=(t2-t0)*1000, total=(t3-t0)*1000)
    return {"observation":obs,"analysis":result}, timing, frame


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, RuntimeError) as exc:
        sys.exit(f"读取失败，{exc}")
