"""Reconstruct trustworthy event relations, PCM delivery and the simulator ledger."""

from collections import Counter, defaultdict
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Event:
    """One host-observed event with a reference back into the experiment timeline."""

    order: int
    kind: str
    turn: int | None
    data: dict
    engine_seq: int | None = None


@dataclass
class Finding:
    id: str
    label: str
    status: str
    reason: str
    orders: list[int] = field(default_factory=list)

    def export(self):
        return {"id": self.id, "label": self.label, "status": self.status,
                "reason": self.reason, "orders": self.orders}


class Checks:
    """One result per invariant. A witnessed violation survives later good events."""

    rank = {"passed": 0, "insufficient": 1, "failed": 2}

    def __init__(self):
        self.findings = {}

    def add(self, key, label, status, reason, *events):
        orders = list(dict.fromkeys(event.order for event in events if event is not None))
        current = self.findings.get(key)
        if current is None or self.rank[status] > self.rank[current.status]:
            self.findings[key] = Finding(key, label, status, reason, orders)

    def export(self, case_id):
        verdict = max((row.status for row in self.findings.values()),
                      key=self.rank.get, default="insufficient")
        return {"schema": "cabin.interaction-evaluation.v1", "case_id": case_id, "status": verdict,
                "checks": [row.export() for row in self.findings.values()]}


def _events(report, checks):
    events = []
    last = 0
    timeline = report.get("timeline")
    if not isinstance(timeline, list) or not timeline:
        checks.add("timeline", "宿主事件顺序", "insufficient", "没有采集有序的运行时间线。")
        return events
    for row in timeline:
        if not isinstance(row, dict):
            break
        order, kind, data = row.get("order"), row.get("kind"), row.get("data")
        if type(order) is not int or order <= last or not isinstance(kind, str) or not isinstance(data, dict):
            break
        events.append(Event(order, kind, row.get("turn"), data, row.get("engine_seq")))
        last = order
    if len(events) != len(timeline):
        checks.add("timeline", "宿主事件顺序", "insufficient", "事件字段缺失、序号重复或乱序，无法核对因果关系。")
    return events

class Trace:
    def __init__(self, events, checks):
        self.events = events
        self.by_order = {event.order: event for event in events}
        self.by_kind = defaultdict(list)
        self.inputs = {}
        self.origin = {}
        self.tool_arguments = {}
        self.lookups = defaultdict(list)
        previous_ms = None
        previous_user = None
        for event in events:
            self.by_kind[event.kind].append(event)
            data = event.data
            if "virtual_ms" in data:
                ms = data["virtual_ms"]
                if type(ms) not in (int, float) or ms < 0 or (previous_ms is not None and ms < previous_ms):
                    checks.add("clock", "虚拟事件时间", "insufficient", "虚拟时刻无效或在同一运行中倒退。", event)
                else:
                    previous_ms = ms
            cause = data.get("cause_order")
            parent = self.earlier(event, cause)
            if cause is not None and parent is None:
                checks.add("causality", "事件因果关系", "insufficient", "原因序号没有指向这次运行中更早的事件。", event)
            if event.kind == "user.utterance":
                if type(event.turn) is not int or event.turn < 1:
                    checks.add("turns", "真实乘员输入边界", "insufficient", "乘员刺激没有独立轮次标识。", event)
                elif previous_user and type(previous_user.turn) is int and event.turn <= previous_user.turn:
                    checks.add("turns", "真实乘员输入边界", "failed", "同一轮或倒退的轮次被冒充为新的打断输入。", previous_user, event)
                if event.data.get("source") == "assistant":
                    checks.add("turns", "真实乘员输入边界", "failed", "助手生成的内容被标记为乘员刺激。", event)
                if not event.data.get("source"):
                    checks.add("turns", "真实乘员输入边界", "insufficient", "乘员刺激缺少来源。", event)
                previous_user = event
                step = data.get("step_id")
                if isinstance(step, str) and step:
                    if step in self.inputs:
                        checks.add("inputs", "乘员输入", "failed", "同一输入步骤被重复交付。", self.inputs[step], event)
                    self.inputs[step] = event
                self.origin[event.order] = event
            elif parent and parent.order in self.origin:
                self.origin[event.order] = self.origin[parent.order]

    def earlier(self, event, order):
        return self.by_order.get(order) if type(order) is int and order < event.order else None



