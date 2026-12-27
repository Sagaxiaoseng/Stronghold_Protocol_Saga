"""供分层推演使用的只读 Maa 截图和 OCR。只向框架提交截图和识别任务。"""
from pathlib import Path
import gc
import os
import shutil
import sys
import tempfile

import numpy as np

from stronghold.paths import MAA_MODELS as MODELS, MAA_PACKAGES as PACKAGES


class MaaReader:
    """在同一进程中复用窗口、资源和 OCR 模型。所有图片均为 BGR。"""

    def __init__(self, live=True, packages=PACKAGES, models=MODELS):
        self.live = live
        self.packages = Path(packages).resolve()
        self.models = Path(models).resolve()

    def __enter__(self):
        self.cwd = Path.cwd()
        self.temp = tempfile.TemporaryDirectory(prefix="stronghold_maa_", ignore_cleanup_errors=True)
        # 避免将框架日志、模型和截图写入项目。命令行在此之前解析所有相对路径。
        os.chdir(self.temp.name)
        try:
            self._init()
            return self
        except BaseException:
            self.close()
            raise

    def _init(self):
        if self.packages.is_dir() and str(self.packages) not in sys.path:
            sys.path.append(str(self.packages))
        from maa.library import Library
        from maa.controller import CustomController, Win32Controller
        from maa.define import MaaWin32ScreencapMethodEnum as Cap, MaaWin32InputMethodEnum as Input, LoggingLevelEnum
        from maa.tasker import Tasker
        from maa.resource import Resource
        from maa.pipeline import JOCR
        from maa.toolkit import Toolkit
        Tasker.set_stdout_level(LoggingLevelEnum.Error)
        Tasker.set_save_draw(False)
        self.version = Library.version()
        self.ocr_type = JOCR
        self.toolkit = Toolkit
        if self.live:
            win = self.window()
            self.hwnd = win.hwnd
            self.ctrl = Win32Controller(win.hwnd, Cap.FramePool, Input.PostMessage, Input.PostMessage)
        else:
            class Static(CustomController):
                def connect(self): return True
                def request_uuid(self): return "stronghold-local"
                def screencap(self): return np.zeros((720,1152,3), np.uint8)
                def reject(self, *a, **kw): return False
                click = swipe = touch_down = touch_move = touch_up = reject
                start_app = stop_app = click_key = key_down = key_up = input_text = reject
            self.ctrl = Static()
        if not self.ctrl.post_connection().wait().succeeded:
            raise RuntimeError("Maa 连接失败")
        if self.live and not self.ctrl.set_screenshot_use_raw_size(True):
            raise RuntimeError("Maa 无法启用原始分辨率")
        folder = Path(self.temp.name) / "resource/model/ocr"
        folder.mkdir(parents=True)
        for dst, src in (("det.onnx","det/inference.onnx"), ("rec.onnx","rec/inference.onnx"), ("keys.txt","rec/keys.txt")):
            shutil.copyfile(self.models / src, folder / dst)
        self.res = Resource()
        if not self.res.post_bundle(folder.parent.parent).wait().succeeded:
            raise RuntimeError("Maa OCR 资源加载失败，请检查 --models")
        self.task = Tasker()
        if not self.task.bind(self.res, self.ctrl) or not self.task.inited:
            raise RuntimeError("无法绑定 Maa 任务")

    def window(self):
        wins = [w for w in self.toolkit.find_desktop_windows()
                if w.class_name == "UnityWndClass" and w.window_name == "明日方舟"]
        if len(wins) != 1:
            raise RuntimeError("需要一个已打开的明日方舟 PC 客户端窗口")
        return wins[0]

    def capture(self):
        if not self.live or self.window().hwnd != self.hwnd:
            raise RuntimeError("游戏窗口已变化，请重新连接")
        frame = self.ctrl.post_screencap().wait().get()
        if frame is None or not frame.size:
            raise RuntimeError("Maa 截图失败")
        return frame

    def read(self, bgr, detect=False):
        opts = self.ocr_type(only_rec=not detect, threshold=.01)
        job = self.task.post_recognition("OCR", opts, np.ascontiguousarray(bgr)).wait()
        detail = job.get()
        found = detail.nodes[-1].recognition if detail and detail.nodes else None
        rows = []
        for result in found.filtered_results if found else ():
            b = result.box
            rect = (b.x, b.y, b.width, b.height) if hasattr(b, "x") else tuple(b)
            rows.append((result.text.strip(), round(result.score, 4), rect))
        return rows

    def line(self, bgr):
        rows = self.read(bgr)
        return rows[0][:2] if rows else ("", 0.)

    def close(self):
        self.task = self.res = self.ctrl = None
        gc.collect()
        os.chdir(self.cwd)
        self.temp.cleanup()

    def __exit__(self, *_):
        self.close()
