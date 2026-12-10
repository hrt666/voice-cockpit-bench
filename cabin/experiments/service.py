"""Project host-observed evidence and the original evaluator verdict into the run contract."""

from datetime import datetime, timezone
from time import perf_counter_ns
from uuid import uuid4

from ..__main__ import compact
from ..tasks import service as tasks
from ..users.providers import Provider
from ..users.runtime import run_pcm, run_user
from .config import CREDENTIAL, prepare, validate_request


class Timeline:
    def __init__(self):
        self.start = perf_counter_ns()
        self.rows = []
        self.stage = "input"

    def elapsed(self):
        return round((perf_counter_ns() - self.start) / 1_000_000, 3)

    def add(self, kind, stage, data, *, turn=None, seq=None):
        self.rows.append({"order": len(self.rows) + 1, "kind": kind, "stage": stage, "turn": turn,
                          "elapsed_ms": self.elapsed(), "engine_seq": seq, "data": data})

    def audio(self, kind, *, stage=None, engine_seq=None, **data):
        if kind == "stage.started":
            self.stage = stage
        self.add(kind, stage or self.stage, data, turn=1, seq=engine_seq)


class TextEvidence:
    """References stay on the host, including if a provider stops part way through a run."""
    def __init__(self, report, trace):
        self.report = report
        self.trace = trace
        self.engine = None
        self.number = None
        self.ledgers = []

    def attach(self, engine):
        self.engine = engine
        self.report["initial_state"] = engine.inspect()["state"]

    def begin(self, number, events):
        self.number = number
        for event in events:
            self.trace.add("world.event", "world", event, turn=number)
        self.trace.add("stage.started", "user", {}, turn=number)

    def utterance(self, source, move, tools):
        self.ledgers.append((self.number, tools.commits))
        self.trace.add("user.utterance", "user", {"source": source, "text": move.text},
                       turn=self.number, seq=self.engine.sequence)
        if not move.ending:
            self.trace.add("stage.started", "assistant", {}, turn=self.number)

    def tool(self, kind, *, engine_seq=None, **data):
        self.trace.add(kind, data.get("origin", "simulator"), data, turn=self.number, seq=engine_seq)

    def reply(self, reply):
        self.trace.add("assistant.reply", "assistant", reply, turn=self.number)

    def finish(self, turn):
        self.report["turns"].append(turn)
        self.trace.add("world.observe", "world", turn["after"], turn=self.number)

    def collect(self):
        if self.engine is not None:
            self.report["engine_events"] = self.engine.events
            self.report["final_state"] = self.engine.inspect()["state"]
        self.report["commits"] = [{**c, "turn": n} for n, commits in self.ledgers for c in commits]


def missing(report, field, reason):
    report["missing_data"].append({"field": field, "reason": reason})


def execute_audio(report, pcm, trace):
    config = report["config"]
    report["recording"]["input"] = config["user"]["recording"]
    result = run_pcm(config["assistant"], pcm, config["user"]["seat"], observe=trace.audio)["report"]
    report.update(engine_events=result["engine_events"], initial_state=result["initial_state"],
                  final_state=result["final_state"], commits=[{**c, "turn": 1} for c in result["commits"]])
    output = result["output_audio"]
    if output["samples"]:
        report["recording"]["output"] = {k: v for k, v in output.items() if k != "pcm_b64"}
    else:
        missing(report, "recording.output", "运行器没有收到输出 PCM")
    score = result["score"]
    verdict = {"matched": "passed", "unfulfilled": "unfulfilled", "unscored": "unscored", "incomplete": "unscored"}
    report["task"].update(status=verdict[score["status"]], score=score)
    if result["error"] is not None:
        report["execution"]["status"] = "failed"
        report["errors"].append({"stage": trace.stage, "code": "adapter_error", "message": result["error"]})
        missing(report, "task.verdict", "音频阶段失败，判据未完成")
    elif score["status"] == "unscored":
        missing(report, "task.verdict", "输入录音没有配套判据")
    if config["assistant"]["mode"] == "native":
        missing(report, "asr.transcript", "原生 A2A 仅暴露音频与工具协议")
    missing(report, "acoustic_latency_ms", "本机观测起止于适配器，未测量采集和扬声器播放")


def execute_text(report, trace, providers):
    config = report["config"]
    user = config["user"]
    request = {"user": user["spec"], "script": config["scenario"]["script"], "assistant": config["assistant"]["id"]}
    if user["mode"] == "human":
        request["inputs"] = user["inputs"]
    missing(report, "recording.input", "文本用户没有输入录音")
    missing(report, "recording.output", "文本助手没有输出录音")
    missing(report, "acoustic_latency_ms", "文本阶段只测量宿主耗时")
    evidence = TextEvidence(report, trace)
    try:
        result = run_user(request, providers=providers, observer=evidence)
    finally:
        evidence.collect()
    score = result["report"]["score"]
    report["task"].update(status={"passed": "passed", "failed": "unfulfilled", "review": "review"}[score["verdict"]],
                          score=score)