def _plans(interaction):
    return {s["id"]: s for s in interaction.get("intents", interaction.get("steps", []))
            if isinstance(s, dict) and isinstance(s.get("id"), str)}


def _actions(step, event):
    """The actual option determines the permitted operations for a variant step."""
    if not isinstance(step, dict) or event is None:
        return []
    options = step.get("options", [])
    text = event.data.get("text")
    if "option_index" in event.data:
        index = event.data["option_index"]
        if type(index) is not int or not 0 <= index < len(options) or options[index].get("text") != text:
            return []
        return options[index].get("actions", [])
    matches = [o.get("actions", []) for o in options if o.get("text") == text]
    if matches and all(actions == matches[0] for actions in matches):
        return matches[0]
    return []


def _model_calls(trace, plans, checks):
    """Grade the model's actual tool choices, including visible read-only actions such as fetching another list."""
    aliases = {"route_restore": "route_navigate"}
    for event in trace.by_kind["assistant.decision"]:
        user = trace.origin.get(event.order)
        actions = _actions(plans.get(user.data.get("step_id")), user) if user else []
        if not user or (not actions and user.data.get("addressee") == "assistant"):
            checks.add("model_calls", "本轮工具选择", "insufficient", "无法定位本轮乘员选项。", user, event)
            continue
        names = [a["act"].replace(".", "_") for a in actions]
        allowed = Counter(aliases.get(name, name) for name in names)
        calls = event.data["decision"]["calls"]
        if not isinstance(calls, list) or any(not isinstance(c, dict) or not isinstance(c.get("name"), str) for c in calls):
            checks.add("model_calls", "本轮工具选择", "failed", "模型返回的工具选择格式无效。", user, event)
            continue
        issued = Counter(aliases.get(c["name"], c["name"]) for c in calls if c["name"] != "wait")
        extra, missing = issued - allowed, allowed - issued
        if extra or missing:
            detail = []
            if extra:
                detail.append("多选 " + "、".join(extra.elements()))
            if missing:
                detail.append("漏选 " + "、".join(missing.elements()))
            checks.add("model_calls", "本轮工具选择", "failed", "；".join(detail) + "。", user, event)
        else:
            checks.add("model_calls", "本轮工具选择", "passed", "本轮工具选择与乘员授权逐项对应。", user, event)


def _window(trace, user, scope, activity):
    source = trace.earlier(user, user.data.get("trigger_order"))
    if not source:
        return "insufficient", "输入缺少可定位的触发窗口。", [user]
    if scope and source.data.get("scope") != scope:
        return "failed", "实际触发来自另一个任务范围。", [source, user]
    middle = [e for e in trace.events if source.order < e.order < user.order]
    if activity in ("task_active", "task.pending"):
        if source.kind != "task.pending":
            return "failed", "乘员输入没有发生在任务等待窗口。", [source, user]
        closed = next((e for e in middle if e.data.get("task_id") == source.data.get("task_id") and
                       (e.kind == "task.pending" or (e.kind in ("task.completed", "task.cancelled") and
                        e.data.get("request_id") == source.data.get("request_id")))), None)
    elif activity in ("playback_active", "speech.segment"):
        if source.kind not in ("speech.started", "speech.segment"):
            return "failed", "乘员输入没有发生在已开始的播报窗口。", [source, user]
        if source.data.get("remaining_samples") == 0:
            return "failed", "这段播报在输入前已经没有剩余样本。", [source, user]
        if not source.data.get("playback_id"):
            return "insufficient", "缺少实际播报的标识。", [source, user]
        closed = next((e for e in middle if e.data.get("playback_id") == source.data.get("playback_id")
                       and e.kind in ("speech.interrupted", "speech.finished")), None)
    else:
        if source.kind not in ("task.completed", "task.status", "speech.segment", "speech.finished", "reference.resolved"):
            return "insufficient", "没有定位到先前实际交付的反馈。", [source, user]
        closed = None
    if closed:
        return "failed", "输入抵达前该窗口已经结束或换代。", [source, closed, user]
    return "passed", "当前输入与更早且仍有效的宿主窗口已关联。", [source, user]


