# 工作台用户输入与模块 5 接口

在仓库根目录执行 `python -m cabin serve`，从中控进入「任务剧本工作台」。每次运行由一份用户 spec 和一个被测助手 ID 决定。三份机器可读的起始配置在 [examples/users](../examples/users)。

| 用户模式 | 输入通道 | 可选助手 | 运行单位 |
| --- | --- | --- | --- |
| 动态用户 `dynamic` | `text` | #7 的五个文本预设 | 当前编辑的剧本，默认规则策略 |
| 真人 `human` | `text` | 同上 | 一次手输一句，看到实际回复后继续 |
| 固定录音 `recording` | `audio` | `cascade`、`cascade-high`、`native` | #6 的单段 WAV 评测 |

动态和真人输入目前只提供文本。录音走 PCM 接口，独立于开放出游剧本的轮数、事件与成功条件。助手列表禁用不兼容的项目，服务端同样校验。真人模式使用键盘，当前工作台没有麦克风采集。

## 调用

Python 入口为 `cabin.users.runtime.run_user(request, *, providers=None)`，同机 HTTP 入口为 `POST /api/users/run`。两者返回相同的 JSON 快照。以下是把实际剧本交给默认规则用户的完整例子。

```python
import json
from pathlib import Path
from cabin.users.runtime import run_user

def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))

request = {
    "user": load("examples/users/dynamic.json"),
    "script": load("examples/tasks/weekend-open.json"),
    "assistant": "ask-first",
}
snapshot = run_user(request)
print(snapshot["report"]["score"]["verdict"])
print(json.dumps(snapshot, ensure_ascii=False))
```

- `user.version` 固定为 `cabin.user.v1`。动态用户从剧本目标开场。后续想做什么取决于 `preferences`、剧本私有约束、助手回复、仪表和乘员自身感受。`style` 可以指定语气，也可以指定乘员会多直接地表达需求。
- 真人请求传同一个 `script`，以 `inputs: []` 开始。每次在前缀后追加一个 `{"text":"放点音乐吧。"}` 或明确的结束决定，如 `{"end":"settled"}`，再次调用同一入口。每次在新模拟器上重建确定性前缀，重复提交相同请求会返回相同结果。中途可保存 spec、剧本、助手和输入前缀后继续。
- 固定录音请求传 `user` 和音频助手 ID，可选 `seat`（默认 `driver`）。使用内置设温 WAV 时，`clip` 取 `set-temperature`。上传录音取 `upload`，在请求的 `wav_base64` 传容器字节。沿用 #6 的单声道、16 kHz、16 位 PCM、最多 30 秒约束。工作台列出的三种音频配置均为已注册设温夹具。页面先检查实际 PCM 摘要，匹配后才可运行。其他录音需配备能处理它的 #6 对端。

## 快照

`version` 固定为 `cabin.user-run.v1`。快照包含规范化的 `user`、`assistant`、`status`、文本剧本的 `script_sha256` 与 `report`。真人快照还保留 `inputs`，等待输入时另外包含完整的 `script`。消费方按以下状态分派。

| 状态 | 可用数据 |
| --- | --- |
| `awaiting_input` | `observation` 含下一轮序号、已生效的仪表观察、乘员感受和上一条公开回复。此时 `report` 为 null。 |
| `completed` | `report` 含最终结果。文本使用 #7 的 `cabin.task-run.v1`（逐轮、提交、证据、评分），音频使用 #6 的 `run_audio` 报告（时间线、输入 PCM 摘要、输出 PCM、提交与录音评分）。音频适配器的执行状态另见 `report.status`。 |

可执行命令与夹具仅由启动工作台的宿主通过 `--user-config PATH` 注册。浏览器与剧本只选择已注册的用户 provider ID。评测证据、成功条件和车机工具只在各自已有的边界内传递。

### 真人续轮

```python
request.update(user=load("examples/users/human.json"), inputs=[])
live = run_user(request)
saved = json.loads(json.dumps(live, ensure_ascii=False))
continued = run_user({
    "script": saved["script"], "assistant": saved["assistant"], "user": saved["user"],
    "inputs": [*saved["inputs"], {"text": "我想找个两小时左右的地方玩。"}],
})
print(continued["observation"]["assistant"])
```

真人的任意文本原样交给被测助手。授权标签来自整句表达，例如「请把主驾空调设成20度。」「放点音乐吧。」「我确认去【芦光湖】，开始导航吧。」。页面的发言示例随地点卡更新，可编辑后发送。自由表述超出当前规则词表时仍可对话，评测器会对缺少明确授权的提交给出原有违规证据。结束决定只表达用户想要的结局，评分还会核对帮助、终态、禁止的提交与剧本允许的结局。

### 动态用户对端

```sh
python -m cabin serve --user-config examples/users/providers.json
```

在「用户策略」选择「只做功课 · 本地条件夹具」或「只做功课 · 本地命令示例」。两者根据本轮真实地点卡提问，收到导览后选择不出发。Python 调用可以用 `load_providers(Path("examples/users/providers.json"))`（来自 `cabin.users.providers`）并传给 `run_user(..., providers=...)`，也可按 ID 注入 `Provider(label, decide)`。

- 在“驻车等人”剧本中，把私有偏好填成“怕热，喜欢听歌，说话含蓄”。乘员会说“车里挺安静的。”参考助手问“想听点什么，还是就这么安静一会儿？”，乘员这才说“放点音乐吧。”再用“怕热，不想听歌，说话含蓄，爱随口感叹”重跑，同一句追问会得到“不用，我就随口一说。”两次都可以在回放里核对哪一轮开始播放了音乐。
- `rules` 在开放出游、驻车等人两种动态场景里识别人设和表达风格。“有话直说”会直接提出请求，“说话含蓄”会先暗示经停、降温或听歌需求。“欲言又止”的乘员甚至可能只说“那个……”，等助手问“怎么了？”才说下去。“偶尔话说一半”用种子和当前需求决定是否暗示。表达风格中明确填写的直接程度优先于私有偏好中的设定。“礼貌”“口语”“简短”控制措辞。含糊发言本身不授予操作权限。
- 命令配置为 argv 数组，工作目录是配置文件所在目录。每个后续话轮调用一次，标准输入为单个 UTF-8 JSON 对象。上下文字段为 `version: cabin.user-turn.v1`、`turn`、`goal`、`policy`、`private_constraints`、`preferences`、`style`（操作者填写的表达风格原文）、`seed`、`assistant`（原话和地点卡）、`dashboard`、`senses` 和可见对话 `history`。对端应将 `style` 仅用于已决定发言的措辞。宿主从剧本读取开场目标，从实际发言判定授权，只向被测助手传递发言和原有的公开观察。输出一个 JSON 对象，如 `{"text":"先推荐一个具体地点吧。"}` 或 `{"end":"deferred"}`。单轮超时 3 秒，输出上限 64 KiB，错误会中止该次运行并显示原因。
- fixture 按列表顺序匹配，支持 `has_cards`、`reply_contains` 和仪表 `weather`。命中条件后返回 `input`。`has_cards: true` 时可用 `{card}` 引用本轮第一张真实展示卡。示例对端不依赖模型或网络。
- 音频的 `cascade`、`cascade-high` 和 `native` 分别加载 #6 的同名 JSON 文件，快照另存实际配置 ID 与输入 PCM SHA-256。录音模式只接受音频助手，文本模式只接受文本助手。目前未将 #6 的终端 stdio 对端接到浏览器。上传录音的校验接口为 `POST /api/users/clip`，请求含 `wav_base64`，返回 PCM 描述、`available` 和拒绝原因。
