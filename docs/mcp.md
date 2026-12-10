# 本地 MCP 工具接口

从解压后的项目根目录运行以下命令。MCP 客户端会启动并持有这个子进程，每次启动都有独立的模拟车况。直接在终端运行时，进程会等待标准输入；结束输入即可退出。服务端只用 Python 标准库。

```bash
python -m cabin.mcp --view grouped --seat driver --profile standard
```

客户端配置选 **stdio**，命令填本机 Python 可执行文件，参数依次填 `-m`、`cabin.mcp` 及所需启动选项，工作目录选包含 `cabin/` 的项目根目录。如果客户端只接收 `command`、`args`、`env`，可在其进程环境的 `PYTHONPATH` 中填该项目根目录的绝对路径。适配器无需账号、API 密钥或监听端口。

| 启动项 | 选择及作用 |
| --- | --- |
| `--view` | `grouped`（默认）向模型给出按功能分组的工具；`flat` 给出可单独选择的原子操作。每个进程固定一种视图。 |
| `--seat` | `unknown`（默认）、`driver`、`passenger`。测试环境在启动时给出座位。 |
| `--profile` | `standard`（默认）、`basic`。引擎按虚构配置检查每个动作所需能力。 |

## 从工具发现到验证执行

以下五行可直接在服务进程的标准输入中逐行发送。第一个返回值声明协商的协议版本，第二行是通知，没有响应。第四行将右前窗调至 35%，第五行以独立的业务编号查询实际开度。该例对应上面的主驾、标准配置启动命令。

```jsonl
{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","clientInfo":{"name":"bench","version":"1"},"capabilities":{}}}
{"jsonrpc":"2.0","method":"notifications/initialized"}
{"jsonrpc":"2.0","id":2,"method":"tools/list"}
{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"window_control","arguments":{"request_id":"window-1","action":"set_position","targets":["front_right"],"percent":35}}}
{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"window_control","arguments":{"request_id":"check-1","action":"get","targets":["front_right"]}}}
```

在 `flat` 视图中，修改请求使用工具 `window.set_position`，参数为 `{"request_id":"window-1","targets":["front_right"],"percent":35}`。查询使用 `window.get`。两种视图都通过同一注册表把调用交给同一个状态引擎。对比实验应为两组各启动一个相同配置的全新进程。

JSON-RPC 的 `id` 关联一次通信的响应。`arguments.request_id` 关联业务动作，并供模拟器识别重试。回执不确定时，用新的 JSON-RPC 编号和原业务编号重发同一动作；以新的业务编号查询当前状态。进程退出会清空会话级去重记录。命令行的 `demo`、`run` 和 `replay` 适合需要注入故障并保存评测日志的场景。

工具返回同时提供 `structuredContent` 对象和内容相同的 JSON 文本。协议错误（例如未知工具）返回 JSON-RPC `error`。动作参数不合规、权限拒绝、超时和部分目标失败通过工具结果的 `isError` 呈现。批量车窗操作仍应读取 `result.items` 查看每扇窗的状态、原因、实际与目标开度。部分成功后再次操作前，先查哪些目标已经生效。

## 从刚展示的候选启动引导

用户问「从哪里出发」时，分组视图调用 `poi_search` 的 `current_location`，平铺视图调用 `location.current`。返回的坐标以米为单位，相对本地测试地图原点，`source=fixture` 标明其来源。

用户说「走刚才第二条」时，客户端从先前展示给用户的那份预览里取 `ordinal=2` 的候选，再将该条的 `option_id` 与同一回包的 `plan_id` 一起提交。以下示例假设已用官方 SDK 建立本页示范的 stdio 会话，且当前行程为空。本地标准配置的默认候选包含第二条。

```python
preview = await session.call_tool("route_preview", arguments={
    "request_id": "show-1", "action": "preview",
    "destination": "south_station", "stops": ["lake_park"],
})
shown = preview.structuredContent["result"]
for item in shown["alternatives"]:
    print(item["ordinal"], item["preference"], item["distance_m"], item["eta_min"])

# 用户看到上述列表并选了第二条。交互期间保留原回包。
chosen = next(item for item in shown["alternatives"] if item["ordinal"] == 2)
selection = {
    "request_id": "choose-1", "action": "select_alternative",
    "plan_id": shown["plan_id"], "option_id": chosen["option_id"],
}
reply = await session.call_tool("navigation_control", arguments=selection)
print(reply.structuredContent)
```

平铺视图对应 `trip.preview`、`trip.select_alternative`，去掉 `action` 字段，保留其余参数。可用新的业务编号调用 `navigation_status` 的 `status` 或 `trip.status` 读取实际行程。空闲时预览不会启动导航。成功的选择会启动引导，同业务编号重发只取原回执。

