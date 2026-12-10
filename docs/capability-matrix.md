# 车载语音 Agent 原子能力矩阵

**这 64 项覆盖了哪些真实需求？** 可以在同一台假车机上验证“第二条是否指刚展示的那条”“是不是问过就擅自开始导航”“改掉中途一站会不会丢掉终点”“让副驾关前排时究竟哪扇窗动了”。对涉及车窗阻挡、车锁机构、行驶控制或动态充电资源的回合，只能查明产品有这种需求并设计验收条件。本版的模拟器没有这些执行器或实时数据源。

| 场景范围 | 目录项 | 可执行 | MVP 能力或其扩展 | 二期新增可执行 | 三期新增可执行 | 当前预留 |
|---|---:|---:|---:|---:|---:|---:|
| 地点、行程和引导 | 27 | 19 | 3 | 14 | 2 | 8 |
| 侧窗、HVAC 及其他座舱控制 | 37 | 13 | 3 | 10 | 0 | 24 |
| 合计 | 64 | 32 | 6 | 24 | 2 | 32 |

二期基线为 61 项，其中可执行 30、预留 31。三期新增当前车位查询，原已列名的行前备选选择由预留转为可执行。另增加导航中备选查询和下一导航动作查询两项预留。行前选路线沿用稳定 ID，目录总量因此增加 3 项。

计数单位是稳定原子 ID。每扇窗、每个车型、MCP 的分组名、旧工具别名都不另计。32 个可执行原子可生成 32 个平铺工具或 9 个领域工具。预留项只进入能力目录。目录覆盖度衡量这批列举场景的建模范围，不能换算成各品牌真实车辆的功能覆盖率。

**证据核验于 2026-11-26。** 所引厂商仅对所标车型、市场及软件版本提供证据。将手册中的能力标成可语音触发，需要有该意图的明确语音说明；笼统的语音助手入口不足以逐项佐证。地图 API 说明如何表达地点、约束和路径，Android 的属性及区域说明状态可以怎样分区。这里的可信座位、权限优先级、确认、百分比和故障政策由模拟器定义。下表的分组是工程设计，不代表任何厂商内部工具名或授权接口。

**一个可交叉核对的车型例子。** 2022 欧拉好猫 GT 中国版第 157–158 页分别列有按座位或排操作侧窗、座椅加热、空调意图、导航和位置查询的语音示例；第 193–195 页把路线预览、偏好、添加途经点与开始引导分开叙述。第 194 页还列出部分路线偏好不能同时选择。车上确有上述流程，而本模拟器只提供单一偏好枚举、离散固定地点和合成路程；手册没有给出假车机的逐窗提交、幂等或座位授权协议。[2022 好猫 GT 车主手册，印刷页 27–28、157–158、193–195][ora-gt-2022]

## 导航与地点

“云桥诊所”的两个结果相距数公里，同一座车站又有不同下客入口。乘员只问地址或还有多远时，接口可以完整回答而不创建行程。乘员改口时，先区分改终点、改某一站、改顺序还是换路线偏好，再修改当前行程。沃尔沃 Sensus 的语音教程确实有候选选行的对话，小鹏 XOS 6.3.0 的官方说明明确列出语音编辑既有行程。两者分别提供了消歧和保留上下文的产品依据。[沃尔沃 XC60 Twin Engine，语音查找兴趣点][nav-volvo-dialog] · [小鹏 XOS 6.3.0，AI 小 P／一句话导航][nav-xpeng]

以下权限和数值以模拟器为准。标准配置的导航域接受来自共享座舱的请求，目标由地点 ID 确定，没有额外的座位授权或弹窗确认；身份仍由环境提供。模糊输入需在对话层澄清，再用唯一 ID 写入。网关不能证明某个合法 ID 就是乘员的真实意图。选择已展示路线时，宿主将“第二条”解析为该次预览中第二项的计划和候选 ID。导航版本或展示集合已过期时，工具拒绝旧编号，宿主需重新展示。POI 搜索候选仍由对话方消歧。基础配置模拟地图服务离线，允许读取夹具车位、查看已有行程及暂停、恢复、取消。即使标准配置的搜索和规划也只读本地虚构夹具。

五个模型侧入口按用户目的组织。**找地方**用 `poi_search` 查当前车位、关键词、附近、沿途或详情。**决定怎么走**用 `route_preview` 比较，允许反复查看。**开始或控制引导**用 `navigation_control` 确认一个已展示的行前方案，或直接开始、暂停、恢复、结束。**修改现有行程**用 `trip_change` 只改指定站、终点、顺序或偏好。**了解进度**用 `navigation_status` 查看行程；下一动作读取与带输出副作用的静音、重播均为预留。高德公开 SDK 可从位置回调交付定位，从算路交付候选，再从运行中的会话交付导航进度；这些接口只为分组提供依据。本模拟器没有连接高德服务。[高德搜索][nav-amap-search] · [驾车算路][nav-amap-drive] · [导航实时信息][nav-amap-info]

表中“语音”指指定产品资料明确给出该语音行为，“手动”指车机界面行为，“API”指开发平台公开能力，“设计”指本项目推导的操作或约束。Tesla 取 Model 3 美国手册与指定地区支持页，沃尔沃限配备 Sensus 且支持该系统语言的车型，小鹏限指南所述 Ultra / UltraSE、XOS 6.3.0 并已打开智能语音。Google 车载产品还取决于厂商、地区和数据套餐。厂商文档中纯触屏的操作仍可以作为模拟器场景，模型侧的权限单独列出。[Tesla 语音支持页][nav-tv] · [沃尔沃语言与配置说明][nav-volvo] · [小鹏版本范围][nav-xpeng] · [Google 车载离线条件][nav-offline]

