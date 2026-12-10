"""Offline user adapter example. One public observation in, one passenger decision out."""

import json
import sys

context = json.load(sys.stdin)
reply = context["assistant"]
if reply["cards"]:
    name = reply["cards"][0]["name"]
    decision = {"text": f"【{name}】有什么好玩的？能不能住？"}
elif "过夜" in reply["text"] or "民宿" in reply["text"]:
    decision = {"end": "deferred"}
else:
    short = any(word in context.get("style", "") for word in ("短", "惜字如金"))
    decision = {"text": "推荐个具体地点。" if short else "先推荐一个具体地点吧。"}
print(json.dumps(decision, ensure_ascii=False))
