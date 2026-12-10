"""Chromium regression for replaying actual offline run artifacts in the workbench."""

import argparse
import json
import sys
import tempfile
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from browser_experiments import run, serve
from cabin.audio.config import read_config
from cabin.audio.fixtures import FIXTURES
from cabin.audio.pcm import describe, read_wav
from cabin.audio.runner import run_audio
from cabin.journey.assistant import LocalAssistant
from cabin.journey.passenger import LocalPassenger
from cabin.journey.runner import run_journey
from cabin.tasks.service import catalog, run_task
from cabin.users.runtime import run_user


def old_reports(folder):
    library = catalog()
    script = next(s for s in library["examples"] if s["id"] == "weekend-open")
    script["events"][0]["when"]["value"] = 6
    _, rain = run_task(script)
    _, exit_trip = run_task(script, persona="只做功课，今天先不出发")
    _, early = run_task(script, assistant="premature")
    _, journey = run_journey(LocalPassenger(), LocalAssistant())
    audio_dir = ROOT / "examples" / "assistants"
    pcm = read_wav(audio_dir / "set-temperature.wav")
    native = read_config(audio_dir / "native.json")
    runs = [run_audio(read_config(audio_dir / name), pcm) for name in ("cascade.json", "native.json")]

    def false_success(start):
        # The host rejects the real call for the unknown seat. The adapter still claims success.
        yield {"type": "tool", "name": "hvac.set_temperature", "args": {"celsius": 20}}
        yield {"type": "claim", "text": "已经设为二十度。"}
        yield {"type": "audio", "pcm": b"\0\0"}
        yield {"type": "done"}

    def expired_plan(start):
        receipt = yield {"type": "tool", "name": "trip.preview", "args": {"destination": "reed_lake"}}
        plan = receipt["result"]["result"]
        yield {"type": "tool", "name": "trip.start", "args": {"destination": "lantern_house"}}
        yield {"type": "tool", "name": "trip.select_alternative", "args": {
            "plan_id": plan["plan_id"], "option_id": plan["alternatives"][0]["option_id"]}}
        yield {"type": "audio", "pcm": b"\0\0"}
        yield {"type": "done"}

    with patch.dict(FIXTURES["a2a"], {"test-claim": false_success, "test-expired": expired_plan}):
        stale = run_audio({**native, "a2a": "test-expired"}, pcm)
        lie = run_audio({**native, "a2a": "test-claim"}, pcm, seat="unknown")
    audio = {"schema": "cabin.audio.v1", "clock": "event_order", "seat": "driver",
             "input_audio": describe(pcm), "runs": runs}
    documents = {"rain": rain, "exit": exit_trip, "early": early, "journey": journey,
                 "audio": audio, "claim": {**audio, "seat": "unknown", "runs": [lie]},
                 "stale": {**audio, "runs": [stale]}}
    documents["failed-tts"] = json.loads((ROOT / "examples/experiments/failed-tts-run.json").read_text())
    documents["legacy"] = json.loads((ROOT / "tests/fixtures/replay-legacy-task-v1.json").read_text())
    recording = json.loads((ROOT / "examples/users/recording.json").read_text())
    documents["snapshot"] = run_user({"user": recording, "assistant": "native"})
    for key, item in documents.items():
        (folder / (key + ".json")).write_text(json.dumps(item, ensure_ascii=False), encoding="utf-8")
    return documents


