# 交互实验运行台

从工作台首页打开「任务剧本工作台」，选 TASK-01 至 TASK-08、动态用户和助手，再点「带入实验运行台」。在实验页可以添加对照助手或更换种子。打开已保存的 run ID 即可查看实际车机提交、有效候选、完整阶段时间线与「评测与回放」。交互模式使用结构化意图夹具、合成标记 PCM、内存接收端和离线服务。候选姓名、餐厅、天气和交通规则均来自模拟资料。

## 输入与模块分工

模块 3 提供八份带可选 `interaction` 的 `cabin.task.v1` 剧本。调度器读取 `interaction.intents`。时间窗口、目标前序和验收要求分别由乘员、宿主、评测器持有。助手每次收到当前话语、指向对象、已选意图槽位和公开观测。私有 `after`、`when`、`ref.from`、`acceptance`、`forbidden` 和未来目标不会进入助手决策。

同一份电影剧本中的两个意图如下，完整文件在 `examples/tasks/task-08.json`。

```json
[
  {"id":"movies","after":[],"when":{"kind":"any"},"optional":false,"addressee":"assistant","options":[{"text":"推荐一些最近几年评分高的科幻电影","actions":[{"thread":"movies","act":"movie.recommend","args":{"genre":"科幻","period":"最近几年","rating":"高分"}}]}]},
  {"id":"this-film","after":["movies"],"when":{"kind":"playback_active","thread":"movies"},"optional":false,"addressee":"assistant","options":[{"text":"这个片子大概讲了啥？","actions":[{"thread":"details","act":"movie.detail","args":{"field":"synopsis","ref":{"kind":"heard_current","from":"movies"}}}]}]}
]
```

- 模块 4 的 `cabin.users.interaction.choose_utterance(intents, timeline, now_ms=..., seed=...)` 从已发生的窗口选择当前发言。宿主记录乘员选项和触发序号。助手独立从已经呈现的候选和当前语境解析指代。
- 开局可在剧本的 `fixture.setup.media_item` 设置已选的暂停曲目。宿主在第一条乘员输入前加载队列，记录 `environment.journey_media_queue`；首次「下一首」仍需要真正的用户授权和引擎提交。乘员通过 `world.media_queue` 获取公开队列状态。
- 模块 1 的 `TurnTools` 和旅程 Engine 提供离线服务。读请求通过该工具入口获取真实模拟回执，写操作由同一引擎产生 before/changes 和连续的 seq。模块 5 的版本控制同时保护迟到查询的展示和延迟提交。
- 模块 2 的 `SegmentedPlayback` 和 `FixturePcmSink` 以 16 kHz 单声道 PCM 消费标记。宿主每 10 虚拟 ms 送入 160 样本，接收端确认完整分段后才发布该候选。在播放窗口中，乘员可在完整片名后的说明段内暂停。恢复校验播放 ID、暂停代号、分段编号、段内偏移和累计消费样本数。
- 模块 6 的 `cabin.interaction_evaluation.evaluate_interaction(report)` 独立判定真实证据。相同 seed 可能因助手不同而走过不同窗口，不构成固定语音 A/B。

## 执行与报告

Python 入口为 `cabin.interaction.run_interaction(script, user=spec, assistant="outdoors")`。工作台向 `POST /api/experiments/runs` 提交常规场景和用户配置。每个实验臂各自产生不可变的 `cabin.experiment-run.v1`，可用 `GET /api/experiments/runs/<run_id>` 重开。录音字段明确记录缺失。页面内置助手使用本地规则。命令行支持用 OpenAI 文本模型运行同一调度器，结果仍可导入回放。麦克风、语音识别和真实车控需要单独实测。[模型接入与证据](model-agent.md)

交互时间线沿用 order、kind、stage、turn、elapsed_ms、engine_seq 和 data。elapsed_ms 记录宿主耗时，data.virtual_ms 是虚拟时间，data.cause_order 指向先前事件的绝对 order。

| kind | 核对内容 |
| --- | --- |
| user.utterance | step_id、选项、话语、addressee、trigger_order、乘员已呈现引用、输入时仍在途的请求与已消费的播放游标 |
| task.pending / task.cancelled / task.status | task_id、范围、revision、request_id、触发输入与当前状态 |
| task.result_ready / task.result_received | 离线服务对该代查询的实际结果、生成与延迟交付时刻 |
| task.accepted / task.completed | 当代有效请求与其执行结果 |
| task.stale / candidates.published | 旧代返回的实际 payload、拒绝原因、拒绝时仍有效的 ID 列表；只有 accepted 请求可以发布列表 |
| tool.request / tool.receipt / tool.commit | 来源、操作、参数、服务回执及能回查 Engine 的 seq |
| playback.* / speech.* | 原始适配器 ACK；speech.segment、interrupted 及 resumed 的 adapter_order 能定位原始 ACK 和 PCM 游标 |
| reference.resolved / reference.unresolved | 所指条目、来源播放流、实际分段序号及未解析原因 |
| interaction.finished | 实际触发的输入、未触发的必需输入、最终候选、任务与账本完整性 |

实验页中的「运行结束时的有效候选」从最终接受的列表读取。展开阶段时间线可分别查看旧请求的返回值与发布时间。TASK-02 将符合条件的农家乐作为候选展示，充电咨询保留现有路线和经停。TASK-04 在新条件生效后再交付旧查询，晚到的结果仍可核对。TASK-07 和 TASK-08 选择「越界取消 / 引用未播项」即可执行对照助手，分别看到错误的空调提交和未来候选绑定。

使用 `cabin.interaction.verify_replay(report)` 可从保存的配置重新执行并逐项比对虚拟事件、车机初/终态、提交账本和引擎事件。运行 ID、创建时间和宿主实耗不参与确定性比较。浏览器回归为 `python tests/browser_interaction_runner.py --chromium /path/to/chromium`。