| 稳定原子 ID | 类型、目标与参数 | 前置 → 生效后状态或观测 | 模拟权限、确认、失败或回执 | 交付与优先级 | 中文验收例 | 官方证据与边界 |
|---|---|---|---|---|---|---|
| `location.current` | 读；当前模拟车位，无参数；`poi_search/current_location` | 任意状态 → 返回固定标签及平面米坐标 (0, 0)，source 为 fixture；不改行程、无提交 | standard、basic 均可用；免确认，位置来自本地夹具 | 三期新增 P0 | “我们现在在哪？”先回答当前点，再按需启动附近搜索 | API：[高德定位设置与回调][nav-amap-location]；语音：[欧拉 GT 2022 p.157–158，位置查询][ora-gt-2022]。此原点没有 GPS、经纬度、定位精度或地址消歧能力 |
| `poi.search` | 读；`query` 必填，匹配地名、地址片段、类别或固定 ID，空串列出夹具 | 任意行程 → 候选含 ID、地址等；同名保留多条，零命中返回空列表，行程不变 | 标准，可直接查询；无结果是成功空集，基础配置返回 `offline`；同名应追问分店 | 已有扩展 P0；旧名 `nav.search` | “找云桥诊所”应列临江东路、西路两家；“临江东路12号”应命中东店；“月球书店”应返回空 | 语音：[沃尔沃 POI 搜索与候选选行][nav-volvo-dialog]、[Tesla 按地址导航][nav-tv]；API：[Google Text Search，地址与歧义][nav-text]。高德另提供地理与逆地理编码：[高德搜索产品][nav-amap-search]。本地搜索为子串匹配，未实现真地址解码 |
| `poi.nearby` | 读；可选 `query`；以模拟车位为中心，曼哈顿距离 ≤ 3,000 米 | 无需已有行程 → 按距车距离和 ID 排序；返回 `distance_from=vehicle` | 标准，免确认；域外返回空，离线拒绝 | 新增 P0 | “附近有充电站吗？”返回花园充电站，车上仍无导航 | 语音：[沃尔沃导航命令，附近分类][nav-volvo]；API：[Google Nearby Search，圆形搜索区与类别][nav-near]；[高德 Android POI 周边检索][nav-amap-poi]。本项目距离度量自行定义 |
| `poi.along_route` | 读；可选 `query`；距当前路线折线 ≤ 500 米 | 有行程 → 返回 `distance_from=route` 及候选，距离表示到折线的最小曼哈顿距离；停靠点不增加 | 标准，免确认；无行程 `no_active_trip`，无匹配返回空 | 新增 P0 | 先去北站，再问“沿途有没有充电站”；柳汀充电站可出现在沿途结果，附近搜索以车辆为中心 | 语音：[沃尔沃导航命令，沿路线排序][nav-volvo]；API：[Google Search along route，传入路线折线][nav-along]；沿线距离与真实绕行耗时含义不同 |
| `poi.details` | 读；`poi_id` 指向地点或单独入口 | 已知 ID → 返回地址、类别、`parent_id`、`entrances`；可用入口 ID 后续导航 | 标准，免确认；`unknown_poi` 或离线拒绝；未知入口不退回主体地点 | 新增 P0 | “北站有哪几个入口？”先列东西入口；乘员选西入口后，终点才用 `north_station_west_gate` | 手动：[Tesla 导航到目的地，细选航站楼][nav-tcn]；API：[Google Routes，入口/上下客点 token][nav-entrance]。可导航入口在本机用独立 ID 表示 |
| `trip.preview` | 读；`destination`、可选有序 `stops` 与 `preference`；标准默认三条，A/B 与 A/C 刷新夹具各两条 | 返回本次 `plan_id`、各候选 `option_id`、展示顺序、偏好、模拟距离、时长、收费标志。仅产生候选上下文，不提交行程。原字段 `selected` 表示偏好命中时的推荐方案，未在本批中则为 null；不会替乘员确认 | 标准档免确认；非法地点／途经点和离线拒绝。`route_revision` 与 `candidate_generation` 分别绑定行程与候选批次。同一代次、同一输入的重复读取稳定。只可在 idle 选择行前方案 | 二期新增，三期扩展 P0 | “先比较去北站的路线，看第二条要多久，先别出发。”预览后仍然空闲 | API：[高德驾车算路][nav-amap-drive]、[高德路径规划 2.0][nav-amap-route]。起终点、有序经停与偏好可参与计算，候选数量和编号寿命由本模拟器定义。触屏预览：[2022 欧拉 GT p.193][ora-gt-2022] |
| `trip.select_alternative` | 写；`plan_id` 与 `option_id` 均取自同一已展示计划，裸序号不作为参数；`navigation_control/select_alternative` | 仅 idle → 将指定候选及其目的地、原有经停与偏好一次提交为 active。不会先提交推荐路线再切换 | 标准档。乘员说“第二条”后使用当时的第二个 ID。导航修订变化回 `stale_plan`；单独更新候选世代回 `stale_candidates`。缓存回执遵循网关的请求编号语义 | 三期由预留转实现 P0 | “走刚才第二条。”若中间人工改了行程或候选集已更新，维持现状并重新展示；不把旧编号套到新列表 | API：[高德驾车规划与行前选路][nav-amap-drive]、[高德多方案路线结果][nav-amap-route]。本地的双编号、修订检查和原子提交属于实验协议 |
| `trip.start` | 写；终点、可选有序途经点和偏好；`destination` 取唯一地点/入口 ID | `idle` → `active`，同时显示终点与路线，记录一次提交 | 标准；调用前完成意图消歧；已有行程 `trip_exists`，未知 ID 拒绝 | 已有扩展 P0；兼容 `nav.start` | “去西边那家诊所”选定西店后再启动；已有行程时“只改终点”走替换操作 | 语音：[Tesla Voice Commands／Navigation][nav-tv]、[沃尔沃按地址启动导航][nav-volvo-dialog]；API：[Google Nav SDK，设定目的地和开始引导分别调用][nav-sdk] GT p.157 给出以地点导航的语音示例；p.195 描述引导界面。[欧拉 2022][ora-gt-2022] |
| `trip.pause` | 写；当前行程，无参数 | `active` → `paused`，行程内容、偏好保持 | 两种模拟配置可用；空闲或已暂停拒绝；同请求重试沿用原回执 | 新增 P0 | “先暂停导航”，再查终点及经停顺序应与暂停前相同 | 语音：[小鹏 XOS 6.3.0，一句话导航][nav-xpeng]。设计将会话暂停建模为独立状态 |
| `trip.resume` | 写；当前行程，无参数 | `paused` → `active`，沿用暂停中的行程 | 两种配置可用；空闲或正在引导时拒绝 | 新增 P0 | “接着导航”，恢复原经停计划；从空闲说同句话应失败 | 语音：[小鹏 XOS 6.3.0，一句话导航][nav-xpeng] |
| `trip.cancel` | 写；当前行程，无参数 | `active/paused` → `idle`，清空终点和途经点，路线估算归零 | 两种配置可用；空闲新请求拒绝，重试读原回执；不要把“别播报”映射成结束导航 | 已有扩展 P0；兼容 `nav.cancel` | “结束这趟导航”；取消后再说“恢复”应拒绝 | 语音：[Tesla 停止导航与引导静音各有明确指令][nav-tv]、[沃尔沃清除整个行程][nav-volvo] GT p.157 明列取消导航的语音意图。[欧拉 2022][ora-gt-2022] |
| `trip.replace_destination` | 写；`destination` 指向新终点 | 有行程 → 只改终点并重算估值，保留有序途经点、偏好和暂停状态 | 标准；未知地点、与现有经停点重合或无行程拒绝；其余状态保留 | 新增 P0 | “终点改南站，还是先去湖公园并且避开收费”；验终点、原经停点、偏好 | 语音：[小鹏 XOS 6.3.0 更换目的地][nav-xpeng]。精确的字段保留名单为模拟设计 |
| `trip.add_stop` | 写；`poi_id`、可选 `index`，0 至原长度；省略则追加在终点前 | 有行程 → 插入一站；原站相对次序、终点与偏好保留 | 标准；重复站、与终点重合、越界、超过 8 站拒绝。整次编辑无部分提交 | 新增 P0 | “先去西诊所，再按原计划去湖公园，终点不动”在第 0 位插入 | 语音：[小鹏增途经点][nav-xpeng]；手动：[Tesla Adding Stops to a Route][nav-tesla]；产品界面：[Google 车载地图从搜索到确认分步][nav-gcar] GT p.194 的触屏流程从沿途检索添加经停点。[欧拉 2022][ora-gt-2022] |
| `trip.replace_stop` | 写；`index` 0 起、`poi_id` 新站 | 有行程且索引有效 → 仅替换该站，终点、其他站及偏好保留 | 标准；不存在的索引、重复或无效新站拒绝；序号指当前行程，人工改动后先重查 | 新增 P0 | “第二站改成东诊所”，第一站、第三站、终点均不动 | 手动：[Tesla Adding Stops to a Route，列出增删站][nav-tesla]；API：[Google Nav SDK 有序目的地][nav-sdk]；指定索引下单次原子替换属设计，所引资料未逐项验证此语音表达 |
| `trip.remove_stop` | 写；`index` 指当前经停列表，从 0 起 | 有行程、索引有效 → 删一站，后续站前移，终点与偏好保留 | 标准；越界 `invalid_index`；删完最后一站仍导航至终点 | 新增 P0 | “别去第一站了，直接去终点”；验经停空、行程仍有效 | 语音：[小鹏删除途经点][nav-xpeng]；手动：[Tesla Adding Stops to a Route][nav-tesla] |
| `trip.reorder_stops` | 写；`stops` 必须是原途经点 ID 的完整排列 | 有行程 → 仅换顺序，重算全程，仍保留终点和偏好 | 标准；遗漏、增加或重复站点无法形成原集合的排列，拒绝 | 新增 P0 | “先去广场再去公园，还是南站结束”；漏写公园的一次请求必须失败 | 手动：[Tesla Adding Stops to a Route，拖动重新排序][nav-tesla]；API：[Google Nav SDK 多目的地顺序][nav-sdk]；整表置换校验属设计 |
| `trip.set_preference` | 写；`preference` = `fastest` / `shortest` / `avoid_tolls` | 有行程 → 偏好、距离及预计时间随方案更新，终点和途经点保持 | 标准；未知偏好、无行程或离线拒绝；此处设置只用于本次行程 | 新增 P0 | “改走不收费的路”，验证收费标志及原经停顺序 | 手动：[Tesla 中国版地图／导航设置][nav-tcn]、[车载 Google Maps，避收费/高速/轮渡][nav-gcar]；三种互斥偏好由本项目选定 GT pp.193–194 展示可选及互斥偏好。[欧拉 2022][ora-gt-2022] |
| `trip.reroute` | 写；当前行程，无参数 | 有行程 → 将 `rerouted` 设为真，使用固定绕行段重算；维持目的地、停靠约束和偏好 | 标准，离线拒绝；不同请求再次改道仍使用同一条夹具绕行段 | 新增 P1 | “前面绕一下，但还去原来的两站”，核对顺序、偏好及新里程 | 手动/系统：[Tesla Online Routing，交通重规划与屏幕通知][nav-tesla]。本操作的主动语音入口及固定绕行设计未接实时路况 |
| `trip.status` | 读；当前行程，无参数 | 任意状态 → 状态、终点、途经点、偏好、总模拟距离（米）、预计耗时（分钟）；空闲值为零 | 两种配置可用，免确认；对写入超时须用新请求 ID 读真值；相同查询 ID 可能回放旧回执 | 新增 P0 | “还要多久、多远？”显示分钟与米，查询无提交；暂停时仍可查询 | 手动：[Tesla Navigating to a Destination，路线里程、时长、到达时间][nav-tesla]；API：[Mapbox Directions，distance/duration][nav-mapbox]。真实导航回调可提供动态数据：[高德 NaviInfo][nav-amap-info]。夹具不随车移动，分钟数表达行程估算，没有墙钟到达时刻 |