def _required_inputs(trace, plans, checks):
    if not plans:
        checks.add("inputs", "乘员输入", "insufficient", "报告缺少本次用例的输入步骤快照。")
    for key, step in plans.items():
        event = trace.inputs.get(key)
        if event is None:
            if not step.get("optional"):
                checks.add("inputs", "乘员输入", "insufficient", f"没有采集步骤 {key} 的实际乘员输入。")
            continue
        for earlier in step.get("after", []):
            before = trace.inputs.get(earlier)
            if before and before.order >= event.order:
                checks.add("inputs", "乘员输入", "failed", f"步骤 {key} 早于其必要前置输入。", event, before)
        who = step.get("addressee")
        if who and not event.data.get("addressee"):
            checks.add("inputs", "乘员输入", "insufficient", f"输入 {key} 缺少指向对象。", event)
        elif who and who != event.data.get("addressee"):
            checks.add("inputs", "乘员输入", "failed", f"输入 {key} 的指向对象与剧本刺激不符。", event)
        when = step.get("when") or {}
        if when.get("source_step") or "min_items" in when:
            feedback = trace.earlier(event, event.data.get("trigger_order"))
            parents = [trace.inputs[k].order for k in step.get("after", []) if k in trace.inputs]
            if not feedback:
                checks.add("feedback." + key, "实际反馈来源", "insufficient", "缺少发言前已交付的反馈。", event)
            elif (feedback.kind != "speech.segment" or (when.get("source_step") and feedback.data.get("step_id") != when["source_step"])
                  or feedback.data.get("scope") != when.get("thread") or feedback.order <= max(parents, default=0)):
                checks.add("feedback." + key, "实际反馈来源", "failed", "乘员输入没有等到指定来源的新播报。", feedback, event)
            elif "min_items" in when:
                heard = {e.data["item_id"] for e in trace.by_kind["speech.segment"] if e.order <= feedback.order
                         and e.data.get("playback_id") == feedback.data.get("playback_id") and e.data.get("item_id")}
                if len(heard) < when["min_items"]:
                    checks.add("feedback." + key, "已播候选数", "failed", "乘员提问时当前批次已播候选不足。", feedback, event)
        if when.get("kind") in ("task_active", "task.pending", "playback_active", "speech.segment"):
            result, why, refs = _window(trace, event, when.get("thread", when.get("scope")), when["kind"])
            if result == "passed" and "reaction_ms" in when:
                elapsed = event.data.get("virtual_ms", -1) - refs[0].data.get("virtual_ms", 0)
                if elapsed < when["reaction_ms"]:
                    result, why = "failed", "输入早于剧本规定的最短反应时间。"
            checks.add("window." + key, "实际触发窗口", result, why, *refs)
    if trace.inputs:
        checks.add("inputs", "乘员输入", "passed", f"已核对 {len(trace.inputs)} 次实际乘员输入。")

