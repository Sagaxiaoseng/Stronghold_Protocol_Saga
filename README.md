# Stronghold Protocol Saga

用于《明日方舟》卫戍协议的敌情推演、商店概率、阵容评分、排阵和 Maa 实机辅助。敌情和商店计算支持联机终极模拟与个人 20 级。个人局实机分档刷新从画面读取规程等级，敌情按个人 20 级估算。

## 快速开始

想让脚本自己决定买牌、刷新、升本和部署，可以先看 [纯评分自动流程](文档/纯评分自动流程.md) 和 [两局 N20 通关记录回放](文档/P0通关回放.md)。本地决策不依赖模型或 API 密钥。核对本局配置后，先在 Pilot 里输入 `solo preview` 只读预览，确认后再用 `solo step`、`solo round` 或 `solo run`。遇到无法核对的局面会暂停，仍可用原来的 AI 接管指令。

在 Windows 下打开 [启动](启动) 文件夹。离线功能可双击 [回合推演](启动/启动回合推演.cmd)、[D 牌计算](启动/启动D牌计算.cmd) 或 [运行示例](启动/运行示例.cmd)。[实机识别](启动/启动实机识别.cmd) 默认只读。

需要操作游戏时，打开明日方舟 PC 客户端，双击 [启动实战接管.cmd](启动/启动实战接管.cmd)。[pilot.py](stronghold/live/pilot.py) 会启动或复用 Maa，会话期间最多确认一次 Windows 授权。看到 `READY` 后输入 `scan` 读商店，`new` 开新记录，`quit` 退出。详见 [接管指令与对局记录](文档/实战接管.md)。单独管理输入会话可使用 [启动Maa会话.cmd](启动/启动Maa会话.cmd)，详见 [授权与暂停](文档/单次授权.md)。

减少逐次指令时可用 [批量购牌、调位和观战](文档/实战接管.md#批量购牌与调位)。给出一份当轮权重和预算后，`auto` 会按成交结果重算。末店使用 `auto place` 可再衔接实名调位，仍需复核后开战。`watch 6` 只读观察第 6 回合。离线用 `python -m stronghold.live.session_stats <对局目录>` 统计实际输入，用 `python -m stronghold.live.replay_batch <对局目录>` 对比商店决策。

命令行使用 Python 3.10 或更高版本。下面的命令都在仓库根目录执行。基础推演用标准库，图形界面需要 Tk，截图、OCR 和相应测试另需 NumPy、OpenCV 与 Maa 依赖。离线文字识别还需要 Pillow，详见 [实机识别](文档/实机识别.md) 和 [接入说明](文档/接入说明.md)。

```powershell
python -B -X utf8 -m stronghold.demo --example
python -B -X utf8 -m stronghold.strategy.team_routes --protocol 小贾斯汀 --bans 奥术 炎
python -B -X utf8 -m stronghold.live.roll_cli 数据/示例/实测配置/单人16_第8回合.json 数据/示例/实测配置/单人16_第8回合D牌目标.json
python -B -X utf8 -m stronghold.strategy.end_turn 数据/示例/实测配置/单人16_第8回合.json
python -B -X utf8 -m unittest discover -s tests -t .
```

只使用离线推演和 D 牌决策时可直接运行测试。未安装图像依赖或缺少私有截图时，相关测试会跳过。

## 目录

| 目录 | 用途 |
|---|---|
| [stronghold/core](stronghold/core) | 地图、敌人规则、商店和剩余卡池 |
| [stronghold/strategy](stronghold/strategy) | 开局自编、路线、干员动态评分、叠层与站位 |
| [stronghold/market](stronghold/market) | 上本、刷新、买卖、装备与冻结 |
| [stronghold/combat](stronghold/combat) | 战斗快判、悬赏、首领范围和独立细算进程 |
| [stronghold/live](stronghold/live) | Maa 会话、截图识别、局面接入、断点和分档执行 |
| [stronghold/autonomous](stronghold/autonomous) | 跨回合状态、统一评分、纯脚本流程、AI 交接与离线回放 |
| [stronghold/ui](stronghold/ui) | 回合推演与 D 牌桌面面板 |
| [stronghold/tools](stronghold/tools) · [stronghold/replay](stronghold/replay) | 离线校准、模拟统计和历史战报复算 |
| [数据](数据) | [规则](数据/规则)、[校准](数据/校准)、[示例与配置](数据/示例)、[奇迹统计](数据/奇迹分析) |
| [文档](文档) | 使用方法、策略说明、攻略和[资料速查](文档/资料/卫戍协议_盟约干员装备速查.txt) |
| [战绩](战绩/README.md) | 实战复盘、模拟战报和本地历史记录 |
| [tests](tests) | 回归测试和目录完整性检查 |
| `实机本地/` | 本机依赖、外观库、最新截图、对局断点和复算输出，Git 忽略 |

主入口为 [stronghold/demo.py](stronghold/demo.py)。[paths.py](stronghold/paths.py) 统一定义数据、战绩和本地目录。命令行通过 `python -m` 运行相应模块，外部脚本可用 `from stronghold.market.roll_policy import prepare, decide` 等包导入。

## 进一步阅读

- [主要命令与数据版本](文档/使用示例.md) · [回合推演](文档/回合推演说明.md) · [D 牌概率](文档/D牌计算说明.md)
- [分层推演](文档/分层推演.md) · [BP 和战力](文档/路线与战力校准.md) · [目标评分](文档/目标评分与商店决策.md) · [干员评分](文档/干员评分说明.md)
- [本地决策与断点](文档/本地决策与断点.md) · [分档 D 牌](文档/分档D牌.md) · [收尾与招募](文档/收尾与招募.md)
- [小贾斯汀攻略](文档/小贾斯汀奇迹攻略.md) · [奇迹叠层对照](数据/奇迹分析/奇迹叠层对照.html) · [N17 复盘](战绩/实战/单人17实战复盘.md)
