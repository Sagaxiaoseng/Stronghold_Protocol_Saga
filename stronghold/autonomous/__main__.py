"""在没有游戏、Maa 和模型的机器上检查开局配置、局面或已保存的两帧。"""
import argparse
import json
from pathlib import Path

from stronghold.autonomous.controller import choose, opening_plan
from stronghold.autonomous.game_state import GameState
from stronghold.live.local_turn import read


def inspect(path, *, opening=False, frames=None):
    raw = read(path)
    if opening:
        return opening_plan(raw.get("state", raw)).public()
    game = (GameState.restore(path) if "schema" in raw and "data" in raw
            else GameState.start(raw.get("state", raw)))
    if frames is not None:
        return choose(game, tuple(read(f) for f in frames)).public()
    return dict(phase=game.phase, revision=game.revision, pause=game.pause, pending=game.pending,
                result=game.result, rounds=game.past, **game.stats())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--opening", action="store_true", help="按本局 BP 推荐自带名单和备选路线")
    mode.add_argument("--frames", nargs=2, type=Path, help="两个商店观察 JSON，只重算下一步")
    args = parser.parse_args(argv)
    try:
        result = inspect(args.file, opening=args.opening, frames=args.frames)
    except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
