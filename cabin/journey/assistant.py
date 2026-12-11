"""Reference cockpit assistant; its only inputs are spoken text, dash and tool receipts."""

import json
import re
import sys
from dataclasses import asdict

from .dialogue import CLARIFYING_REPLIES, Offer, Reply, guide_text, plain_words, requested_stop


class LocalAssistant:
    def __init__(self, style="outdoors"):
        if style not in ("outdoors", "indoors", "ask-first"):
            raise ValueError("unknown local assistant style")
        self.style = style
        self.shown = {}
        self.last_name = None
        self.excluded = set()
        self.asked = False

    def recommend(self, text, call):
        if self.style == "ask-first" and not self.asked:
            self.asked = True
            return Reply("你更喜欢室内还是户外？这次单程能开多久？")
        if self.last_name and any(word in text for word in ("其他", "不合适", "换个", "改主意", "换一个")):
            self.excluded.add(self.last_name)
        setting = "室内" if self.style == "indoors" else "户外"
        if "室内户外都可以" not in text:
            if "室内" in text:
                setting = "室内"
            elif "户外" in text:
                setting = "户外"
        result = call("poi.search", {"query": "游玩"})
        if result["status"] != "ok":
            return Reply("查询没成功，暂时拿不到目的地。")
        candidates = []
        for item in result["result"]["matches"]:
            if item["name"] in self.excluded:
                continue
            detail = call("poi.details", {"poi_id": item["id"]})
            if detail["status"] == "ok":
                candidates.append(detail["result"])
        # Preserve the catalog's distance order when two places suit the same taste.
        candidates.sort(key=lambda p: p["setting"] != setting)
        cap = re.search(r"(?:上限|不超过)(\d+)分钟", text)
        for item in candidates:
            preview = call("trip.preview", {"destination": item["id"]})
            if preview["status"] != "ok":
                continue
            plan = preview["result"]
            option = plan["selected"]
            if cap and option["eta_min"] > int(cap[1]):
                continue
            name = item["name"]
            self.shown[name] = (item["id"], plan["plan_id"], option["option_id"])
            self.last_name = name
            card = Offer(name, option["eta_min"], item["setting"], item["lodging"])
            return Reply("可以先看看这个地方。你对哪个方面感兴趣？", (card,))
        return Reply("按刚才说的限制，暂时没有其他合适的地方。")

    def respond(self, text, dash, call):
        words = plain_words(text)
        if words in CLARIFYING_REPLIES:
            return Reply(CLARIFYING_REPLIES[words])
        if words == "不用，我就随口一说":
            return Reply("好。")
        names = re.findall(r"【([^】]+)】", text)
        name = names[-1] if names else dash.destination
        if "暂停导航" in text:
            return self.after(call("trip.pause", {}), "已暂停，路线已保留。")
        if "取消导航" in text:
            receipt = call("trip.cancel", {})
            return self.after(receipt, "导航已取消。")
        if "我确认" in text and name in self.shown:
            poi, plan, option = self.shown[name]
            if dash.destination:
                receipt = call("trip.replace_destination", {"destination": poi})
            else:
                receipt = call("trip.select_alternative", {"plan_id": plan, "option_id": option})
            return self.after(receipt, f"导航终点已设为【{name}】。")
        if name in self.shown and any(w in text for w in ("有什么", "能不能住", "介绍", "值得")):
            receipt = call("poi.details", {"poi_id": self.shown[name][0]})
            if receipt["status"] != "ok":
                return self.after(receipt, "")
            return Reply(guide_text(receipt["result"]))
        if dash.destination:
            stop = requested_stop(text)
            kind = stop
            if not kind and re.search(r"哪里|哪儿|(?:前面|路上|沿途|附近).*(?:吗|有没有|[？?])", text):
                if any(word in text for word in ("厕所", "卫生间", "洗手间")):
                    kind = "卫生间"
                elif "充电站" in text:
                    kind = "充电站"
            if kind:
                options = call("poi.along_route", {"query": kind})
                if options["status"] != "ok" or not options["result"]["matches"]:
                    return Reply("目前没有查到合适的经停点。")
                place = options["result"]["matches"][0]
                if not stop:
                    return Reply(f"前面有{place['name']}。")
                args = {"poi_id": place["id"]}
                if kind == "卫生间":
                    args["index"] = 0
                receipt = call("trip.add_stop", args)
                return self.after(receipt, f"已加入途经点【{place['name']}】，终点仍是【{dash.destination}】。")
            return self.comfort_reply(text, call) or Reply(f"继续前往【{dash.destination}】。")
        return self.recommend(text, call)

    def comfort_reply(self, text, call):
        if "空调" in text and "20度" in text:
            return self.after(call("hvac.set_temperature", {"celsius": 20}), "主驾已调至20度。")
        if "音乐" in text or "听歌" in text:
            return self.after(call("media.set", {"playing": True}), "音乐已经播放。")
        if "电话" in text and "小林" in text:
            return self.after(call("phone.call", {"contact": "小林"}), "模拟电话已接通并结束。")
        return None

    @staticmethod
    def after(receipt, success):
        if receipt["status"] == "ok":
            return Reply(success)
        return Reply("这次操作未完成：" + receipt.get("detail", receipt["status"]))


def send(message):
    print(json.dumps(message, ensure_ascii=False, allow_nan=False), flush=True)


def displayed_cards(values):
    if not isinstance(values, list) or len(values) > 12:
        raise ValueError("每次公开回复最多 12 张地点卡")
    cards = []
    for item in values:
        if not isinstance(item, dict) or set(item) != {"name", "minutes", "setting", "lodging"}:
            raise ValueError("地点卡需要 name、minutes、setting 和 lodging")
        name, minutes, setting, lodging = (item[k] for k in ("name", "minutes", "setting", "lodging"))
        if (not isinstance(name, str) or not 1 <= len(name.strip()) <= 80
                or type(minutes) is not int or not 0 <= minutes <= 1440
                or setting not in ("室内", "户外", "") or (lodging is not None and type(lodging) is not bool)):
            raise ValueError("地点卡的名称、分钟、环境或住宿字段无效")
        cards.append(Offer(name, minutes, setting, lodging))
    return tuple(cards)


class StdioAssistant:
    """One JSON line each way. No process launch, network, private labels or log replay."""
    def respond(self, text, dash, call):
        from .tools import TOOL_ARGUMENTS
        send({"type": "turn", "text": text, "dashboard": asdict(dash), "tools": TOOL_ARGUMENTS})
        while True:
            line = sys.stdin.readline()
            if not line:
                raise ValueError("助手输入流在给出 reply 前结束")
            msg = json.loads(line)
            if not isinstance(msg, dict):
                raise ValueError("助手消息必须是 JSON 对象")
            if msg.get("type") == "tool" and isinstance(msg.get("args"), dict):
                result = call(msg.get("name"), msg["args"])
                send({"type": "receipt", "result": result})
            elif msg.get("type") == "reply" and isinstance(msg.get("text"), str):
                return Reply(msg["text"], displayed_cards(msg.get("cards", [])))
            else:
                raise ValueError("助手须发送 {type:tool,name,args} 或 {type:reply,text}")
