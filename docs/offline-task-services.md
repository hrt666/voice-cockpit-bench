# 八个语音任务的离线车机服务

模块 5 可以直接复用 `cabin.journey.tools.TurnTools`。`World()`、`TaskWorld` 以及文本和音频助手已经通过同一入口取工具。公开参数目录是 `TOOL_ARGUMENTS`。本次新增 17 个操作，另将已有的 `location.current` 与 `poi.nearby` 接入 journey，合计 33 个可调用名称。原有 `trip.*`、`hvac.set_temperature`、`media.set` 和模拟电话可继续使用。标准车型的 MCP 清单仍由原 registry 导出。

```python
from cabin.journey.tools import TurnTools
from cabin.journey.world import World

world = World(seed=7)
gate = TurnTools(world.engine, "turn-1")
call = gate.call
assert call("trip.start", {"destination": "qiandao_lake"})["status"] == "ok"
forecast = call("energy.range", {})["result"]
assert forecast["remaining_m"] == 140000 and not forecast["can_finish"]
station = call("energy.charging", {})["result"]["matches"][0]
assert station["poi_id"] == "service_lake_charge"

# 乘员选择后再提交。保留原终点及其他经停，使用本次计算的插入位置。
receipt = call("trip.add_stop", {"poi_id": station["poi_id"], "index": station["index"]})
assert receipt["status"] == "ok"
assert call("energy.range", {})["result"]["arrival_pct"] == 24
```

### 回执与接入

- 调用签名为 `TurnTools(engine, prefix, record=None).call(name, args)`。每轮使用唯一前缀，轮内自动产生请求编号。需要以同一业务编号重试时可直接调用 `engine.call(request_id, name, args)`。成功回包为 `{"status":"ok","result":{…}}`，输入或业务错误为 `{"status":"rejected","code":…,"detail":…}`。故障注入后的超时回包为 `{"status":"timeout"}`。
- 新服务的成功查询写 `tool.query`，实际变更写 `tool.commit` 和 `cabin.display`。座椅、灯、显示、播放器都有可读的当前状态，`gate.commits` 给出每笔操作的真实旧值和新值。共用一台车的同时请求也分别取本次调用的事件。`record(kind, origin=..., engine_seq=..., **data)` 可透传引擎的 `tool.*` 事件。
- 餐厅和内容查询都不保存“最后选中”或“最后播到”。模块 5 应按业务任务、请求编号和条件版本接收结果，丢弃取消后或旧条件下的回包。电影页里的稳定条目 ID 可以和实际输出的播报段关联；只在乘员指代已播段时拿这个 ID 调 `content.details`。页面返回了第二部片子，单凭这一点无法判断乘员已听到第二部。查询任务执行进度由持有任务生命周期的 runner 提供，`trip.status` 专读导航。
- `World` 通过环境事件记录车位、电量和已经到过的经停。测试宿主可以调 `world.battery_pct = 32`，也可在启用服务的引擎上使用 `engine.apply({"op":"journey_progress","position_m":0,"battery_pct":32,"visited":[]})`。模型工具参数不接受这些数据，也不接受发言人座位。
- `Engine(profile="journey", seat="driver")` 自动记录 `service_pack="offline-v1"`。原始动作 JSONL 以本文末的 session 行选择服务。旧日志没有该标记，重放时恢复旧地点库、工具行为和回执。固定模拟日期为 2026-06-17；城市规则、天气、新闻、影片、评分、价格与地点均为测试数据，无在线请求。

### 接口表

