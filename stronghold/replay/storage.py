"""历史战绩只读。复算输出和原始战报使用不同目录。"""
import json
from shutil import copyfile

from stronghold.paths import REPLAY_OUTPUT, SIMULATIONS


class ReplayFiles:
    def __init__(self, name, *, sort_keys=False):
        self.source = SIMULATIONS / name
        self.output = REPLAY_OUTPUT / name
        self.sort_keys = sort_keys

    def read(self, name):
        current = self.output / name
        return json.loads((current if current.exists() else self.source / name).read_bytes())

    def prepare(self):
        # 报告中的相对链接指向同一局的决策、数据和图表。
        self.output.mkdir(parents=True, exist_ok=True)
        for src in self.source.iterdir():
            dst = self.output / src.name
            if src.is_file() and not dst.exists():
                copyfile(src, dst)
        return self.output

    def save(self, name, data):
        out = self.prepare() / name
        text = json.dumps(data, ensure_ascii=False, indent=1, sort_keys=self.sort_keys)
        out.write_text(text + "\n", encoding="utf-8")