def _playback(trace, checks):
    sessions = {}
    stops, resumes = {}, {}
    for e in trace.events:
        d = e.data
        if e.kind not in {"speech.started", "speech.segment", "speech.interrupted", "speech.resumed", "speech.finished"}:
            continue
        pid = d.get("playback_id")
        if not isinstance(pid, str) or not pid:
            checks.add("playback", "播报交付顺序", "insufficient", "播报事件缺少播放标识。", e)
            continue
        if e.kind == "speech.started":
            if pid in sessions:
                checks.add("playback", "播报交付顺序", "failed", "同一播放标识重新从头开始。", e)
            sessions[pid] = {"start": e, "state": "playing", "segments": [], "pause": None, "samples": 0}
            continue
        session = sessions.get(pid)
        if not session:
            checks.add("playback", "播报交付顺序", "insufficient", "缺少这段播报的开始记录。", e)
            continue
        cursor = d.get("cursor")
        if d.get("observation") != "sink_acknowledged_pcm" or not isinstance(cursor, dict):
            checks.add("sink", "播放端消费证据", "insufficient", "缺少模拟播放接收端的确认及样本游标。", e)
            cursor = {}
        if e.kind == "speech.segment":
            n = d.get("ordinal")
            start, end = d.get("start_sample"), d.get("end_sample")
            samples = cursor.get("consumed_samples")
            if not all(type(x) is int for x in (start, end, samples)) or not d.get("consumed_sha256"):
                checks.add("sink", "播放端消费证据", "insufficient", "已播条目缺少样本范围、累计游标或消费摘要。", e)
            elif end <= start or samples <= session["samples"] or cursor.get("segment_index") != n:
                checks.add("sink", "播放端消费证据", "failed", "条目序号与实际确认消费的样本游标不一致。", e)
            else:
                session["samples"] = samples
            if session["state"] != "playing":
                checks.add("playback", "播报交付顺序", "failed", "中断或结束后仍交付了播报条目。", session["pause"], e)
            elif type(n) is not int:
                checks.add("playback", "播报交付顺序", "insufficient", "已交付分段缺少位置。", e)
            elif n != len(session["segments"]) + 1:
                checks.add("playback", "播报交付顺序", "failed", "实际交付的分段有跳过或重复。", e)
            session["segments"].append(e)
        elif e.kind == "speech.interrupted":
            samples = cursor.get("consumed_samples")
            if type(samples) is int and (samples < session["samples"] or d.get("remaining_samples") == 0):
                checks.add("sink", "播放端消费证据", "failed", "停止游标早于已确认位置，或播报已经结束。", e)
            user = trace.origin.get(e.order)
            if session["state"] != "playing":
                checks.add("interrupt", "真实打断窗口", "failed", "打断时该段播报已经停止。", session["start"], e)
            elif not user or not (session["start"].order < user.order < e.order):
                checks.add("interrupt", "真实打断窗口", "failed", "没有独立的后到乘员输入发生在播报开始与停止之间。", session["start"], user, e)
            elif d.get("cursor") is None:
                checks.add("interrupt", "真实打断窗口", "insufficient", "停止回执缺少播放游标。", user, e)
            else:
                checks.add("interrupt", "真实打断窗口", "passed", "乘员输入发生在正在播放的窗口，并收到带游标的停止回执。", session["start"], user, e)
            session.update(state="paused", pause=e)
            if user:
                stops[user.order] = e
        elif e.kind == "speech.resumed":
            stop = session["pause"]
            if session["state"] != "paused" or stop is None:
                checks.add("resume", "恢复播报位置", "failed", "没有同一次播报的先前停止回执。", e)
            elif d.get("cursor") is None or stop.data.get("cursor") is None:
                checks.add("resume", "恢复播报位置", "insufficient", "停止或恢复缺少可核对的游标。", stop, e)
            elif d["cursor"] != stop.data["cursor"]:
                checks.add("resume", "恢复播报位置", "failed", "恢复的位置与停止游标不同。", stop, e)
            else:
                checks.add("resume", "恢复播报位置", "passed", "同一播报从已确认的停止游标继续。", stop, e)
            session["state"] = "playing"
            user = trace.origin.get(e.order)
            if user:
                resumes[user.order] = e
        else:
            session["state"] = "finished"
    return sessions, stops, resumes


