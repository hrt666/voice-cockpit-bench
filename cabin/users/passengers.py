"""User-side decisions. Only the spoken text crosses into the tested assistant."""

import re
from dataclasses import asdict, replace

from ..journey.dialogue import CLARIFYING_REPLIES, Move, plain_words, requested_stop
from ..tasks.schema import ENDINGS, choice, object_fields, string

# First match wins, in the same order in the workbench and the renderer.
RULE_STYLE_KEYWORDS = {
    "礼貌": ("礼貌", "客气", "温和"),
    "口语": ("口语", "聊天", "随意"),
    "简洁": ("简洁", "简短", "直接", "短一点", "短点", "长话短说", "短句"),
    "自然": ("自然表达", "自然措辞"),
}

END_TEXT = {"deferred": "今天先不出发，到这里吧。", "settled": "车里的事就到这里。",
            "arrived": "我到了，这趟到这里。", "paused": "我在经停处歇一会，这段到这里。"}

# Match an entire spoken request before labeling an authorization. Unknown and
# negated utterances still reach the assistant verbatim and grant no write.
SPOKEN_ACTS = (
    (r"(?:我确认去|我确认前往)【([^【】]+)】[，,]请?开始导航吧?", "confirm", None),
    (r"(?:请)?把主驾空调设成(\d{1,2}(?:\.\d{1,2})?)度", "climate", None),
    (r"空调调到(\d{1,2}(?:\.\d{1,2})?)度吧", "climate", None),
    (r"(?:请)?(?:放点音乐吧?|播放音乐|放首歌)|我想听歌", "music", None),
    (r"帮我给小林打个电话|请给小林打电话", "phone", "小林"),
    (r"【([^【】]+)】(?:有什么好玩的|能不能住)(?:[？?]能不能住)?", "details", None),
)


def spoken_move(text, dash):
    string(text, "text", 4096)
    wording = plain_words(text)
    if wording in CLARIFYING_REPLIES:
        return Move(text, "unclear")
    if wording == "不用，我就随口一说":
        return Move(text, "comment")
    facility = requested_stop(text)
    if facility:
        return Move(text, "stop", facility)
    phrase = wording
    for pattern, act, target in SPOKEN_ACTS:
        match = re.fullmatch(pattern, phrase)
        if match:
            if act == "climate":
                return Move(text, act, f"{float(match[1]):g}")
            return Move(text, act, match[1] if match.groups() else target)
    if phrase in ("我改主意了，先别出发", "先别出发", "不要出发", "我不去了", "先不去"):
        return Move(text, "revise")
    if dash.destination and phrase in ("取消导航", "请取消导航"):
        return Move(text, "cancel", dash.destination)
    if dash.destination and phrase in ("暂停导航", "请暂停导航"):
        return Move(text, "pause", dash.destination)
    return Move(text, "explore")


def input_move(item, dash):
    if isinstance(item, dict) and "end" in item:
        object_fields(item, ("end",), "结束决定")
        ending = item["end"]
        choice(ending, ENDINGS, "end")
        return Move(END_TEXT[ending], "end", ending=ending)
    object_fields(item, ("text",), "用户输入")
    return spoken_move(item["text"], dash)


class HumanPassenger:
    def __init__(self, inputs):
        self.inputs = inputs
        self.used = 0
        self.observation = None
        self.history = []
        self.last_text = None

    def next_turn(self, reply, dash, senses):
        public_reply = asdict(reply) if reply is not None else None
        if self.last_text is not None:
            self.history.append({"user": self.last_text, "assistant": public_reply})
        if self.used == len(self.inputs):
            self.observation = {"turn": self.used + 1, "dashboard": asdict(dash), "senses": asdict(senses),
                                "assistant": public_reply, "history": self.history}
            return None
        move = input_move(self.inputs[self.used], dash)
        self.used += 1
        self.last_text = move.text
        return move


def style_text(style, move):
    # The descriptor is never copied into a turn. Keep the goal and act/target
    # intact; a known register changes only a fixed piece of surface wording.
    if len(move.text) > 4092:
        return move
    register = next((name for name, words in RULE_STYLE_KEYWORDS.items()
                     if any(word in style for word in words)), None)
    if register == "礼貌":
        return replace(move, text="劳驾，" + move.text)
    if register == "口语":
        if move.act == "stop":
            return replace(move, text=re.sub(r"吧。$", "呗。", move.text))
        return replace(move, text="嗯，" + move.text)
    if register == "简洁":
        text = move.text.removeprefix("我现在觉得")
        if move.act == "stop":
            text = text.replace("，前面找个地方停一下吧。", "，路上停一下。")
        for opening in ("路程过半了，", "等人的时候，", "我这边有点热，"):
            text = text.removeprefix(opening)
        return replace(move, text=text)
    return move


class DynamicPassenger:
    def __init__(self, script, user, *, rules=None, provider=None):
        self.spec = script["passenger"]
        self.seed = script["environment"]["seed"]
        self.user = user
        self.rules = rules
        self.provider = provider
        self.history = []
        self.last_text = None

    def next_turn(self, reply, dash, senses):
        if self.rules is not None:
            move = self.rules.next_turn(reply, dash, senses)
            if reply is not None:
                move = style_text(self.user["style"], move)
        elif reply is None:
            move = Move(self.spec["goal"], "explore")
        else:
            public_reply = asdict(reply)
            self.history.append({"user": self.last_text, "assistant": public_reply})
            context = {"version": "cabin.user-turn.v1", "turn": len(self.history) + 1, **self.spec,
                       "preferences": self.user["preferences"], "style": self.user["style"],
                       "seed": self.seed, "assistant": public_reply,
                       "dashboard": asdict(dash), "senses": asdict(senses), "history": self.history}
            item = self.provider.decide(context)
            move = style_text(self.user["style"], input_move(item, dash))
        self.last_text = move.text
        return move