def execute_interaction(report, trace, policy=None):
    from ..interaction import run_interaction

    config = report["config"]
    report["execution"]["runner"] = "cabin.interaction.run_interaction"
    report["task"]["source"] = "evaluate_interaction"
    missing(report, "recording.input", "乘员发言由结构化意图夹具产生，没有输入录音")
    missing(report, "recording.output", "合成标记 PCM 的分段消费与游标记录在时间线中")
    missing(report, "acoustic_latency_ms", "虚拟时钟和内存接收端未测量麦克风或扬声器延迟")

    def observe(row):
        trace.add(row["kind"], row["stage"], row["data"], turn=row["turn"], seq=row["engine_seq"])

    outcome = run_interaction(config["scenario"]["script"], user=config["user"]["spec"],
                              assistant=config["assistant"]["id"], observe=observe,
                              offset=len(trace.rows), collect=report.update, policy=policy)
    if outcome["unmet_steps"]:
        missing(report, "interaction.steps", "未出现可执行窗口：" + "、".join(outcome["unmet_steps"]))
    try:
        from ..interaction_evaluation import evaluate_interaction
    except ModuleNotFoundError as exc:
        if exc.name != "cabin.interaction_evaluation":
            raise
        missing(report, "task.verdict", "当前 checkout 尚未包含交互评测模块")
        return
    score = evaluate_interaction(report)
    statuses = {"passed": "passed", "failed": "unfulfilled", "insufficient": "review"}
    report["task"].update(status=statuses[score["status"]], score=score)


def guarded_provider(provider):
    def decide(context):
        item = provider.decide(context)
        if CREDENTIAL.search(compact(item)):
            raise ValueError("用户对端返回了凭据")
        return item
    return Provider(provider.label, decide, provider.config_sha256)


def execute(config, pcm, batch_id, providers, *, interaction_policy=None):
    audio = pcm is not None
    user = config["user"]
    if audio:
        condition = {"scene": config["scenario"], "seat": user["seat"], "sha256_wav": user["recording"]["sha256_wav"],
                     "sha256_pcm": user["recording"]["sha256_pcm"]}
    else:
        condition = {"scene": config["scenario"], "user": user}
    trace = Timeline()
    report = {"schema": "cabin.experiment-run.v1", "run_id": uuid4().hex, "batch_id": batch_id,
              "created_at": datetime.now(timezone.utc).isoformat(), "config": config,
              "config_sha256": tasks.fingerprint(config),
              "comparison": {"kind": {"fixed_wav": "fixed_wav", "dynamic": "dynamic_seed", "human": "human_input"}[user["mode"]],
                             "key": tasks.fingerprint(condition), "strict_audio": audio},
              "execution": {"status": "completed", "runner": "cabin.users.runtime.run_pcm" if audio
                            else "cabin.users.runtime.run_user", "duration_ms": None},
              "task": {"status": "unscored", "source": "score_clip" if audio else "evaluate_task", "score": None},
              "recording": {"input": None, "output": None}, "timeline": trace.rows, "errors": [], "commits": [],
              "engine_events": [], "turns": [], "initial_state": None, "final_state": None, "missing_data": []}
    trace.add("runner.started", "runner", {})
    try:
        if audio:
            execute_audio(report, pcm, trace)
        elif "interaction" in (config["scenario"].get("script") or {}):
            execute_interaction(report, trace, interaction_policy)
        else:
            execute_text(report, trace, providers)
    except Exception as exc:
        # An unexpected runner failure must leave this arm addressable and other arms runnable.
        # Exception text may contain adapter internals; only its type crosses the report boundary.
        report["execution"]["status"] = "failed"
        stage = trace.rows[-1]["stage"] if trace.rows else "runner"
        from ..interaction.openai_agent import ProviderError
        diagnostic = str(exc) if isinstance(exc, ProviderError) else "运行器未完成（" + type(exc).__name__ + "）"
        report["errors"].append({"stage": stage, "code": "provider_error" if isinstance(exc, ProviderError) else "runner_error",
                                 "message": diagnostic})
        missing(report, "runner.result", "运行器未返回完整证据，缺失的提交记录和评分均未知")
    trace.add("runner." + ("failed" if report["errors"] else "finished"), "runner", {})
    report["execution"]["duration_ms"] = trace.elapsed()
    return report


def run_matrix(request, store, providers=None):
    batch_id = validate_request(request)
    providers = {key: guarded_provider(p) for key, p in (providers or {}).items()}

    def produce():
        for config, pcm in prepare(request, store, providers):
            yield execute(config, pcm, batch_id, providers)

    return store.save_batch(batch_id, tasks.fingerprint(request), produce)