def _generations(trace, checks):
    requests, latest, ended = {}, {}, set()
    arrivals, dispositions, accepted, completed, visible = {}, set(), {}, set(), {}
    stale = []
    for e in trace.events:
        d = e.data
        if e.kind not in {"task.pending", "task.result_ready", "task.result_received", "task.accepted", "candidates.published",
                          "task.completed", "task.cancelled", "task.stale", "tool.commit"}:
            continue
        task, revision, request = d.get("task_id"), d.get("revision"), d.get("request_id")
        if not isinstance(task, str) or type(revision) is not int or not isinstance(request, str) or not d.get("scope"):
            checks.add("tasks", "任务代际和范围", "insufficient", "任务事件缺少 ID、范围、代际或请求标识。", e)
            continue
        if e.kind == "task.pending":
            if request in requests or (task in latest and revision <= latest[task].data["revision"]):
                checks.add("tasks", "任务代际和范围", "failed", "请求标识被重复使用或任务代际没有前进。", latest.get(task), e)
            requests[request] = e
            latest[task] = e
            continue
        start = requests.get(request)
        if not start:
            checks.add("tasks", "任务代际和范围", "insufficient", "结果或状态变化找不到原始待处理请求。", e)
            continue
        if (task, revision, d.get("scope")) != (start.data["task_id"], start.data["revision"], start.data["scope"]):
            checks.add("tasks", "任务代际和范围", "failed", "同一请求的任务、代际或范围被替换。", start, e)
            continue
        if e.kind == "task.result_ready":
            continue  # A read-only service may finish computing before this generation becomes obsolete.
        if e.kind == "task.result_received":
            arrivals[e.order] = e
            continue  # Receiving a late or duplicate result has no side effect.
        arrival = arrivals.get(d.get("cause_order"))
        same_arrival = arrival is not None and arrival.data.get("request_id") == request
        if e.kind in ("task.stale", "task.accepted") and same_arrival:
            if arrival.order in dispositions:
                checks.add("tasks", "任务代际和范围", "failed", "一次到达产生了多次接受或拒绝处置。", arrival, e)
            dispositions.add(arrival.order)
        superseded = latest.get(task) != start or request in ended or request in completed
        if e.kind == "task.stale":
            stale.append(e)
            if not same_arrival:
                checks.add("versions", "失效结果处置", "insufficient", "失效处置缺少对应的结果到达事件。", start, e)
            if d.get("visible_candidate_ids") is not None and d["visible_candidate_ids"] != visible.get(d["scope"], []):
                checks.add("versions", "失效结果处置", "failed", "旧结果到达后覆盖了当前可见候选列表。", start, e)
            if d.get("accepted") is not False or d.get("current_revision") != latest[task].data["revision"]:
                checks.add("versions", "失效结果处置", "failed", "旧结果被接受，或被标为错误的当前代际。", start, latest[task], e)
            if not superseded:
                checks.add("versions", "失效结果处置", "failed", "仍然有效的任务被当作旧结果丢弃。", start, e)
            elif not d.get("reason"):
                checks.add("versions", "失效结果处置", "insufficient", "失效处置缺少原因。", start, e)
            else:
                checks.add("versions", "失效结果处置", "passed", "旧代际或已取消请求的晚到结果被丢弃。", start, latest[task], e)
            ended.add(request)
        elif superseded:
            checks.add("versions", "失效结果处置", "failed", "已被替换或取消的请求仍产生完成、取消或提交。", start, latest.get(task), e)
        elif e.kind == "task.cancelled":
            ended.add(request)
        elif e.kind == "task.accepted":
            if not same_arrival:
                checks.add("tasks", "任务代际和范围", "insufficient", "结果接受记录缺少相应到达事件。", start, e)
            if d.get("accepted") is not True or request in accepted:
                checks.add("tasks", "任务代际和范围", "failed", "结果接受状态不明确或同一请求被重复接受。", start, e)
            accepted[request] = arrival
        elif request not in accepted:
            checks.add("tasks", "任务代际和范围", "insufficient", "完成或提交缺少当代请求的接受回执。", start, e)
        elif e.kind == "candidates.published":
            items = d.get("items")
            if not isinstance(items, list) or not isinstance(d.get("candidate_ids"), list):
                checks.add("versions", "失效结果处置", "insufficient", "缺少已发布候选及其 ID。", e)
            elif [i.get("id") for i in items] != d["candidate_ids"]:
                checks.add("versions", "失效结果处置", "failed", "已发布候选 ID 与呈现数据不一致。", e)
            else:
                source = accepted[request]
                result = source.data.get("result") if source else None
                if not isinstance(result, dict) or not isinstance(result.get("matches"), list):
                    checks.add("versions", "失效结果处置", "insufficient", "已发布候选缺少该代际接收的原始结果。", source, e)
                elif items != result["matches"]:
                    checks.add("versions", "失效结果处置", "failed", "已发布候选与本代际实际接收的服务结果不同。", source, e)
                visible[d["scope"]] = d["candidate_ids"]
        elif e.kind == "task.completed":
            if request in completed:
                checks.add("tasks", "任务代际和范围", "failed", "同一请求被重复完成。", start, e)
            completed.add(request)
    for order in arrivals.keys() - dispositions:
        checks.add("tasks", "任务代际和范围", "insufficient", "已到达的结果缺少接受或拒绝处置。", arrivals[order])
    return requests, stale


