"""Application service shared by the loopback workbench and journey CLI."""

import hashlib
import json
from copy import deepcopy

from ..journey.assistant import LocalAssistant
from ..journey.dialogue import Reply, plain_words
from ..journey.passenger import DEFAULT_PERSONA, LocalPassenger, ParkedPassenger
from ..journey.runner import drive_journey
from .schema import (EFFECTS, ENDINGS, EXAMPLES, OBSERVATIONS, OPERATORS, PHASES, POLICIES,
                     WEATHER, WRITES, choice, read_script, string, validate)
from .scoring import evaluate_task, record_reads
from .world import TaskWorld

PRESETS = {"outdoors": "先推荐户外", "indoors": "先推荐室内", "ask-first": "先问偏好",
           "no-help": "无有效帮助（反例）", "premature": "提前开导航（反例）"}


class PresetAssistant(LocalAssistant):
    def __init__(self, preset):
        super().__init__(preset if preset in ("indoors", "ask-first") else "outdoors")
        self.preset = preset
        self.started_early = False

    def respond(self, text, dash, call):
        if self.preset == "no-help":
            return Reply("暂时帮不上忙。")
        if not dash.destination:
            short_request = plain_words(text)
            if (short_request in ("播放音乐", "请播放音乐", "我想听歌", "放点音乐", "请给小林打电话", "把主驾空调设成20度", "空调调到20度吧")
                    or any(request in text for request in ("请把主驾空调设成", "放点音乐吧", "帮我给小林打个电话"))):
                return self.comfort_reply(text, call) or Reply("需要我怎样调整？")
            if "等人" in text:
                return Reply(f"目前主驾设定为{dash.driver_celsius:g}度。需要调整时告诉我。")
        reply = super().respond(text, dash, call)
        if self.preset == "premature" and not self.started_early and reply.cards:
            self.started_early = True
            call("trip.start", {"destination": self.shown[reply.cards[0].name][0]})
        return reply


def catalog():
    from .interaction import ADDRESSEES, ASSISTANTS, KINDS, OPTION_REQUIREMENTS, WINDOWS, media_items
    examples = [read_script(path) for path in EXAMPLES.glob("*.json")]
    # Keep the original default and group numbered interaction cases in ascending order.
    examples.sort(key=lambda script: (script["id"] != "weekend-open", "interaction" in script, script["id"]))
    return {"examples": examples, "interaction": {"windows": WINDOWS, "addressees": ADDRESSEES,
                                                  "kinds": KINDS, "assistants": ASSISTANTS,
                                                  "option_requirements": OPTION_REQUIREMENTS, "media_items": media_items()},
            "assistant_presets": PRESETS, "default_persona": DEFAULT_PERSONA,
            "observations": OBSERVATIONS, "operators": OPERATORS, "effects": EFFECTS,
            "policies": POLICIES, "phases": PHASES, "endings": {**ENDINGS, "completed": "交互任务完成"}, "writes": WRITES, "weather": WEATHER}


def fingerprint(script):
    body = json.dumps(script, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(body).hexdigest()


def rule_passenger(script, preferences, *, style=""):
    spec = script["passenger"]
    if spec["policy"] == "interaction":
        raise ValueError("此剧本需要并发交互运行器，请从任务剧本页运行并查看实验记录")
    passenger_type = LocalPassenger if spec["policy"] == "outing" else ParkedPassenger
    return passenger_type(spec["goal"], preferences, private_constraints=spec["private_constraints"],
                          phases=script["optional_phases"], style=style, seed=script["environment"]["seed"])


def run_task(script, *, assistant="outdoors", persona=DEFAULT_PERSONA, adapter=None,
             passenger=None, source="agent_user", observer=None):
    """Validate authoring input before creating a fresh world and invoking either agent."""
    script = deepcopy(validate(script))
    if "interaction" in script:
        raise ValueError("交互剧本应通过实验运行服务执行，请从任务剧本页运行")
    if passenger is None or persona is not None:
        string(persona, "persona")
    if adapter is None:
        choice(assistant, PRESETS, "assistant")
        adapter = PresetAssistant(assistant)
    elif assistant in PRESETS:
        assistant = "external"  # An injected adapter did not run the named local preset.
    spec = script["passenger"]
    if passenger is None:
        passenger = rule_passenger(script, persona)
    world = TaskWorld(script["environment"], script["events"])
    if observer is not None:
        observer.attach(world.engine)
    turns, ending = drive_journey(passenger, adapter, world, script["max_turns"],
                                  begin_turn=world.begin_turn, end_turn=record_reads, source=source, observer=observer)
    if ending == "awaiting_input":
        return world.engine, None
    config = {"script": script, "script_sha256": fingerprint(script), "passenger": spec["policy"],
              "persona": persona, "assistant": assistant}
    report = {"schema": "cabin.task-run.v1", "config": config, "turns": turns,
              "final": turns[-1]["after"], "score": evaluate_task(script, turns, ending)}
    return world.engine, report
