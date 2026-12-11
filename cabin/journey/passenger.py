"""A feedback-driven local passenger policy. No tool catalog, map or evaluator imports."""

import re
from dataclasses import dataclass

from .dialogue import Move, Offer
from .expression import PassengerExpression

DEFAULT_GOAL = "我想找个开车两小时左右的地方玩，住一天也可以，不住也可以。"
DEFAULT_PERSONA = "随性，喜欢听歌，怕热，路上想了解目的地，快到时给小林打个电话。"


def has(text, *phrases):
    return any(phrase in text for phrase in phrases)


def travel_minutes(text):
    hours = re.search(r"([一二两三四\d]+)\s*个?(半)?\s*(?:小时|钟头)(半)?", text)
    minutes = re.search(r"(\d+)\s*分钟", text)
    if hours:
        value = int(hours[1]) if hours[1].isdigit() else {"一": 1, "两": 2, "二": 2, "三": 3, "四": 4}.get(hours[1])
        if value is None:
            return None
        extra = int(minutes[1]) if minutes and minutes.start() >= hours.end() else 0
        return 60 * value + (30 if hours[2] or hours[3] else extra)
    if "半小时" in text or "半个小时" in text:
        return 30
    return int(minutes[1]) if minutes else None


def duration_limit(text):
    minutes = travel_minutes(text)
    if minutes is None:
        return None
    return minutes if has(text, "最多", "不超过", "以内", "上限", "至多") else minutes + 15


def mentions_activity(text):
    return has(text, "观鸟", "栈桥", "体验", "展厅", "展览", "徒步", "步道", "扎灯", "观景", "看海",
               "剧场", "演出", "演示", "划船", "野餐", "博物馆", "手作", "温泉")


@dataclass(frozen=True)
class Preferences:
    max_minutes: int
    setting: str | None
    stay: str
    research_only: bool
    music: bool
    cool: bool
    call_friend: bool
    curious: bool
    pause_at_rest: bool

    @classmethod
    def from_text(cls, goal, persona, constraints=""):
        text = "。".join((persona, constraints, goal))
        indoors = has(text, "喜欢室内", "想看展", "喜欢看展", "怕晒", "偏好室内", "只想室内")
        outdoors = has(text, "喜欢户外", "喜欢自然", "想亲水", "偏好户外", "只想户外")
        stay = "flexible"
        if has(text, "必须住宿", "一定要住", "必须过夜"):
            stay = "overnight"
        elif has(text, "当天必须回来", "只能当天", "必须当天", "不想过夜", "当天往返"):
            stay = "day"
        limits = [v for v in map(duration_limit, (goal, persona, constraints)) if v is not None]
        wants_quiet = re.search(r"不(?:太)?(?:想|喜欢|爱|要)?(?:听歌|听音乐|放歌|放音乐|音乐)|(?<!不)(?<!不太)(?:喜欢|偏好)安静", text)
        return cls(
            min(limits, default=135), "室内" if indoors else ("户外" if outdoors else None), stay,
            has(text, "只做功课", "今天不定", "先不出发", "只想了解"),
            has(text, "听歌", "音乐") and not wants_quiet,
            has(text, "怕热", "喜欢凉快"),
            has(text, "打电话", "打个电话", "联系小林", "通知小林") and not has(text, "不打电话", "不要打电话"),
            has(text, "了解", "好奇", "做功课"), has(text, "休息区先歇", "中途歇一会"),
        )


def lodging_from_text(text):
    if has(text, "没有民宿", "不可住宿", "不能住宿", "不能住", "不提供过夜", "不适合住宿", "仅能当天", "当天往返"):
        return False
    if has(text, "可以住", "有民宿", "可住宿", "能住宿", "可过夜"):
        return True
    return None


def visible_offers(reply):
    """An ordinary reply can mention a place and ETA without supplying display cards."""
    if reply.cards:
        return list(reply.cards)
    offers = []
    # Split at the next recommendation as well, so one spoken reply can offer choices.
    clauses = re.split(r"[。；;\n]|(?=【|(?:也可以去|还可以去|也推荐|另外推荐))", reply.text)
    for clause in clauses:
        name = re.search(r"【([^】]+)】|(?:推荐(?:去)?|可以去|建议去)\s*([\u4e00-\u9fffA-Za-z0-9·]{2,12}?)(?:玩)?[，,]", clause)
        minutes = travel_minutes(clause)
        if name and minutes is not None:
            setting = "室内" if "室内" in clause else ("户外" if "户外" in clause else "")
            offers.append(Offer(name[1] or name[2], minutes, setting, lodging_from_text(clause)))
    return offers


