"""实战接管。启动后仅截图待命，逐行读取指令，整次任务共用一个 Maa 输入会话。"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import time

from stronghold.core.planner import personal_difficulty
from stronghold.live import maa_session as maa
from stronghold.live.roll_runner import RollSession, names
from stronghold.paths import LOCAL


HELP = """look 截图   scan 商店   ocr 全屏文字   state 状态   new 新局
x y 点击   x1 y1 x2 y2 [毫秒] 拖动   w秒数 等待   roll 执行本局 plan.json
收起商店后每次一条，坐标 xy 或整备位 b1～b10，装备栏从左至右 1～5
place 地图 起点 落点 朝向 干员 [被换者]   equip 地图 装备栏号 目标格 干员 新装备
replace 地图 装备栏号 目标格 干员 新装备 待销毁装备
confirmgear 干员 新装备 待销毁装备   只处理已打开的替换弹窗
pause 暂停   resume 恢复   probe 测试截图   quit 退出   stop 结束 Maa 会话并退出
输入坐标使用 1152 × 720。多条指令以分号分隔。发送操作前请让游戏回到前台。"""


def emit(data):
    print(json.dumps(data, ensure_ascii=False, separators=(",", ":")), flush=True)


def append(path, data):
    with path.open("a", encoding="utf-8") as stream:
        print(json.dumps(data, ensure_ascii=False), file=stream)


@contextmanager
def connection(attach=False):
    """启动窗口拥有自己创建的会话。复用时不恢复暂停，也不代替原窗口关闭。"""
    if attach:
        info = dict(maa.status(), reused=True)
        if info.get("state") not in ("ready", "paused"):
            raise maa.SessionError("没有可接入的 Maa 会话，未申请授权")
    else:
        info = maa.start(panel_pid=os.getpid())
    try:
        yield info
    finally:
        if not info["reused"]:
            current = maa.status()
            if current.get("session") == info["session"] and current.get("state") in ("ready", "paused"):
                maa.command("stop", expected_session=info["session"])


class Pilot:
    def __init__(self, reader, info, root, interactive):
        self.reader = reader
        self.sid = info["session"]
        self.hwnd = reader.hwnd
        self.interactive = interactive
        self.root = root
        if (self.hwnd, info["game"]) != maa._game():
            raise maa.GameClosed("Maa 会话与截图窗口不一致，请检查游戏是否重启")
        self.new_game()

    def new_game(self):
        # MaaReader 工作时会切换到临时目录。所有持久化路径均在进入前解析。
        prefix = time.strftime("%Y%m%d_%H%M%S_")
        self.work = Path(tempfile.mkdtemp(prefix=prefix, dir=self.root))
        self.records = self.work / "记录"
        self.records.mkdir()
        self.shop = RollSession(self.reader, self.click, self.foreground, self.work)
        print("RUN", self.work, flush=True)

    def status(self):
        data = maa.status()
        if data.get("session") != self.sid or data.get("state") not in ("ready", "paused"):
            raise maa.GameClosed("原 Maa 会话已结束，请重新启动接管")
        return data

    def foreground(self):
        return maa.foreground(self.hwnd)

    def before_input(self):
        if self.status()["state"] != "ready":
            raise maa.SessionError("输入已暂停，请核对画面后输入 resume")
        if self.interactive and not self.foreground():
            print("请在 5 秒内切回游戏，超时取消本条指令。", flush=True)
            until = time.monotonic() + 5
            while not self.foreground() and time.monotonic() < until:
                time.sleep(.05)
        if not self.foreground():
            raise maa.SessionError("游戏不在前台，未发送输入")

    def click(self, frame, x, y):
        maa.click(frame, x, y, expected_session=self.sid)

    def snapshot(self, cmd, error=None):
        from stronghold.live._cv import cv2
        frame = self.reader.capture()
        stamp = time.strftime("%H%M%S_") + f"{time.time_ns() % 1_000_000_000:09d}"
        def jpeg(width, height):
            small = cv2.resize(frame, (width, height), interpolation=cv2.INTER_AREA)
            ok, data = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 94])
            if not ok:
                raise RuntimeError("截图编码失败")
            return data.tobytes()

        image = jpeg(maa.WIDTH, maa.HEIGHT)
        (self.work / "mini.jpg").write_bytes(jpeg(864, 540))
        (self.work / "current.jpg").write_bytes(image)
        (self.records / (stamp + ".jpg")).write_bytes(image)
        info = self.status()
        fields = [info["state"], info.get("inputs", 0), self.foreground()]
        append(self.records / "end.jsonl", [time.time(), stamp, cmd, *fields])
        with (self.records / "log.txt").open("a", encoding="utf-8") as log:
            print(stamp, cmd, *fields, error or "", file=log)
        print("READY", stamp, *fields, flush=True)

    def roll(self):
        source = self.work / "plan.json"
        if not source.is_file():
            raise ValueError(f"请先写入本局计划 {source}")
        request = json.loads(source.read_text(encoding="utf-8-sig"))
        if not isinstance(request, dict) or not all(isinstance(request.get(k), dict) for k in ("state", "order")):
            raise ValueError("plan.json 需要 state 和 order 两个对象")
        state, order = request["state"], request["order"]
        self.before_input()
        if "actualDifficulty" not in state:
            # 仅补齐计划缺失的读数。RollSession 仍独立再读两帧并逐项核对。
            _, obs = self.shop.scan()
            if obs.get("screen") != "shop":
                raise ValueError("未能确认商店，请展开商店后重新核对")
            state = dict(state, actualDifficulty=obs.get("actualDifficulty"))
        if not personal_difficulty(state["actualDifficulty"]):
            raise ValueError("规程等级未确认，未执行 D 牌")
        # 在首次可能的输入前领取一次性计划。操作中断也不自动重放。
        saved = self.records / f"plan_{time.time_ns()}.json"
        if (source.resolve() != source or saved.resolve().parent != self.records
                or not self.records.is_relative_to(self.work)):
            raise ValueError("计划文件必须在当前对局目录内")
        source.rename(saved)
        emit(self.shop.run(state, order))

    def action(self, token):
        if token in ("", "look"):
            return
        if token in ("state", "status", "authorize"):
            # 兼容旧脚本的 authorize 指令，只查询，绝不再次调用 start。
            info = self.status()
            emit(dict(state=info["state"], inputs=info.get("inputs", 0), foreground=self.foreground()))
        elif token in ("pause", "resume", "probe"):
            emit(maa.command(token, expected_session=self.sid))
        elif token == "scan":
            _, obs = self.shop.scan()
            report = {k: obs.get(k) for k in ("screen", "actualDifficulty", "round", "life",
                                              "level", "coins", "remaining", "issues", "ms")}
            report["store"] = names(obs.get("store") or [])
            emit(report)
        elif token == "ocr":
            from stronghold.live._cv import cv2
            frame = cv2.resize(self.reader.capture(), (1440, 900))
            emit([row[0] for row in self.reader.read(frame, detect=True)])
        elif token.split()[0] in ("place","equip","replace","confirmgear"):
            from stronghold.live.placement import command
            emit(command(self,token))
        elif token == "roll":
            self.roll()
        elif token.startswith("w"):
            seconds = float(token[1:])
            if not math.isfinite(seconds) or not 0 <= seconds <= 90:
                raise ValueError("单次等待范围为 0 到 90 秒")
            time.sleep(seconds)
        else:
            values = [int(value) for value in token.split()]
            if len(values) not in (2, 4, 5):
                raise ValueError("点击需两个坐标值，拖动需四个坐标值和可选时长")
            self.before_input()
            if len(values) == 2:
                self.click(self.reader.capture(), *values)
            else:
                maa.swipe(self.reader.capture(), *values, expected_session=self.sid)
            time.sleep(.27)

    def run(self, stream):
        print(HELP, flush=True)
        self.snapshot("open")
        for line in stream:
            cmd = line.strip().lower() or "state"
            cmd = {"p": "pause", "r": "resume", "q": "quit", "t": "probe"}.get(cmd, cmd)
            if cmd == "quit":
                return
            if cmd == "stop":
                maa.command("stop", expected_session=self.sid)
                return
            if cmd in ("help", "?"):
                print(HELP, flush=True)
                continue
            self.status()
            if cmd == "new":
                self.new_game()
            append(self.records / "start.jsonl", [time.time(), cmd])
            error = None
            try:
                if cmd != "new":
                    for token in cmd.split(";"):
                        self.action(token.strip())
            except maa.GameClosed:
                raise
            except (ValueError, KeyError, TypeError, IndexError, OSError, RuntimeError) as exc:
                # 中止这一整行的剩余指令，不自动补点。
                error = str(exc)
                emit({"error": error})
            self.snapshot(cmd, error)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, epilog=HELP,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--attach", action="store_true", help="仅复用已有的 Maa 会话，不发起授权")
    parser.add_argument("--output", type=Path, default=LOCAL / "实战接管", help="每局独立目录的存放位置")
    args = parser.parse_args(argv)
    root = args.output.resolve()
    try:
        maa._game()
        from stronghold.live._cv import cv2
        from stronghold.live.maa_reader import MaaReader
        cv2.setNumThreads(2)
        root.mkdir(parents=True, exist_ok=True)
        print("正在连接明日方舟并加载 Maa 识别资源。", flush=True)
        with MaaReader() as reader:
            # 启动授权前先检查只读截图，避免在窗口/依赖异常时请求 UAC。
            frame = reader.capture()
            h, w = frame.shape[:2]
            if not h or abs(w / h - 1.6) > .006:
                raise ValueError("请将明日方舟 PC 客户端调整为 16:10")
            del frame
            with connection(args.attach) as info:
                print("复用已有 Maa 会话" if info["reused"] else "已启动 Maa 会话",
                      info["state"], flush=True)
                Pilot(reader, info, root, sys.stdin.isatty()).run(sys.stdin)
    except KeyboardInterrupt:
        print("已退出实战接管。", flush=True)
    except (ImportError, OSError, RuntimeError, ValueError) as exc:
        print(f"实战接管已停止。{exc}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
