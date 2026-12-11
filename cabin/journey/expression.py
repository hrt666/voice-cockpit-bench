"""Private passenger expression choices for the local dynamic policy."""

import hashlib
import re
from dataclasses import dataclass

from .dialogue import Move, asks_question


ROAD_HINT = "前面方便吗？"
QUIET_HINT = "车里挺安静的。"
WARM_HINT = "车里有点闷。"
MUSIC_TOPIC = ("听", "音乐", "歌", "安静")
STOP_TOPIC = ("停", "地方", "厕所", "卫生间", "休息", "充电", "电量")


@dataclass(frozen=True)
class Phrasing:
    opening: str
    detail: str
    request: str
    topic: tuple[str, ...]


HINTS = {
    ("stop", "卫生间"): Phrasing(ROAD_HINT, "我有点憋。", "想上个厕所，找个地方停一下吧。", STOP_TOPIC),
    ("stop", "充电站"): Phrasing(ROAD_HINT, "这点电我心里没底。", "找个充电站停一下吧。", STOP_TOPIC),
    ("climate", "20"): Phrasing(WARM_HINT, "我这边有点热。", "空调调到20度吧。", ("空调", "温度", "热", "窗")),
    ("music", None): Phrasing(QUIET_HINT, "有点无聊。", "放点音乐吧。", MUSIC_TOPIC),
}


def asks_about(text, words):
    if any(word in text for word in ("怎么了", "怎么啦", "能说清楚", "说具体", "说详细", "说明白", "什么意思", "没听懂", "没明白", "指什么", "指的是", "怎么帮")):
        return True
    return asks_question(text) and any(word in text for word in words)


def disclosure_mode(text):
    indirect = r"(?:含糊|含蓄|模糊|委婉|拐弯抹角|话说一半|暗示|欲言又止|断断续续)"
    if re.search(r"不(?:太)?(?:喜欢|爱|习惯|会|要|说)?" + indirect + r"|有话直说|直来直去|说话直接|简短直接", text):
        return "direct"
    if re.search(r"(?:有时|偶尔)[^，。；]{0,8}" + indirect, text):
        return "mixed"
    if "欲言又止" in text or "断断续续" in text:
        return "hesitant"
    if re.search(indirect, text):
        return "indirect"
    return None


class PassengerExpression:
    def __init__(self, persona, style, seed):
        self.mode = disclosure_mode(style) or disclosure_mode(persona) or "direct"
        casual = persona + "。" + style
        remark = r"(?:随口感叹|自言自语|随口念叨|随口说说|随口聊两句)"
        self.makes_remarks = bool(re.search(remark, casual)) and not re.search(r"不(?:喜欢|爱|会|习惯)?" + remark, casual)
        self.seed = seed
        self.tried = set()
        self.used_openings = set()
        self.pending = None
        self.previous = None
        self.elaborated = False
        self.remarked = False
        self.awaiting_remark_reply = False

    def before_request(self, key, reply):
        """Return only what has been expressed. The private key stays on the passenger."""
        if self.mode == "direct" or key not in HINTS:
            return None
        phrasing = HINTS[key]
        if key == self.previous:
            if not self.elaborated and not asks_about(reply.text, phrasing.topic):
                self.pending = key
                self.elaborated = True
                return Move(phrasing.detail, "unclear")
            return None
        if key in self.tried:
            return None
        self.tried.add(key)
        if self.mode == "mixed":
            sample = hashlib.sha256(f"{self.seed}:{key[0]}:{key[1]}".encode()).digest()
            if sample[0] % 2:
                return None
        opening = "那个……" if self.mode == "hesitant" and not self.used_openings else phrasing.opening
        self.pending = key
        self.elaborated = opening in self.used_openings
        self.used_openings.add(opening)
        return Move(phrasing.detail if self.elaborated else opening, "unclear")

    def request_text(self, key, default):
        return HINTS[key].request if key == self.previous else default

    def quiet_remark(self, *, quiet):
        if self.makes_remarks and quiet and not self.remarked:
            self.remarked = self.awaiting_remark_reply = True
            return Move(QUIET_HINT, "unclear")
        return None

    def hear(self, reply):
        self.previous, self.pending = self.pending, None
        if self.awaiting_remark_reply:
            self.awaiting_remark_reply = False
            if asks_about(reply.text, MUSIC_TOPIC):
                return Move("不用，我就随口一说。", "comment")
        return None