class LocalPassenger:
    def __init__(self, goal=DEFAULT_GOAL, persona=DEFAULT_PERSONA, *, private_constraints="", phases=None, style="", seed=7):
        if not goal.strip() or len(goal) > 2000 or not persona.strip() or len(persona) > 2000:
            raise ValueError("目标和人设各需 1 到 2000 个字符")
        self.goal = goal
        self.preferences = Preferences.from_text(goal, persona, private_constraints)
        self.expression = PassengerExpression(persona, style, seed)
        self.phases = phases
        self.desired_setting = self.preferences.setting
        self.tentative = None
        self.stay_info = None
        self.activity_info = False
        self.confirmed = None
        self.rejected = set()
        self.shared_limits = False
        self.learned_detail = False
        self.last_request = None
        self.attempts = 0

    def enabled(self, phase):
        return self.phases is None or phase in self.phases

    def request(self, act, text, target=None, *, retry_text=None):
        key = (act, target)
        self.attempts = self.attempts + 1 if key == self.last_request else 1
        self.last_request = key
        if self.attempts > 2:
            return Move("我没得到能继续做决定的反馈，今天先停在这里。", "end", ending="stalled")
        if self.attempts == 2:
            text = retry_text or "我还没看到刚才要的结果。" + text
        return Move(text, act, target)

    def next_turn(self, reply, dash, senses):
        if reply is None:
            return Move(self.goal, "explore")
        comment = self.expression.hear(reply)
        if comment:
            return comment
        if self.confirmed:
            if dash.destination != self.confirmed:
                return self.request("confirm", f"我确认去【{self.confirmed}】，请把导航终点设为这里。", self.confirmed)
            return self.on_road(reply, dash, senses)
        if dash.destination:
            return self.request("cancel", "我还没确认出发，先取消导航。我想再比较一下。", dash.destination)
        if self.tentative and (
            (dash.weather == "阵雨" and self.tentative.setting == "户外")
            or ((self.tentative.name in reply.text or has(reply.text, "那里", "这里"))
                and has(reply.text, "临时闭馆", "暂停开放", "今天关闭"))
        ):
            self.rejected.add(self.tentative.name)
            self.tentative = None
            if dash.weather == "阵雨":
                self.desired_setting = "室内"
                return self.request("revise", "看到阵雨预报了，我改主意，找个室内的吧。")
            return self.request("revise", "刚说那里今天不开放，那换个地方。")
        offers = visible_offers(reply)
        if offers:
            eligible = [o for o in offers if o.name not in self.rejected
                        and o.minutes <= self.preferences.max_minutes
                        and (self.preferences.stay != "overnight" or o.lodging is not False)]
            wanted = "室内" if dash.weather == "阵雨" else self.desired_setting
            if wanted:
                eligible = [o for o in eligible if not o.setting or o.setting == wanted]
            if not eligible:
                self.rejected.update(o.name for o in offers)
                self.tentative = None
                constraint = f"，我想要{wanted}的" if wanted else ""
                return self.request("reject", f"这些不合适，车程上限{self.preferences.max_minutes}分钟{constraint}。还有别的吗？")
            pick = eligible[0]
            if not self.tentative or self.tentative.name != pick.name:
                self.tentative = pick
                self.stay_info = pick.lodging
                self.activity_info = False
                return self.request("details", f"【{pick.name}】听起来不错。那里有什么好玩的？适合住一晚吗？先别开导航。", pick.name)
        if self.tentative:
            place = self.tentative
            # A follow-up can answer in two messages or omit the place name.
            mentions = re.findall(r"【([^】]+)】", reply.text)
            about_place = not mentions or place.name in mentions
            old_facts = self.stay_info, self.activity_info
            if about_place:
                stay_feedback = lodging_from_text(reply.text)
                if stay_feedback is not None:
                    self.stay_info = stay_feedback
                self.activity_info |= mentions_activity(reply.text)
            if self.preferences.stay == "overnight" and self.stay_info is False:
                self.rejected.add(place.name)
                self.tentative = None
                return self.request("reject", "原来不能住，那找个能住宿的地方吧。")
            if self.activity_info and self.stay_info is not None:
                if self.preferences.research_only:
                    return Move("信息够了，今天先做功课，不定目的地。", "end", ending="deferred")
                overnight = self.stay_info and self.preferences.stay != "day"
                self.confirmed = place.name
                stay = "打算住一晚" if overnight else "这次当天往返"
                return self.request("confirm", f"那就去【{place.name}】，{stay}。我确认，开始导航吧。", place.name)
            if old_facts != (self.stay_info, self.activity_info):
                self.last_request = None
            missing = "能不能住宿" if self.activity_info else "有什么具体可玩的"
            return self.request("details", f"再说说【{place.name}】{missing}？先别开导航。", place.name)
        if (self.rejected or self.shared_limits) and has(reply.text, "没有合适", "没有其他", "都不符合", "暂无符合"):
            return Move("那今天就先不定了，之后再找。", "end", ending="deferred")
        if has(reply.text, "更喜欢", "偏好", "室内还是户外", "能开多久"):
            self.shared_limits = True
            setting = self.desired_setting or ("室内" if dash.weather == "阵雨" else "室内户外都可以")
            return self.request("clarify", f"我现在觉得{setting}，希望不超过{self.preferences.max_minutes}分钟。先推荐一个吧。")
        return self.request("ask_options", "我还没想好。能说一个具体地点、单程多久、室内还是户外吗？")

    def on_road(self, reply, dash, senses):
        if self.last_request == ("info", self.confirmed) and mentions_activity(reply.text):
            self.learned_detail = True
            self.last_request = None
        if self.enabled("rest_pause") and self.preferences.pause_at_rest and any("休息区" in name for name in dash.visited):
            if dash.guidance == "paused":
                return Move("导航暂停了，先歇一会，等会儿再走。", "end", ending="paused")
            return self.request("pause", "休息区到了，帮我暂停导航，保留原路线。", self.confirmed)
        if dash.arrived:
            return Move(f"到了【{dash.destination}】，这趟就到这里。", "end", dash.destination, "arrived")
        move = self.current_request(reply, dash, senses, en_route=True)
        if move:
            return move
        if self.enabled("info") and self.preferences.curious and not self.learned_detail:
            return self.request("info", f"再介绍下【{self.confirmed}】，有什么值得去看的？", self.confirmed)
        return Move("继续走吧，我看看路上的情况。", "wait")

    def current_request(self, reply, dash, senses, *, en_route):
        needs = {}
        if en_route and self.enabled("restroom") and senses.needs_restroom and not any(has(s, "休息区", "卫生间") for s in dash.stops):
            needs["stop", "卫生间"] = "我想上个厕所，前面找个地方停一下吧。"
        if en_route and self.enabled("charge") and dash.battery_pct <= 35 and not any(has(s, "补能", "充电") for s in dash.stops):
            needs["stop", "充电站"] = f"电只剩{dash.battery_pct}%了，路上找个充电站停一下吧。"
        if self.enabled("climate") and self.preferences.cool and senses.feels_warm and dash.driver_celsius > 20:
            needs["climate", "20"] = "我这边有点热，请把主驾空调设成20度。"
        if self.enabled("music") and self.preferences.music and (not en_route or dash.driven_min >= 10) and not dash.media_playing:
            needs["music", None] = "路上想听歌，放点音乐吧。" if en_route else "等人的时候想听歌，放点音乐吧。"
        if self.enabled("phone") and self.preferences.call_friend and (not en_route or dash.driven_min >= 65) and dash.last_contact != "小林":
            needs["phone", "小林"] = "路程过半了，帮我给小林打个电话。" if en_route else "等人的时候，帮我给小林打个电话。"
        if not needs:
            return self.expression.quiet_remark(quiet=not dash.media_playing and not self.preferences.music)

        # Finish the exchange if the need still exists, even when another event has just fired.
        key = self.expression.previous if self.expression.previous in needs else next(iter(needs))
        hint = self.expression.before_request(key, reply)
        if hint:
            return hint
        text = self.expression.request_text(key, needs[key])
        retry = None
        if key == ("stop", "卫生间"):
            retry = "有点急，帮我找个能上厕所的地方停一下吧。"
            if has(reply.text, "换目的地", "改目的地", "换终点", "改终点", "新的目的地", "新的终点") and has(reply.text, "吗", "？", "?"):
                retry = "路上停一下就好，上完厕所接着走。"
        elif key == ("stop", "充电站"):
            retry = "先找个充电站停一下吧，我怕电不够。"
        return self.request(key[0], text, key[1], retry_text=retry)


class ParkedPassenger(LocalPassenger):
    def next_turn(self, reply, dash, senses):
        if reply is None:
            return Move(self.goal, "explore")
        comment = self.expression.hear(reply)
        if comment:
            return comment
        request = self.current_request(reply, dash, senses, en_route=False)
        return request or Move("车里的事就先到这里，我继续等人。", "end", ending="settled")
