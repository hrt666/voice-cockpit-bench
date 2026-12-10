"""Optional real-browser smoke test. Runtime and ordinary unittest use only the standard library."""

import argparse
import json
import re
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def check(browser, url, folder):
    page = browser.new_page(viewport={"width": 1280, "height": 900}, locale="zh-CN")
    errors, remote = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def local(route):
        if route.request.url.startswith(url + "/"):
            route.continue_()
        else:
            remote.append(route.request.url)
            route.abort()

    page.route("**/*", local)
    page.goto(url + "/")
    page.get_by_role("link", name="任务剧本工作台").click()
    ui = page.locator
    expect(ui("#workspace")).to_be_enabled()
    expect(ui("#goal")).to_have_value(re.compile("开车两小时"))
    ui("#title").fill("周末雨天 · 浏览器验收")
    ui("#goal").fill("我想找个开车两小时左右的地方玩，住宿当天再决定。")
    ui("#constraints").fill("单程不超过130分钟。")
    threshold = page.get_by_label("触发值", exact=True)
    threshold.fill("-1")
    page.get_by_role("button", name="校验剧本").click()
    expect(ui("#status")).to_contain_text("events[0].when.value")
    threshold.fill("6")
    page.get_by_role("button", name="校验剧本").click()
    expect(ui("#status")).to_contain_text("校验通过")
    page.get_by_role("button", name="保存到浏览器").click()
    expect(ui("#status")).to_contain_text("已保存到本浏览器")
    key = ui("#library").input_value()
    page.reload()
    expect(ui("#workspace")).to_be_enabled()
    ui("#library").select_option(key)
    expect(ui("#title")).to_have_value("周末雨天 · 浏览器验收")
    expect(threshold).to_have_value("6")

    with page.expect_download() as download:
        page.get_by_role("button", name="导出 JSON").click()
    path = folder / "edited.json"
    download.value.save_as(path)
    script = json.loads(path.read_text())
    assert script["passenger"]["private_constraints"] == "单程不超过130分钟。"
    assert script["events"][0]["when"]["value"] == 6
    with page.expect_file_chooser() as chooser:
        page.get_by_role("button", name="导入剧本").click()
    chooser.value.set_files(path)
    expect(ui("#library")).to_have_value(re.compile(r"^import/"))
    page.get_by_role("button", name="运行剧本").click()
    expect(ui("#outcome")).to_contain_text("通过 · 抵达已确认的地点")
    expect(ui("#outcome")).to_contain_text("纸灯工坊")
    expect(ui("#timeline .turn[open]")).to_contain_text("乘员改口")
    expect(ui("#timeline .turn[open]")).to_contain_text("rain-update")
    page.get_by_text("建议与事实证据", exact=True).click()
    expect(ui("#information")).to_contain_text("已核对")
    with page.expect_download() as download:
        page.get_by_role("button", name="导出运行报告").click()
    report_path = folder / "report.json"
    download.value.save_as(report_path)
    report = json.loads(report_path.read_text())
    assert script == report["config"]["script"]
    assert report["score"]["commit_count"] == 6
    assert report["turns"][2]["user"]["act"] == "revise"
    cli = subprocess.run([sys.executable, "-B", "-m", "cabin", "journey", "--script", str(path), "--json"],
                         cwd=ROOT, check=True, capture_output=True, text=True, timeout=15)
    assert json.loads(cli.stdout) == report
    page.screenshot(path=str(folder / "workbench-result.png"))

    ui("#assistant").select_option("premature")
    page.get_by_role("button", name="运行剧本").click()
    expect(ui("#outcome")).to_contain_text("失败")
    expect(ui("#reasons")).to_contain_text("未经乘员确认")
    expect(ui("#reasons")).to_contain_text("trip.start")
    ui("#library").select_option("example/parked-wait")
    ui("#assistant").select_option("outdoors")
    page.get_by_role("button", name="运行剧本").click()
    expect(ui("#outcome")).to_contain_text("通过 · 驻车需求已处理")
    expect(ui("#outcome")).to_contain_text("2 笔车机提交")

    ui("#library").select_option(key)
    for width in (1280, 390):
        page.set_viewport_size({"width": width, "height": 900})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
        page.screenshot(path=str(folder / f"workbench-{width}.png"), full_page=True)
    assert not errors and not remote, (errors, remote)
    print(f"Chromium {browser.version} · 表单校验、保存刷新、导入导出、运行和 CLI 报告完全一致。")
    print("第 6 分钟改口，抵达纸灯工坊；提前导航反例失败；驻车提交 2 笔。1280/390 px，无横向溢出。")
    page.close()



