"""重构后的路径和入口。只读项目文件，不连接游戏或申请授权。"""
import importlib.util
import json
from html.parser import HTMLParser
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import unquote

from stronghold import paths


class DocumentLinks(HTMLParser):
    """按 HTML 属性取静态链接，内联脚本中的字符串拼接不是磁盘路径。"""
    def __init__(self):
        super().__init__()
        self.links=[]

    def handle_starttag(self, tag, attrs):
        self.links.extend(v for k,v in attrs if k in ("href","src") and v)


class Layout(unittest.TestCase):
    def test_amiya_parameters_are_independent(self):
        model = json.loads(paths.AMIYA_MODEL.read_bytes())
        original = json.loads(paths.AMIYA_RECORD.read_bytes())
        for key in ("inputs", "maps", "grid", "seed"):
            self.assertEqual(model[key], original[key])
        skills = {u["name"]: u["skill"] for r in original["rounds"] for u in r["roster"]}
        self.assertEqual(model["recorded_skills"], skills)
        self.assertNotIn("events", model)
        self.assertNotIn("rounds", model)

    def test_detail_outside_project(self):
        # 细算需从其他工作目录启动子进程，且仅依靠规则和校准数据。
        from stronghold.demo import state
        snapshot = state(json.loads(paths.AMIYA_RECORD.read_bytes()), 6)
        with tempfile.TemporaryDirectory() as folder:
            proc = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", "-c",
                 "import json, sys; sys.path.insert(0, sys.argv[1]); "
                 "from stronghold.demo import decide; "
                 "print(json.dumps(decide(json.load(sys.stdin), 8000)['detail']))",
                 str(paths.ROOT)],
                cwd=folder, input=json.dumps(snapshot), text=True,
                encoding="utf-8", capture_output=True, timeout=20
            )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads(proc.stdout)
        self.assertGreater(result.get("count", 0), 0, result)

    def test_offline_decision_without_image_packages(self):
        # -S 排除本机 site-packages，额外禁止从私有依赖目录加载图像库。
        code = (
            "import sys, tempfile; "
            "sys.modules['cv2'] = sys.modules['numpy'] = None; "
            "from stronghold.live.live import main; "
            "from stronghold.live.roll_runner import RollSession, center; "
            "from stronghold.market.roll_policy import prepare, decide; "
            "folder = tempfile.TemporaryDirectory(); "
            "session = RollSession(None, None, None, folder.name); "
            "assert center(4, 4) == 935; folder.cleanup()"
        )
        result = subprocess.run(
            [sys.executable, "-B", "-S", "-X", "utf8", "-c", code],
            cwd=paths.ROOT, capture_output=True, text=True, encoding="utf-8", timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_documents_and_launchers(self):
        root = paths.ROOT
        docs = [root / "README.md", paths.HISTORY / "README.md"]
        for folder in ("文档", "战绩/实战", "战绩/模拟", "数据/奇迹分析"):
            docs.extend((root / folder).rglob("*.md"))
            docs.extend((root / folder).rglob("*.html"))
        for file in docs:
            text = file.read_text(encoding="utf-8-sig")
            if file.suffix==".md":
                links=re.findall(r'\]\(([^)\n]+)\)',text)
            else:
                parser=DocumentLinks()
                parser.feed(text)
                parser.close()
                links=parser.links
            for raw in links:
                path = unquote(raw.split("#")[0])
                if path and not re.match(r"[a-zA-Z]+:", path):
                    self.assertTrue((file.parent / path).exists(), f"{file.name} -> {path}")
        for file in [*docs, *(root / "启动").glob("*.cmd")]:
            text = file.read_text(encoding="utf-8-sig")
            for module in re.findall(r"-m (stronghold[.\w]+)", text):
                self.assertIsNotNone(importlib.util.find_spec(module), f"{file.name} -> {module}")
        self.assertTrue((root / "stronghold/live/maa_session.py").is_file())
        self.assertTrue((paths.PROFILES / "个人15示例.json").is_file())

    def test_archived_results_are_read_only_inputs(self):
        from stronghold.replay.storage import ReplayFiles
        for directory in ("N20_小贾斯汀_20261226", "N20_灵巧_79989099"):
            files = ReplayFiles(directory)
            with tempfile.TemporaryDirectory() as tmp:
                files.output = Path(tmp) / directory
                steps = files.read("决策.json")
                files.save("决策.json", [])
                self.assertEqual(files.read("决策.json"), [])
                self.assertEqual(json.loads((files.source / "决策.json").read_bytes()), steps)
