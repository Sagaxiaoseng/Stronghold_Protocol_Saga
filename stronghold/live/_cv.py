"""优先使用环境中的 OpenCV，兼容桌面项目已有的本地安装。"""
import sys

from stronghold.paths import LOCAL

try:
    import cv2
except ModuleNotFoundError as exc:
    if exc.name != "cv2" or not (LOCAL / "依赖" / "cv2").is_dir():
        raise
    sys.path.append(str(LOCAL / "依赖"))
    import cv2