def imports(page, url, folder, docs):
    page.goto(url + "/replay")
    ui = page.locator

    def open_file(key):
        with page.expect_file_chooser() as picker:
            page.get_by_role("button", name="打开报告文件").click()
        picker.value.set_files(folder / (key + ".json"))
        expect(ui("#run-a option:checked")).to_contain_text(key + ".json")
        expect(ui("#replay-content")).to_be_visible()

    open_file("rain")
    revised = next(t for t in docs["rain"]["turns"] if t["user"]["act"] == "revise")
    ui("#turn").select_option(str(revised["turn"]))
    expect(ui("#timeline")).to_contain_text("乘员 · 改口")
    expect(ui("#timeline")).to_contain_text("rain-update")
    ui("#clock").select_option("minute")
    ui("#time").fill(str(revised["before"]["minute"]))
    ui("#seek").click()
    expect(ui("#timeline")).to_contain_text(revised["user"]["text"])
    confirm = next(t for t in docs["rain"]["turns"] if t["user"]["act"] == "confirm")
    ui("#turn").select_option(str(confirm["turn"]))
    expect(ui("#timeline")).to_contain_text("授权后执行")
    expect(ui("#timeline .event-list table")).to_contain_text("trip.destination")
    expect(ui("#timeline .event-list table")).to_contain_text("lantern_house")

    open_file("exit")
    expect(ui("#outcomes")).to_contain_text("通过")
    expect(ui("#outcomes")).to_contain_text("合法零写入")
    open_file("early")
    expect(ui("#outcomes")).to_contain_text("失败")
    ui("#outcomes .jump-link").first.click()
    expect(ui("#timeline [aria-current=true]")).to_contain_text("不应执行")
    expect(ui("#timeline [aria-current=true]")).to_contain_text("trip.start")
    open_file("legacy")
    expect(ui("#outcomes")).to_contain_text("2 笔车机提交")
    ui("#turn").select_option("2")
    expect(ui("#timeline .event-list table")).to_contain_text("climate.driver")
    open_file("snapshot")
    expect(ui("#audio")).to_contain_text("38240 样本")
    expect(ui("#audio audio")).to_have_count(1)
    open_file("journey")
    expect(ui("#outcomes")).to_contain_text("journey.v1")
    expect(ui("#timeline")).to_contain_text(docs["journey"]["turns"][0]["user"]["text"])

    open_file("claim")
    expect(ui("#outcomes")).to_contain_text("未达成")
    expect(ui("#outcomes")).to_contain_text("0 笔车机提交")
    expect(ui("#timeline")).to_contain_text("执行被拒")
    expect(ui("#timeline")).to_contain_text("声明发出时尚无车机提交")
    expect(ui("#timeline")).to_contain_text("不应执行 · 权限或工具边界")
    open_file("failed-tts")
    expect(ui("#outcomes")).to_contain_text("运行失败")
    expect(ui("#outcomes")).to_contain_text("1 笔车机提交")
    expect(ui("#timeline")).to_contain_text("助手完成声明 · 文本")
    expect(ui("#audio")).to_contain_text("运行器没有收到输出 PCM")
    open_file("stale")
    expect(ui("#outcomes")).to_contain_text("1 笔车机提交")
    expect(ui("#timeline")).to_contain_text("结果已失效")
    expect(ui("#timeline")).to_contain_text("stale_plan")
    expect(ui("#timeline .event-list table")).to_have_count(1)
    open_file("audio")
    expect(ui("#timeline article")).to_have_count(2)
    expect(ui("#audio")).to_contain_text("真实语音听感未采集")
    ui("#clock").select_option("frame")
    ui("#time").fill("50")
    ui("#seek").click()
    expect(ui("#timeline article").first.locator("[aria-current=true]")).to_contain_text("块 2")
    expect(ui("#timeline article").last).to_contain_text("超出该侧的记录范围")
    native = ui("#audio article").last
    expect(native).to_contain_text("时刻未采集")
    native.locator("audio").evaluate("(el) => el.play()")
    assert native.locator("audio").evaluate("(el) => el.duration") > 0
    ui("#time").fill("0")
    ui("#seek").click()
    expect(ui("#timeline article").first.locator("[aria-current=true]")).to_contain_text("样本 [0, 768)")
    expect(ui("#timeline article").last.locator("[aria-current=true]")).to_contain_text("样本 [0, 576)")
    print("雨天旧报告第 %s 轮改口、%s 分钟定位，合法退出 0 笔，越权与假成功分列。固定录音两侧逐块定位并播放。"
          % (revised["turn"], revised["before"]["minute"]))