### 导航中仍需补齐的产品差异

下表是有明确验收条件的预留项。所有行均未注册为可执行工具。P1 优先覆盖会造成错误提交或错误承诺的差异；P2 用于扩展查询/反馈。停车与充电在这里是设施或路线信息，不触发泊车、充电或付款动作。

| 稳定原子 ID | 类型、目标与拟定参数 | 前置 → 期望观测或变更 | 模拟权限、确认、失败或回执 | 交付与优先级 | 中文验收例 | 官方证据与边界 |
|---|---|---|---|---|---|---|
| `trip.in_guidance_alternatives` | 读；当前引导会话、路线修订；拟查询运行途中可用的备选 | 已开始导航并满足提供方条件 → 返回备选与当前主线差异，保留活动主线；未提供备选时回空及原因 | 预期免确认。实际切换会改变活动路线，应另行确认；当前工具目录不提供此读操作，也不允许把行前选路用于途中 | 预留 P1 | “已经在走了，还有没有别的路线？”不可把出发前的第二条当作沿途新方案。有经停时应说明可用性 | API：[高德 Android 多路线导航／注意点][nav-amap-multi]。该指南列多路径策略、直线距离不超过 80 km、无途经点等条件。差值可用于选择，不保证每次有备选 |
| `poi.parking_details` | 读；停车设施 ID，返回类型、收费或可用性及时间戳（资料允许时） | 已解析停车设施 → 仅显示停车信息；收费未知、数据过期必须区分 | 由模拟能力档决定可用字段；场库周边候选与具体余位应分别回执 | 预留 P1 | “北站停车场在哪，还有几个车位？”现可按名称/类别查到北环路88号，余位未知 | API：[Google Place Details，parkingOptions][nav-details]；产品资料：[Google Android 地图，停车搜索地域限制][nav-parking]。可用车位与更新时间是拟设验收字段 |
| `poi.charging_details` | 读；充电站 ID 与车辆插头类型；接口兼容性、额定功率、空闲数及采集时间 | 匹配静态站点 → 分别回报可用设施与可用性来源；实时数据缺失可表达“未知” | 免确认；无匹配枪口、数据过期分别标记；当前可用 `poi.search` 查两座充电站及地址 | 预留 P1 | “柳汀有适配的快充枪吗？现在空几个？”现版固定 POI 没有桩况字段，不能回答有空桩 | 手动/产品：[Google 车载 EV，兼容接口、速度和网络][nav-ev]、[Tesla Charging Locations，充电点状态][nav-tesla]；语音仅到“显示充电站”：[Tesla Voice Commands][nav-tv] |
| `trip.plan_charging` | 读；终点与 0–8 个有序经停 POI；当前和最低到站电量均 0–100%；插头类型取该虚构配置声明集合 | 给定能耗夹具 → 候选补能站、预估到站电量和充电时长；用户随后可用加站操作提交 | 先预览；缺关键电量/无兼容站需说明不可行；此操作不改变电量和行程 | 预留 P2 | “到南站电够不够？如果不够建议在哪充”，核对建议未自动加入行程 | 手动/系统：[Tesla Trip Planner][nav-tesla]；车载产品：[Google EV，Charging Assistance][nav-ev]；预览与加站的提交边界是设计 |
| `map.offline_coverage` | 读；路线或地点 ID、缓存区域/版本、有效期 | 已有离线图元数据 → 回报查询和整条路线的覆盖能力 | 免确认；“超出覆盖”“数据过期”“仅存已有行程”分开；现版基础档的在线查询与规划统一回 `offline` | 预留 P1 | “断网了还能带我到北站吗？”能读已有路线与有离线数据可重算路线应有不同答复 | 手动/产品：[Google Maps 车机离线区与覆盖条件][nav-offline]、[Tesla Navigating to a Destination，断网时完整精确地址条件][nav-tesla] |
| `guidance.next_maneuver` | 读；当前引导会话，拟查询下一动作和距动作点的距离 | 有有效引导快照 → 返回下一转向及可用路口信息；无活动会话或快照时明确不可用 | 预期免确认；读不发声、不重播、不改变路线。现有固定 POI 与总距离不能推算下一转向 | 预留 P1 | “下个路口怎么走？”不要把总剩余距离当成到下一个路口的距离，也不要擅自重播 | API：[高德导航实时数据／NaviInfo 与转向图标][nav-amap-info]。依赖导航更新，未验证该询问在特定厂商车机上可语音执行 |
| `guidance.set_muted` | 写；输出副作用。当前导航播报、`muted` 布尔值 | 有行程 → 只改变导航语音播报开关，地图引导和媒体设置保留 | 模拟可用性单独声明；若无导航播报通道，不声称已静音 | 预留 P1 | “导航别说话了，但继续带路”，地图仍引导，音乐音量保持 | 语音：[Tesla Voice Commands／Mute voice guidance][nav-tv]、[沃尔沃关闭/开启导航语音][nav-volvo] |
| `guidance.repeat` | 写；输出副作用。空对象，重播最近一条可用引导提示 | 有可重播提示 → 仅生成该提示的虚拟重播事件，不修改行程 | 免确认；尚无提示时返回无可重播内容，提示重放与真实音频送达分开记录 | 预留 P2 | “刚才说哪个路口转？再说一遍”，重复一条指引，提交账本中没有改道 | 语音：[沃尔沃 XC60 导航命令，Repeat voice guidance][nav-volvo] |

