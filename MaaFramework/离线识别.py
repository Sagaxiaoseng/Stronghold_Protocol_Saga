"""用 MaaFramework 从离线截图中查找卫戍协议条目，不连接设备，不发送输入。"""
from __future__ import annotations
from pathlib import Path
import argparse
import gc
import json
import os
import shutil
import sys
import tempfile
import unicodedata
import re

HERE = Path(__file__).resolve().parent
PKG = Path.home() / "Documents/Codex/2026-10-21/new-chat-4/work/maa-fw-packages"
MODELS = Path(r"D:\hxy_daily\Maa\resource\PaddleOCR")
DB = HERE.parent / "数据" / "卫戍协议_V3_1_1.json"
SAMPLE_WORDS = ("乌萨斯", "维多利亚", "塔露拉", "艾雅法拉", "博士投影", "维式重锤", "源石虫", "妖怪")

def normalize(s):
    return re.sub(r'[\s“”‘’「」【】()（）·.。]+', "", unicodedata.normalize("NFKC", s)).casefold()

def equipped_text(skill):
    if not skill:
        return ""
    def pair(values):
        return "/".join(map(str, values))
    if skill["cd"] is not None:
        charge = "CD " + pair(skill["cd"]) + " 秒"
    elif "spCost" in skill:
        charge = skill["recovery"] + "回复 " + pair(skill["spCost"]) + " 技力"
    else:
        charge = "被动"
    if "ammo" in skill:
        duration = pair(skill["ammo"]) + " 发弹药"
    elif skill.get("infiniteFrom") == 1:
        duration = "常驻"
    else:
        duration = "瞬发" if not any(skill["duration"]) else "持续 " + pair(skill["duration"]) + " 秒"
        if skill.get("infiniteFrom") == 2:
            duration += "，二次起常驻"
    return f'  S{skill["index"]} {skill["name"]}  {charge}  {duration}'

def make_index(data):
    index = {}
    def insert(label, name, text):
        index[normalize(name)] = f"【{label}】{name}  {text}"
    for b in data['bonds']:
        insert("盟约", b["name"], "  ".join(b["effects"]))
    for key, label in (("operators", "干员"), ("customCandidates", "自编"), ("prototypes", "原型")):
        for r in data[key]:
            n = r["unit"]["name"]
            ds = "、".join(r.get("bonds", []))
            if key == "operators":
                ds = f'{r["tier"]}阶  {ds}'
            elif key == "customCandidates":
                ds = "推定盟约 " + ds
            else:
                ds = r["unit"]["profession"] + "·" + r["unit"]["branch"]
            insert(label, n, ds + equipped_text(r["unit"].get("skill")))
    index[normalize("阿米娅")] = index[normalize("阿米娅（医疗）")]
    for e in data["equipment"]:
        insert("装备", e["name"], " → ".join(e["effects"]))
    for key, entry in data.get("enemies", {}).items():
        name = entry["name"].strip()
        typ = "、".join(data["spawnRules"]["types"][t] for t in entry.get("groups", []))
        item = f"【敌人】{name}  {key}  {typ}".rstrip()
        s = normalize(name)
        index[s] = (index[s] + "  /  " if s in index else "") + item
    return index