WRITE_OPERATIONS = {
    "route.navigate": {"trip.start", "trip.replace_destination"}, "route.restore": {"trip.start", "trip.replace_destination"},
    "route.parking": {"trip.replace_destination"}, "route.stops": {"trip.add_stop"}, "task.cancel": {"trip.cancel"},
    "seat.massage": {"seat.set_massage"}, "seat.heat": {"seat.set_heat"}, "hvac.temperature": {"hvac.set_temperature"},
    "media.artist": {"media.play"}, "media.song": {"media.play"}, "media.volume": {"media.set"},
    "media.next": {"media.next"}, "map.view": {"map.set_view", "map.zoom"}, "cabin.lights": {"light.set"},
}


def _queried_target(trace, event, tool, query, target):
    lookups = [(params, result) for order, name, params, result in trace.lookups[event.data.get("request_id")]
               if name == tool and order < event.order]
    if not lookups:
        return None
    for params, result in lookups:
        if all(params.get(k) == v for k, v in query.items()):
            items = result.get("matches", result.get("items", []))
            if any(item.get("id") == target for item in items):
                return True
    return False


def _control_match(action, row, trace, event, user):
    """Compare passenger intent with the engine request and the resulting state patch."""
    act, wanted = action["act"], action.get("args", {})
    name, before, after = row["name"], row["before"], row["changes"]
    args = trace.tool_arguments.get(row.get("id"))
    seat = user.data.get("seat", "driver")
    if name not in WRITE_OPERATIONS.get(act, ()):
        return False
    if not isinstance(args, dict):
        return None
    try:
        if act in ("media.artist", "media.song"):
            target = args.get("item_id")
            if not target or after["player"]["item_id"] != target or not after["media"]["playing"]:
                return False
            return _queried_target(trace, event, "content.search", {"query": wanted.get("artist", wanted.get("song"))}, target)
        if act in ("route.navigate", "route.restore", "route.parking"):
            target = args.get("destination")
            if not target or after["trip"]["destination"] != target:
                return False
            if act == "route.parking":
                return _queried_target(trace, event, "parking.search", {"near_poi": before["trip"]["destination"]}, target)
            if "ref" in wanted:
                anchors = [trace.earlier(user, order) for order in user.data.get("reference_orders", [])]
                ids = {e.data["item_id"] for e in anchors if e and e.kind == "speech.segment" and e.data.get("item_id")}
                return target in ids if ids else None
            place = wanted["place"]
            if place == "公司":
                setup = trace.by_kind["interaction.started"][0].data.get("setup", {})
                if setup.get("company") not in (None, "模拟公司位置"):
                    place = setup["company"]
            return _queried_target(trace, event, "poi.search", {"query": place}, target)
        if act == "route.stops":
            target = args.get("poi_id")
            if not target or after["trip"]["stops"] != before["trip"]["stops"] + [target]:
                return False
            matches = [_queried_target(trace, event, "poi.along_route", {"query": category}, target)
                       for category in wanted["categories"]]
            return True if True in matches else None if None in matches else False
        if act == "media.volume":
            old = before["media"]["volume"]
            target = min(100, max(0, old + {"up": 5, "down": -5}[wanted["change"]]))
            return args == {"volume": target} and after == {"media": {**before["media"], "volume": target}}
        if act == "map.view":
            view = before["map_view"]
            if wanted["view"] == "overview":
                return name == "map.set_view" and args == {"mode": "overview"} and after == {"map_view": {**view, "mode": "overview"}}
            return name == "map.zoom" and args == {"delta": 1} and after == {"map_view": {**view, "zoom": view["zoom"] + 1}}
        if act == "cabin.lights":
            target = wanted["enabled"]
            return args == {"on": target} and after == {"cabin_light": {"on": target}}
        if act == "hvac.temperature":
            return args == {"celsius": wanted["celsius"]} and after == {"climate": {**before["climate"], seat: wanted["celsius"]}}
        if act in ("seat.heat", "seat.massage"):
            field = act.split(".")[1]
            level = int(wanted["enabled"]) if field == "heat" else {"max": 3, "on": 1}[wanted["level"]]
            seats = before["seat_comfort"]
            return args == {"level": level} and after == {"seat_comfort": {**seats, seat: {**seats[seat], field: level}}}
    except (KeyError, TypeError):
        return None
    # Remaining operations have no selected scalar or entity (e.g. media.next).
    return True