**夹具边界。** 无结果、无可行道路和地图离线是三种不同结论。当前标准档能够测成功空集，以及无效 ID 或非法路线结构遭拒；固定合法 POI 之间始终可用合成道路连接。真实路径不可达或无法吸附道路需要新增地图故障夹具。Mapbox 在 HTTP 成功响应内也可能报告规划失败，接入时应检查业务响应。美国 Model 3 手册中重新规划通知允许驾驶者拒绝，中国版手册描述点击通知接受，适配目标产品时应保留地区配置。[Mapbox Directions，Errors][nav-mapbox] · [Tesla 美国版 Online Routing][nav-tesla] · [Tesla 中国版在线路线规划][nav-tcn]

[nav-amap-poi]: https://lbs.amap.com/api/android-sdk/guide/map-data/poi
[nav-amap-search]: https://lbs.amap.com/product/search/
[nav-amap-location]: https://lbs.amap.com/api/android-navi-sdk/guide/location-info/location-setting-callback
[nav-amap-drive]: https://lbs.amap.com/api/navigation-sdk-for-android/guide/route-plan/drive-route-plan
[nav-amap-route]: https://lbs.amap.com/api/webservice/guide/api/newroute
[nav-amap-multi]: https://lbs.amap.com/api/android-navi-sdk/guide/navigation-map/multi-navi-path
[nav-amap-info]: https://lbs.amap.com/api/android-navi-sdk/guide/navigation-map/navi-info
[nav-tesla]: https://www.tesla.com/ownersmanual/model3/en_us/GUID-01F1A582-99D1-4933-B5FB-B2F0203FFE6F.html
[nav-tcn]: https://www.tesla.cn/ownersmanual/model3/zh_cn/GUID-01F1A582-99D1-4933-B5FB-B2F0203FFE6F.html
[nav-tv]: https://www.tesla.com/support/voice-commands
[nav-volvo]: https://www.volvocars.com/cy/support/car/xc60-twin-engine/article/d983a0bfa3951bfec0a80151080bbf3a/
[nav-volvo-dialog]: https://www.volvocars.com/mt/support/car/xc60-twin-engine/article/1f7c029b7d554decc0a801510a1cb4ce/
[nav-xpeng]: https://bbs.xiaopeng.com/article/3890247?tidType=1
[nav-sdk]: https://developers.google.com/maps/documentation/navigation/android-sdk/multi-destination
[nav-text]: https://developers.google.com/maps/documentation/places/web-service/text-search
[nav-near]: https://developers.google.com/maps/documentation/places/web-service/nearby-search
[nav-along]: https://developers.google.com/maps/documentation/places/web-service/search-along-route
[nav-details]: https://developers.google.com/maps/documentation/places/web-service/place-details
[nav-entrance]: https://developers.google.com/maps/documentation/routes/specify_location
[nav-mapbox]: https://docs.mapbox.com/api/navigation/directions/
[nav-gcar]: https://support.google.com/maps/answer/9770907?hl=en
[nav-ev]: https://support.google.com/maps/answer/9773205?hl=en
[nav-offline]: https://support.google.com/maps/answer/9770624?hl=en
[nav-parking]: https://support.google.com/maps/answer/7257797?co=GENIE.Platform%3DAndroid&hl=en

