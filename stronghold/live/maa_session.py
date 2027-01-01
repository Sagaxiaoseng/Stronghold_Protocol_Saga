"""卫戍协议单任务 Maa 输入会话。只有 start 可以请求 UAC，其他命令只复用会话。"""
from __future__ import annotations
import argparse
import base64
from contextlib import contextmanager
import ctypes as C
from ctypes import wintypes as W
import json
import mmap
import os
from pathlib import Path
import secrets
import struct
import subprocess
import sys
import tempfile
import time

# Local 限于当前 Windows 登录会话。共享区仅保存一个请求、一个应答，不落盘。
NAME = r"Local\StrongholdProtocol.MaaInput.v1"
SLOT = 32768
WIDTH, HEIGHT = 1152, 720
MAX_AGE = 3.0
PACKAGES = Path.home() / "Documents/Codex/2026-10-21/new-chat-4/work/maa-fw-packages"


class SessionError(RuntimeError):
    pass


class GameClosed(SessionError):
    pass


class FrameChanged(SessionError):
    """仅在工作进程显式证明本次手势尚未发出时返回。绝不表示可以原样重发。"""


def _api(dll, name, result, *args):
    call = getattr(C.WinDLL(dll, use_last_error=True), name)
    call.argtypes, call.restype = args, result
    return call


@contextmanager
def _locked():
    """所有普通调用方串行化，含等待系统确认的时间。重复启动不能打开第二个弹窗。"""
    if os.name != "nt":
        raise SessionError("该会话仅支持 Windows")
    create = _api("kernel32","CreateMutexW",W.HANDLE,C.c_void_p,W.BOOL,W.LPCWSTR)
    wait = _api("kernel32","WaitForSingleObject",W.DWORD,W.HANDLE,W.DWORD)
    release = _api("kernel32","ReleaseMutex",W.BOOL,W.HANDLE)
    close = _api("kernel32","CloseHandle",W.BOOL,W.HANDLE)
    handle = create(None,False,NAME+".client")
    if not handle:
        raise C.WinError(C.get_last_error())
    try:
        if wait(handle,1500) not in (0,0x80):
            raise SessionError("会话正在启动或处理请求，请稍后查 status")
        try:
            with _memory() as mem:
                yield mem
        finally:
            release(handle)
    finally:
        close(handle)


def _memory():
    return mmap.mmap(-1,2*SLOT,tagname=NAME,access=mmap.ACCESS_WRITE)


def _put(mem, slot, message):
    body = json.dumps(message,ensure_ascii=False,allow_nan=False,separators=(",",":")).encode()
    if len(body)>SLOT-4:
        raise SessionError("Maa 会话消息过长")
    pos = SLOT*slot
    mem[pos:pos+4] = bytes(4)
    mem[pos+4:pos+4+len(body)] = body
    mem[pos:pos+4] = struct.pack("<I",len(body))


def _get(mem, slot):
    pos = SLOT*slot
    size = struct.unpack("<I",mem[pos:pos+4])[0]
    if not 0 < size <= SLOT-4:
        return {}
    try:
        data = json.loads(mem[pos+4:pos+4+size])
        return data if isinstance(data,dict) else {}
    except (ValueError,RecursionError):
        return {}


def _game():
    find = _api("user32","FindWindowW",W.HWND,W.LPCWSTR,W.LPCWSTR)
    get_pid = _api("user32","GetWindowThreadProcessId",W.DWORD,W.HWND,C.POINTER(W.DWORD))
    hwnd = find("UnityWndClass","明日方舟")
    pid = W.DWORD()
    if not hwnd or not get_pid(hwnd,C.byref(pid)):
        raise GameClosed("请先打开明日方舟 PC 客户端")
    return hwnd,pid.value


