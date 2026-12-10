# 实验报告与回放接口

模块 6 可以直接校验 [JSON Schema](schemas/experiment-run-v1.schema.json)，或读取 [原生 A2A 实际运行样例](../examples/experiments/fixed-wav-run.json)。样例由工作台导入的固定 WAV、副驾和本地 A2A 夹具生成，包含一起可关联的设温请求、实际提交、回执与音频首块。

另外两份浏览器下载的样例覆盖[真人文本的实际提交](../examples/experiments/human-run.json)与[输出阶段失败但车机已生效](../examples/experiments/failed-tts-run.json)。原始 run ID 保留在样例中；每台本机服务只提供自己数据库中的运行。

## 数据入口

同源 `GET /api/experiments/runs` 返回 `{"runs": [...]}`，按保存顺序逆序列出最近 50 次，含 `run_id`、`batch_id`、场景、助手、两种状态和提交笔数。按完整 `run_id` 请求 `GET /api/experiments/runs/{run_id}` 可读取以前的报告。浏览器使用 `/experiments#run={run_id}`。这些接口与实验页共用服务端 SQLite，默认文件为 `runs/experiments.sqlite3`。在相同目录重启或显式设置 `python -m cabin serve --runs-dir PATH` 可以重新打开已有运行。

| 字段 | 读取约定 |
|---|---|
| `schema`、`run_id`、`batch_id`、`created_at` | v1 契约，每个矩阵成员独立分配 run ID，同批共享 batch ID，创建时间为 UTC。 |
| `config`、`config_sha256` | 三部分为当次实际的 scenario、user、assistant，保留完整剧本及覆盖后的种子。使用 UTF-8、无额外空白、键排序、保留 Unicode 的规范 JSON 计算 SHA-256。助手适配器使用本地枚举标识。所选模块 4 乘员保存在 user.spec。宿主注册的动态用户对端还保留配置 SHA-256；命令参数、环境变量和凭据不进入报告。 |
| `comparison` | 匹配 `kind=fixed_wav`、`strict_audio=true` 和相等的 `key` 才能按严格同音频处理。key 覆盖场景、座位、原 WAV 及解码后 PCM 摘要。动态文本用户使用 `dynamic_seed`，同种子会随助手答复改变后续话语。真人文本使用 `human_input`，快照保留实际输入前缀。两者的 strict_audio 均为 false。 |
| `execution`、`errors` | 宿主执行成功为 completed，适配器或运行器异常为 failed。errors 含具体阶段、代码和消息。一个成员失败仍可保留同批其他成员。 |
| `task` | 原音频或任务评分完整保存在 score。passed、unfulfilled、review、unscored 分别表示通过、任务未完成/违反约束、需人工复核、无可用判定。只有 execution.completed 且 task.passed 才是已确认通过。 |
| `recording` | input/output 各自为音频摘要或 null。输入 WAV 与 PCM 分别计算 SHA-256，输出为实际收到的 PCM 摘要及块数。音频夹具的输出是合成提示音。 |
| `timeline` | 按 order 排序。kind 标识语音阶段、公开回复、工具事件或模拟世界变化。elapsed_ms 来自宿主单调时钟，null 表示仅有逻辑顺序；模拟分钟见相应 data。原生 A2A 不生成级联转写。 |
| `commits`、`engine_events` | commits 来自实际生效的写入，含 seq、name、before、changes 和所属轮次。使用 timeline.engine_seq、commits.seq 关联 engine_events.seq，并将完整账本交给 Engine.replay。助手声明和成功回执应分别展示。 |
| `turns`、`initial_state`、`final_state` | 文本剧本原始逐轮证据和引擎状态。单段音频以 timeline 记录。 |
| `missing_data` | 路径与缺测原因。未采集的物理时延或音频数据保留未知；运行器异常时，空数组并不能证明没有过提交。 |

提交实验使用 `POST /api/experiments/runs`。请求含 32 位小写十六进制 `request_id`、一个 `scenario`、`inputs` 与 `assistants` 两条轴，乘积 1–8。相同请求重试返回同一组 ID，改参须更换 request_id。系统先校验完整矩阵，再原子保存全部成员。服务拒绝未知配置字段、stdio 或与场景不兼容的助手。自选 WAV 先以 `Content-Type: audio/wav` 提交 `POST /api/experiments/recordings`，得到内容寻址的录音 ID。可选项来自 `GET /api/experiments/catalog`。已导入的 WAV 会标注当前本地助手的 PCM 兼容性，未注册录音在整批启动前报错。

```json
{
  "request_id": "0123456789abcdef0123456789abcdef",
  "scenario": {"kind": "audio", "id": "own_zone_20c"},
  "inputs": [{"mode": "fixed_wav", "seat": "driver", "recording_id": "set-temperature"}],
  "assistants": [
    {"version": 1, "mode": "cascade", "id": "cascade-a", "asr": "fixture.clip-lookup", "llm": "fixture.thermostat", "tts": "fixture.low-tone"},
    {"version": 1, "mode": "native", "id": "native-b", "a2a": "fixture.native-thermostat"}
  ]
}
```

## 模块 4 用户进入实验

在任务工作台选用户与助手，点「带入实验运行台」。动态用户可携带当前编辑的剧本、私有偏好、表达风格和已注册的用户策略。固定录音会携带原始 WAV 的内容标识与座位。真人用户在工作台完成对话后可将逐轮文本、结束决定和对应剧本带入；等待下一轮的会话仍留在用户工作台。

文本实验直接使用 `cabin.users.runtime.run_user`，固定音频实验和原用户工作台共用 `cabin.users.runtime.run_pcm`，在同一已解析 PCM 上更换已注册的 ASR、LLM、TTS 或 A2A。默认规则用户可离线运行，使用 `--user-config examples/users/providers.json` 可选择仓库内条件夹具。每个矩阵成员从新车机状态开始。宿主阶段用单调时钟计时；查看同源接口中保存的 timeline 与 engine_events 可区分工具声明、回执、实际写入和物理声学缺测。

模块 5 产生并持久化报告，模块 6 经只读接口消费证据和原始评分。任务工作台中现场试跑的完整 `cabin.user-run.v1` 和实验报告分属各自版本。后续迭代可继续读取已有 v1 运行。