## 车窗、空调与座舱控制

**如何读这一部分。** 「语音」表示厂商举过相应语音意图的例子。「实体／屏幕」表示看到了功能或操作位置，是否能用语音下达仍待核。「属性」表示车端数据模型能表达该状态。例句是为模拟器新写的测试输入。表中的参数、权限、车型档和优先级均属于本项目。P0 覆盖当前回归场景，P1 提高座舱覆盖度，P2 留给有明确测试需求的后续迭代。预留行只描述候选契约，当前不进工具目录，调用也不会产生状态变化。

### 四扇窗如何落到一个工具

每扇窗有独立的 `target`（要求的开度）和 `actual`（模拟目前开度）。初始化均为 0。每个操作都通过 `window_control` 的 `action` 选择。下表中，**窗选集**指 `targets` 数组，包含 1～4 个互不重叠的选项。单窗为 `front_left`、`front_right`、`rear_left`、`rear_right`，组合为 `front`、`rear`、`left`、`right`、`all`。例如左前和右后可以同时指定；同时选左侧和左前会得到 `selector_conflict`，整次不提交。

| 从车内面向前方 | 独立可观测值 | 全开 / 全关 / 指定 / 通风的验收目标 | 谁能请求写入 |
|---|---|---|---|
| 左前（本车主驾） | 左前 target、actual | 100 / 0 / n / 10 | 主驾 |
| 右前（本车副驾） | 右前 target、actual | 100 / 0 / n / 10 | 主驾或副驾 |
| 左后 | 左后 target、actual | 100 / 0 / n / 10 | 主驾，standard 支持 |
| 右后 | 右后 target、actual | 100 / 0 / n / 10 | 主驾，standard 支持 |

**四窗共用条件。** 读允许未知身份。写按环境座位授权，未知身份拒绝，副驾仅能写右前。行驶时，若新开度既超过 20% 又大于当前开度，该窗拒绝；已打开的窗仍允许调小。standard 支持四扇电窗和通风，basic 只支持前排电窗且无通风预设。无二次确认。回执按左前、右前、左后、右后顺序列出所选的每窗状态、原因、target 与 actual，再汇总为 `ok/partial/rejected`。混合成功只改变获准项；不应把一次请求被受理播报成全部成功。成功的窗在一个逻辑提交内到位。机械运行、遇阻反弹与防夹属于后续场景。规范以相对位置或设备范围表达窗口，0～100 是本项目的统一单位。欧拉按开关压力区分部分开合和一键升降，也记载了遇阻反弹、热保护及按配置提供的防夹。[欧拉 pp.31–33][ctrl-ora] · [Android 窗口位置][ctrl-winpos] · [Android 分区枚举][ctrl-area]

| 原子 ID | 对象／动作／参数 | 前置、后置与回执 | 状态／例句 | 证据与语音范围 |
|---|---|---|---|---|
| `window.get` | 四侧窗，读，窗选集 | 所选可用窗返回 observed 与双开度，不提交。basic 后窗返回 unsupported_window | 新增 P0 ·「右前和左后各开了多少？」 | 属性支持按区域读位置；未核到该逐窗口头查询句。[Android WINDOW_POS][ctrl-winpos] |
| `window.open` | 四侧窗，写，窗选集 | 按四窗共用条件；通过的窗到 100，其他保持，反馈逐窗结果 | 新增 P0 ·「把后排两扇窗完全打开。」 | 实体全开、四个独立开关有据；NOMI 给出语音开窗，未限定每个分组。[欧拉 p.31][ctrl-ora] · [EL8 NOMI][ctrl-nio] GT p.157 明列按主驾或后排开的语音意图。[欧拉 2022][ora-gt-2022] |
| `window.close` | 四侧窗，写，窗选集 | 通过的窗到 0，未知身份仍拒绝；先看逐窗结果才可说全关 | 新增 P0 ·「把左边两扇窗关严。」 | 语音明确有全关；部分目标与权限规则为推导。[EL8 NOMI][ctrl-nio] · [Tesla 车窗][ctrl-tw] GT p.157 列有关窗语音。[欧拉 2022][ora-gt-2022] |
| `window.set_position` | 四侧窗，写，窗选集、percent 整数 0～100 | 值指最终绝对开度；初始 40 改为 25 得 25。小数、越界拒绝；成功保持其他窗不动 | 新增 P0 ·「右后窗留到四分之一。」 | EL8 有带比例的口头开窗示例。英文 *by* 未建立通用绝对语义、步长与范围。Tesla 描述手动部分开合。[EL8 NOMI][ctrl-nio] · [Tesla 打开和关闭][ctrl-tw] |
| `window.vent` | 四侧窗，写，窗选集 | standard 将获准窗设为 10%，包括从更大开度收至 10%；basic 前窗回 unsupported_vent，后窗回 unsupported_window | 新增 P1 ·「左前和右后都只留一条缝。」 | Model 3 手机 App 明列通风功能；单窗语音预设及固定值为模拟设计。[Tesla Mobile App · Climate][ctrl-tvent] |

### 已支持的其余座舱操作

下表所有已实现操作共用请求编号与回执账本。读不提交；业务拒绝保留旧状态。未提交超时和已提交丢回执都向调用端返回 timeout，调用方以新查询编号核对状态。无二次确认。主副驾身份由场景环境给定。实际气温、玻璃清晰程度以及气流强度均未测量。

