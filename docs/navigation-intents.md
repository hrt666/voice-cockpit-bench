# 按乘员目的组织导航工具

乘员问“沿途有充电站吗”，希望得到候选地点；说“就把刚才那家安排在第二站”，才要求车机改变行程。同一座充电站在这两句话中分别是查询结果和写入目标。工具按乘员希望得到的结果分组，原子操作保留唯一 ID，方便从模型调用一直追溯到模拟车机的状态变更。

## 目的树与模型接口

表中斜杠两边分别为分组 MCP 的工具名和 `action`。平铺 MCP 直接使用第三列的原子 ID。两种视图都传入 `request_id`。读操作返回观察或预览，写操作通过网关记录拒绝、提交与回执。这里的“实现”指本地 Python 模拟器。

| 乘员目的与话术 | 分组工具 / action | 平铺原子 ID | 读写、前置与实际结果 | SDK／产品依据 |
|---|---|---|---|---|
| **一、找地方** · “我们现在在哪？” | `poi_search / current_location` | `location.current` | 读，已实现。返回虚构车位“云桥模拟起点”、平面米坐标及 `source=fixture`，基础离线档也可查。 | SDK 支持接收定位回调；本机坐标由环境提供。[高德定位设置与回调](https://lbs.amap.com/api/android-navi-sdk/guide/location-info/location-setting-callback) |
| “找云桥诊所”“临江东路12号是哪一家？” | `poi_search / search` | `poi.search` | 读，已实现。按名称、地址片段、类别或 ID 查词，显示同名分店的地址和稳定 ID；零命中返回空集。真正的正向／逆向地理编码属于扩展范围。 | SDK 列出关键词检索与带区域的输入提示；结构化地址转换另有接口。[高德 POI 检索](https://lbs.amap.com/api/android-sdk/guide/map-data/poi) · [地理编码](https://lbs.amap.com/api/webservice/guide/api/georegeo) |
| “我附近哪里能充电？” | `poi_search / nearby` | `poi.nearby` | 读，已实现。相对固定车位搜索 3,000 米内的夹具，结果可用于当前无行程的情况。 | SDK 传中心与半径；沃尔沃语音命令支持附近分类查找。[高德周边检索](https://lbs.amap.com/api/android-sdk/guide/map-data/poi) · [XC60 语音查询](https://www.volvocars.com/cy/support/car/xc60-twin-engine/article/d983a0bfa3951bfec0a80151080bbf3a/) |
| “去北站的路上有充电站吗？” | `poi_search / along_route` | `poi.along_route` | 读，已实现。有既有行程才可查；搜索距当前路线折线 500 米内的地点。结果距离指到路线的距离，不能据此承诺绕行只需几分钟。 | SDK 支持根据指定路径段查询沿途地点；充电站是本地夹具。[高德搜索 SDK，V5.1.0](https://developer.amap.com/api/android-sdk/changelog/search) |
| “哪一家？哪个门能到？” | `poi_search / details` | `poi.details` | 读，已实现。用唯一 ID 取地址、父地点和入口 ID；北站东西入口均可独立成为终点。两家诊所同名时应先澄清，再选 ID。 | 高德地点详情有入口坐标字段；沃尔沃语音教程演示在列表中选候选。[地点搜索 2.0](https://lbs.amap.com/api/webservice/guide/api-advanced/newpoisearch) · [沃尔沃候选选择](https://www.volvocars.com/mt/support/car/xc60-twin-engine/article/1f7c029b7d554decc0a801510a1cb4ce/) |
| **二、决定怎么走** · “走最快和不收费各要多久？先看看。” | `route_preview / preview` | `trip.preview` | 读，已实现。按终点、有序途经点和偏好返回本次展示的候选。空闲、导航中、暂停中都可比较；公交、货车、真实路线和实时收费均无夹具。 | SDK 的独立算路可在当前引导继续期间获取预览。[高德独立路径规划](https://lbs.amap.com/api/android-navi-sdk/guide/route-plan/independentcalculateroute) |
| **三、开始或控制引导** · “去北站西入口。” | `navigation_control / start` | `trip.start` | 写，已实现。仅空闲时按明确地点、可选途经点与偏好启动。已有行程时要先判断用户希望修改哪一项。 | SDK 区分算路成功和启动引导；Tesla 官方给出按地点或地址导航的语音例句。[高德驾车算路](https://lbs.amap.com/api/navigation-sdk-for-android/guide/route-plan/drive-route-plan) · [Tesla 语音命令](https://www.tesla.com/support/voice-commands) |
| “走刚才显示的第二条。” | `navigation_control / select_alternative` | `trip.select_alternative` | 写，本阶段实现。仅空闲时可启动本次展示的一个明确候选，入参为 `plan_id` 和 `option_id`；展示序号只用于解释乘员指代。 | Tesla 手册描述从可见的备选路线中选择，高德 SDK 可按独立规划结果启动；候选身份与过期规则由项目定义。[Model 3 备选路线](https://www.tesla.com/ownersmanual/model3/en_us/GUID-01F1A582-99D1-4933-B5FB-B2F0203FFE6F.html) · [高德独立算路](https://lbs.amap.com/api/android-navi-sdk/guide/route-plan/independentcalculateroute) |
| “先暂停。”“继续带路。”“结束导航。” | `navigation_control / pause`、`resume`、`cancel` | `trip.pause`、`trip.resume`、`trip.cancel` | 写，已实现。运行中可暂停，暂停后可恢复；两种状态都可结束，结束后清空行程。暂停保留原线路，恢复沿用已保存的站序。 | 小鹏举出语音暂停和恢复，Tesla 举出结束导航。高德 Java 的暂停／恢复限 SDK 模拟导航，停止适用于两种模式。[小鹏 XOS 6.3.0](https://bbs.xiaopeng.com/article/3890247?tidType=1) · [Tesla 语音命令](https://www.tesla.com/support/voice-commands) · [AMapNavi](https://a.amap.com/lbs/static/unzip/Android_Navi_Doc/com/amap/api/navi/AMapNavi.html) |
| **四、修改现有行程** · “只把终点改到南站。” | `trip_change / replace_destination` | `trip.replace_destination` | 写，已实现。运行或暂停中可用；换终点、重算估值并保留经停顺序及偏好。 | 小鹏明确列出语音换终点并保留其余计划。[小鹏一句话导航](https://bbs.xiaopeng.com/article/3890247?tidType=1) |
| “把公园加到第一站。”“把第二站换成东诊所。” | `trip_change / add_stop`、`replace_stop` | `trip.add_stop`、`trip.replace_stop` | 写，已实现。插入可指定索引，默认在终点前追加；替换必须指定现有站索引和新 POI。仅目标站变化；最多八个互异途经点，不能与终点重复。 | 语音加站见小鹏指南；高德支持有序途经点。索引替换和八站上限是模拟器契约。[小鹏官方指南](https://bbs.xiaopeng.com/article/3890247?tidType=1) · [高德驾车算路](https://lbs.amap.com/api/navigation-sdk-for-android/guide/route-plan/drive-route-plan) |
| “删掉第一站。”“把两站换个顺序。” | `trip_change / remove_stop`、`reorder_stops` | `trip.remove_stop`、`trip.reorder_stops` | 写，已实现。删除按当前索引，重排传原站点的完整排列；遗漏、增加站点或索引越界均拒绝。工具的站点索引从 0 开始。 | 小鹏有语音删除，小鹏来源未逐项验证语音重排；Tesla 屏幕支持拖动调整顺序。[小鹏官方指南](https://bbs.xiaopeng.com/article/3890247?tidType=1) · [Model 3 编辑停靠点](https://www.tesla.com/ownersmanual/model3/en_us/GUID-01F1A582-99D1-4933-B5FB-B2F0203FFE6F.html) |
| “还是避开收费。”“前面绕一下，原来两站都要去。” | `trip_change / set_preference`、`reroute` | `trip.set_preference`、`trip.reroute` | 写，已实现。修改偏好取 `fastest`、`shortest`、`avoid_tolls`，主动改道选用固定绕行段；终点与站序保留。行驶中点击另一条实时备选尚未开放。 | SDK 有算路偏好和重算原因；模拟固定绕行由本项目执行。[高德驾车算路](https://lbs.amap.com/api/navigation-sdk-for-android/guide/route-plan/drive-route-plan) · [重算类型](https://a.amap.com/lbs/static/unzip/Android_Navi_Doc/com/amap/api/navi/enums/ReCalculateRouteType.html) |
| “已经在走了，还有没有替代路线？” | 暂无模型工具 | `trip.in_guidance_alternatives`（预留） | 拟读。需有活动会话且满足提供方条件；列出当前备线与主线的差异，切换当前主线还需要独立写操作。 | 高德实时驾车多备选有距离、策略和途经点条件，产生更新时通过回调提供。[高德多路线导航](https://lbs.amap.com/api/android-navi-sdk/guide/navigation-map/multi-navi-path) |
| **五、了解进度与管理播报** · “还要多久？下一站是哪？” | `navigation_status / status` | `trip.status` | 读，已实现。查看本次行程、站序、模拟米数和预计耗时；未输入移动轨迹，不能观测随行驶递减的剩余里程、路口转向或真实到达时刻。 | 高德从会话回调读取道路及距离终点的时间、距离，模拟器只提供固定路线估值。[高德 NaviInfo](https://lbs.amap.com/api/android-navi-sdk/guide/navigation-map/navi-info) |
| “下个路口往哪里转，还有多远？” | 暂无模型工具 | `guidance.next_maneuver`（预留） | 拟读。需有新鲜引导快照；返回下一动作及到动作点的距离，缺快照时返回不可用。读取不改变路线、不触发重播。 | SDK 导航引导信息可供转向和路口提示使用；此处未核实某车型支持对应口令。[高德实时导航数据](https://lbs.amap.com/api/android-navi-sdk/guide/navigation-map/navi-info) |
| “导航别说话了，地图继续带路。”“刚才哪边转，再说一遍。” | 暂无模型工具 | `guidance.set_muted`、`guidance.repeat`（预留） | 拟写。前者只改变导航播报开关，后者需存在一条可重复的提示。已有虚拟提示音与播报标记来自环境；两项预留操作未注册。 | Tesla 有语音静音导航，沃尔沃另列重复上一条导航提示，均与路线编辑区分。[Tesla 语音命令](https://www.tesla.com/support/voice-commands) · [沃尔沃导航语音命令](https://www.volvocars.com/cy/support/car/xc60-twin-engine/article/d983a0bfa3951bfec0a80151080bbf3a/) |

**配置与共用规则。** 标准档用本地假数据响应地图查询、路线预览与编辑。基础档模拟地图服务离线，可读固定车位和已有行程并执行暂停、恢复、取消。行程的状态写入用同一套幂等账本。收到超时可用新请求编号查状态，重新发送同一业务请求时沿用原编号。地图搜索使用测试环境提供的车位，不读取设备定位；导航没有自报座位参数。两视图的完整参数与覆盖边界见[能力矩阵](capability-matrix.md)和[工具协议](mcp.md)。

## 怎样把“第二条”交给正确的一批候选

`trip.preview` 随结果签出 `plan_id`、`route_revision`、`candidate_generation` 与每个 `alternatives[]` 项的 `route_id`、`option_id`、`ordinal`。展示器保存本次屏幕上“第几条 → 哪个 option_id”的对应关系，同时保存该 `plan_id`。算出的里程、分钟和收费标志供比较；预览不会启动、暂停或覆盖已有导航。只读的 `route_id` 是合成路线内容的指纹，便于比较不同批次的路线是否相同。选择动作只提交 `plan_id` 与 `option_id`；序号、偏好名或 `route_id` 都不能充当提交凭据。

| 可重现的现场 | 预期处理与可验收结果 |
|---|---|
| 空闲，屏幕显示 A、B，乘员说“第二条” | 展示器从该屏找到 B，提交这一批的 `plan_id` 和 B 的 `option_id`。成功后进入导航，提交日志中只出现一次执行。原请求因丢回执重发时，读取已经记录的执行结果。 |
| **优先回归**：本次展示 A/B（B 最短），环境 `route_candidates` 从 `ab` 切至 `ac`（C 避收费）。行程修订相同，B 和 C 在各自展示中均排第二 | 整批候选轮换，旧计划上的 B 返回 `stale_candidates`；不把旧口令自动应用到 C。先重新预览，展示 A/C 及差异，让乘员明确选择，再发送新计划的配对 ID。B、C 对应不同的 `route_id`；共同路线 A 的内容指纹可以相同，A 在新批次也会得到新的 `option_id`。此前选的即便是 A，也要重新展示。 |
| 展示后乘员或环境已改了行程，例如人工改终点 | `route_revision` 已变；旧配对返回 `stale_plan`，新终点保持。以新请求 ID 重查状态与预览，再问乘员要执行哪个动作。 |
| 在运行或暂停的行程上预览 | 可以比较候选。选择启动操作只接受空闲行程；要改终点、改站或重算，应调用相应的 `trip_change`。 |
| 只说“重新算一下”，或一路改口“顺序别动，换条路” | 先区分“想看看新方案”和“现在改道”。前者调用 `preview`，后者才提交 `reroute`。比较原有终点、站序和偏好，确认这次修改只作用于路线。 |

目的地不同的独立预览可以同时有效。例如先预览去北站再预览去南站，若行程未动、候选环境也未刷新，乘员明确要北站时仍可从北站的展示中选。显式刷新候选环境会让此前整批选择失效，这是本项目的保守规则。执行端分别核验行程修订和候选批次。A/B、A/C 是可重放的虚构数据，当中没有高德线路 ID；`plan_id` 也没有跨产品互通含义。

## 高德开放平台能提供哪些依据

**定位、地址与搜索。** 定位给出搜索中心，地理编码把结构化地址变成坐标，逆编码从坐标获得地址；用“北环路”查本机字符串夹具只完成地点匹配。高德 Android 搜索分别提供关键词、周边、ID 详情和输入提示。提示可能只是搜索词，也可能是公交线路，同名对象可结合行政区和地址消歧。地点搜索 2.0 的导航相关字段可带入口坐标，字段的实际可用性取决于地点数据。高德 IP 定位文档限定境内 IPv4 并返回城市范围，用它不能确定车辆所在车位。[高德搜索产品](https://lbs.amap.com/product/search/) · [Android 获取 POI 数据](https://lbs.amap.com/api/android-sdk/guide/map-data/poi) · [地理与逆地理编码](https://lbs.amap.com/api/webservice/guide/api/georegeo) · [地点搜索 2.0](https://lbs.amap.com/api/webservice/guide/api-advanced/newpoisearch) · [IP 定位](https://lbs.amap.com/api/webservice/guide/api/ipconfig)

**附近与沿途。** Android 指南用中心点与半径定义周边搜索，搜索 SDK 3.5.0 起提供道路沿途检索，示例以起终点、算路方式、类别和范围查询，文中举出加油站等类别。V5.1.0 新增按一段路线的经纬度点串查询，建议点数不超过 100，线段太长可能失败。因此“沿着刚选的这条路”需要知道具体路线；中心附近有站，仅能证明它离车近。模拟器的充电站类别和 500 米走廊是自己的规则。[Android 道路沿途检索 POI](https://lbs.amap.com/api/android-sdk/guide/map-data/poi) · [高德搜索 SDK 更新日志，V5.1.0](https://developer.amap.com/api/android-sdk/changelog/search)

**行前算路。** Android 导航 SDK 是面向应用的在线导航产品，分别提供路径规划、导航数据、定位、组件与播报。Android 驾车算路接受起终点、途经点和策略，可通过成功回调取回多方案；从 V5.0.0 起底层规划最多支持 16 个途经点，指南另列 UI 导航组件上限 3 个。独立路径规划文档的接口标注始于 V7.7.0；结果交给调用者，可在已有引导过程中预览，再显式应用。Web 路径规划 2.0 是另一个接口面，距离为米，可选 `show_fields=cost` 中有秒级耗时及以元计的收费。模拟器用逻辑路段、预计分钟和布尔收费标志，无法回答具体收费金额。[Android 导航概述](https://lbs.amap.com/api/android-navi-sdk/summary/) · [驾车算路](https://lbs.amap.com/api/navigation-sdk-for-android/guide/route-plan/drive-route-plan) · [独立路径规划](https://lbs.amap.com/api/android-navi-sdk/guide/route-plan/independentcalculateroute) · [Web 路径规划 2.0](https://lbs.amap.com/api/webservice/guide/api/newroute)

**导航中选备线与重算。** 高德 Android 指南记载，V6.3.0 起实时驾车引导可出现 1～2 条备选。需开启多路线模式、采用多路径策略，起终点直线距离不超过 80 公里，且没有途经点。运行中更新备选会触发回调，应用可用相应路径 ID 切换。Java 参考还区分普通与货车多备选模式，列出 SDK 模拟导航的限制。拥堵即将触发重算的通知只表达准备重算，备选更新、算路完成和引导改道应分别观察。项目的行前选择及固定绕行是可控测试操作。[导航中多路线](https://lbs.amap.com/api/android-navi-sdk/guide/navigation-map/multi-navi-path) · [AMapNavi 方法说明](https://a.amap.com/lbs/static/unzip/Android_Navi_Doc/com/amap/api/navi/AMapNavi.html) · [导航事件回调](https://a.amap.com/lbs/static/unzip/Android_Navi_Doc/com/amap/api/navi/AMapNaviListener.html) · [重算原因枚举](https://a.amap.com/lbs/static/unzip/Android_Navi_Doc/com/amap/api/navi/enums/ReCalculateRouteType.html)

**会话、进度与声音。** 真实导航会话通过 `onNaviInfoUpdate` 提供当前道路及距离终点的剩余时间和距离。Java 参考将 `pauseNavi`、`resumeNavi` 限在 SDK 的模拟导航，`stopNavi` 可处理实时和模拟两类；`readNaviInfo` 发起播报请求。车机是否另行支持语音暂停，需要看具体车型。项目复用本地活动／暂停状态，读到的是夹具的路线估算；真正的导航进度、扬声器送达和声学回录需另行接入。[导航实时数据获取](https://lbs.amap.com/api/android-navi-sdk/guide/navigation-map/navi-info) · [AMapNavi 生命周期与播报](https://a.amap.com/lbs/static/unzip/Android_Navi_Doc/com/amap/api/navi/AMapNavi.html)

**高德官方 MCP 与 OEM 会话。** 官方 2025-03-25 更新列出首批搜索、地址与路径规划等 12 项服务；2025-04-25 加入地图 App 联动。服务说明给“导航到目的地”的工具输出定义为高德导航唤端链接，驾车算路则返回方案数据。要确认车机已经开始带路，或乘员第二个途经点已经改对，仍须目标车机的可观察状态与执行回执。日志后续记录 2025-06-23 推出通用 Streamable HTTP、2026-03-17 下线通用 SSE；本项目的分组名称与本地 stdio 服务由模拟器自行定义。[高德 MCP 服务说明](https://lbs.amap.com/api/mcp-server/summary) · [官方更新日志](https://lbs.amap.com/api/mcp-server/changelog)

## 车型语音证据与停车、充电

- **搜索与编辑。** 沃尔沃 XC60 Twin Engine 的 Sensus 语音资料明确区分附近查找与沿路排列，也描述从候选列表中报序号。小鹏官方 XOS 6.3.0 指南面向 Ultra／UltraSE，要求启用智能语音；其中明确给出语音增删经停、换终点、暂停和恢复。Tesla Model 3 手册则说明可以在屏幕上添加、删除和重排停靠点，语音支持页另列去指定地址、结束导航和静音。由此可以设计在途口令，逐索引替换、版本校验和权限仍按模拟器自己的契约验收。[沃尔沃导航语音命令](https://www.volvocars.com/cy/support/car/xc60-twin-engine/article/d983a0bfa3951bfec0a80151080bbf3a/) · [沃尔沃候选选择](https://www.volvocars.com/mt/support/car/xc60-twin-engine/article/1f7c029b7d554decc0a801510a1cb4ce/) · [小鹏 XOS 6.3.0 官方指南](https://bbs.xiaopeng.com/article/3890247?tidType=1) · [Tesla 路线编辑](https://www.tesla.com/ownersmanual/model3/en_us/GUID-01F1A582-99D1-4933-B5FB-B2F0203FFE6F.html) · [Tesla 语音命令](https://www.tesla.com/support/voice-commands)
- **停车。** “北站停车场在哪”走 `poi_search/search` 或 `details`；虚构夹具能返回北环路88号。“途中顺便停一下”还需明确停车场、插入位置，再走 `trip_change/add_stop`。实时余位、价格、预约、泊入属于不同结果；`poi.parking_details` 尚未暴露。Google Places 的设施字段提供停车信息的参考，无法据此承诺车位有空。[Google Place Details 的 parkingOptions 字段](https://developers.google.com/maps/documentation/places/web-service/place-details)
- **充电。** “附近有桩吗”从车位查得到花园充电站；启动去北站的行程后，“沿途有桩吗”从线路查得到柳汀充电站。选定后可增加虚构经停点。Tesla 有语音显示充电站的例子；车载 Google Maps 文档另述兼容插头、速度及行程补能。站点地址、可用枪、预计补能时长和实际开始充电各需要不同证据。当前 `poi.charging_details`、`trip.plan_charging` 均为预留，没有连接充电设备或计费服务。[Tesla 语音导航](https://www.tesla.com/support/voice-commands) · [Google 车载 EV 导航](https://support.google.com/maps/answer/9773205?hl=en)

资料核对日期为 2026-11-26。上述 SDK、Web API、官方 MCP 和车型手册用于验证场景来源。全部可执行示例在本地假车机内处理，不需请求地图 Key、启用真实定位、连接模型或实车。
