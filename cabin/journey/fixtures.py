"""Opt-in, fictional driving corridor. Coordinates are metres from the same origin."""

from ..domain import DomainError

from .places import PLACES


GUIDE = {
    "reed_lake": {"setting": "户外", "lodging": True, "detail": "栈桥旁有观鸟屋，傍晚开放。"},
    "lantern_house": {"setting": "室内", "lodging": False, "detail": "展厅可以体验扎灯，下午有演示。"},
    "cloud_terrace": {"setting": "户外", "lodging": False, "detail": "步道尽头是观景台，雨天台阶较滑。"},
}


def place_simulated_call(args, state):
    if args != {"contact": "小林"}:
        raise DomainError("unknown_demo_contact", "模拟通讯录仅有虚构联系人小林。")
    phone = {"last_contact": "小林", "calls": state["phone"]["calls"] + 1}
    return {"phone": phone}, {"contact": "小林", "outcome": "模拟通话已结束"}