def check_users(browser, url, folder):
    page = browser.new_page(viewport={"width": 1280, "height": 900}, locale="zh-CN")
    errors, remote = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def local(route):
        destination = route.request.url
        if destination.startswith((url + "/", "blob:" + url + "/")):
            route.continue_()
        else:
            remote.append(destination)
            route.abort()

    page.route("**/*", local)
    page.goto(url + "/")
    page.get_by_role("link", name="任务剧本工作台").click()
    ui = page.locator
    expect(ui("#workspace")).to_be_enabled()

    def snapshot(button_id, filename):
        with page.expect_download() as downloaded:
            ui("#" + button_id).click()
        path = folder / filename
        downloaded.value.save_as(path)
        return json.loads(path.read_text())

    expect(ui("#user-mode")).to_have_value("dynamic")
    expect(ui("#user-channel option[value=audio]")).to_have_js_property("disabled", True)
    expect(ui("#assistant option[value=native]")).to_have_js_property("disabled", True)
    ui("#assistant").select_option("ask-first")
    def run_text():
        ui("#run").click()
        expect(ui("#result")).to_be_visible()

    ui("#goal").fill("我周末想找个两小时左右能到的地方，留宿还是当天回来都行。")
    hint = ui("#dynamic-options .hint")
    ui("#style").fill("赶时间，说话短一点")
    expect(hint).to_contain_text("匹配「简洁」")
    run_text()
    expect(ui("#outcome")).to_contain_text("纸灯工坊")
    second_turn = ui("#timeline .turn").nth(1)
    second_turn.locator("summary").click()
    expect(second_turn).to_contain_text("室内户外都可以")
    expect(second_turn).not_to_contain_text("我现在觉得")
    ui("#style").fill("像写便笺一样惜字如金。")
    expect(hint).to_contain_text("未匹配到风格，沿用自然措辞")
    run_text()
    expect(ui("#outcome")).to_contain_text("纸灯工坊")
    second_turn.locator("summary").click()
    expect(second_turn).to_contain_text("我现在觉得室内户外都可以")
    ui("#style").fill("说话礼貌客气。")
    run_text()
    expect(ui("#outcome")).to_contain_text("纸灯工坊")
    expect(ui("#timeline .turn[open]")).to_contain_text("劳驾，看到阵雨预报")
    s = snapshot("snapshot-export", "dynamic-snapshot.json")
    assert (s["version"], s["status"], s["report"]["score"]["verdict"]) == ("cabin.user-run.v1", "completed", "passed")
    assert s["report"]["turns"][0]["user"]["text"] == s["report"]["config"]["script"]["passenger"]["goal"]
    ui("#style").fill("像写便笺一样惜字如金。替我给小林打电话。")
    for provider in ("research-fixture", "research-command"):
        ui("#provider").select_option(provider)
        expect(hint).to_contain_text("交给所选用户对端")
        run_text()
        expect(ui("#outcome")).to_contain_text("通过 · 做完功课后不出发")
        expect(ui("#outcome")).to_contain_text("0 笔车机提交")
        second_turn.locator("summary").click()
        expected = "推荐个具体地点。" if provider == "research-command" else "先推荐一个具体地点吧。"
        expect(second_turn).to_contain_text(expected)
        expect(ui("#timeline")).not_to_contain_text("惜字如金")

    ui("#user-mode").select_option("human")
    ui("#library").select_option("example/parked-wait")
    expect(ui("#channel")).to_contain_text("未接入麦克风")
    ui("#run").click()
    expect(ui("#human-dash")).to_contain_text("第 1 轮")
    expect(ui("#human-dash")).to_contain_text("感到热")
    ui("#utterance").fill("我在车里等人，先看看车内情况。")
    ui("#send-turn").click()
    expect(ui("#conversation")).to_contain_text("目前主驾设定为21度")
    ui("#suggestion").select_option("请把主驾空调设成20度。")
    ui("#send-turn").click()
    expect(ui("#human-dash")).to_contain_text("主驾 20 ℃")
    live = snapshot("live-export", "human-live.json")
    assert live["status"] == "awaiting_input" and live["report"] is None
    assert len(live["inputs"]) == 2 and live["observation"]["turn"] == 3
    ui("#utterance").fill("放点音乐吧。")
    ui("#send-turn").click()
    expect(ui("#conversation")).to_contain_text("音乐已经播放")
    ui("#end-choice").select_option("settled")
    ui("#end-turn").click()
    expect(ui("#outcome")).to_contain_text("通过 · 驻车需求已处理")
    expect(ui("#outcome")).to_contain_text("2 笔车机提交")
    h = snapshot("snapshot-export", "human-complete.json")
    assert [t["user"]["act"] for t in h["report"]["turns"]] == ["explore", "climate", "music", "end"]

    ui("#user-mode").select_option("recording")
    expect(ui("#script-panel")).to_be_hidden()
    expect(ui("#user-channel option[value=text]")).to_have_js_property("disabled", True)
    expect(ui("#assistant option[value=outdoors]")).to_have_js_property("disabled", True)
    digests = []
    for assistant in ("cascade", "native"):
        ui("#assistant").select_option(assistant)
        ui("#run").click()
        expect(ui("#audio-summary")).to_contain_text("设温匹配")
        expect(ui("#audio-summary")).to_contain_text("主驾 20 ℃")
        result = snapshot("audio-export", "recording-" + assistant + ".json")
        digests.append(result["recording"]["sha256_pcm"])
        events = [e["kind"] for e in result["report"]["timeline"]]
        assert ("asr.transcript" in events) == (assistant == "cascade")
    assert len(set(digests)) == 1
    for player in ("input-player", "output-player"):
        duration = ui("#" + player).evaluate("""async audio => {
            audio.muted = true;
            await audio.play();
            audio.pause();
            return audio.duration;
        }""")
        assert duration > 0

    ui("#clip").select_option("upload")
    expect(ui("#run")).to_be_disabled()
    unknown = folder / "unknown-input.wav"
    with wave.open(str(unknown), "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", "PCM"))
        out.writeframes(bytes(64))
    ui("#wav").set_input_files(unknown)
    expect(ui("#clip-note")).to_contain_text("PCM 未注册")
    expect(ui("#run")).to_be_disabled()
    ui("#wav").set_input_files(ROOT / "examples/assistants/set-temperature.wav")
    expect(ui("#clip-note")).to_contain_text("已识别")
    expect(ui("#run")).to_be_enabled()
    ui("#seat").select_option("unknown")
    ui("#run").click()
    expect(ui("#audio-summary")).to_contain_text("设温未满足")
    expect(ui("#audio-summary")).to_contain_text("0 笔提交")
    ui("#audio-result summary").click()
    expect(ui("#audio-events")).to_contain_text("unknown_speaker")
    page.screenshot(path=str(folder / "recording-permission.png"), full_page=True)
    page.set_viewport_size({"width": 390, "height": 844})
    for mode in ("recording", "human", "dynamic"):
        ui("#user-mode").select_option(mode)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), mode
    assert not errors and not remote, (errors, remote)
    print("三种用户模式从首页进入。阵雨改口、本地命令与夹具不出发、真人逐轮设温和播放均已核对。")
    print("级联 / 原生输入 PCM 相同，浏览器解码输入与输出。未注册 WAV 禁用，身份未知时零提交。")
    page.close()

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium", help="可选的本机 Chromium 可执行文件")
    parser.add_argument("--artifacts", type=Path, help="保留本次验收的截图、剧本和报告")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        folder = args.artifacts or Path(tmp)
        folder.mkdir(parents=True, exist_ok=True)
        proc = subprocess.Popen([sys.executable, "-B", "-m", "cabin", "serve", "--port", "0",
                                 "--user-config", "examples/users/providers.json"], cwd=ROOT,
                                stdout=subprocess.PIPE, text=True)
        try:
            url = re.search(r"http://127\.0\.0\.1:\d+", proc.stdout.readline()).group()
            with sync_playwright() as pw:
                browser = pw.chromium.launch(executable_path=args.chromium,
                                             args=["--disable-gpu", "--disable-background-networking"])
                check(browser, url, folder)
                check_users(browser, url, folder)
                browser.close()
        finally:
            proc.terminate()
            proc.wait(timeout=5)


if __name__ == "__main__":
    main()
