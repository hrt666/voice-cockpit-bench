"""Public evaluator for versioned interaction cases and replay on the local workbench."""

from .interaction_criteria import Criteria
from .interaction_evidence import Checks, Trace, _events, _model_calls, _plans, _required_inputs


BUILTIN_CASES = {f"TASK-{number:02}" for number in range(1, 9)}


def _case(report):
    if not isinstance(report, dict):
        return None
    config = report.get("config")
    scenario = config.get("scenario") if isinstance(config, dict) else None
    if not isinstance(scenario, dict):
        return None
    script = scenario.get("script") or {}
    interaction = script.get("interaction") if isinstance(script, dict) else None
    if isinstance(interaction, dict) and isinstance(interaction.get("case_id"), str) and interaction["case_id"]:
        return interaction["case_id"], interaction
    candidates = [scenario.get("id"), script.get("id") if isinstance(script, dict) else None]
    for candidate in candidates:
        if isinstance(candidate, str) and candidate.upper() in BUILTIN_CASES:
            return candidate.upper(), interaction if isinstance(interaction, dict) else {}
    if isinstance(interaction, dict):
        return str(scenario.get("id", "interaction")), interaction
    return None


def evaluate_interaction(report):
    """Return a read-only, evidence-linked result, or None for a legacy non-interaction run."""
    case = _case(report)
    if case is None:
        return None
    case_id, spec = case
    checks = Checks()
    try:
        events = _events(report, checks)
        trace = Trace(events, checks)
        plans = _plans(spec)
        _required_inputs(trace, plans, checks)
        _model_calls(trace, plans, checks)
        verifier = Criteria(report, trace, plans, checks)
        verifier.spec = spec
        end = verifier.closed
        if report.get("execution", {}).get("status") != "completed":
            checks.add("complete", "证据完整性", "insufficient", "运行器未完成，已保留中断前的证据。", end)
        beginnings = trace.by_kind["interaction.started"]
        endings = trace.by_kind["interaction.finished"]
        if len(beginnings) != 1 or len(endings) != 1:
            checks.add("complete", "证据完整性", "insufficient", "实际交互窗口缺少唯一的开始或结束。", end)
        elif any("virtual_ms" in e.data and not beginnings[0].order <= e.order <= end.order for e in events):
            checks.add("complete", "证据完整性", "insufficient", "已封存的交互窗口外仍有虚拟事件。", end)
        for event in trace.by_kind["assistant.invalid_call"]:
            checks.add("model_tools", "助手工具调用", "failed", "助手选择了无效的工具调用。", event)
        for ignored in trace.by_kind["assistant.ignored"]:
            parent = trace.origin.get(ignored.order)
            if parent and parent.data.get("addressee") == "assistant" and parent.data.get("actions"):
                checks.add("ignored_command", "已授权输入", "failed", "助手明确忽略了已交付的命令。", parent, ignored)
        if not end or end.data.get("ledger_complete") is not True or end.data.get("unmet_steps") or end.data.get("pending"):
            checks.add("complete", "证据完整性", "insufficient", "缺少完整结束记录，或仍有未触发的必要输入或未决任务。", end)
        else:
            checks.add("complete", "证据完整性", "passed", "调度已结束，已采集完整提交账本。", end)
        if not spec.get("acceptance"):
            checks.add("criteria", "用例判据", "insufficient", "该交互用例缺少验收目标快照。")
        for name, assess in (("acceptance", verifier.positive), ("forbidden", verifier.forbidden)):
            for rule in spec.get(name, []):
                status, reason, refs = assess(rule)
                checks.add(rule["id"], rule["description"], status, reason, *refs)
    except (KeyError, TypeError, ValueError, AttributeError, IndexError, RecursionError):
        # Imported/truncated evidence remains viewable even when nested fields are malformed.
        checks.add("shape", "报告格式", "insufficient", "部分交互字段缺失或类型不完整，无法核对全部判据。")
    return checks.export(case_id)