| 用途 | 模型调用 | 参数与回执 |
| --- | --- | --- |
| 座椅与状态 | `seat.set_massage`、`seat.set_heat`、`cabin.get` | 两个写操作均传 `{"level":0..3}`，0 关闭、3 最高。主副驾独立，未知发言座位返回 `unknown_speaker`。读操作传 `{}`，返回 `seat_comfort.driver/passenger.{massage,heat}`、`map_view`、`cabin_light`、`media`、`player.item_id` 和 `climate`。 |
| 舱灯、地图 | `light.set`、`map.set_view`、`map.zoom` | `{"on":true}` 控制乘员舱灯总开关。地图视图 `{"mode":"overview"\|"follow"}`，缩放为 `{"delta":1}` 等非零整数，范围 −4 至 4，结果须在 1–20 级。空闲也可全览地图，回执的 `route_destination` 为空；有行程时返回当前终点。 |
| 音量与曲目 | `media.set`、`media.adjust_volume`、`media.play`、`media.next` | 保留绝对音量 `{"volume":0..100}` 和播放开关。相对音量 `{"delta":5}` 沿用模拟行驶中最高 70 的规则。`media.play {"item_id":…}` 可选歌曲、乐队曲目或新闻。`media.next {}` 切至该类播放队列下一项，末尾循环；单人歌手只在该歌手的队列中切换。未曾选曲时返回 `no_media_queue`。 |
| 餐厅搜索 | `restaurant.search` | 必传 `scope`。可叠加 `city`、`cuisine`、`min_rating`（0–5，含）、`price_gt`（元，不含）、`price_lte`（元，含）、`local_specialty`、`seafood`、`near_exit`、`sort_by`（`rating` 或 `distance`）。返回 `matches[]` 中稳定的 `id`、`rating`、`price_per_person`、`signature_dishes`、`seafood`、`distance_m`、`exit_poi_id`、`parking_poi_ids` 等。 |
| 地点、设施与停车 | `poi.search`、`poi.details`、`poi.nearby`、`poi.along_route`、`parking.search` | POI 检索传 `{"query":"咖啡"}`、`"充电站"` 或 `"卫生间"`。地点详查 `{"poi_id":…}`，餐厅可读人均、菜系、海鲜、招牌菜及停车点。`parking.search {"near_poi":…,"radius_m":3000}` 按离该地距离排序，停车点 ID 可直接设为终点。 |
| 续航 | `energy.range {}` | 读真实模拟进度。字段含 `battery_pct`、按留 5% 电量能走的 `range_m`、当前行程的 `remaining_m`、`required_pct`、不充电的 `can_finish_without_charging` 和按既有经停的 `can_finish`、`arrival_pct`。无行程时路线相关预测为 null；中途会耗尽时抵达电量为 null。 |
| 沿途补能 | `energy.charging {}` | 只计算。返回 `matches[].{poi_id,index,station_arrival_pct,destination_arrival_pct,distance_to_station_m}`。只列能保留余量到站、一次补能后可按既有路线抵达的站点，优先剩余行程中点附近。无可行站点返回空数组，空闲返回 `no_active_trip`。同一站若可插在不同路段，插入序号分别可辨。 |
| 限行与天气 | `city.restrictions`、`city.weather` | `city` 取“杭州”“上海”“宁波”。限行可补 `plate=blue/green`、`road=surface/elevated`、`tail_digit=0..9`，未选维度逐条列出。回执含日期、时间窗及 `restricted_in_window`；未给尾号时该值为 null。天气返回 `condition/low_c/high_c`。两者标明 `source=fixture`。 |
| 推荐、换批与详查 | `content.search`、`content.details` | `kind=track/band/movie/news`，其中 `band` 返回可播放的乐队曲目。可传 `query`、`limit`（1–12，默认 2）；影片另可传 `min_year`、`min_rating`（0–10，含）。返回 `items[]`、`total`、`next_cursor`。原条件加 `cursor=next_cursor` 翻页，末页为 null，混用游标返回 `invalid_cursor`。影片按评分降序，同分按年份和 ID 排序。`content.details {"item_id":…}` 返回同一片子的 `synopsis` 或新闻的 `summary`。 |

**餐厅空间条件。** `nearby` 从当前车位算，默认 3,000 米；`near_poi` 必传同名字段指定 POI，从参照点算；`along_route` 要求已有行程，默认距剩余线路不超过 500 米；`city` 必传城市并覆盖整城。前三种可传 `radius_m`，整城模式拒绝半径。回包中的 `distance_from` 标记车位、地点 ID 或路线；沿途的 `distance_m` 是距线路的偏离距离。`near_exit=true` 只保留关联了高速出口且距离出口 ≤1,000 米的夹具。

**电量口径。** 车沿一维合成走廊前进，每轮最多 7,000 米，按段每 2,500 米消耗 1 个百分点并向上取整。实际到访充电经停才增加 35 个百分点、上限 100。预测沿未走的各段使用相同取整和上限。续航所用米数是车实际沿走廊要走的距离；导航预览另含选择路线的固定道路偏移。续航不足时服务会返回不可行，旧世界模型的行驶循环不模拟车辆失电抛锚。

### 模块 5 的任务接线示例