def process(args, root):
    # 优先使用解释器自带的 NumPy。旧目录包含针对 CPython 3.14 的副本。
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont
    sys.path.append(str(args.packages))
    from maa.controller import CustomController
    from maa.library import Library
    from maa.resource import Resource
    from maa.tasker import Tasker
    from maa.pipeline import JOCR
    from maa.define import LoggingLevelEnum

    if args.image:
        with Image.open(args.image) as f:
            pic = f.convert("RGB")
    else:
        # 仅用于检验本机 OCR 和字典查询。这里没有游戏截图或游戏素材。
        pic = Image.new("RGB", (1280, 720), (26, 30, 39))
        font = ImageFont.truetype(str(Path(os.environ["WINDIR"])/"Fonts/msyhbd.ttc"), 48)
        draw = ImageDraw.Draw(pic)
        for j, label in enumerate(SAMPLE_WORDS):
            draw.text((125+555*(j%2), 54+(j//2)*160), label, font=font, fill="white")
    frame = np.ascontiguousarray(np.asarray(pic)[:, :, ::-1])

    class StaticFrame(CustomController):
        def connect(self): return True
        def request_uuid(self): return "offline-static-frame"
        def screencap(self): return frame.copy()
        def reject(self, *args, **kwargs): return False
        click = swipe = touch_down = touch_move = touch_up = reject
        start_app = stop_app = click_key = key_down = key_up = input_text = reject

    db = json.loads(args.database.read_text(encoding="utf-8-sig"))
    lookup = make_index(db)
    print(f'MaaFramework {Library.version()}，国服 {db["meta"]["versionId"]}，图片 {pic.width}×{pic.height}')
    Tasker.set_stdout_level(LoggingLevelEnum.Error)
    Tasker.set_save_draw(False)
    model = root/"resource"/"model"/"ocr"
    model.mkdir(parents=True, exist_ok=True)
    for dst, src in (("det.onnx","det/inference.onnx"),("rec.onnx","rec/inference.onnx"),("keys.txt","rec/keys.txt")):
        shutil.copyfile(args.models / src, model / dst)
    res = Resource()
    if not res.post_bundle(model.parent.parent).wait().succeeded:
        raise RuntimeError("无法加载本地 OCR 模型")
    ctrl = StaticFrame()
    if not ctrl.post_connection().wait().succeeded:
        raise RuntimeError("无法创建离线图片控制器")
    task = Tasker()
    if not task.bind(res, ctrl) or not task.inited:
        raise RuntimeError("MaaFramework 绑定失败")
    job = task.post_recognition("OCR", JOCR(threshold=args.threshold), frame).wait()
    detail = job.get()
    if detail is None or not detail.nodes or not detail.nodes[-1].recognition:
        print("未识别到文字，未执行任何操作。")
        return 2
    hits = set()
    results = detail.nodes[-1].recognition.filtered_results
    def position(rec):
        box = rec.box
        return (box.x, box.y) if hasattr(box, "x") else (box[0], box[1])
    for rec in sorted(results, key=lambda r: (position(r)[1] // 14, position(r)[0])):
        x, y = position(rec)
        if rec.score < args.threshold:
            continue
        s = normalize(rec.text)
        if s in lookup:
            hits.add(s)
            print(f"{rec.score:.3f}  ({x},{y})  {lookup[s]}")
        elif args.all_text:
            print(f"{rec.score:.3f}  ({x},{y})  未匹配  {rec.text}")
    print(f"共匹配 {len(hits)} 个不同名称。")
    if args.round is not None:
        from planner import Planner, describe
        names = sorted({v["name"].strip() for v in db["enemies"].values() if normalize(v["name"]) in hits})
        if names:
            print("将命中的敌人名称作为本轮主波的部分观测，不推断数量。")
            try:
                result = Planner(args.mode, args.types, args.boss).simulate(args.round, {args.round:names})
                describe(result["current"], 1)
                describe(result["next"], 3)
            except ValueError as err:
                print(f"无法用这些文字确定一致的主波。{err}")
                return 4
        else:
            print("没有匹配到敌人名称，未生成推演。")
    if args.image is None:
        expected = set(map(normalize, SAMPLE_WORDS))
        count = len(expected & hits)
        print(f"合成文字样例 {count}/{len(expected)}，不代表游戏画面上的准确率。")
        return 0 if count == len(expected) else 3
    return 0 if hits else 2

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path, nargs="?", help="PNG、JPG 等本地截图。省略则运行内置样例。")
    parser.add_argument("--database", type=Path, default=DB, help="卫戍协议 JSON 的路径")
    parser.add_argument("--packages", type=Path, default=PKG, help="包含 maa 模块的文件夹")
    parser.add_argument("--models", type=Path, default=MODELS, help="包含 det、rec 的 PaddleOCR 文件夹")
    parser.add_argument("--threshold", type=float, default=0.70, help="OCR 置信度下限，默认 0.70")
    parser.add_argument("--all-text", action="store_true", help="也打印未匹配的文字")
    parser.add_argument("--round", type=int, choices=range(1,16), help="把识别出的敌人名称作为本轮线索，推演下一轮")
    parser.add_argument("--mode", choices=["联机终极","个人20"], default="联机终极")
    parser.add_argument("--types", default="", help="已知的特训类型，如 飞行,频次")
    parser.add_argument("--boss", default="", help="已知的第14轮领袖")
    args = parser.parse_args()
    if args.round and args.database.resolve() != DB.resolve():
        parser.error("推演需要使用随附的同版本数据库。")
    if not 0 <= args.threshold <= 1:
        parser.error("阈值应在0至1之间")
    for key in ("image", "database", "packages", "models"):
        value = getattr(args, key)
        if value:
            setattr(args, key, value.resolve())
    original = Path.cwd()
    with tempfile.TemporaryDirectory(prefix="ak_ocr_", ignore_cleanup_errors=True) as t:
        try:
            os.chdir(t)
            return process(args, Path(t))
        finally:
            gc.collect()
            os.chdir(original)

if __name__ == "__main__":
    sys.exit(main())
