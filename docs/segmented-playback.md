# 可中断的分段 PCM 消费接口（实验性）

TASK-08 的探针使用三部虚构影片，每部有一个片名段和一个介绍段，各段由可重复生成的 PCM 标记音表示。运行时使用 Python 标准库，无需声卡、网络或模型密钥。

```sh
python -m cabin audio --playback-fixture task-08 --report playback.json
python -m cabin audio --playback-fixture task-08 --interrupt-after-samples 1279 --report earlier.json
python -m unittest tests.test_segmented_playback -v
```

默认在内存接收端确认消费第 1440 个样本后打断。此时第二部《潮汐来信》的片名段已完整消费，介绍段只消费了 160 个样本，第三部尚未出现。夹具在暂停确认后询问“这个片子大概讲了啥？”，用最后一个已确认的候选取到《潮汐来信》的简介。随后“你继续说”触发续播，从原介绍段样本 160 开始交付余下的 1440 个样本。

| 确认消费到第几个样本 | 当时可指代的影片 | 原因 |
| --- | --- | --- |
| 319 | 暂无 | 第一部的片名还差 1 个样本 |
| 320 | 《折光轨道》 | 第一部片名段完整 |
| 1279 | 《折光轨道》 | 第二部片名还差 1 个样本 |
| 1280、1440 | 《潮汐来信》 | 第二部片名段完整 |
| 2240 | 《雾港信标》 | 第三部片名段完整 |

2879 是本夹具最后一个可测试的中途打断点。2880 个样本全部消费后，CLI 会拒绝把这个位置标记为中途打断。

## 接入播放端

`cabin.audio.playback` 提供 `Segment`、`SegmentedPlayback` 和 `PlaybackSink`。每个 `Segment(segment_id, pcm, candidate_id=None)` 携带单声道、16 kHz、小端 PCM16。可选的候选 ID 绑定在**段末**。上游提供 PCM 与片名的对齐标注，介绍段及缺少对齐证据的音频可省略该 ID。控制器接受预生成的分段，按外部调用逐段、逐样本预算消费。

```python
from cabin.audio.playback import SegmentedPlayback
from cabin.audio.playback_fixture import FixturePcmSink, fixture_segments

sink = FixturePcmSink()
events = []
def observe(kind, **data):
    events.append({"kind": kind, **data})

player = SegmentedPlayback("list-1", fixture_segments(), sink, observe=observe)
player.start()
for budget in (320, 640, 320, 160):
    player.consume(budget)
remaining = player.interrupt()                # 第 4 段，偏移 160
assert player.last_heard_candidate == "film-tide"
assert player.consume(320) == 0               # 暂停时不向接收端交付
player.resume(remaining)
while player.state == "playing":
    player.consume(320)
```

- 每次播报使用唯一的 `playback_id` 和独立接收端，由一个调用方顺序驱动。`consume(max_samples)` 最多交付当前段的一部分。接收端返回**本次实际消费的样本数**，包括可能的短消费或 0。仅被确认的前缀推进游标。接收端须丢弃未确认的后缀，下一次调用会从该处重新交付。
- 接收端的 `start()`、`interrupt()` 和 `resume()` 成功时均须返回 `True`。`interrupt()` 的确认表示接收端已暂停，之前回执之外的 PCM 不会在暂停期间自行消费。控制器在消费回执返回后才能确认打断。接收端异常、未确认停止或返回不合法的样本数会使该次播放进入 `failed`。
- `SegmentedPlayback.interrupt()` 返回 `PlaybackCursor`，含 `playback_id`、`pause_id`、从零开始的 `segment_index` 和 `sample_offset`，以及累计 `consumed_samples`。传给 `resume(cursor)` 的值须与当前暂停匹配。同一播报可以反复暂停，同一暂停只能恢复一次。
- 调度方可在任意消费回合之间调用 `interrupt()`，包括一个介绍段内部。应用处理插话时读取 `last_heard_candidate`。该值只在接收端确认完整消费带候选锚点的分段时更新。任务编排可直接使用这个接口选择打断时机。

## 证据与边界

| 观察事件 | 可核对的信息 |
| --- | --- |
| `playback.start` | 接收端确认启动，累计消费为 0 |
| `playback.pcm_consumed` | 本段已消费一个前缀，`start_sample` 包含、`end_sample` 不包含，偏移按本段计算 |
| `playback.segment_heard` | 接收端确认消费到段末。事件列出本段及锚定候选，游标已经指向下一段 |
| `playback.interrupt_ack` | 接收端确认暂停，给出 `remaining_cursor`、剩余样本数及最后一个确认的候选 |
| `playback.resume` | 接收端确认按上述游标恢复 |
| `playback.complete` | 全部 PCM 已由接收端确认消费 |
| `playback.sink_error` | 接收端未提供有效回执，游标保留最后已知的位置 |

`playback.json` 同时含各段的样本数与 SHA-256、打断前缀和续播后缀的摘要，以及接收端实际收下的完整 PCM（`consumed_pcm.pcm_b64`）。可按 `at_interrupt.samples * 2` 字节切开，再分别核对两个摘要。夹具的询问、回答和“你继续说”作为 `scripted_text` 记录在暂停与恢复之间。

这里的 `heard` 指有标注分段的接收端消费证据。`source=synthetic_marker_pcm`、`physical_playback_measured=false` 标明本次使用内存标记音，未测扬声器播放、真人说话、声学重叠或延迟。现有级联和原生单 WAV 入口记录模型输出块到达，TTS／A2A 产出首块的时间不能替代播放端确认。真实音频设备、服务商流式取消及多轮语音模型接入仍待验证。