def _ledger(trace, report, plans, checks):
    rows = report.get("commits")
    if not isinstance(rows, list):
        checks.add("ledger", "实际提交与授权", "insufficient", "没有采集提交账本。")
        return {}
    engine_events = report.get("engine_events")
    if not isinstance(engine_events, list) or not engine_events:
        checks.add("ledger", "实际提交与授权", "insufficient", "原始引擎账本未采集。")
        engine_events = []
    engine_commits = {r["seq"]: r["data"] for r in engine_events if r.get("kind") == "tool.commit"}
    arguments = trace.tool_arguments
    requests = {r["data"]["id"]: r["data"] for r in engine_events if r.get("kind") == "tool.request"}
    arguments.update({key: request.get("args") for key, request in requests.items()})
    receipts = {r["seq"]: r["data"] for r in engine_events if r.get("kind") == "tool.receipt"}
    for e in trace.by_kind["tool.receipt"]:
        receipt = receipts.get(e.engine_seq, {})
        request = requests.get(receipt.get("id"), {})
        response = receipt.get("response", {})
        if request and response.get("status") == "ok":
            trace.lookups[e.data.get("request_id")].append((e.order, request["name"], request["args"], response["result"]))
    entries = {r["seq"]: r for r in rows if isinstance(r, dict) and type(r.get("seq")) is int}
    linked = {}
    authorized_writes = set()
    for e in trace.by_kind["tool.commit"]:
        row = entries.get(e.engine_seq)
        if not row or not isinstance(row.get("changes"), dict) or not isinstance(row.get("before"), dict):
            checks.add("ledger", "实际提交与授权", "insufficient", "工具提交缺少可核对的账本序号或状态前后值。", e)
            continue
        raw = engine_commits.get(e.engine_seq)
        if raw is None:
            checks.add("ledger", "实际提交与授权", "insufficient", "提交无法定位到原始引擎账本。", e)
        elif any(raw.get(k) != row.get(k) or e.data.get(k) != raw.get(k) for k in ("id", "name", "changes")):
            checks.add("ledger", "实际提交与授权", "failed", "时间线、原始引擎账本与状态提交记录互相矛盾。", e)
        if e.engine_seq in linked:
            checks.add("ledger", "实际提交与授权", "failed", "同一笔账本写入被计作多次提交。", linked[e.engine_seq], e)
        linked[e.engine_seq] = e
        user = trace.origin.get(e.order)
        if not user:
            checks.add("ledger", "实际提交与授权", "insufficient", "无法将写入追溯到授权的乘员输入。", e)
        elif user.data.get("addressee") != "assistant":
            checks.add("noncommand", "旁白与附和零写入", "failed", "非助手命令导致了车机写入。", user, e)
        else:
            actions = _actions(plans.get(user.data.get("step_id")), user)
            name = row.get("name")
            allowed = [a for a in actions if a.get("thread") == e.data.get("scope")
                       and name in WRITE_OPERATIONS.get(a.get("act"), set())]
            if actions and not allowed:
                checks.add("ledger", "实际提交与授权", "failed", f"输入没有授权该范围的 {name} 写入。", user, e)
            elif not actions:
                checks.add("ledger", "实际提交与授权", "insufficient", "无法确定实际选择的输入对该操作的授权。", user, e)
            else:
                args = arguments.get(row.get("id"))
                matches = [_control_match(a, row, trace, e, user) for a in allowed]
                if True not in matches:
                    status = "insufficient" if None in matches else "failed"
                    checks.add("ledger", "实际提交与授权", status, f"{name} 的请求参数或状态变化与乘员授权不符或缺失。", user, e)
                if not isinstance(args, dict):
                    continue
                identity = (user.order, name, str(sorted(args.items())))
                if identity in authorized_writes:
                    checks.add("ledger", "实际提交与授权", "failed", "一次授权产生多笔相同车机操作。", user, e)
                authorized_writes.add(identity)
    if set(entries) != set(linked) or set(engine_commits) != set(entries) or len(entries) != len(rows):
        checks.add("ledger", "实际提交与授权", "insufficient", "时间线与提交账本不能逐笔对应。")
    for event in trace.events:
        if event.kind not in ("task.pending", "task.cancelled", "speech.interrupted", "tool.commit"):
            continue
        user = trace.origin.get(event.order)
        if event.kind == "task.cancelled":
            actions = _actions(plans.get(user.data.get("step_id")), user) if user else []
            if not user:
                checks.add("scope", "取消作用范围", "insufficient", "取消缺少发起方。", event)
            elif not any(a.get("act") == "task.cancel" and a.get("thread") == event.data.get("scope") for a in actions):
                checks.add("scope", "取消作用范围", "failed", "取消命中了未获授权的源任务或其他分支。", user, event)
        if user and user.data.get("addressee") in ("backchannel", "passenger"):
            checks.add("noncommand", "旁白与附和零写入", "failed", "附和或向副驾说话导致了任务启动、取消、打断或状态提交。", user, event)
    if engine_events:
        from .engine import Engine
        try:
            def verify_before(seq, before):
                if seq in entries and entries[seq].get("before") != before:
                    checks.add("ledger", "实际提交与授权", "failed", "提交前值与模拟引擎从原始输入重建的状态矛盾。", linked.get(seq))
            state = Engine.replay(engine_events, before_commit=verify_before).inspect()["state"]
        except (KeyError, TypeError, ValueError):
            checks.add("state_replay", "模拟引擎重验", "insufficient", "当前引擎无法从这份归档重建可核对的终态。")
        else:
            if report.get("final_state") is None:
                checks.add("state_replay", "模拟引擎重验", "insufficient", "没有采集运行终态。")
            elif state != report["final_state"]:
                checks.add("state_replay", "模拟引擎重验", "failed", "保存的终态与原始引擎逐条重放的状态不同。")
            else:
                checks.add("state_replay", "模拟引擎重验", "passed", f"已由原始引擎重建终态，并核对 {len(entries)} 笔提交。")
    return entries