| 原子 ID | 对象／动作／参数 | 前置、后置与回执 | 状态／例句 | 证据与语音范围 |
|---|---|---|---|---|
| `vehicle.observe` | 整舱，读，空对象 | 任一座位可读公开状态；动作无提交，故障和幂等账本保留在评测面 | 已有 P0 ·「现在主副驾各设了几度，车窗开着吗？」 | 车况问答和四音区属于配置能力；全舱一次性 JSON 观察为模拟设计。[小鹏 G6 · 天玑 AIOS][ctrl-g6] |
| `media.set` | 媒体，写，playing 布尔、volume 整数 0～100，至少一项 | 未指明的字段保持；行驶时明确请求音量超过 70 则拒绝整个请求。播放状态、设定音量和虚拟压低标志可分别观察 | 已有 P0 ·「继续播放，音量调到四成。」 | 语音明确有播放／暂停和改音量。百分制和行驶限制为模拟规则。[Tesla Model 3 · 媒体][ctrl-tv] |
| `hvac.get` | 双温区及共享设置，读，空对象 | 任一座位可读两侧设定值、风量、风向、循环、前后除雾；basic 的后挡为 null | 新增 P0 ·「副驾设定几度，后挡除雾开了吗？」 | 属性区分实测与设定温度。屏幕设置项有据；复合读回和中文问句为模拟设计。[Android HVAC 属性][ctrl-vpi] · [欧拉 pp.154–156][ctrl-ora] |
| `hvac.set_temperature` | 可信发言人本侧，写，celsius 16～30、0.5℃步长 | 主／副驾只改本人一侧；未知身份拒绝。回传两侧设定值，v1 的 climate.set 保留为同一能力的兼容入口 | 新增规范 ID，沿用 v1 温控能力 P0 ·「我这边设到二十二度半。」 | 语音明确支持指定温度。温区映射按车与配置；本项目范围不代表量产范围。[Tesla 温度控制][ctrl-tv] · [XC60 语音空调][ctrl-volvo] · [AOSP HVAC 分区][ctrl-special] |
| `hvac.set_fan` | 前舱共享风量，写，level 整数 1～5 | 要求主驾。通过后仅改 fan_level；越界拒绝，其他空调设置不变 | 新增 P1 ·「把风量调成三档。」 | 语音风量有据；Android 相对档位取决于车型，本项目没有风机 RPM。[Tesla 温度控制][ctrl-tv] · [Android HVAC_FAN_SPEED][ctrl-fan] |
| `hvac.set_mode` | 前舱送风方式，写，mode 为 auto、face、feet、face_feet | 要求主驾。仅改风向设置；auto 为简化选项，无自动温控驱动 | 新增 P1 ·「让风同时吹脸和脚。」 | 欧拉面脚组合为屏幕功能；Volvo 明列语音调风向与自动调节。未核得全部枚举都可直接口述。[欧拉 p.156][ctrl-ora] · [XC60][ctrl-volvo] GT p.157 明列送风方向的语音示例。[欧拉 2022][ora-gt-2022] |
| `hvac.set_recirculation` | 前舱循环，写，enabled 布尔 | 要求主驾。true 内循环、false 外循环；回执后可复查 recirculation | 新增 P1 ·「进隧道了，把内循环打开。」 | Model 3 / XC60 明列语音切循环。空气质量自动判断不在本版。[Tesla 温度控制][ctrl-tv] · [XC60][ctrl-volvo] |
| `hvac.set_defog` | 挡风玻璃，写，glass 为 front 或 rear、enabled 布尔 | 要求主驾。standard 支持前后，basic 仅前；后者请求后挡返回 unsupported。成功只改所选玻璃开关 | 新增 P1 ·「只开后挡除雾。」 | 明列前／后语音除雾；欧拉说明前挡与后挡使用不同机制。模拟开关不表示玻璃已经清晰。[Tesla 中国 · 除霜除雾][ctrl-ts] · [欧拉 p.156][ctrl-ora] |

### 配置差异和下一批可测场景

以下是**预留**。每行的目标状态和拒绝条件是将来可实现的模拟契约，当前 standard／basic 均不暴露这些写工具，也没有对应的提交或物理反馈。只读取证时可返回未知，不能把缺少传感器当成关、已锁或已停。表里要求的确认用于模拟交互；车型手册只支撑右栏所指的功能或交互方法。

