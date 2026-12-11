# Voice Cockpit Bench · 车载语音 Agent 交互评测台

一个可以用真实文本模型试跑的座舱交互 benchmark。它用八个中文剧本测试插话、改口、局部取消和播报打断。每次评分都可以追到乘员说了什么、模型选了哪个工具、车机改了什么，以及乘员当时已经听到了什么。

**先看一例模型实测。** 乘员只要求按距离介绍餐厅。模型正确排了序，也保住了后来设定的 23 °C，却额外调用了进度查询并向乘员播报。报告能定位到这次多余操作，即使最终车况完全正确。[事件 11、12、23 与完整回放](docs/model-agent.md)

例如，乘员先说“导航过去，顺便把空调调到 23 度”，随后只取消导航。下面两组助手都完成了运行。右侧反例多执行了一次空调写入，把主驾调回 21 °C。点失败理由旁的事件编号，就能找到这笔未经授权的操作。

![TASK-07 在种子 7 的实际回放。A 侧两笔提交、任务通过。B 侧三笔提交，温度被改回 21 °C，失败判据可点回对应事件。](docs/images/task-07-replay.png)

## 五分钟跑出第一份报告

工作台需要 Python 3.10 或以上版本。克隆默认分支后即可用标准库离线运行内置案例。

```sh
git clone https://github.com/hrt666/voice-cockpit-bench.git
cd voice-cockpit-bench
python3 scripts/run_model.py --replay examples/reports/task-07-openai.json
python3 -m cabin serve
```

上面的回放命令使用归档里的真实模型决策，预期看到 `verdict=failed` 和 `replay=True`。随后启动的网页可用于查看录制证据或运行本机对照。