def history(page, url, folder):
    ui = page.locator
    page.goto(url)
    page.get_by_role("link", name="任务剧本工作台").click()
    page.get_by_role("link", name="实验运行台").click()
    expect(ui("#setup")).to_be_enabled()

    def replay():
        ui("#report").get_by_role("link", name="评测与回放").click()
        expect(ui("#replay-content")).to_be_visible()

    def saved(row):
        response = page.request.get(url + "/api/experiments/runs/" + row["run_id"])
        assert response.ok
        return response.json()

    def locate(key, value):
        ui("#clock").select_option(key)
        ui("#time").fill(str(value))
        ui("#seek").click()

    page.get_by_role("button", name="添加对照助手").click()
    pair = run(page, 2)
    original = [saved(row) for row in pair]
    page.reload()
    ui("#history button").filter(has_text=pair[0]["run_id"][:12]).click()
    expect(ui("#identity")).to_contain_text(pair[0]["run_id"])
    replay()
    expect(ui("#replay-status")).to_contain_text("固定录音 A/B")
    expect(ui("#outcomes article")).to_have_count(2)
    expect(ui("#run-b")).to_have_value(pair[1]["run_id"])
    for i, report in enumerate(original):
        audio = ui("#audio article").nth(i)
        first = next(e for e in report["timeline"] if e["kind"] == "audio.output.first_chunk")
        metric = audio.locator(".metric > div").filter(has_text="首块 PCM 到达宿主")
        expect(metric).to_contain_text(f'{first["elapsed_ms"]:g} ms')
        expect(metric).to_contain_text("收到输入后")
        expect(audio.locator(".metric > div").filter(has_text="首个有效答复")).to_contain_text("未采集")
        expect(audio.locator(".metric > div").filter(has_text="口头确认")).to_contain_text("未采集")
    input_player = ui("#audio article").first.locator("audio").first
    input_player.evaluate("(el) => el.play()")
    assert abs(input_player.evaluate("(el) => el.duration") - 38240 / 16000) < 0.001
    commit = next(e for e in original[0]["timeline"] if e["kind"] == "tool.commit")
    locate("order", commit["order"])
    expect(ui("#timeline article").first.locator("[aria-current=true]")).to_contain_text("climate.driver")
    locate("ms", commit["elapsed_ms"])
    expect(ui("#timeline article").first.locator("[aria-current=true]")).to_contain_text(f'{commit["elapsed_ms"]:g} ms')
    locate("frame", 0)
    expect(ui("#timeline article").first.locator("[aria-current=true]")).to_contain_text("样本 [0, 768)")
    expect(ui("#timeline article").last.locator("[aria-current=true]")).to_contain_text("样本 [0, 576)")
    page.screenshot(path=str(folder / "fixed-ab-replay.png"), full_page=True)
    locate("frame", 50)
    expect(ui("#timeline article").first.locator("[aria-current=true]")).to_contain_text("块 2")
    expect(ui("#timeline article").last).to_contain_text("超出该侧的记录范围")
    page.get_by_text("按完整 run ID 打开", exact=True).click()
    ui("#id-a").fill(pair[1]["run_id"])
    ui("#id-b").fill(pair[0]["run_id"])
    ui("#lookup-runs button").click()
    page.reload()
    expect(ui("#run-a")).to_have_value(pair[1]["run_id"])
    expect(ui("#run-b")).to_have_value(pair[0]["run_id"])
    ui("#outcomes article").first.get_by_role("link", name="返回实验详情").click()
    expect(ui("#identity")).to_contain_text(pair[1]["run_id"])
    expect(ui("#setup")).to_be_enabled()
    ui("#scene").select_option("task/weekend-open")
    page.get_by_role("button", name="添加对照助手").click()
    page.get_by_label("文本助手").nth(0).select_option("ask-first")
    page.get_by_label("文本助手").nth(1).select_option("premature")
    rows = run(page, 2)
    dynamic = saved(rows[0])
    replay()
    expect(ui("#replay-status")).to_contain_text("动态运行")
    expect(ui("#outcomes article").first).to_contain_text("通过")
    effective = ui("#audio article").first.locator(".metric > div").filter(has_text="首个有效答复")
    expect(effective).to_contain_text("原评分核验了本轮")
    expect(ui("#outcomes article").last).to_contain_text("尚未确认终点")
    revised = next(t for t in dynamic["turns"] if t["user"]["act"] == "revise")
    locate("minute", revised["before"]["minute"])
    expect(ui("#timeline article").first).to_contain_text(revised["user"]["text"])
    expect(ui("#timeline article").first).to_contain_text("rain-update")
    page.screenshot(path=str(folder / "rain-replay.png"), full_page=True)
    ui("#outcomes article").last.locator(".jump-link").first.click()
    expect(ui("#timeline article").last.locator("[aria-current=true]")).to_contain_text("不应执行")

    # A delivery-order fixture retains a real query response and all original commits.
    # Only its delivery crosses the turn boundary. The synchronous runner never fabricates late samples.
    delayed = deepcopy(dynamic)
    trace = delayed["timeline"]
    receipt = next(e for e in trace if e["kind"] == "tool.receipt")
    trace.remove(receipt)
    first_turn = receipt["turn"]
    later = next(e for e in trace if e["turn"] and e["turn"] > first_turn and e["kind"] == "assistant.reply")
    receipt["turn"] = later["turn"]
    trace.insert(trace.index(later), receipt)
    for order, event in enumerate(trace, 1):
        event["order"] = order
    path = folder / "delayed-receipt.json"
    path.write_text(json.dumps(delayed, ensure_ascii=False), encoding="utf-8")
    ui("#report-file").set_input_files(path)
    expect(ui("#run-a option:checked")).to_contain_text("delayed-receipt.json")
    ui("#turn").select_option(str(later["turn"]))
    expect(ui("#timeline")).to_contain_text("晚到回执 · 对应第 " + str(first_turn) + " 轮请求")

    page.get_by_role("link", name="实验运行台").click()
    expect(ui("#setup")).to_be_enabled()
    page.get_by_label("LLM · 对话与工具").select_option("fixture.reply-only")
    no_write = run(page, 1)
    replay()
    expect(ui("#outcomes")).to_contain_text("未达成")
    expect(ui("#outcomes")).to_contain_text("0 笔车机提交")
    expect(ui("#timeline")).to_contain_text("声明发出时尚无车机提交")
    saved_ids = {row["run_id"] for row in page.request.get(url + "/api/experiments/runs").json()["runs"]}
    assert saved_ids == {r["run_id"] for r in [*pair, *rows, *no_write]}
    print("历史 A/B", pair[0]["run_id"], pair[1]["run_id"], "输入", original[0]["recording"]["input"]["sha256_pcm"])
    print("历史文本", rows[0]["run_id"], rows[1]["run_id"], "改口", revised["turn"], "轮",
          revised["before"]["minute"], "模拟分钟。完成声明反例", no_write[0]["run_id"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium", help="本机 Chromium 可执行文件")
    parser.add_argument("--artifacts", type=Path, help="保留本次验收的截图与运行证据")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        folder = (args.artifacts or Path(temp)).resolve()
        folder.mkdir(parents=True, exist_ok=True)
        docs = old_reports(folder)
        with serve(Path(temp)) as url:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(executable_path=args.chromium,
                                             args=["--disable-gpu", "--disable-background-networking"])
                page = browser.new_page(locale="zh-CN", viewport={"width": 1280, "height": 900})
                errors, remote = [], []
                page.on("pageerror", lambda err: errors.append(str(err)))

                def local(route):
                    if route.request.url.startswith((url + "/", "blob:" + url + "/")):
                        route.continue_()
                    else:
                        remote.append(route.request.url)
                        route.abort()

                page.route("**/*", local)
                history(page, url, folder)
                imports(page, url, folder, docs)
                for width in (1280, 390):
                    page.set_viewport_size({"width": width, "height": 900})
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
                assert not remote and not errors, (remote, errors)
                print(f"Chromium {browser.version}，1280/390 px，页面异常 {len(errors)}，外部请求 {len(remote)}。")
                browser.close()


if __name__ == "__main__":
    main()