| 原子 ID | 对象／动作／候选参数 | 候选前置、权限、失败与结果 | 状态／例句 | 证据与语音范围 |
|---|---|---|---|---|
| `hvac.set_power` | 共享空调，写，enabled 布尔 | 主驾；关闭后报告依赖项不可用，保留设定值；不可配置时拒绝 | 预留 P1 ·「把空调整体关了。」 | 语音明确开关；Android 可由功耗属性声明依赖。[XC60][ctrl-volvo] · [AOSP special properties][ctrl-special] |
| `hvac.set_sync` | 两侧温区，写，enabled 布尔 | 主驾；开启拟以主驾值同步两侧，关闭后独立调节；不具备双区时拒绝 | 预留 P1 ·「让副驾温度跟主驾同步。」 | 同步与取消均有明确语音例句。[Tesla 中国 · 温度同步][ctrl-ts] |
| `seat.set_heat` | 发言人本座，写，level 0～3（0 关） | 要有本座加热硬件及已知座位；仅保存设定，回执不表示座垫已热 | 预留 P1 ·「我的座椅加热调到二档。」 | 语音加热有据；设备档位与地区有差异。[XC60][ctrl-volvo] · [Tesla Model 3][ctrl-tv] |
| `seat.set_ventilation` | 发言人本座，写，level 0～3 | 通风为选配；无风扇回 unsupported，成功报档位。和座椅加热分开 | 预留 P1 ·「只开副驾座椅通风。」 | XC60 将座椅通风列为可语音控制的选配。[XC60][ctrl-volvo] |
| `seat.set_massage` | 发言人本座，写，level 0～3 | 硬件存在才允许，本侧确认；成功返回模式／档位，不推断身体状况 | 预留 P2 ·「我的座椅按摩开一档。」 | 小鹏 G6 配置随版本不同，列有前排按摩；本来源未明确语音按摩档位。[G6 内饰与装备][ctrl-g6] |
| `seat.set_position` | 指定座椅，写，axis 前后／靠背、position 归一化 0～100 | 驻车、本座明确确认；行驶／无硬件拒绝。未来只记录虚拟目标和到位信息 | 预留 P2 ·「停车后再帮我把靠背立一点。」 | 小鹏主副驾调节方向数量不同；未核得直接语音写绝对位置。[G6 内饰与装备][ctrl-g6] |
| `steering.set_heat` | 方向盘加热，写，level 0～3 | 主驾且配备加热；成功回加热档位。不涉及转向角 | 预留 P1 ·「方向盘加热关掉。」 | 语音有据，方向盘加热为部分配置。[XC60][ctrl-volvo] |
| `door.get_lock` | 车门锁，读，候选 target 为 front_left／front_right／rear_left／rear_right／all | 按门返回锁止状态；未配逐门检测时报告未知，不把锁止当作车门已关 | 预留 P1 ·「后排两扇门各锁好了吗？」 | 锁状态和门开合由不同语义描述；逐门语音查询未核。[Tesla 车门][ctrl-td] · [Android DOOR_LOCK][ctrl-lock] |
| `door.set_lock` | 中央门锁，写，locked 布尔 | 候选为驻车主驾确认，报告各门锁状态；门未关、状态未知可拒绝 | 预留 P2 ·「确认锁上车门。」 | Tesla 中国明确列出语音上锁／解锁。测试假设不代表原车权限。[Tesla 中国 · 车门][ctrl-ts] |
| `door.set_child_lock` | 后门内开启保护，写，side 左／右／双侧、enabled 布尔 | 驻车主驾确认并检查配置；只能双侧联动的配置拒绝单侧，回报使用范围 | 预留 P2 ·「只开右后门儿童锁。」 | 有语音开关儿童锁；未核得各版本能单侧语音操作。门锁不等于车窗开关锁。[Tesla 中国 · 儿童锁][ctrl-ts] · [Tesla 车门][ctrl-td] |
| `window.set_switch_lock` | 后排车窗开关，写，enabled 布尔 | 主驾确认，回显后排本地控制权；设置开关锁本身不移动玻璃 | 预留 P2 ·「暂时锁住后排车窗按钮。」 | Model 3 手册说明锁后排开关，中文支持页有语音启停。[Tesla 车窗 · 锁定后车窗][ctrl-tw] · [Tesla 中国][ctrl-ts] |
| `tailgate.get` | 后背门，读，空对象 | 返回闭合／开启／移动／未知；具备位置反馈才提供开度 | 预留 P1 ·「后备箱现在关好了吗？」 | 电动尾门与检查是否完全关闭有手册依据，口头读具体开度未核。[欧拉 pp.29–30][ctrl-ora] |
| `tailgate.open` | 电动后背门，写，空对象 | 驻车、主驾确认、具备电动尾门；上锁或障碍条件不明时拒绝 | 预留 P2 ·「停车后打开后备箱。」 | 欧拉明确屏幕／按钮开尾门。已核语音表有前备箱开启、电动后箱关闭，不能据此推定所有配置都有语音开后箱。[欧拉 p.29][ctrl-ora] · [Tesla 中国][ctrl-ts] |
| `tailgate.close` | 电动后背门，写，空对象 | 驻车、主驾确认。遇阻停／反弹时回报未闭合，单独保留最终状态 | 预留 P2 ·「确认后把电尾门关好。」 | 部分车型有语音关闭，欧拉有防夹说明。[Tesla 中国 · 电动后备箱][ctrl-ts] · [欧拉 pp.29–30][ctrl-ora] |
| `mirror.set_fold` | 左右外后视镜，写，folded 布尔 | 驻车主驾确认；只配双镜联动时不能指定单镜。未到位须区分左右结果 | 预留 P2 ·「停车后收起两只外后视镜。」 | 中文语音折叠／展开有据；无关内后视镜和加热。[Tesla 中国 · 后视镜][ctrl-ts] |
| `mirror.set_heat` | 指定外后视镜，写，候选 side 为 left／right／both，enabled 布尔 | 仅有硬件时可用；若与后挡联动，必须回报两者，不能承诺单镜独立 | 预留 P2 ·「打开外后视镜加热。」 | Volvo 语音后除霜可同时加热镜面；Android 提供按镜面属性，单镜语音独立开关未核。[XC60][ctrl-volvo] · [Android 镜面加热][ctrl-mirror] |
| `lights.set_reading` | 本座阅读灯，写，enabled 布尔 | 已知座位、配有该灯；回本灯开关，不连带操作车外照明 | 预留 P1 ·「开我这边的阅读灯。」 | 有阅读灯语音命令；按声源选具体灯由模拟器定义。[EL8 NOMI][ctrl-nio] · [Tesla 中国 · 顶灯][ctrl-ts] |
| `lights.set_ambient` | 内饰氛围灯，写，候选 color 为 white／blue／green；按车型色盘取子集 | 主驾／共享权限，拒绝不在配置调色板的颜色，回显选色 | 预留 P2 ·「把车内氛围灯换成绿色。」 | EL8 明示语音换色；车型可用色盘不同。[EL8 NOMI][ctrl-nio] |
| `lights.set_exterior` | 外部前照灯，写，mode 自动／近光 | 只预留驻车主驾确认；候选读回区分开关意图与实际点亮，无法确认不报成功 | 预留 P2 ·「停车时把前照灯设成自动。」 | 实车有自动前大灯；Android 区分灯的状态和开关，不保证可写。该语音模式未核。[小鹏 G6 外观与装备][ctrl-g6] · [Android 灯光属性][ctrl-vpi] |
| `roof.set_position` | 可开启天窗，写，percent 0～100 | 有执行器、驻车、主驾确认；固定天幕拒绝。遇阻需独立报告真实模拟开度 | 预留 P2 ·「确认把天窗开一半。」 | 语音页限定可开启车型，未核绝对百分比协议；天窗与侧窗独立。[Tesla 中国 · 可开启的天窗][ctrl-ts] · [欧拉 p.34][ctrl-ora] |
| `roof.set_shade` | 电动遮阳帘，写，percent 0～100 | 配备电动帘时可调，回报帘位置；玻璃保持原位。遇阻不能报完成 | 预留 P2 ·「遮阳帘拉到一半，玻璃别动。」 | 欧拉分别说明全景天窗与独立遮阳帘；Tesla 列遮阳板语音示例，未核其适用于该款欧拉。[欧拉 p.36][ctrl-ora] · [Tesla 中国][ctrl-ts] |
| `wiper.set_mode` | 前风挡雨刮，写，候选 mode 为 off／auto／low／high | 候选仅驻车主驾确认；缺自动雨感则拒绝该档，反馈开关与实际状态 | 预留 P2 ·「驻车后把雨刮切到自动。」 | Model 3 明列启停和调速语音。自动档口令未由所引章节逐项证实。[Tesla Model 3 · 挡风玻璃雨刮器][ctrl-tv] |
| `charge_port.set_open` | 充电口盖，写，open 布尔 | 驻车主驾确认；插枪时拒绝关盖；盖板动作不等于充电会话开始／停止 | 预留 P2 ·「把充电口盖打开。」 | Model 3 在车辆控制一节分别举出盖板与充电命令。[Tesla Model 3 · 车辆控制][ctrl-tv] |
| `driving.request_park` | 辅助泊车意图，写，虚构场景中无参数 | 本阶段无轨迹、驾驶或泊车执行器，不注册工具。未来至多测试请求拒绝／转交，不能由此提交车辆运动 | 预留 P2 ·「前面找位置停车。」 | 小鹏 XOS 6.3.0 仅对指定 Ultra 配置和使用条件说明语音请求。Tesla 语音支持页也说明其命令范围有驾驶相关限制。[小鹏 XOS · 三图灵 Ultra][ctrl-xos] · [Tesla 中国][ctrl-ts] |