def _elevate(session, hwnd, pid):
    # 固定入口和参数。禁止从共享区读取路径、Python 代码或启动命令。
    execute = _api("shell32","ShellExecuteW",C.c_void_p,W.HWND,W.LPCWSTR,W.LPCWSTR,
                   W.LPCWSTR,W.LPCWSTR,C.c_int)
    argv = ["-I","-B","-X","utf8",str(Path(__file__).resolve()),"_worker",session,str(hwnd),str(pid)]
    rc = execute(None,"runas",sys.executable,subprocess.list2cmdline(argv),None,0)
    if not rc or rc<=32:
        raise SessionError("Windows 未授权启动，已停止，不会自动重新申请")


def _wait(mem, check, seconds, failure):
    end = time.monotonic()+seconds
    while time.monotonic()<end:
        result = _get(mem,0)
        if check(result):
            return result
        time.sleep(.01)
    raise SessionError(failure)


def start(*, panel_pid=0):
    """只有这个显式入口可以启动新会话。相同会话重复调用仅返回状态。"""
    with _locked() as mem:
        existing = _get(mem,0)
        if existing:
            if existing.get("state") not in ("ready","paused"):
                raise SessionError("会话正在启动或退出，请查询 status")
            return dict(existing,reused=True)
        hwnd,pid = _game()
        sid = secrets.token_hex(16)
        _put(mem,0,dict(session=sid,state="starting",panel=panel_pid))
        _elevate(sid,hwnd,pid)
        result = _wait(mem,lambda d:d.get("session")==sid and d.get("state") in ("ready","error"),
                       25,"启动未确认，不重复申请。请检查 status")
        if result["state"]!="ready":
            raise SessionError(result.get("error","Maa 启动失败"))
        return dict(result,reused=False)


def status():
    with _locked() as mem:
        return _get(mem,0) or {"state":"stopped"}


def _request(op, *, expected_session=None, **fields):
    with _locked() as mem:
        state = _get(mem,0)
        if state.get("state") not in ("ready","paused"):
            raise SessionError("没有活动的 Maa 任务，请显式启动会话")
        reqid = secrets.token_hex(12)
        sid = state["session"]
        if expected_session is not None and sid != expected_session:
            raise SessionError("原 Maa 会话已结束，拒绝向新会话发送指令")
        _put(mem,1,dict(fields,op=op,session=sid,id=reqid,issued=time.perf_counter()))
        result = _wait(mem,lambda d:d.get("session")==sid and d.get("id")==reqid,
                       6,"未收到动作回执，请重新截图核对，禁止自动重发")
        if (op=="input" and fields.get("placementCheck") is True
                and result.get("refusedBeforeSend") is True and result.get("state")=="ready"
                and result.get("error") and "times" not in result):
            raise FrameChanged(result["error"])
        if result.get("error"):
            raise SessionError(result["error"])
        return result


def _validate(action):
    if type(action) is not list or len(action) not in (2,5) or any(type(x) is not int for x in action):
        raise SessionError("只允许游戏内点击或拖动")
    if len(action)==5 and not 100<=action[4]<=1200:
        raise SessionError("拖动时长范围为 100 到 1200 毫秒")
    for x,y in zip(action[:4:2],action[1:4:2]):
        if not (10<=x<WIDTH-10 and 10<=y<HEIGHT-10):
            raise SessionError("动作超出游戏客户区")


