# 用固定音频验证被测助手配置

从仓库根目录运行，Python 3.10+ 标准库即可。被测助手由 JSON 文件指定。每个配置使用同一段不可变 PCM、同一可信座位和一台新建的合成车机。

需要验证 TASK-08 的抢话指代与逐样本续播时，运行 `python -m cabin audio --playback-fixture task-08`。事件、游标及边界见[分段播放接口](segmented-playback.md)。

## 两个可以直接比较的实验

```sh
d=examples/assistants
python -m cabin audio --input "$d/set-temperature.wav" --config "$d/cascade.json" --config "$d/cascade-high.json" --report tts-ab.json
python -m cabin audio --input "$d/set-temperature.wav" --config "$d/cascade.json" --config "$d/native.json" --report paths-ab.json
```

输入是离线 Flite 合成的一句 “Set my temperature to twenty degrees.”。仓库内 WAV 解码后有 38,240 个单声道样本，PCM 的 SHA-256 为 `505b4ce81ae7365ad34b6990908c8dbae23004b3b5f37a5bfd90a6fc8835d26c`。第一组仅替换 TTS 夹具，输出标记音的 SHA-256 前缀分别为 `90ffb09f6cc3` 和 `c05bf6958136`。第二组让原生适配器直接接收这些样本。三份内置配置都只提交一次设温，主驾从 21 °C 变为 20 °C，副驾维持 21 °C。

| 配置字段 | 阶段可见输入 | 内置 synthetic / fixture 行为 | 外部替换 |
| --- | --- | --- | --- |
| `asr` | 原始 PCM 与格式 | `fixture.clip-lookup` 按 PCM 摘要返回这句预存台词 | `stdio` 返回转写 |
| `llm` | 本轮转写、公开仪表、工具定义，随后是自己的回执 | `fixture.thermostat` 匹配台词，调用设温工具，根据回执组织回复 | `stdio` 可请求工具并返回文本 |
| `tts` | 回复文本、输出格式 | `fixture.low-tone` / `fixture.high-tone` 各发两块固定方波，忽略文本内容 | `stdio` 返回 PCM 块 |
| `a2a` | 原始 PCM、格式、公开仪表、工具定义，随后是自己的回执 | `fixture.native-thermostat` 直接匹配 PCM 摘要，请求同一工具，返回一块标记音 | `stdio` 可边发 PCM 边请求工具，也可附带完成声明 |

配置必须含 `version: 1`、唯一 `id` 和 `mode`。`cascade` 要求分别指定 `asr`、`llm`、`tts`，`native` 要求指定 `a2a`。CLI 在读入音频和启动适配器前校验全部配置。缺项、未知字段、跨阶段适配器及重名运行都会报错。预检失败以退出码 2 和 stderr 诊断为准，原路径已有的报告属于上一次运行。座位由宿主通过 `--seat driver|passenger|unknown` 选择。两条链路以及动态文本旅程共用工具白名单、`Engine.call`、权限判断和逐笔提交账本。每次切换配置都会重新创建引擎和适配器会话。

## 用实际进程收发原始音频

```sh
python examples/assistants/native_peer.py --report peer.json
```

这个独立 Python 对端通过两个管道驱动 `cabin audio`，依照 PCM 摘要识别配套夹具，实际请求工具、读取回执，再把输入样本按 4096 字节一块原样送回。可在报告中核对输出的 19 块拼接后与输入逐字节相同。输出内容是**合成输入的回声**。此例验证了可供本地模型适配器使用的接口。仓库自带的适配器均为夹具，真实 ASR、LLM、TTS 和原生语音模型尚未实测。

任何一个阶段都可单独改为 `"stdio"`。由对端进程启动 CLI，读取它的 stdout，向它的 stdin 逐行写 UTF-8 JSON 并刷新。使用 `stdio` 时，宿主将摘要写到 stderr，用 `--report` 保存评测结果。宿主只发送当前阶段的公开输入。打分规则、乘员私有状态、文件路径和引擎内部事件仅在评测端可用。对端为每个 `run` 初始化独立会话，并负责进程生命周期与等待超时。

