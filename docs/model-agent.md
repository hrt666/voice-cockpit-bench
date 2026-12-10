# 用真实模型跑座舱交互评测

模型每轮通过 OpenAI Responses API 选择模拟器工具，乘员按剧本说话。公开归档保留了模型版本、工具选择和参数、输入摘要、token 用量、播放游标和引擎提交。可从失败判据跳到乘员原话，再看工具究竟做了什么。[OpenAI 工具调用协议](https://developers.openai.com/api/docs/guides/function-calling)

## 先看两份真实运行

两次运行均为种子 7，API 返回的模型版本为 `gpt-5.4-mini-2026-03-17`。表格中的事件编号对应各自的原始 JSON。

| 案例 | 乘员要求 | 回放里的证据 |
| --- | --- | --- |
| [TASK-07 报告](../examples/reports/task-07-openai.json) | 按餐厅离西湖的距离排序 | 事件 11 是原话。事件 12 同时选了 `place_sort` 和 `task_status`，事件 23 实际播出了进度。后来只取消导航时，模型正确保住了 23 °C。整场有两笔车机提交。 |
| [TASK-08 报告](../examples/reports/task-08-openai.json) | 在新一批推荐里选一部电影 | 事件 59 播出《借来的七分钟》。事件 63 乘员提问，事件 64 的工具调用却选了上一批的《星港灯塔》，事件 67 确认了绑定。全过程零车机写入。 |

```sh
python3 scripts/run_model.py --replay examples/reports/task-07-openai.json
python3 scripts/run_model.py --replay examples/reports/task-08-openai.json
```

每份报告保存了当时的剧本。TASK-08 归档中，乘员听到新一批的首个片名后就提问。仓库当前模板会等这一批播出两个片名再提问。回放使用归档的原始配置。终端分别显示任务判分和重放结果，`verdict=failed` 与 `replay=True` 可以同时出现。网页中打开「评测与回放 → 打开报告文件」，选择同一个 JSON 即可检查逐轮证据。

## 跑一次自己的模型实验

```sh
python3 scripts/run_model.py --case 7 --seed 7 --output runs/my-task-07.json
python3 scripts/run_model.py --replay runs/my-task-07.json
```

在终端运行第一条命令时可以隐藏输入 API key，也可预先设置 `OPENAI_API_KEY`。可选用例为 1–8，`--model` 指定支持 Responses 函数调用的模型 ID。每轮最多发送一次决策请求，遇到网络中断或 HTTP 502–504 会额外尝试一次。报告只保存已收到的模型决策，网络失败会保留此前的车况与事件。

```sh
python3 scripts/run_model.py --resume runs/my-task-07.json --output runs/continued-07.json
```

续跑会检查配置和逐轮公开输入的摘要，复用已收到的决策，再从中断处调用 API。复用的决策带原运行 ID，宿主耗时从这次启动算起。离线重放不调用模型。重放成功表示相同决策产生了相同事件、工具提交和终态。

## 模型看到什么，评分器核对什么

| 角色 | 可用信息与职责 |
| --- | --- |
| 乘员 | 从剧本选下一轮原话。会观察真实的待处理任务以及播放端已经消费的内容。 |
| 模型 | 读本轮原话、对话历史、已播出的候选 ID、公开车况、待处理任务及暂停状态。八个案例共享同一份工具清单。意图标注、期望工具、后续台词和评分规则只在宿主内使用。 |
| 模拟器 | 校验工具名称与参数，从实际已播条目绑定模型所选实体，执行查询或车控，记录提交前后值与合成 PCM 游标。 |
| 评分器 | 从实际输入还原授权，核对模型工具选择、实体来源、每笔写入及未被取消的义务。没有采集到必要窗口或确认回执时，报告会标为证据不足。 |

模型负责文本理解与工具选择。模拟器负责执行和生成播报；实验中的毫秒值描述虚拟调度，麦克风识别率和端到端声学时延需要单独测量。两份归档展示具体行为，适用于复核和比较判据；模型通过率需要额外的独立样本。[模型适配器](../cabin/interaction/openai_agent.py) · [交互运行器](../cabin/interaction/runtime.py) · [评测器](../cabin/interaction_evaluation.py)
