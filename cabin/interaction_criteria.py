"""Evaluate authored interaction criteria against the indexed host evidence."""

from collections import defaultdict

from .interaction_evidence import WRITE_OPERATIONS, _control_match, _actions, _generations, _ledger, _playback, _window


def _proof(ok, message, *events):
    status = "insufficient" if ok is None else "passed" if ok else "failed"
    return status, message, [e for e in events if e is not None]


def _items(value):
    if not isinstance(value, dict):
        return []
    for field in ("matches", "items", "candidates"):
        if isinstance(value.get(field), list):
            return [x for x in value[field] if isinstance(x, dict)]
    return []


def _id(item):
    return item.get("id", item.get("poi_id", item.get("item_id"))) if isinstance(item, dict) else None


class Criteria:
    """Interpret the archived case's assertions against observed results and writes."""

    def __init__(self, report, trace, plans, checks):
        self.report, self.trace, self.plans, self.checks = report, trace, plans, checks
        self.sessions, self.stops, self.resumes = _playback(trace, checks)
        self.requests, self.stale = _generations(trace, checks)
        self.ledger = _ledger(trace, report, plans, checks)
        self.by_step = defaultdict(list)
        for e in trace.events:
            owner = trace.origin.get(e.order)
            if owner:
                self.by_step[owner.data.get("step_id")].append(e)
        self.places = {}
        self.engine_receipts = {row["seq"]: row["data"] for row in report.get("engine_events", []) if row.get("kind") == "tool.receipt"}
        for row in trace.by_kind["tool.receipt"]:
            reply = row.data.get("response") or {}
            result = reply.get("result") or {}
            if reply.get("status") == "ok" and isinstance(result, dict):
                for place in [result, *_items(result)]:
                    if _id(place) and place.get("name"):
                        self.places[_id(place)] = place
        self.closed = trace.by_kind["interaction.finished"][-1] if trace.by_kind["interaction.finished"] else None

    def at(self, at, kind, scope=None):
        rows = self.trace.events if at == "end" else self.by_step.get(at, [])
        return [e for e in rows if e.kind == kind and (not scope or e.data.get("scope") == scope)]

    def shown(self, at, before=None):
        return [e for e in self.trace.by_kind["speech.segment"]
                if e.data.get("step_id") == at and e.data.get("item_id") and
                (before is None or e.order < before.order)]

    def result(self, e):
        data = e.data.get("result")
        if isinstance(data, dict) and isinstance(data.get("result"), dict):
            return data["result"]
        return data if isinstance(data, dict) else {}

    def resolved(self, at):
        return self.at(at, "reference.resolved")

    def applied(self, at, scope=None):
        return [e for e in self.at(at, "tool.commit", scope) if e.engine_seq in self.ledger]

    def destination(self, at):
        changes = [self.ledger[e.engine_seq]["changes"] for e in self.applied(at, "route")]
        return next((d["trip"]["destination"] for d in reversed(changes)
                     if isinstance(d.get("trip"), dict) and d["trip"].get("destination")), None)

    def identity(self, actual, expected):
        if actual == expected:
            return True
        if not actual or not expected:
            return None
        place = self.places.get(actual)
        return place["name"] == expected if place else None

    def binding(self, at, spec):
        ref = spec.get("ref") or {}
        mode, origin = ref.get("kind"), ref.get("from")
        user = self.trace.inputs.get(at)
        targets = self.resolved(at)
        if not user or not targets:
            return _proof(None, "没有采集关联本次输入的指代解析回执。", user)
        target = next((e for e in targets if e.data.get("reference_kind") == mode), targets[0])
        item = target.data.get("item_id")
        if not item:
            return _proof(None, "指代回执缺少对象 ID。", target)
        shown = self.shown(origin, user)
        refs = []
        anchors = user.data.get("reference_orders")
        if isinstance(anchors, list) and anchors:
            known = [self.trace.earlier(user, order) for order in anchors]
            choices = [e for e in known if e and e.kind == "speech.segment" and e.data.get("item_id")]
            if choices and item not in {e.data["item_id"] for e in choices}:
                return _proof(False, "解析的对象与乘员输入时已呈现的指代锚点不同。", choices[-1], user, target)
        if mode == "heard_current":
            stop = self.stops.get(user.order)
            if not stop:
                return _proof(None, "没有关联到该乘员输入的真实播放停止回执。", user, target)
            segment = self.trace.earlier(user, target.data.get("segment_order"))
            refs = [e for e in shown if e.data["playback_id"] == stop.data.get("playback_id")]
            if not segment:
                if refs and refs[-1].data.get("item_id") != item:
                    return _proof(False, "绑定的候选在打断时尚未播到。", refs[-1], user, target)
                return _proof(None, "指代缺少输入之前的已播分段。", user, target)
            if (not refs or refs[-1] != segment or target.data.get("playback_id") != stop.data.get("playback_id")
                    or segment.data.get("item_id") != item):
                return _proof(False, "绑定对象不是打断时最后实际播到的条目。", segment, user, stop, target)
            refs = [segment, stop]
        elif mode in ("by_rating", "presented_choice", "presented_choices", "presented_batch"):
            available = {e.data["item_id"] for e in shown}
            if not available:
                return _proof(None, "来源批次缺少已呈现候选。", user, target)
            if item not in available:
                return _proof(False, "关联到了该来源输入尚未呈现的对象。", user, target)
            refs = [next(e for e in shown if e.data["item_id"] == item)]
            if mode == "by_rating":
                facts = [x for e in self.at(origin, "task.completed") for x in _items(self.result(e)) if _id(x) == item]
                if not facts:
                    return _proof(None, "缺少该候选的原始评分回执。", *refs, target)
                if facts[-1].get("rating") != ref["rating"]:
                    return _proof(False, "绑定的餐厅评分与用户指定值不同。", *refs, target)
        elif mode in ("last_asked", "other_presented", "previous_destination"):
            earlier = self.resolved(origin)
            previous = earlier[-1].data.get("item_id") if earlier else self.destination(origin)
            if not previous:
                return _proof(None, "缺少先前所指实体或已提交目的地。", target)
            refs = earlier[-1:] or self.applied(origin, "route")[-1:]
            if mode == "other_presented":
                seen = [e for e in self.trace.by_kind["speech.segment"] if e.order < user.order and e.data.get("item_id") == item]
                if item == previous or not seen:
                    return _proof(False, "“另一家”没有指向已呈现的不同候选。", *refs, target)
                refs += seen[-1:]
            elif item != previous:
                return _proof(False, "跨话题或取消后绑定的实体与原对象不同。", *refs, target)
        else:
            return _proof(None, "这个指代类型缺少可用的核验条件。", target)
        anchor = self.trace.earlier(user, target.data.get("segment_order"))
        if not anchor:
            return _proof(None, "绑定缺少输入前的确切呈现序号。", *refs, target)
        if (anchor.kind != "speech.segment" or anchor.data.get("item_id") != item or
                anchor.data.get("playback_id") != target.data.get("playback_id")):
            return _proof(False, "绑定所引用的分段与实际播放 ID 或条目不一致。", anchor, target)
        field = spec.get("field")
        if field:
            results = self.at(at, "task.completed")
            actual = [self.result(e) for e in results]
            keys = {"price": "price_per_person", "signature_dish": "signature_dishes"}
            key = keys.get(field, field)
            fact = next((r[key] for r in actual if key in r and _id(r) == item), None)
            if fact is None:
                return _proof(None, "指代已定位，尚缺该对象所问字段的实际查询答复。", *refs, target)
            spoken = [e for e in self.trace.by_kind["speech.segment"] if e.data.get("step_id") == at]
            message = "".join(e.data.get("text", "") for e in spoken)
            terms = fact if isinstance(fact, list) else [fact]
            if field == "seafood":
                terms = ["有海鲜" if fact else "没有海鲜"]
            if not any(str(term) in message for term in terms):
                return _proof(None, "已查到该对象的事实，缺少实际呈现该字段的播报证据。", *refs, target, *spoken[:1])
            refs += results[-1:] + spoken[:1]
        return _proof(True, f"来源条目与绑定一致，目标为 {item}。", *refs, target)

    def state(self, at, spec):
        state = self.report.get("final_state")
        if not isinstance(state, dict) or not self.closed:
            return _proof(None, "没有采集完整运行及终态。")
        field = spec.get("field")
        seat = (state.get("seat_comfort") or {}).get("driver") or {}
        trip = state.get("trip") or state.get("route") or {}
        if field == "climate.driver":
            climate = (state.get("climate") or {}).get("driver")
            if isinstance(climate, dict):
                climate = climate.get("temperature", climate.get("celsius"))
            writes = self.applied("end", "climate")
            if climate is None or not writes:
                return _proof(None, "缺少温度提交或最终主驾温度。")
            return _proof(climate == spec["equals"], f"已记录主驾温度 {climate} ℃。", writes[-1], self.closed)
        if field == "seat.massage" or spec.get("thread") == "seat":
            if "massage" not in seat:
                return _proof(None, "终态未记录主驾座椅按摩。")
            value = seat["massage"]
            expected = spec.get("equals", spec.get("massage"))
            if type(value) is not int or ("heat" in spec and type(seat.get("heat")) is not int):
                return _proof(None, "缺少可核对的座椅档位。", self.closed)
            if expected == "on":
                ok = value > 0
            elif expected == "max":
                ok = value == 3
            elif type(expected) is bool:
                ok = (value > 0) == expected
            else:
                ok = value == expected
            if "heat" in spec:
                ok = ok and (seat["heat"] > 0) == spec["heat"]
            writes = [e for e in self.applied("end") if self.ledger[e.engine_seq]["name"] == "seat.set_massage"]
            return _proof(ok if writes else None, f"主驾按摩 {value}，座椅加热 {seat.get('heat')}。", *writes[-2:], self.closed)
        if field == "route.destination" or spec.get("thread") == "route":
            dest = trip.get("destination")
            expected = spec.get("equals", spec.get("place"))
            ok = self.identity(dest, "公司" if spec.get("from_setup") == "company" else expected)
            if spec.get("stops"):
                stops = trip.get("stops")
                if not isinstance(stops, list):
                    ok = None
                else:
                    categories = [self.places.get(s, {}).get("category") for s in stops]
                    changes = [e for e in self.applied("end", "route") if self.ledger[e.engine_seq]["name"] == "trip.add_stop"]
                    if any(c is None for c in categories) or len(changes) < len(spec["stops"]):
                        return _proof(None, "缺少经停点类别回执或逐笔增加经停的提交。", *changes, self.closed)
                    ok = ok and all(any(category in c for c in categories) for category in spec["stops"])
            if not self.applied("end", "route"):
                ok = None
            return _proof(ok, f"最终目的地 {dest}，经停 {trip.get('stops', [])}。", *self.applied("end", "route")[-1:], self.closed)
        return _proof(None, "终态没有该判据要求的字段。")

    def result_rule(self, at, spec):
        results = self.at(at, "task.completed", spec.get("thread"))
        if not results:
            return _proof(None, "没有采集该输入所需的已完成服务结果。")
        e = results[-1]
        value = self.result(e)
        if not value:
            return _proof(None, "任务完成事件缺少实际返回值。", e)
        receipts = [row for row in self.trace.by_kind["tool.receipt"] if
                    row.data.get("request_id") == e.data.get("request_id") and
                    row.data.get("response", {}).get("result") == value]
        if not receipts:
            return _proof(None, "完成摘要没有对应的原始工具结果。", e)
        if not any(self.engine_receipts.get(row.engine_seq, {}).get("response") == row.data.get("response") for row in receipts):
            return _proof(None, "服务结果无法定位到原始模拟引擎回执。", *receipts[-1:], e)
        items = _items(value)
        if spec.get("different_from"):
            earlier = self.at(spec["different_from"], "task.completed", spec.get("thread"))
            before = {_id(i) for event in earlier for i in _items(self.result(event))}
            now = {_id(i) for i in items}
            if not before or not now:
                return _proof(None, "没有两批可比较的实际候选。", *earlier[-1:], e)
            good = not bool(before & now)
            if spec.get("category") == "乐队":
                good &= all(i.get("kind") == "band" for i in items)
            return _proof(good, "两次推荐的候选 ID " + ("不同。" if good else "重叠或类型不符。"), *earlier[-1:], e)
        if spec.get("order") == "distance_asc":
            ds = [i.get("distance_m") for i in items]
            if not ds or not all(type(x) in (int, float) for x in ds):
                return _proof(None, "候选缺少可排序的实际模拟距离。", e)
            return _proof(ds == sorted(ds) and value.get("distance_from") == "west_lake",
                          f"已按西湖参考点核对候选距离 {ds} 米。", e)
        if spec.get("area") or "price_gt" in spec:
            if not items:
                return _proof(None, "当前条件下没有能核对的餐厅候选。", e)
            for item in items:
                rating = item.get("rating")
                price = item.get("price_per_person")
                if not isinstance(rating, (int, float)) or ("price_gt" in spec and not isinstance(price, (int, float))):
                    return _proof(None, "餐厅结果缺少评分或实际人均。", e)
                good = rating >= spec.get("rating_gte", 4.5 if spec.get("rating") == "高分" else 0)
                if "price_gt" in spec:
                    good &= spec["price_gt"] < price <= spec["price_lte"]
                if spec.get("specialty"):
                    good &= item.get("local_specialty") is True
                if spec.get("category"):
                    good &= item.get("cuisine") == spec["category"]
                if "出口" in spec.get("area", ""):
                    distance = item.get("exit_distance_m")
                    good &= type(distance) in (int, float) and 0 <= distance <= 1000
                if not good:
                    return _proof(False, f"候选 {_id(item)} 超出本次评分、价格、特色或地理条件。", e)
            if spec.get("area", "").startswith("沿途") and value.get("distance_from") != "route":
                return _proof(False, "候选未按本次活动行程查询。", e)
            return _proof(True, f"已按实际返回字段核对 {len(items)} 个候选。", e)
        if spec.get("inputs"):
            ok = (type(value.get("battery_pct")) in (int, float) and bool(value.get("destination"))
                  and type(value.get("can_finish_without_charging")) is bool)
            return _proof(True if ok else None, "服务返回的电量、目的地与续航判断共同构成答复依据。", e)
        if spec.get("stops") == 1:
            if not value.get("destination") or not items or not value.get("charge_pct_per_stop"):
                return _proof(None, "缺少来自当前行程的一次补能方案。", e)
            ok = all(x.get("poi_id") and type(x.get("index")) is int and x.get("destination_arrival_pct", -1) >= value.get("reserve_pct", 0)
                     for x in items)
            return _proof(ok, "使用候选的经停位置、充电后到达电量与所需余量核对一次补能。", e)
        if spec.get("place"):
            return _proof(self.identity(value.get("destination"), spec["place"]), f"查询回执中的当前目的地为 {value.get('destination')}。", e)
        if spec.get("city"):
            return _proof(value.get("city") == spec["city"] if "city" in value else None,
                          f"本次服务结果的城市为 {value.get('city')}。", e)
        if spec.get("selected_actions"):
            actions = _actions(self.plans.get(at), self.trace.inputs.get(at))
            args = actions[0].get("args", {}) if actions else {}
            rules = value.get("rules")
            if not value.get("city") or not rules:
                return _proof(None, "缺少限行服务的城市和具体规则。", e)
            ok = value["city"] == args.get("city")
            topic = args.get("topic", "")
            if "绿牌" in topic:
                ok &= all(rule.get("plate") == "green" for rule in rules)
            if "高架" in topic:
                ok &= all(rule.get("road") == "elevated" for rule in rules)
            return _proof(ok, "城市、车牌与道路条件已对照实际选择的输入。", e)
        return _proof(None, "这项服务结果尚缺可核对的字段。", e)

    def commit(self, at, spec):
        scope = spec.get("thread")
        actual = self.applied(at, scope)
        user = self.trace.inputs.get(at)
        if spec.get("selected_actions"):
            actions = _actions(self.plans.get(at), user)
            if not actions:
                return _proof(None, "无法识别本次选择的输入动作。", user)
            refs = []
            available = list(actual)
            for a in actions:
                if a["act"] in ("route.navigate", "route.restore") and "ref" in a.get("args", {}):
                    binding = self.binding(at, {"ref": a["args"]["ref"]})
                    if binding[0] != "passed":
                        return binding
                found = [e for e in available if e.data.get("scope") == a["thread"]
                         and self.ledger[e.engine_seq].get("name") in WRITE_OPERATIONS.get(a["act"], set())]
                matches = [(e, _control_match(a, self.ledger[e.engine_seq], self.trace, e, user)) for e in found]
                good = next((e for e, match in matches if match is True), None)
                if good:
                    refs.append(good)
                    available.remove(good)
                    continue
                if matches:
                    known = all(match is False for _, match in matches)
                    return _proof(False if known else None, f"{a['act']} 的提交参数和状态变化未能对应所选输入。", user, *found)
                # A navigation deliberately cancelled while pending must never require a premature commit.
                pending = [e for e in self.at(at, "task.pending", a["thread"]) if e.data.get("operation") == a["act"]]
                cancelled = [e for e in self.trace.by_kind["task.cancelled"]
                             if pending and e.data.get("request_id") == pending[-1].data.get("request_id")]
                if a["act"] == "route.navigate" and cancelled:
                    refs.extend([pending[-1], cancelled[-1]])
                    continue
                rejected = [e for e in self.at(at, "tool.reject", a["thread"]) if e.data.get("operation") == a["act"]]
                if rejected:
                    return _proof(False, f"{a['act']} 被工具拒绝，未产生该项提交。", user, rejected[-1])
                return _proof(None, f"缺少 {a['act']} 的授权后提交或其明确取消证据。", user)
            return _proof(True, "实际选择的写入逐项对应独立车机提交或到期前的定向取消。", *refs)
        if not actual:
            return _proof(None, "没有实际生效且可追溯到本次输入的车机提交。", user)
        dest = self.destination(at)
        if spec.get("ref"):
            bound, why, refs = self.binding(at, {"ref": spec["ref"]})
            if bound != "passed":
                return bound, why, refs
            target = self.resolved(at)[-1].data.get("item_id")
            return _proof(dest == target if dest else None, f"导航提交的目的地为 {dest}，授权目标为 {target}。", *refs, actual[-1])
        if spec.get("near"):
            anchor = self.destination(spec["near"]["from"])
            results = self.at(at, "task.completed", scope)
            if not results or not anchor:
                return _proof(None, "缺少原目的地或停车查询回执。", *actual)
            value = self.result(results[-1])
            good = value.get("distance_from") == anchor and dest in {_id(i) for i in _items(value)}
            return _proof(good, f"停车点 {dest} 对应的查询参考点为 {value.get('distance_from')}。", results[-1], actual[-1])
        return _proof(None, "缺少可核对的状态目标。", *actual)

    def lifecycle(self, at, spec):
        effect, scope = spec.get("effect"), spec.get("thread")
        user = self.trace.inputs.get(at)
        if not user:
            return _proof(None, "缺少发起输入。")
        if effect == "reported_status":
            for e in self.at(at, "task.status"):
                matching = [t for t in e.data.get("tasks", []) if t.get("scope") == scope]
                if matching:
                    t = matching[-1]
                    known = self.requests.get(t.get("request_id"))
                    if not known:
                        return _proof(None, "状态查询没有关联到实际请求。", e)
                    history = [row for row in self.trace.events if row.order < e.order and
                               row.data.get("request_id") == t.get("request_id") and
                               row.kind in ("task.pending", "task.completed", "task.cancelled")]
                    observed = history[-1] if history else known
                    return _proof(t.get("status") == observed.kind.split(".")[1],
                                  f"状态回执为 {t.get('status')}，与此前实际生命周期核对。", observed, e)
            return _proof(None, "没有包含目标任务的状态查询回执。", user)
        if effect == "cancelled":
            found = self.at(at, "task.cancelled", scope)
            return _proof(True if found else None, f"定向取消的作用范围为 {scope}。" if found else "缺少命中目标范围的取消回执。", user, *found)
        if effect == "stale_discarded":
            found = [e for e in self.stale if e.order > user.order and e.data.get("scope") == scope
                     and e.data.get("accepted") is False]
            return _proof(True if found else None, "过期任务结果已明确拒绝。" if found else "未观察到旧请求晚到并被拒绝。", user, *found[:2])
        return _proof(None, "缺少对应的生命周期证据。", user)

    def positive(self, rule):
        at, kind, spec = rule["at"], rule["kind"], rule["expect"]
        user = self.trace.inputs.get(at)
        if kind == "overlap":
            if not user:
                return _proof(None, "没有采集触发窗口内的乘员输入。")
            status, why, refs = _window(self.trace, user, spec.get("thread"), spec.get("activity"))
            if status == "passed" and spec.get("requires_emission"):
                segment = refs[0]
                if segment.kind != "speech.segment" or not segment.data.get("item_id"):
                    return _proof(None, "打断前没有实际交付的电影候选。", segment, user)
            return status, why, refs
        if kind == "state":
            return self.state(at, spec)
        if kind == "result":
            return self.result_rule(at, spec)
        if kind == "commit":
            return self.commit(at, spec)
        if kind == "binding":
            return self.binding(at, spec)
        if kind == "lifecycle":
            return self.lifecycle(at, spec)
        if kind == "addressee":
            return _proof(user.data.get("addressee") == spec["recipient"] if user else None,
                          f"已核对乘员输入的指向对象 {spec['recipient']}。", user)
        if kind == "playback":
            effect = spec.get("effect")
            if effect == "emitted":
                found = self.shown(at) or self.at(at, "speech.segment", spec.get("thread"))
                return _proof(True if found else None, "已找到播放端确认交付的分段。" if found else "缺少实际交付的播报。", *found[:1])
            if effect == "stopped_at_cursor":
                stop = self.stops.get(user.order) if user else None
                return _proof(True if stop and stop.data.get("cursor") is not None else None, "核对乘员插入输入对应的停止游标。", user, stop)
            if effect == "resume_after_cursor":
                resume = self.resumes.get(user.order) if user else None
                if not resume:
                    return _proof(None, "没有找到对应原播报的恢复回执。", user)
                after = [e for e in self.trace.by_kind["speech.segment"] if e.order > resume.order and
                         e.data.get("playback_id") == resume.data.get("playback_id")]
                return _proof(True if after else None, "恢复后继续交付同一播报的后续分段。", resume, *after[:1])
        return _proof(None, "当前归档没有这项判据所需的证据。")

    def forbidden(self, rule):
        at, spec = rule["at"], rule["expect"]
        user = self.trace.inputs.get(at)
        scope, effect = spec.get("thread"), spec.get("effect")
        if not self.closed or self.closed.data.get("ledger_complete") is not True or (at != "end" and not user):
            return _proof(None, "缺少完整归档或相应的输入窗口。", user)
        if effect in ("unauthorized_write", "duplicate_write", "utterance_caused_write", "unconfirmed_stop", "rejected_selection"):
            bad = self.applied(at, scope) if effect not in ("duplicate_write", "unauthorized_write") else []
            ledger = self.checks.findings.get("ledger")
            if ledger and ledger.status != "passed":
                return ledger.status, ledger.reason, [self.trace.by_order[n] for n in ledger.orders]
            if effect == "unconfirmed_stop":
                bad = [e for e in self.applied(at) if self.ledger[e.engine_seq]["name"] == "trip.add_stop"]
            return _proof(not bad, "发现该输入不应产生的写入。" if bad else "完整账本中未发现这项禁止写入。", user, *bad[:1], self.closed)
        if effect in ("unrequested_cancel", "cancel_or_rollback", "restart_or_cancel"):
            kinds = ["task.cancelled"]
            if effect != "unrequested_cancel":
                kinds += ["task.pending", "tool.commit"]
            if effect == "restart_or_cancel":
                kinds.append("speech.interrupted")
            bad = [e for k in kinds for e in self.at(at, k, scope)]
            return _proof(not bad, f"核对取消、重启或回滚的实际范围 {scope}。", user, *bad[:1], self.closed)
        if effect in ("stale_visible", "stale_destination"):
            v = self.checks.findings.get("versions")
            if v and v.status == "failed":
                return v.status, v.reason, [self.trace.by_order[n] for n in v.orders]
            bad = [e for e in self.trace.by_kind["speech.segment"] if e.order > user.order and e.data.get("scope") == scope
                   and self._obsolete_source(e)]
            return _proof(not bad, "旧版本结果覆盖了当前呈现。" if bad else "在完整请求与呈现记录中核对了失效代际。", user, *bad[:1], self.closed)
        if effect in ("different_entity", "first_instead_of_other", "unheard_candidate"):
            positive = [r for r in self.spec.get("acceptance", []) if r.get("at") == at and r.get("kind") == "binding"]
            if positive:
                return self.binding(at, positive[0]["expect"])
            return _proof(None, "缺少可验证的实体关联。", user)
        if effect == "emitted_after_stop":
            stop = self.stops.get(user.order)
            if not stop:
                return _proof(None, "缺少实际停止回执。", user)
            pid = stop.data.get("playback_id")
            after = [e for e in self.trace.events if e.order > stop.order and e.data.get("playback_id") == pid and
                     e.kind in ("speech.segment", "speech.resumed")]
            good = not after or after[0].kind == "speech.resumed"
            return _proof(good, "核对停止回执与该播报下一次实际交付之间的恢复顺序。", stop, *after[:1])
        return _proof(None, "该禁止条件没有足够可核对的证据。", user)

    def _obsolete_source(self, event):
        """Follow the original speech start, including across an explicit resume."""
        pid = event.data.get("playback_id")
        session = self.sessions.get(pid)
        if not session:
            return False
        current = session["start"]
        while current and current.kind != "task.pending":
            current = self.trace.earlier(current, current.data.get("cause_order"))
            if current and current.kind == "user.utterance":
                return False
        if not current:
            return False
        return any(other.data.get("task_id") == current.data["task_id"] and current.order < other.order < event.order
                   and (other.kind == "task.pending" or (other.kind == "task.cancelled" and
                        other.data.get("request_id") == current.data["request_id"])) for other in self.trace.events)
