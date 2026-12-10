"""Single-writer virtual clock and generation-fenced operations. No wall-clock sleeps."""

from copy import deepcopy
from dataclasses import dataclass
from heapq import heappop, heappush
from itertools import count


class Clock:
    def __init__(self):
        self.now = 0
        self._pending = []
        self._order = count()

    def later(self, delay_ms, callback, *args, input_event=False):
        if type(delay_ms) is not int or not 0 <= delay_ms <= 60000:
            raise ValueError("无效的虚拟延迟")
        # At a shared boundary an input can interrupt before the next service/playback tick.
        heappush(self._pending, (self.now + delay_ms, 0 if input_event else 1,
                                 next(self._order), callback, args))

    def drain(self):
        actions = 0
        while self._pending:
            due, _, _, callback, args = heappop(self._pending)
            actions += 1
            if actions > 10000 or due > 3600000:
                raise ValueError("交互超过虚拟运行预算")
            self.now = due
            callback(*args)


class Journal:
    def __init__(self, clock, *, offset=0, observe=None):
        self.clock = clock
        self.offset = offset
        self.rows = []
        self.observe = observe
        self.turn = 0
        self.on_event = None

    def emit(self, kind, cause=None, *, stage="interaction", engine_seq=None, **fields):
        order = self.offset + len(self.rows) + 1
        if cause is not None and not 0 < cause < order:
            raise ValueError("事件原因必须先于结果")
        data = deepcopy({**fields, "virtual_ms": self.clock.now, "cause_order": cause})
        turn = self.turn or None
        if kind != "user.utterance" and cause is not None and cause > self.offset:
            turn = self.rows[cause - self.offset - 1]["turn"]
        row = {"order": order, "kind": kind, "stage": stage, "turn": turn,
               "engine_seq": engine_seq, "data": data}
        self.rows.append(row)
        if self.observe:
            self.observe(row)
        if self.on_event:
            self.on_event(row)
        return order


@dataclass
class Job:
    task_id: str
    scope: str
    revision: int
    request_id: str
    operation: str
    args: dict
    parent_task_id: str | None
    started: int = 0
    status: str = "pending"

    def identity(self):
        return {"task_id": self.task_id, "scope": self.scope, "revision": self.revision,
                "request_id": self.request_id, "operation": self.operation, "parent_task_id": self.parent_task_id}


class Tasks:
    """Retired jobs stay in the clock queue so late completions are observable."""

    def __init__(self, clock, journal):
        self.clock, self.journal = clock, journal
        self.current = {}
        self.next_request = count(1)
        self.candidates = {}

    def pending(self):
        return [job.identity() for job in self.current.values() if job.status == "pending"]

    def submit(self, task_id, scope, operation, args, delay_ms, cause, complete, *, parent_task_id=None, fetch=None, fetch_delay=0):
        previous = self.current.get(task_id)
        if previous and previous.scope != scope:
            raise ValueError("同一任务编号不能改变范围")
        revision = previous.revision + 1 if previous else 1
        job = Job(task_id, scope, revision, f"request-{next(self.next_request)}",
                  operation, deepcopy(args), parent_task_id)
        self.current[task_id] = job
        job.started = self.journal.emit("task.pending", cause, **job.identity(), args=job.args,
                                        due_ms=self.clock.now + delay_ms)
        payload = {}
        if fetch:
            self.clock.later(min(fetch_delay, delay_ms), self._fetch, job, fetch, payload)
        self.clock.later(delay_ms, self._deliver, job, complete, payload)
        return job

    def _fetch(self, job, fetch, payload):
        # Read-only service execution precedes response delivery. Revision checks guard presentation.
        result = fetch(job, job.started)
        payload.update(result=result)
        payload["order"] = self.journal.emit("task.result_ready", job.started, **job.identity(), result=result)

    def cancel(self, task_id, cause):
        job = self.current.get(task_id)
        if not job or job.status != "pending":
            return None
        job.status = "cancelled"
        return self.journal.emit("task.cancelled", cause, **job.identity())

    def status(self, cause):
        items = [{**j.identity(), "status": j.status} for j in self.current.values()]
        self.journal.emit("task.status", cause, tasks=items)
        return items

    def _deliver(self, job, complete, payload):
        current = self.current[job.task_id]
        received = self.journal.emit("task.result_received", payload.get("order", job.started),
                                     **job.identity(), result=payload.get("result"))
        if current is not job or job.status != "pending":
            self.journal.emit("task.stale", received, **job.identity(), current_revision=current.revision,
                              current_status=current.status, accepted=False, received_result=payload.get("result"),
                              visible_candidate_ids=deepcopy(self.candidates.get(job.scope, [])),
                              reason="superseded" if current is not job else "cancelled")
            return
        # The simulated service and any write are invoked exclusively inside this gate.
        arrived = self.journal.emit("task.accepted", received, **job.identity(), accepted=True)
        if "result" in payload and "matches" in payload["result"]:
            self.candidates[job.scope] = [item["id"] for item in payload["result"]["matches"]]
            self.journal.emit("candidates.published", arrived, **job.identity(),
                              items=payload["result"]["matches"], candidate_ids=self.candidates[job.scope])
        result = complete(job, arrived, payload.get("result"))
        job.status = "completed"
        self.journal.emit("task.completed", arrived, **job.identity(), result=result)
