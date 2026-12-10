"""Real Chromium acceptance from the cockpit homepage. Use --artifacts to keep evidence."""

import argparse
import json
import re
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
import wave

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def serve(folder, port=0):
    proc = subprocess.Popen([sys.executable, "-B", "-m", "cabin", "serve", "--port", str(port),
                             "--runs-dir", str(folder / "db"), "--user-config", "examples/users/providers.json"], cwd=ROOT, stdout=subprocess.PIPE, text=True)
    try:
        line = proc.stdout.readline()
        yield re.search(r"http://127\.0\.0\.1:\d+", line).group()
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def download(page, directory):
    with page.expect_download() as event:
        page.get_by_role("link", name="下载报告 JSON").click()
    target = directory / event.value.suggested_filename
    event.value.save_as(target)
    return json.loads(target.read_text())


def run(page, expected):
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/api/experiments/runs")) as wait:
        page.get_by_role("button", name="运行实验", exact=True).click()
    response = wait.value
    assert response.ok, response.text()
    rows = response.json()["runs"]
    assert len(rows) == expected, rows
    expect(page.locator("#identity")).to_contain_text(rows[0]["run_id"])
    return rows


def expect_blocked_run(page, posts):
    button = page.get_by_role("button", name="运行实验", exact=True)
    expect(button).to_be_disabled()
    before_posts = len(posts)
    before_rows = page.locator("#history button").count()
    button.click(force=True)
    with page.expect_response(lambda r: r.request.method == "GET" and r.url.endswith("/api/experiments/runs")) as wait:
        page.get_by_role("button", name="刷新", exact=True).click()
    assert len(wait.value.json()["runs"]) == before_rows
    assert len(posts) == before_posts, "An invalid form posted an experiment"