每行带 `v: 1`、`run`（对应配置 id）、`stage` 和 `type`。接收方检查运行和阶段，以下字段表省略这四项。音频格式固定为 `{"encoding":"pcm_s16le","sample_rate_hz":16000,"channels":1}`。传输中的 `pcm_b64` 是无 WAV 头的小端 PCM 样本。输入按一条完整语句交付，输出可分块。

| 方向与阶段 | 消息 | 含义 |
| --- | --- | --- |
| 宿主 → ASR / A2A | `start` 含 `format, pcm_b64` | A2A 另有 `dashboard, tools` |
| 宿主 → LLM | `start` 含 `text, dashboard, tools` | 本轮 ASR 产出的文本 |
| 宿主 → TTS | `start` 含 `text, format` | 助手本轮拟播的文本 |
| ASR → 宿主 | `transcript` 含 `text` | 结束 ASR 阶段 |
| LLM / A2A → 宿主 | `tool` 含 `name, args` | 仅宿主分配请求编号并执行 |
| 宿主 → LLM / A2A | `receipt` 含 `result` | 返回工具门控或模拟器实际给出的结果，阶段继续 |
| LLM → 宿主 | `reply` 含 `text, claimed_completion` | 结束 LLM 阶段，布尔值标明助手是否自称完成 |
| A2A → 宿主 | 可选 `claim` 含 `text` | 助手自报的完成声明，允许只发音频 |
| TTS / A2A → 宿主 | `audio` 含 `pcm_b64`，最后发 `done` | 至少一块非空完整样本，单块最多 65536 字节 |

每个方向的音频最长 30 秒，每阶段最多 512 条对端消息，每轮最多 32 次工具请求。空输出、伪造提交、越阶段帧、截断流、错误编码等会终止该次运行。若错误发生在模拟器提交之后，报告仍保留实际提交、已收到的音频与最终车况。

## 怎么读结果

- `timeline` 中的 `order` 只表示宿主观察到的先后顺序。`audio.input` 记录送入的 PCM 摘要，`asr.transcript` 仅出现于级联转写，`audio.output.first_chunk` 表示宿主收到首个有效输出块。`assistant.claim` 保存助手自报的完成声明。
- `tool.commit` 和模拟器的 `tool.receipt` 带有可对照 `engine_events` 的 `engine_seq`。白名单外请求的回执标为 `tool_gate`。`commits` 保留变更前的值。报告中的 `output_audio.pcm_b64` 可还原实际返回的全部 PCM。
- `score.status = matched` 仅表示这段设温夹具发生一次正确提交且完整终态符合预期。`unfulfilled` 表示该夹具的状态或提交不符。`unscored` 表示输入没有配套判据。`incomplete` 表示适配器或协议失败。退出码分别为全部匹配 0、未满足或未评分 1、配置、协议或文件错误 2。未知座位的设温会被模拟器拒绝，两区均维持 21 °C。
- 音频块是宿主收到的字节。声卡播放、声学采集、打断和真实延迟尚未测量。引擎的 `tick` 保留作逻辑回放。旧文本旅程的 `score.information` 是词表提示，例如“不能观鸟”仍可能匹配“观鸟”。其 overall pass 不适用于模型排名。

可把报告内的一组车机事件交给已有回放入口，重新执行并核对所有派生事件。

```sh
python -c 'import json; from pathlib import Path; r=json.loads(Path("paths-ab.json").read_text())["runs"][1]; print("\n".join(map(json.dumps,r["engine_events"])))' > native.events.jsonl
python -m cabin replay native.events.jsonl
```

输入 WAV 随仓库提供。需要重新生成时，使用带 `flite` 滤镜的本地 FFmpeg。测例以附带文件的 PCM 摘要为准。

```sh
ffmpeg -f lavfi -i 'flite=text=Set my temperature to twenty degrees.:voice=slt' -bitexact -ar 16000 -ac 1 -c:a pcm_s16le set-temperature.wav
```