1. 在同一台电脑打开工作台，点 **TASK-07 部分任务取消**。[本机任务剧本工作台](http://127.0.0.1:8765/tasks)
2. 保留默认种子 `7` 和「本机交互助手」，点 **运行剧本 → 查看评测与回放**。展开「已核对」，找到主驾温度判据。预期看到 2 笔车机提交，主驾保持 23 °C，任务通过。
3. 回到同一剧本，点 **带入实验运行台 → 添加对照助手**。第二组选择「合成反例 · 越界取消 / 引用未播项」，点 **运行实验**，再从运行详情进入 **评测与回放**。

在 B 侧点击温度判据下的 **事件 50**，可定位到第 4 轮的 `hvac.set_temperature`。这笔引擎提交的 `seq` 是 `22`。展开 `before` 与 `changes`，可以看到只有主驾温度被改回，副驾始终为 21 °C。

## 八个剧本分别测什么

| 剧本 | 回放时重点核对 |
| --- | --- |
| [TASK-01 闲聊与简单任务穿插](examples/tasks/task-01.json) | 城市政策问答与座舱操作交错时，回答仍对应乘员问的城市，操作各自生效。 |
| [TASK-02 任务中闲聊](examples/tasks/task-02.json) | 插入电量和补能咨询后，目的地仍是千岛湖，原来的沿途农家乐搜索继续返回候选。 |
| [TASK-03 任务中无关对话](examples/tasks/task-03.json) | 乘员向副驾说话或随口附和时，车机没有因此执行未经授权的动作。 |
| [TASK-04 任务中条件变更](examples/tasks/task-04.json) | 缩紧餐厅筛选条件后，迟到的旧查询被拒绝，最终候选满足新条件。 |
| [TASK-05 任务中插入任务](examples/tasks/task-05.json) | 处理中途的音乐推荐与按摩请求后，原行程的三个经停仍在。 |
| [TASK-06 任务取消](examples/tasks/task-06.json) | 撤销新搜索，恢复先前选定的目的地，再导航到它附近的停车点。 |
| [TASK-07 部分任务取消](examples/tasks/task-07.json) | 只取消导航，保留主驾 23 °C，并能把“另一家”关联到刚才展示的餐厅。 |
| [TASK-08 播报中途选择](examples/tasks/task-08.json) | “这个片子”指向打断前已播出的片名，继续播报时从中断位置恢复。 |

八个剧本共用规则乘员。页面内置可重复的参考助手和故障对照，命令行可换成只看原话、公开车况和已播候选的模型。播报位置来自内存播放端对合成 PCM 样本的确认。报告能验证任务行为与播报顺序，真实语音识别效果和车内声学时延需要实测数据。[剧本与验收条件](docs/interaction-scripts.md) · [交互运行机制](docs/interaction-runtime.md)

工作台还提供“开放出游”和“驻车等人”两种动态场景。在“驻车等人”里，同一句“车里挺安静的”既可能是想听歌，也可能只是随口感叹。换一组乘员偏好，观察助手怎样追问，再用回放核对音乐是在乘员哪句话之后开始播放的。[复现这组人设对照](docs/user-modes.md#动态用户对端)

## 换成 OpenAI 模型

```sh
python3 scripts/run_model.py --case 7 --seed 7 --output runs/my-task-07.json
```

终端会隐藏输入 API key，也可使用环境变量 `OPENAI_API_KEY`。一次运行按乘员轮次调用模型，生成的 JSON 可在同一回放页打开。仓库附两份完整实测报告，各有 5 轮真实决策，覆盖多余工具调用和跨批次指代错误。[实测记录与复现方法](docs/model-agent.md) · [TASK-07 报告](examples/reports/task-07-openai.json) · [TASK-08 报告](examples/reports/task-08-openai.json)

## 保存和交接证据

- **同机复查。** 记下 run ID。重启服务后，从「实验运行台」按 ID 打开。默认归档在 `runs/experiments.sqlite3`，重启时使用同一运行目录即可。[实验运行台](http://127.0.0.1:8765/experiments)
- **给同事复核。** 在运行详情点「下载报告 JSON」。同事启动工作台后，在回放页点「打开报告文件」，即可查看这次运行。反馈问题时附上代码提交、剧本 ID、种子和事件序号，方便对齐版本、输入和现场。[本机回放页](http://127.0.0.1:8765/replay) · [报告字段](docs/experiment-reports.md)
- **读判分。** `execution.status` 说明运行器是否完成，`task.score.status` 给出交互判据的结论。出现「证据不足」时，先看缺了哪个输入、任务窗口或提交记录。核对写操作时，用 `timeline[].engine_seq` 找到 `commits[].seq`，查看 `before` 与 `changes`。[交互证据与判分](docs/interaction-evaluation.md)

## 从哪里读代码

| 部分 | 实现与入口 |
| --- | --- |
| 剧本与乘员 | 剧本声明目标、可插话的时机和判据。规则乘员根据已观察到的任务与播放进度决定下一句。[预制剧本](examples/tasks/) · [乘员实现](cabin/users/interaction.py) |
| 交互运行器与车机 | 调度器处理并发任务、取消和迟到回包。车机引擎记录实际提交，离线服务提供导航、餐饮、补能和媒体数据。[交互调度](cabin/interaction/) · [状态引擎](cabin/engine.py) · [业务服务](cabin/journey/services/) |
| 音频 | 分段播放记录已消费样本和打断游标。固定 WAV 场景还可用相同输入比较级联 ASR / LLM / TTS 与原生音频助手。[音频实现](cabin/audio/) · [助手接入手册](docs/assistant-audio.md) |
| 归档与评测 | 实验服务把配置和报告写入 SQLite。评测器按剧本判据核对时间线与提交账本，回放可按事件序号定位。[实验服务](cabin/experiments/) · [交互评测器](cabin/interaction_evaluation.py) · [报告格式](docs/schemas/experiment-run-v1.schema.json) |
| 工作台与回归材料 | 网页资源集中在同一目录。旧导航固定轨迹、兼容性样本和自动测试分别维护。[网页资源](cabin/web/static/) · [固定轨迹](scenarios/) · [测试](tests/) |

## 复现基线

在仓库根目录运行以下命令，即可复核 README 中的案例和对照结果。

```sh
python3 scripts/verify_interactions.py
python3 -m unittest discover
python3 -m cabin.matrix --check
```

第一条命令用规则助手 `outdoors` 跑八个剧本各 20 个种子（0–19），得到 160 份通过且可重放的报告。按「步骤、选项、虚拟时刻」去重，共 26 条输入轨迹，脚本逐案输出计数。另有两个故障对照和七个时序边界探针。导航取消晚到 2 个虚拟毫秒就可能错过窗口，播报打断相差 1 个虚拟毫秒可以落在不同的 PCM 帧上。[复现脚本](scripts/verify_interactions.py)

单测覆盖工具授权、错误模型调用、实时与离线重放、播报游标和旧报告兼容性。已安装 `mcp` 1.x 和 `jsonschema` 时会一并核验 SDK 与 Schema，缺少对应依赖时跳过这 3 项。浏览器验收使用 Playwright 和 Chromium，可从首页依次跑完八个剧本。[八任务浏览器验收脚本](tests/browser_interaction_runner.py) · [能力矩阵](docs/capability-matrix.md) · [MCP 接口](docs/mcp.md)