def check(browser, folder):
    page = browser.new_page(locale="zh-CN", viewport={"width": 1280, "height": 900})
    ui = page.locator
    errors, remote, run_posts = [], [], []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    with serve(folder) as url:
        def local(route):
            if route.request.method == "POST" and route.request.url == url + "/api/experiments/runs":
                run_posts.append(route.request.url)
            if route.request.url.startswith(url + "/"):
                route.continue_()
            else:
                remote.append(route.request.url)
                route.abort()
        page.route("**/*", local)
        page.goto(url)
        page.get_by_role("link", name="任务剧本工作台").click()
        expect(ui("#workspace")).to_be_enabled()
        ui("#user-mode").select_option("recording")
        ui("#clip").select_option("upload")
        ui("#wav").set_input_files(ROOT / "examples/assistants/set-temperature.wav")
        expect(ui("#clip-note")).to_contain_text("已识别设温夹具")
        ui("#seat").select_option("passenger")
        page.get_by_role("button", name="带入实验运行台").click()
        expect(ui("#setup")).to_be_enabled()
        expect(ui("[name=seat][value=passenger]")).to_be_checked()
        page.get_by_role("button", name="添加对照助手").click()
        expect(page.get_by_label("A2A · 原生音频")).to_be_visible()
        first = run(page, 2)
        cascade = download(page, folder)
        ui("#batch-rows button").nth(1).click()
        expect(ui("#identity")).to_contain_text(first[1]["run_id"])
        native = download(page, folder)
        assert all(r["task"]["status"] == "passed" and len(r["commits"]) == 1 for r in (cascade, native))
        assert cascade["recording"]["input"] == native["recording"]["input"]
        assert cascade["config"]["user"]["spec"]["clip"] == "upload"
        assert cascade["final_state"]["climate"] == {"passenger": 20, "driver": 21}
        assert cascade["comparison"] == native["comparison"] and native["comparison"]["strict_audio"]
        page.get_by_text("阶段时间线", exact=True).click()
        expect(ui("#timeline")).to_contain_text("audio.output.first_chunk")
        expect(ui("#timeline")).not_to_contain_text("asr.transcript")
        page.screenshot(path=str(folder / "fixed-ab.png"), full_page=True)

        page.get_by_label("助手类型").nth(1).select_option("cascade")
        page.get_by_label("TTS · 输出音频").nth(1).select_option("fixture.high-tone")
        before_edit = len(run_posts)
        ids = page.get_by_label("配置标识")
        ids.nth(0).fill("voice-tone-ab")
        ids.nth(1).fill("voice-tone-ab")
        expect(ui("#assistant-error")).to_contain_text("同批助手的 id 必须唯一")
        expect(ids.nth(0)).to_have_attribute("aria-invalid", "true")
        expect(ids.nth(1)).to_have_attribute("aria-invalid", "true")
        expect_blocked_run(page, run_posts)
        for invalid in ("", "Invalid", "-invalid", "a" * 65):
            ids.nth(1).fill(invalid)
            expect(ui("#assistant-error")).to_contain_text("1 至 64")
            expect(ui("#run")).to_be_disabled()
        ids.nth(1).fill("voice-tone-high")
        expect(ui("#assistant-error")).to_be_empty()
        expect(ui("#run")).to_be_enabled()
        assert len(run_posts) == before_edit
        corrected = run(page, 2)
        assert len(run_posts) == before_edit + 1
        assert [r["assistant"] for r in corrected] == ["voice-tone-ab", "voice-tone-high"]

        previous = ui("#recording").input_value()
        ui("#wav").set_input_files({"name": "corrupt.wav", "mimeType": "audio/wav", "buffer": b"RIFFbroken!"})
        expect(ui("#status")).to_contain_text("无效的 PCM WAV")
        expect(ui("#status")).to_contain_text("请重新选择录音种子")
        expect(ui("#recording")).to_have_value("")
        expect(ui("#wav-digest")).to_be_empty()
        expect_blocked_run(page, run_posts)
        assert len(run_posts) == before_edit + 1
        ui("#recording").select_option(previous)
        expect(ui("#run")).to_be_enabled()
        before_retry = len(run_posts)
        only_tts = run(page, 2)
        assert len(run_posts) == before_retry + 1
        assert only_tts[0]["batch_id"] != corrected[0]["batch_id"]
        assert all(r["input"]["recording_id"] == previous for r in only_tts)
        ui("#batch-rows button").nth(1).click()
        expect(ui("#identity")).to_contain_text(only_tts[1]["run_id"])
        high = download(page, folder)
        assert high["recording"]["output"]["sha256_pcm"] != cascade["recording"]["output"]["sha256_pcm"]
        page.get_by_label("ASR · 语音识别").nth(0).select_option("fixture.misheard-clip")
        page.get_by_label("LLM · 对话与工具").nth(1).select_option("fixture.reply-only")
        assert all(row["task"] == "unfulfilled" and row["execution"] == "completed" for row in run(page, 2))
        expect(ui("#outcome")).to_have_text("运行完成 · 任务未完成")

        stream = BytesIO()
        with wave.open(stream, "wb") as out:
            out.setparams((1, 2, 16000, 0, "NONE", ""))
            out.writeframes(bytes(320))
        ui("#wav").set_input_files({"name": "silence.wav", "mimeType": "audio/wav", "buffer": stream.getvalue()})
        expect(ui("#status")).to_contain_text("未注册")
        expect(ui("#run")).to_be_disabled()
        ui("#recording").select_option("set-temperature")
        page.get_by_label("ASR · 语音识别").nth(0).select_option("fixture.clip-lookup")
        page.get_by_label("TTS · 输出音频").nth(0).select_option("fixture.empty-output")
        failed = run(page, 2)
        assert (failed[0]["execution"], failed[0]["task"], failed[0]["commits"]) == ("failed", "unscored", 1)
        expect(ui("#problems")).to_contain_text("tts")
        assert download(page, folder)["recording"]["output"] is None
        page.get_by_text("录音摘要与缺测项", exact=True).click()
        expect(ui("#recording-info")).to_contain_text("没有收到输出 PCM")
        page.screenshot(path=str(folder / "failed-audio.png"), full_page=True)

        ui("#scene").select_option("task/weekend-open")
        expect(ui("#fixed-input")).to_be_hidden()
        ui("#seeds").fill("7, 11")
        page.get_by_role("button", name="添加对照助手").click()
        page.get_by_label("文本助手").nth(1).select_option("outdoors")
        expect(ui("#assistant-error")).to_contain_text("同批助手的 id 必须唯一")
        expect_blocked_run(page, run_posts)
        page.get_by_label("文本助手").nth(1).select_option("no-help")
        expect(ui("#assistant-error")).to_be_empty()
        text_rows = run(page, 4)
        assert [row["task"] for row in text_rows] == ["passed", "unfulfilled", "passed", "unfulfilled"]
        dynamic = download(page, folder)
        assert dynamic["turns"] and dynamic["recording"]["input"] is None
        assert not dynamic["comparison"]["strict_audio"]
        expect(ui("#comparison")).to_contain_text("动态用户种子 7")
        for width in (1280, 390):
            page.set_viewport_size({"width": width, "height": 900})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
            page.screenshot(path=str(folder / f"matrix-{width}.png"), full_page=True)
        page.get_by_role("link", name="任务剧本", exact=True).click()
        expect(ui("#workspace")).to_be_enabled()
        ui("#provider").select_option("research-fixture")
        ui("#style").fill("礼貌")
        ui("#assistant").select_option("indoors")
        page.get_by_role("button", name="带入实验运行台").click()
        expect(ui("#provider")).to_have_value("research-fixture")
        expect(ui("#style")).to_have_value("礼貌")
        run(page, 1)
        selected = download(page, folder)
        assert selected["task"]["score"]["ending"] == "deferred"
        assert selected["config"]["user"]["provider_config_sha256"]
        assert selected["config"]["assistant"]["id"] == "indoors"

        page.get_by_role("link", name="任务剧本", exact=True).click()
        expect(ui("#workspace")).to_be_enabled()
        ui("#library").select_option("example/parked-wait")
        ui("#user-mode").select_option("human")
        ui("#run").click()
        expect(ui("#human-live")).to_be_visible()
        ui("#utterance").fill("播放音乐")
        ui("#send-turn").click()
        expect(ui("#human-dash")).to_contain_text("第 2 轮")
        ui("#end-turn").click()
        expect(ui("#outcome")).to_contain_text("通过")
        with page.expect_download() as saved:
            ui("#snapshot-export").click()
        original_path = folder / "human-source.json"
        saved.value.save_as(original_path)
        original = json.loads(original_path.read_text())
        page.get_by_role("button", name="带入实验运行台").click()
        expect(ui("#text-mode")).to_have_value("human")
        expect(ui("#human-note")).to_contain_text("2 项实际输入")
        run(page, 1)
        human = download(page, folder)
        assert human["turns"] == original["report"]["turns"] and human["task"]["score"] == original["report"]["score"]
        assert human["comparison"]["kind"] == "human_input" and human["commits"][0]["name"] == "media.set"
        page.screenshot(path=str(folder / "human-reopened.png"), full_page=True)
        keep_url = url
    # Fresh Python process, new page load, same on-disk DB.
    with serve(folder, int(keep_url.rsplit(":", 1)[1])) as url:
        page.goto(url + "/experiments")
        expect(ui("#setup")).to_be_enabled()
        ui("#run-id").fill(cascade["run_id"])
        page.get_by_role("button", name="打开", exact=True).click()
        expect(ui("#identity")).to_contain_text(cascade["run_id"])
        assert download(page, folder) == cascade
        page.reload()
        expect(ui("#identity")).to_contain_text(cascade["run_id"])
        expect(ui("#commits")).to_contain_text("hvac.set_temperature")
    assert not errors and not remote, (errors, remote)
    print(f"Chromium {browser.version} · 固定 WAV {cascade['run_id']} / {native['run_id']}；单独换 TTS 输出摘要不同。")
    print("错听和仅确认导致任务未完成，未知 WAV 禁止运行，空 TTS 失败保留真实设温。两种子 × 两助手四组。")
    print(f"模块 4 录音、动态条件夹具 {selected['run_id']}、真人输入 {human['run_id']} 均从工作台带入；重启后报告逐字段相同。")
    print("同批标识冲突和损坏 WAV 均阻止提交，运行数保持不变。更正标识并重选原录音后只提交一次矩阵。")
    print("1280px、390px 无横向溢出，无外连或页面错误。")
    page.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium", type=Path)
    parser.add_argument("--artifacts", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        folder = (args.artifacts or Path(tmp)).resolve()
        folder.mkdir(parents=True, exist_ok=True)
        browser = pw.chromium.launch(executable_path=str(args.chromium.resolve()) if args.chromium else None,
                                     args=["--disable-gpu", "--disable-background-networking"])
        try:
            check(browser, folder)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