| 回执 | 对话处理 |
| --- | --- |
| `stale_candidates` | 候选批次已刷新。重新预览并展示，再让用户从新列表中确认。之前的「第二条」可能已经换了一条路。 |
| `stale_plan` | 行程版本发生变化。先查询实际行程，按最新目的地和途经点决定是否重新预览。 |
| `trip_exists` | 已有活动或暂停的引导。需要改终点、途经点时使用 `trip_change` 对应动作。 |
| `unknown_plan`、`unknown_option`、`invalid_args` | 检查两个编号是否来自该会话同一份预览。选择接口只接收编号对，直接提交列表序号会被拒绝。 |

`route_revision` 表示行程修订，`candidate_generation` 表示候选批次，`ordinal` 从 1 开始。相同行程修订和候选批次下，相同预览的编号可复现。`route_id` 用来跨批次辨认内容相同的路线；刷新后，即使同一路线仍在，提交也要使用新展示的编号对。这些字段是模拟器的会话约定。

## 保存实际 stdio 会话供重放

可信操作员可在启动参数末尾添加 `--log session.jsonl`。客户端正常关闭标准输入后，进程会在退出前将引擎事件一次性原子写入指定文件。相对路径按服务进程工作目录解析；目标文件存在时会被替换，建议每场会话使用单独文件名。强制终止的会话可能没有新日志。标准输出是客户端读取的 JSON-RPC 通道，重定向标准输出只会收到线上的回包，并会干扰客户端通信。

```bash
python -m cabin.mcp --view grouped --seat passenger --profile basic --log session.jsonl
# 首个进程接收客户端输入并正常退出后
python -m cabin replay session.jsonl
```

日志含可信座位、模拟配置和内部事件，供操作员离线复查。对照同一业务编号的 `window.result`、`tool.commit`、`tool.receipt` 可以逐窗核对部分成功，查验重试有没有再次提交。给模型的输入应使用 MCP 公开回执。握手、工具发现及格式错误属于传输层，评测日志记录到达状态引擎的业务输入和派生事件。

## 协议及边界

本服务实现握手型 **MCP 2025-11-25** 的 stdio 工具接口。传输使用 UTF-8，每个消息占一行，标准输出只承载协议消息。握手协商只回报服务实际支持的版本；客户端收到自己不支持的版本时应断开。工具目录一次全部返回，同时支持 `ping`。服务未声明 prompts、resources 或后台任务能力。[stdio 传输](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports) · [初始化与版本协商](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle)

`tools/list` 提供每个工具的名称、说明、输入 JSON Schema 和行为注解。该协议的缺省 Schema 方言为 JSON Schema 2020-12。混合读写工具按可能写入描述。注解供客户端展示和选择工具；实际能否执行由服务端按动作、座位、车况、模拟配置逐项判断。分组清单的 Schema 使用动作判别字段和分支约束。将其转换成仅支持部分 JSON Schema 的模型工具格式时，应保留每个动作的必填参数及字段边界，并用同一组调用重新验证。操作者可在进程启动参数中设座位，工具参数仅接受本动作定义的字段，模型可见结果只包含公开回执。[工具、注解与错误语义](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)

截至 2026-11-26，官方现行规范为 2026-07-28，采用逐请求版本元数据和 `server/discover`。本实现固定在上述握手版本。支持两代协议的 stdio 客户端可以通过旧版握手回退，要求仅使用 2026-07-28 的客户端超出本实现范围。[版本与兼容矩阵](https://modelcontextprotocol.io/specification/2026-07-28/basic/versioning)

## 复现互操作测试

```bash
python -m unittest -v tests.test_mcp
```

标准库测试通过管道启动实际子进程，检查两种视图的初始化、发现、修改、重试和查询，以及错误消息与权限拒绝。如果当前 Python 环境已有官方 `mcp` 1.x，测试还会用 SDK 的 `stdio_client`、`ClientSession.initialize()`、`list_tools()` 和 `call_tool()` 分别连接两种视图。没有 SDK 时只跳过该互操作用例。[官方 Python SDK 1.x 客户端接口](https://py.sdk.modelcontextprotocol.io/v1/client/)

本次交付用官方 Python SDK 1.29.0 完成两种视图的真实子进程互操作；以上测试 6 项通过，无跳过。

导航候选的额外互操作测试可单独运行。

```bash
python -m unittest -v tests.test_mcp_route_plans
```

普通 stdio 用例在分组和平铺视图中各自启动 `python -m cabin.mcp`，读取回包后再构造下一次调用，核验错配编号、失效计划和一次提交。批次刷新用例在测试子进程中复用服务端相同的 `Session` 和 stdio 传输。可信夹具在第一次预览回答后，将「最快、最短」刷新为「最快、避收费」。客户端尝试用旧的第二条后收到拒绝，重新展示并确认新选项后成功启动。这个后台事件只对测试环境开放。官方 SDK 另有用例连入普通入口，验证两个视图返回的编号均可实际提交。

宿主应单独保存实际向乘员展示的列表快照。后台计算的新候选不能更新这份快照，重新展示时才替换。序号解释在宿主完成，MCP 只提交该展示的两个编号。收到过期回执后请用新请求编号获取预览，再向乘员确认。以上交互没有音频输入或播放测量。