def _stamp(frame, action):
    """比较全局场景及点击点附近的画面，不向管理员进程传递文件或图片解码指令。"""
    import numpy as np
    h,w = frame.shape[:2]
    if abs(w/h-1.6)>.006 or frame.shape!=(h,w,3) or frame.dtype!=np.uint8:
        raise SessionError("只支持 16:10 的 Maa BGR 截图")
    def sample(x,y,u,v):
        rows = np.clip(np.arange(y,v,4)*h//HEIGHT,0,h-1)
        cols = np.clip(np.arange(x,u,4)*w//WIDTH,0,w-1)
        return frame[rows[:,None],cols].tobytes()
    # 72 × 45 全图采样，另加起点和终点各 12 × 12。
    data = frame[np.arange(0,HEIGHT,16)[:,None]*h//HEIGHT,
                 np.arange(0,WIDTH,16)*w//WIDTH].tobytes()
    for x,y in zip(action[:4:2],action[1:4:2]):
        data += sample(x-24,y-24,x+24,y+24)
    return base64.b64encode(data).decode("ascii")


def _matches(a, b):
    import numpy as np
    x = np.frombuffer(base64.b64decode(a,validate=True),dtype=np.uint8)
    y = np.frombuffer(base64.b64decode(b,validate=True),dtype=np.uint8)
    if x.size!=y.size or x.size not in (9720+432,9720+864):
        return False
    delta = np.abs(x.astype(np.int16)-y)
    return delta[:9720].mean()<=16 and (delta[9720:].reshape(-1,432).mean(axis=1)<=32).all()


def click(frame, x, y, *, expected_session=None):
    return _action(frame,[x,y],expected_session)


def swipe(frame, x, y, to_x, to_y, duration=550, *, expected_session=None):
    return _action(frame,[x,y,to_x,to_y,duration],expected_session)


def _action(frame, action, expected_session=None):
    _validate(action)
    return _request("input",expected_session=expected_session,action=action,reference=_stamp(frame,action))


def placement_input(frame, action, *, expected_session):
    """部署端接收明确的未发送回执。仍逐次核验原会话、前台、时间戳和画面。"""
    _validate(action)
    if not expected_session:
        raise SessionError("部署缺少当前 Maa 会话")
    return _request("input", expected_session=expected_session, action=action,
                    reference=_stamp(frame, action), placementCheck=True)


def command(name, *, expected_session=None):
    if name not in ("pause","resume","stop","probe"):
        raise SessionError("未知的会话操作")
    return _request(name,expected_session=expected_session)


def foreground(hwnd):
    return _api("user32","GetForegroundWindow",W.HWND)() == hwnd


class Game:
    """仅在首次授权的游戏 PID 与窗口中使用 Maa Seize，拒绝其他前台窗口。"""
    def __init__(self, hwnd, pid):
        self.hwnd,self.pid = hwnd,pid
        self.check()
        _check_exe(pid)
        # 加载固定安装目录，-I 屏蔽 PYTHONPATH 和用户脚本目录。
        sys.path.append(str(PACKAGES))
        from maa.controller import Win32Controller
        from maa.define import MaaWin32ScreencapMethodEnum as Cap, MaaWin32InputMethodEnum as Input
        from maa.define import LoggingLevelEnum
        from maa.tasker import Tasker
        from maa.library import Library
        Tasker.set_stdout_level(LoggingLevelEnum.Error)
        Tasker.set_save_draw(False)
        self.version = Library.version()
        self.ctrl = Win32Controller(hwnd,Cap.FramePool,Input.Seize,Input.PostMessage)
        if not self.ctrl.post_connection().wait().succeeded:
            raise SessionError("Maa 无法连接目标窗口")
        if not self.ctrl.set_screenshot_use_raw_size(True):
            raise SessionError("无法启用原始截图尺寸")

    def check(self):
        if _game()!=(self.hwnd,self.pid):
            raise GameClosed("游戏窗口或进程已变化，会话结束")

    def capture(self):
        self.check()
        frame = self.ctrl.post_screencap().wait().get()
        if frame is None or not frame.size:
            raise SessionError("截图失败")
        if abs(frame.shape[1]/frame.shape[0]-1.6)>.006:
            raise SessionError("当前画面非 16:10")
        return frame

    def _foreground(self, action):
        self.check()
        fg = _api("user32","GetForegroundWindow",W.HWND)
        if fg()!=self.hwnd:
            raise SessionError("游戏不在前台")
        rect = W.RECT()
        client = _api("user32","GetClientRect",W.BOOL,W.HWND,C.POINTER(W.RECT))
        screen = _api("user32","ClientToScreen",W.BOOL,W.HWND,C.POINTER(W.POINT))
        window = _api("user32","WindowFromPoint",W.HWND,W.POINT)
        if not client(self.hwnd,C.byref(rect)) or rect.right<=0 or rect.bottom<=0:
            raise SessionError("游戏客户区不可用")
        x,y = action[:2]
        ex,ey = action[2:4] if len(action)==5 else (x,y)
        for i in range(9):
            pt = W.POINT(round((x+(ex-x)*i/8)*rect.right/WIDTH),
                         round((y+(ey-y)*i/8)*rect.bottom/HEIGHT))
            if not screen(self.hwnd,C.byref(pt)) or window(pt)!=self.hwnd:
                raise SessionError("游戏输入位置被其他窗口遮挡")
        if fg()!=self.hwnd:
            raise SessionError("游戏失去焦点")
        return rect.right,rect.bottom

    def send(self, action, frame, issued):
        h,w = frame.shape[:2]
        coords = [round(x*w/WIDTH) if i%2==0 else round(x*h/HEIGHT)
                  for i,x in enumerate(action[:4])]
        if self._foreground(action)!=(w,h):
            raise SessionError("游戏客户区尺寸变化")
        before = time.perf_counter()
        if not 0<=before-issued<=MAX_AGE:
            raise SessionError("动作过期")
        job = (self.ctrl.post_click(*coords) if len(action)==2 else
               self.ctrl.post_swipe(*coords,action[4]))
        if not job.wait().succeeded:
            raise SessionError("Maa 输入未确认，请重新截图，勿自动重试")
        return [before,time.perf_counter()]


def _check_exe(pid):
    op = _api("kernel32","OpenProcess",W.HANDLE,W.DWORD,W.BOOL,W.DWORD)
    query = _api("kernel32","QueryFullProcessImageNameW",W.BOOL,W.HANDLE,W.DWORD,
                 W.LPWSTR,C.POINTER(W.DWORD))
    close = _api("kernel32","CloseHandle",W.BOOL,W.HANDLE)
    proc = op(0x1000,False,pid)
    if not proc:
        raise SessionError("无法核对游戏进程")
    try:
        path = C.create_unicode_buffer(4096)
        n = W.DWORD(len(path))
        if not query(proc,0,path,C.byref(n)) or Path(path.value).name.lower()!="arknights.exe":
            raise SessionError("仅允许明日方舟 PC 客户端")
    finally:
        close(proc)


class Session:
    def __init__(self, sid, game):
        self.sid,self.game = sid,game
        self.state = "ready"
        self.used = set()
        self.inputs = 0

    def info(self):
        return dict(session=self.sid,state=self.state,worker=os.getpid(),game=self.game.pid,
                    maa=self.game.version,inputs=self.inputs)

    def dispatch(self, req):
        """同一请求至多执行一次，拒绝时不缓存、不重试。异常后只暂停输入。"""
        key = req.get("id")
        if (req.get("session")!=self.sid or not isinstance(key,str) or not 0<len(key)<=32
                or key in self.used or self.state=="stopped"):
            return None
        self.used.add(key)
        op = req.get("op")
        reply = dict(id=key)
        try:
            if op=="stop":
                self.state = "stopped"
            elif op=="pause":
                self.state = "paused"
            elif op=="resume":
                self.game.check()
                self.state = "ready"
            elif op=="probe":
                frame = self.game.capture()
                reply["size"] = list(frame.shape[1::-1])
            elif op=="input":
                if self.state!="ready":
                    raise SessionError("会话已暂停，请明确恢复")
                action = req["action"]
                _validate(action)
                issued = req["issued"]
                if type(issued) not in (int,float) or not 0<=time.perf_counter()-issued<=MAX_AGE:
                    raise SessionError("动作过期")
                frame = self.game.capture()
                if not _matches(_stamp(frame,action),req["reference"]):
                    # 请求已消费，本次没有进入 send。只让部署端有机会重新观察。
                    # 不恢复暂停状态，不放松比较阈值。失焦、超时和输入未确认仍照常暂停。
                    if req.get("placementCheck") is True:
                        return dict(self.info(), **reply, refusedBeforeSend=True,
                                    error="部署画面变化，本次手势未发送")
                    raise SessionError("画面变化，已取消本次动作")
                reply["times"] = self.game.send(action,frame,issued)
                self.inputs += 1
            else:
                raise SessionError("拒绝未定义的操作")
        except GameClosed as exc:
            self.state = "stopped"
            reply["error"] = str(exc)
        except Exception as exc:
            self.state = "paused"
            reply["error"] = f"{str(exc)[:180]}。已暂停，请核对再恢复"
        return dict(self.info(),**reply)


def _worker(sid, hwnd, pid):
    if not C.windll.shell32.IsUserAnAdmin() or not sys.flags.isolated:
        raise SessionError("只能通过指定入口启动控制器")
    with _memory() as mem:
        init = _get(mem,0)
        if init.get("session")!=sid or init.get("state")!="starting":
            return
        owner = None
        if init.get("panel"):
            op = _api("kernel32","OpenProcess",W.HANDLE,W.DWORD,W.BOOL,W.DWORD)
            wait = _api("kernel32","WaitForSingleObject",W.DWORD,W.HANDLE,W.DWORD)
            owner = op(0x100000,False,init["panel"])
            if not owner:
                _put(mem,0,dict(session=sid,state="error",error="启动窗口已关闭"))
                return
        try:
            if hasattr(C.windll.user32,"SetProcessDpiAwarenessContext"):
                C.windll.user32.SetProcessDpiAwarenessContext(C.c_void_p(-4))
            with tempfile.TemporaryDirectory(prefix="maa_task_",ignore_cleanup_errors=True) as tmp:
                os.chdir(tmp)
                session = Session(sid,Game(hwnd,pid))
                _put(mem,0,session.info())
                next_check = 0.
                while session.state!="stopped":
                    if time.monotonic()>=next_check:
                        if owner and wait(owner,0)!=258:
                            break
                        session.game.check()
                        next_check = time.monotonic()+.5
                    req = _get(mem,1)
                    if req:
                        _put(mem,1,{})
                        response = session.dispatch(req)
                        if response is not None:
                            _put(mem,0,response)
                    time.sleep(.012 if session.state=="ready" else .04)
                os.chdir(Path.home())
        except GameClosed:
            _put(mem,0,dict(session=sid,state="stopped"))
        except Exception as exc:
            _put(mem,0,dict(session=sid,state="error",error=str(exc)[:300]))
        finally:
            if owner:
                _api("kernel32","CloseHandle",W.BOOL,W.HANDLE)(owner)


def show(data):
    print(json.dumps(data,ensure_ascii=False),flush=True)


def panel():
    print("启动单次 Maa 任务。游戏关闭时会话自动结束。",flush=True)
    connected = start(panel_pid=os.getpid())
    show(connected)
    print("在此窗口按回车查询状态。输入 p 暂停、r 恢复、t 测试截图、q 结束。",flush=True)
    try:
        while True:
            name = input("Maa > ").strip().lower()
            current = status()
            if current.get("session")!=connected["session"]:
                print("原会话已经结束")
                return
            if name=="q":
                show(command("stop"))
                return
            op = {"p":"pause","r":"resume","t":"probe"}.get(name)
            try:
                show(command(op) if op else current)
            except SessionError as exc:
                print(exc)
    finally:
        if not connected["reused"] and status().get("session")==connected["session"]:
            command("stop")



def main():
    if len(sys.argv)==5 and sys.argv[1]=="_worker":
        return _worker(sys.argv[2],int(sys.argv[3]),int(sys.argv[4]))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("op",choices=("panel","start","status","pause","resume","stop","probe"))
    op = parser.parse_args().op
    if op=="panel":
        return panel()
    show(start() if op=="start" else status() if op=="status" else command(op))


if __name__=="__main__":
    try:
        main()
    except (OSError,ValueError,SessionError) as exc:
        sys.exit(f"Maa 会话操作未完成。{exc}")
    except (KeyboardInterrupt,EOFError):
        pass
