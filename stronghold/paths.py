"""仓库路径集中维护。用户传入的相对路径仍按调用目录解释。"""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "数据"
RULES_DIR = DATA / "规则"
DATABASE = RULES_DIR / "卫戍协议_V3_1_1.json"
NOTES = RULES_DIR / "卫戍协议_V3_1_1_辅助.json"
CALIBRATION = DATA / "校准"
AMIYA_MODEL = CALIBRATION / "阿米娅战斗.json"
EXAMPLES = DATA / "示例"
PROFILES = EXAMPLES / "实测配置"
MIRACLE = DATA / "奇迹分析"
HISTORY = ROOT / "战绩"
SIMULATIONS = HISTORY / "模拟"
AMIYA_RECORD = SIMULATIONS / "个人20_阿米娅_20261223" / "本局数据.json"
LOCAL_HISTORY = HISTORY / "本地"
LOCAL = ROOT / "实机本地"
REPLAY_OUTPUT = LOCAL / "复算输出"

# 仅供只读识别使用。隔离运行的管理员输入进程独立指定依赖目录。
MAA_PACKAGES = Path(os.environ.get(
    "MAA_PACKAGES", Path.home() / "Documents/Codex/2026-10-21/new-chat-4/work/maa-fw-packages"
))
MAA_MODELS = Path(os.environ.get("MAA_MODELS", r"D:\hxy_daily\Maa\resource\PaddleOCR"))