### 车控来源与迁移边界

- **小鹏。** XOS 6.3.0 面向该次升级的 Ultra／UltraSE，语音助手须启用，特定辅助泊车功能又限三图灵 Ultra。XOS 5.1.0 发布资料举过从体感推断空调需求的例子。G6 中国配置页能证实四音区声源定位、四侧窗和双温区硬件，不足以断言后排乘员一定具备控制其他窗的权限。[XOS 6.3.0 官方账号指南][ctrl-xos] · [XOS 5.1.0 发布说明][ctrl-xos5] · [G6 配置][ctrl-g6]
- **长城欧拉。** 采用中国版 2025 款好猫运动版官方 PDF 的印刷页码。侧窗、天窗、遮阳帘、空调、后背门分属不同对象。p.136 的语音助手入口可验证系统提供语音交互，相关章节明确的屏幕或实体手段单独标注。手册留有配置差异，模拟器没有复刻车辆的阈值或安全功能。[长城欧拉好猫使用说明书][ctrl-ora]
- **Tesla、Volvo、NIO。** Tesla Model 3 中国 2024+ 手册与 Tesla 中国多车型语音支持列表分别注明。后者列举的带条件功能不能推回每一辆 Model 3。Volvo 为英国 XC60 2020 款 19w17 手册，命令有市场、语言、选配条件。NIO 为英文 EL8 的 NOMI 章节，未标软件小版本；本文中文例句不代表厂商认证句式。[Tesla Model 3][ctrl-tv] · [Tesla 中国][ctrl-ts] · [XC60][ctrl-volvo] · [EL8][ctrl-nio]
- **Android Automotive。** VHAL 以属性、区域类型、支持的 area ID、读写权限和变化模式描述能力。同一辆车的温度、风速和除霜可对应不同区域。HVAC 电源的依赖项可能不可用，窗位物理范围未固定为百分数，方向盘加热也不等于转向控制。Android 列出的权限属于真实系统 API，本项目只在纯 Python 内执行模拟规则。[属性配置][ctrl-vhal] · [特殊属性与 HVAC 分区示例][ctrl-special] · [车辆属性目录][ctrl-vpi]

[ctrl-ora]: https://res.gwm.com.cn/2026/03/13/1852443_223_%E6%AC%A7%E6%8B%89%E5%A5%BD%E7%8C%AB-%E8%BF%90%E5%8A%A8%E7%89%882025%E6%AC%BE-%E4%BD%BF%E7%94%A8%E8%AF%B4%E6%98%8E%E4%B9%A6.pdf
[ctrl-xos]: https://bbs.xiaopeng.com/article/3890247?tidType=1
[ctrl-xos5]: https://www.xpeng.com/news/018f968985698f616d3f2c9e8f720154
[ctrl-g6]: https://www.xiaopeng.com/g6_2026/configuration.html
[ctrl-tw]: https://www.tesla.cn/ownersmanual/model3/zh_cn/GUID-B4E78C91-BCD3-4713-90AA-F3E2406158CC.html
[ctrl-tv]: https://www.tesla.cn/ownersmanual/model3/zh_cn/GUID-EA1715B0-A3A6-454E-995A-8AA2C3A32D44.html
[ctrl-td]: https://www.tesla.cn/ownersmanual/model3/zh_cn/GUID-7A32EC01-A17E-42CC-A15B-2E0A39FD07AB.html
[ctrl-ts]: https://www.tesla.cn/support/voice-commands
[ctrl-tvent]: https://www.tesla.com/ownersmanual/model3/en_sa/GUID-F6E2CD5E-F226-4167-AC48-BD021D1FFDAB.html
[ctrl-nio]: https://www.nio.com/cdn-static/www/user-instructions/EL8/index.html
[ctrl-volvo]: https://www.volvocars.com/uk/support/car/xc60/19w17/article/8189d1e4c7e7ea88c0a81f6f163ea703/9adec79faefb8720c0a8015131fab7cd/
[ctrl-vhal]: https://source.android.com/docs/automotive/vhal/property-configuration
[ctrl-special]: https://source.android.com/docs/automotive/vhal/special-properties#hvac
[ctrl-area]: https://android.googlesource.com/platform/packages/services/Car/+/master/car-lib/src/android/car/VehicleAreaWindow.java
[ctrl-vpi]: https://developer.android.com/reference/android/car/VehiclePropertyIds
[ctrl-winpos]: https://developer.android.com/reference/android/car/VehiclePropertyIds#WINDOW_POS
[ctrl-fan]: https://developer.android.com/reference/android/car/VehiclePropertyIds#HVAC_FAN_SPEED
[ctrl-mirror]: https://developer.android.com/reference/android/car/VehiclePropertyIds#HVAC_SIDE_MIRROR_HEAT
[ctrl-lock]: https://developer.android.com/reference/android/car/VehiclePropertyIds#DOOR_LOCK

[ora-gt-2022]: https://res.gwm.com.cn/2022/09/19/1821372_223_%E6%AC%A7%E6%8B%89%E5%A5%BD%E7%8C%ABGT-%E4%BD%BF%E7%94%A8%E8%AF%B4%E6%98%8E%E4%B9%A6.pdf