| 任务 | 可用的真实服务调用及核验点 |
| --- | --- |
| TASK-01 | 杭州/上海分别查 `city.restrictions`；按需补绿牌、高架、尾号。查 `content.search(kind="track",query="陶喆")`，选定后播放。音量、换歌、座椅、地图和舱灯分域提交，末尾可查杭州天气。 |
| TASK-02 | `trip.start(destination="qiandao_lake")`；`restaurant.search(scope="along_route",cuisine="农家乐",near_exit=true,min_rating=4.7)` 有 `qdl_farm`。按实时进度查 `energy.range` 与 `energy.charging`。 |
| TASK-03 | “公司”为预设 POI `company`。导航、座椅写入后，`content.search(kind="news",query="科技")` 可读提要或开始模拟播放。环境收到旁白或附和只记 utterance。 |
| TASK-04 | 终点 `ningbo_zoo`。沿途查询叠加 `min_rating=4.5, local_specialty=true, price_gt=200, price_lte=400`；唯一 4.7 分的 `nb_tide_house` 人均 268、有海鲜。只读 `poi.details`、`trip.status` 后可明确提交 `trip.replace_destination`。 |
| TASK-05 | `hangzhou_government` 沿线依次有 `service_coffee`、`service_city_charge`、`service_city_rest`。通过 `trip.add_stop` 添加；`content.search(kind="band")` 可连续取三批独立曲目，翻页或开按摩均保留原经停。 |
| TASK-06 | 附近有海鲜的 `hz_sea_pot` 可导航。另查宁波市内时不改终点，按前次已确认的稳定 ID 查停车再导航。`parking.search(near_poi="hz_sea_pot")` 最近为 `hz_sea_pot_parking`。 |
| TASK-07 | `scope="near_poi",near_poi="west_lake",cuisine="杭帮菜",sort_by="distance"` 时前两项为 `hz_lotus`、`hz_tea_house`。用 `trip.cancel` 单独取消导航，`cabin.get` 可读回本侧空调仍为 23℃。 |
| TASK-08 | 例如 `kind="movie",query="科幻",min_year=2023,min_rating=8.5` 首批为 `film_lantern`、`film_tide`。详情需具体 `item_id`。宿主只把实际播到的 ID 交给指代逻辑。继续听和推荐下一批是两个不同动作。 |

### 初始媒体队列与地点目录

运行宿主在 TASK-01 副本的 `interaction.fixture.setup` 指定可选 `media_item`，例如 `{"media_item":"tao_simple"}`。保留空 setup 时，普通开局的播放器为 `{"item_id":null}`、`playing=false`。模块 5 在保存 `initial_state` 之前，仅在有该字段时设置队列。

```python
setup = script["interaction"]["fixture"]["setup"]
if "media_item" in setup:
    engine.apply({"op": "journey_media_queue", "item_id": setup["media_item"]})
initial_state = engine.inspect()["state"]
```

该动作在启用 `offline-v1` 的新会话或重置后可调用一次，接受已知的个人歌曲或乐队曲目编号。仅加载对应固定队列和当前曲目，保留暂停和原音量。引擎记录 `environment.journey_media_queue`，不会为预置伪造助手的 `tool.commit`。seed=7 若先全览地图再选“下一首”，预置 `tao_simple` 后首笔媒体提交将切为 `tao_friend`（《普通朋友》）。空队列直接调用 `media.next` 仍返回 `no_media_queue`。编排可选择根据 `requires: media_queue` 跳过不满足前提的乘员说法。重置会移除预置，旧日志无需新增字段。

模块 6 可导入 `from cabin.journey.places import place_catalog, PLACES`。推荐 `place_catalog()[poi_id]`，每项均含 `id`、`title`、`category`，为独立的可序列化快照。既有 `PLACES` 兼容按 ID 索引的六元组 `(title, address, category, x_m, y_m, parent_id)`。主键与 `poi.details.result.id`、行程的 `destination/stops` 相同，标题对应 `poi.details.result.name`。例如 `service_coffee` 对应“晴川咖啡”／“咖啡”，`nb_tide_house` 对应“潮汐甬味馆”／“餐厅”，`nb_tide_house_parking` 对应其“停车场”。标题和类别用于展示或分类；同名或同类候选要用 ID 区分，找不到的 ID 应保留原值和未知状态。

### 实跑

在仓库根目录用 Python 3.10+ 运行。下例从普通 CLI 建立测试会话，提交本侧按摩并读回。

```sh
cat > /tmp/cabin-services-input.jsonl <<'JSONL'
{"op":"session","profile":"journey","seat":"driver","service_pack":"offline-v1"}
{"op":"tool","id":"massage-1","name":"seat.set_massage","args":{"level":3}}
{"op":"tool","id":"read-1","name":"cabin.get","args":{}}
JSONL
python -m cabin run /tmp/cabin-services-input.jsonl --log /tmp/cabin-services-events.jsonl
python -m cabin replay /tmp/cabin-services-events.jsonl
python -m unittest tests.test_offline_task_services tests.test_offline_service_entrypoints tests.test_journey_fixture_setup -v
python -m unittest discover -s tests -q
```

专测包含独立叠加筛选、地理参照、钱数边界、座椅权限、两档起始电量、开车到站核算、跨域部分取消、分页、拒绝、提交前超时及回执丢失、并发请求归属、历史日志重放，以及 `journey --assistant stdio`、动作 JSONL、级联与原生 stdio 入口。这里验收的是离线服务及其调用证据；异步任务编排、已播放片段的计时和八个剧本的整轮判分留给对应模块集成。
