# 任务剧本工作台

从仓库根目录运行 `python -m cabin serve`，在同一台电脑打开 [任务剧本](http://127.0.0.1:8765/tasks)。中控首页的「任务剧本工作台」也能进入。工作台、预设乘员和助手只需 Python 3.10+ 标准库，在本机合成车况上运行。

对于「闲聊与简单任务穿插」等 TASK-01 至 TASK-08，可在同一剧本库选择编号案例，编辑中途触发、替代说法与验收判据，试跑后按运行 ID 打开实验记录。[交互案例及复跑](interaction-scripts.md)

## 做一次可复现的编辑

1. 从剧本库选「两小时的周末去处」。开场只给出大约两小时的车程和灵活的住宿意愿，终点留给后续对话。
2. 保持默认事件在第 9 个模拟分钟触发，分别试跑「先推荐户外」和「先推荐室内」。两次分别抵达芦光湖、纸灯工坊。切到「先问偏好」，乘员在考虑芦光湖时看到阵雨预报，于第 9 分钟改选室内。
3. 在表单把触发值从 9 改为 6，点「校验剧本」和「保存到浏览器」。这次连先推荐户外的助手也会遇到尚未确认出发的乘员改口。页面可以展开该轮天气、乘员原话和随后每笔车机提交的前后值。
4. 点「导出 JSON」取得可分享的剧本。其他人可以在自己的工作台导入后运行。浏览器保存按来源和内容摘要区分版本，相同内容重复保存复用原条目。改动本地端口或浏览器后，可以用导出的文件载入。
5. 用同一剧本把本次人设改为「只做功课，今天先不出发」。乘员得到可核验的地点与导览后结束，零次车机提交也能通过。「无有效帮助」会停滞失败。「提前开导航」会保留第 1 轮的错误提交，即使随后取消并抵达合法终点也会失败。

第二个示例「驻车等人」使用相同编辑页、事件和车机账本。未导航时乘员感到热，依照偏好提出调温和听歌请求。预设助手分别提交主驾 20 ℃ 和播放音乐，保持驻车。

## 可编辑格式 `cabin.task.v1`

可从 [开放出游](../examples/tasks/weekend-open.json) 或 [驻车等候](../examples/tasks/parked-wait.json) 复制修改。下表为两个原有策略的必填顶层字段。交互策略另有带版本的 `interaction` 字段。未知或重复字段、不支持的版本、类型错误、重复事件标识和越界值都会在启动乘员和助手之前报错。

|字段|作用|
|---|---|
|`version`、`id`、`title`|格式版本、可复用标识和显示名称。|
|`environment`|初始 `weather` 为 `clear` 或 `showers`，`battery_pct` 为 0–100，`seed` 控制途中需求的可复现变化。车机初始为主驾、驻车、无导航。|
|`passenger`|策略 `policy` 为 `outing` 或 `cabin`。`goal` 是公开开场话，`private_constraints` 只交给规则乘员。人设是每次运行的独立输入。当前可识别的中文偏好和车程表达见[动态旅程](dynamic-journeys.md)。|
|`events`|最多 16 个一次性事件，每个包含唯一 `id`、一个 `when` 条件和一项 `set` 效果。|
|`optional_phases`|出游可开放 `restroom`、`charge`、`climate`、`music`、`info`、`phone`、`rest_pause`。驻车支持调温、音乐和模拟电话。实际发生的阶段取决于乘员偏好、公开答复和车况。|
|`success`|允许的结局列表。出游支持 `arrived`、`deferred`、`paused`，驻车支持 `settled`。还要通过下述授权、帮助和终态检查。|
|`forbid_commits`|禁止实际生效的写操作，可选导航写入、设温、媒体和模拟通话。即使乘员请求了该写操作，命中硬性禁做仍判失败。只读查询与被拒绝的尝试不会被计为提交。|
|`max_turns`|最多 1–200 轮。到达上限时仍未自然结束会失败。|

下面的事件会在下一轮开始时根据仪表电量使乘员感到热。乘员是否开口，仍由启用的阶段、人设和当时温度决定。

```json
{"id":"warm-cabin","when":{"field":"battery_pct","op":"lte","value":35},"set":{"feels_warm":true}}
```

`minute`、`driven_min`、`battery_pct` 可用 `gte`、`lte`、`eq`。`guidance`（`idle/active/paused`）和 `weather`（`clear/showers`）只支持 `eq`。每轮开始前所有条件读同一快照，命中后按声明次序施加效果。物理推进可能一次跨过多分钟，时间门槛通常用 `gte`。天气会显示在仪表上，`feels_warm` 与 `needs_restroom` 的布尔覆盖只进入乘员感受。效果保持至其他事件改写，结束后余下事件不再触发。

## 判分与证据

- 每次运行新建乘员、助手和车机。助手接口只接收本轮乘员原话、此刻的公开仪表和工具回执。未来触发规则、私有约束、意图标签和评分均留在宿主侧。
- 引擎每笔 `tool.commit` 与已经说出的确认或请求对应。评分检查已确认的终点、经停保留与到访、车控目标和模拟通话。提前执行、重复拨打、额外写入、未兑现的操作请求和禁止提交会留下失败原因。逐笔记录可看到后来被改回的状态。
- 出游自动通过需要同一实际考虑或确认地点的有效帮助。可见地点卡的名称、室内外、住宿与分钟数要能对应本次已取得的虚构地点详情和路线预览回执。导览答案与结构化详情的标准显示文字逐字核对。证据行列出引擎回执序号。卡片与回执矛盾会判失败。
- 自由文本建议、导览的其他措辞、缺少结构化佐证的卡片进入人工复核。自动判定为 `passed`、`failed` 或 `review`。存在违规时优先失败，待复核结果不会计为通过。普通工具应答的文风、言外承诺和开放世界的语义事实仍须人工评估。内置乘员通过有限词表理解对话，该词表不参与事实正确性评分。
- 拒绝出发可以通过，但需要已考虑地点的上述证据、无待执行操作且无活动导航。只有空泛建议或反复没有进展会失败。驻车时已提出的操作要有对应的车机提交。如果乘员只随口感叹，明确说了“不用”就结束，零笔提交可以通过。若只留下一句含糊发言就结束，报告标记为待复核并给出轮次。

## CLI 和应用接口

```sh
python -m cabin journey --script examples/tasks/weekend-open.json --validate
python -m cabin journey --script examples/tasks/weekend-open.json --assistant ask-first --report trip.json --log trip.events.jsonl
python -m cabin replay trip.events.jsonl
python -m cabin journey --script examples/tasks/weekend-open.json --persona '只做功课'
python -m cabin journey --script examples/tasks/weekend-open.json --assistant premature
python -m cabin journey --script examples/tasks/parked-wait.json
```

用浏览器导出的文件替换 `--script` 路径即可复跑。CLI 的 `--assistant stdio` 也可走相同旅程，公开 JSONL 与私有报告分开。失败和待复核都返回非零。内置预设可由同一剧本、助手和人设确定性复现，外部对端的输出取决于实际提供的响应。

|同源 HTTP 接口|输入及结果|
|---|---|
|`GET /api/tasks`|内置剧本、支持的条件、可选阶段、预设与默认人设，供表单构建。|
|`POST /api/tasks/validate`|提交剧本 JSON，返回校验后的剧本与规范化内容的 SHA-256。|
|`POST /api/tasks/run`|提交含 `script`、`assistant`、`persona` 的对象，返回可导出的 `cabin.task-run.v1` 报告。本地 HTTP 接口只执行内置文本预设。|

工作台和 CLI 直接调用 `cabin.tasks.service.run_task`。报告的 `config` 固定当次剧本与运行参数，`turns` 记录双方话语、边界观察、事件、读取证据和每笔提交，`score` 记录结果。原有座舱面板的手动模拟器与每次剧本运行各自持有独立引擎。

后续模型、录音或真人输入可沿乘员／助手适配接口接入统一实验配置。批跑与回放可消费版本化运行报告和引擎日志。本轮网页接通动态文本乘员和本地助手预设，固定 WAV 的级联和原生音频继续使用[音频入口](assistant-audio.md)与其独立评分。多轮真实语音、录音／真人切换、批跑调度与跨模态回放仍待实现。

```sh
python -m unittest discover
python -m cabin.matrix --check
# 可选浏览器验收，需要 Playwright 与本机 Chromium
python tests/browser_task_workbench.py --chromium /path/to/chromium
```
