"""Drive two agents through a virtual world. The evaluator runs after the dialogue."""

from dataclasses import asdict

from .dialogue import Assistant, Passenger, Reply, asks_question
from .score import evaluate
# Existing text adapters can import the public catalog from this module.
from .tools import CABIN_OPS, TOOL_ARGUMENTS, TurnTools
from .world import World


def drive_journey(passenger: Passenger, assistant: Assistant, world, max_turns, *, begin_turn=None,
                 end_turn=None, source="agent_user", observer=None):
    if type(max_turns) is not int or not 1 <= max_turns <= 200:
        raise ValueError("max_turns 必须在 1 到 200 之间")
    engine = world.engine
    turns = []
    reply = None
    ending = "turn_limit"

    for number in range(1, max_turns + 1):
        start_seq = engine.sequence
        events = begin_turn() if begin_turn else []
        before = world.observe()
        if observer is not None:
            observer.begin(number, events)
        move = passenger.next_turn(reply, before, world.senses(before))
        if move is None:
            if source == "human":
                return turns, "awaiting_input"
            raise ValueError("动态用户必须提供本轮发言或结束决定")
        engine.apply({"op": "utterance", "source": source, "text": move.text})
        tools = TurnTools(engine, f"journey:{number}", observer.tool if observer is not None else None)
        if observer is not None:
            observer.utterance(source, move, tools)

        if move.ending:
            reply = None
            ending = move.ending
        else:
            reply = assistant.respond(move.text, before, tools.call)
            if not isinstance(reply, Reply) or not reply.text.strip() or len(reply.text) > 4096:
                raise ValueError("助手必须返回 1 到 4096 字的公开回复")
            if observer is not None:
                observer.reply(asdict(reply))
            # A spoken clarification and its answer share the same simulated minute.
            # A normal driving tick would move the car up to seven kilometres between them.
            if move.act != "unclear" or tools.calls or not asks_question(reply.text):
                world.advance()
        turns.append({"turn": number, "before": asdict(before), "user": asdict(move),
                      "assistant": asdict(reply) if reply else None,
                      "after": asdict(world.observe()), "calls": tools.calls, "commits": tools.commits})
        if begin_turn:
            turns[-1]["events"] = events
        if end_turn:
            end_turn(turns[-1], engine.events_since(start_seq))
        if observer is not None:
            observer.finish(turns[-1])
        if move.ending:
            break
    return turns, ending


def run_journey(passenger: Passenger, assistant: Assistant, *, seed=7, weather="clear", max_turns=40):
    world = World(seed, weather)
    turns, ending = drive_journey(passenger, assistant, world, max_turns)

    report = {"schema": "journey.v1", "seed": seed, "weather": weather, "turns": turns,
              "final": turns[-1]["after"], "score": evaluate(turns, ending)}
    return world.engine, report
