"""Exercise the task workbench from the cockpit home, including the persistent experiment handoff."""

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def check(browser, url, folder, require_execution):
    page = browser.new_page(locale="zh-CN", viewport={"width": 1280, "height": 850})
    failures = []
    page.on("pageerror", lambda err: failures.append(str(err)))
    page.goto(url + "/")
    page.get_by_role("link", name="任务剧本工作台").click()
    ui = page.locator
    expect(ui("#workspace")).to_be_enabled()
    presets = page.get_by_role("region", name="预制交互剧本")
    expect(presets.get_by_role("button")).to_have_count(8)
    expect(ui("#personal-entries option")).to_have_count(0)
    expect(ui("#import-entries option")).to_have_count(0)
    for width in (1280, 390):
        page.set_viewport_size({"width": width, "height": 850})
        for button in presets.get_by_role("button").all():
            expect(button).to_be_in_viewport()
    page.set_viewport_size({"width": 1280, "height": 850})
    for n in range(1, 9):
        key = f"task-{n:02}"
        builtin = json.loads((ROOT / "examples/tasks" / (key + ".json")).read_text())
        button = presets.get_by_role("button", name=key.upper() + " " + builtin["title"], exact=True)
        button.click()
        expect(button).to_have_attribute("aria-pressed", "true")
        expect(ui("#library")).to_have_value("example/" + key)
        expect(ui("#case-id")).to_contain_text(key.upper())
        ui("#validate").click()
        expect(ui("#status")).to_contain_text("校验通过")
        with page.expect_download() as download:
            ui("#export").click()
        path = folder / (key + ".json")
        download.value.save_as(path)
        assert json.loads(path.read_text()) == json.loads((ROOT / "examples/tasks" / path.name).read_text())

    case04 = presets.get_by_role("button", name="TASK-04 任务中条件变更", exact=True)
    case04.click()
    ui("#title").fill("宁波餐厅 · 筛选复跑")
    expect(ui("#library")).to_have_value(re.compile("^draft/"))
    draft = ui("#library").input_value()
    expect(ui("#library option:checked")).to_contain_text("宁波餐厅 · 筛选复跑")
    expect(case04).to_have_attribute("aria-pressed", "false")
    case04.click()
    expect(ui("#title")).to_have_value("任务中条件变更")
    ui("#library").select_option(draft)
    expect(ui("#title")).to_have_value("宁波餐厅 · 筛选复跑")
    ui("#goal").fill("先导航去宁波野生动物园。")
    expect(ui('[data-intent="zoo"] [data-role="text"]')).to_have_value("先导航去宁波野生动物园。")
    ui('#case-brief [data-role="priority"]').select_option("中")
    budget = ui('[data-intent="budget"]')
    budget.locator(":scope > summary").click()
    budget.locator("details > summary").click()
    budget.locator('[data-role="price_gt"]').fill("400")
    ui("#validate").click()
    expect(ui("#status")).to_contain_text("价格下界须小于上界")
    budget.locator('[data-role="price_gt"]').fill("210")
    ui("#acceptance-label").click()
    criterion = ui('[data-check="filters"]')
    criterion.locator(":scope > summary").click()
    criterion.locator('[data-role="price_gt"]').fill("210")
    criterion.locator('[data-role="description"]').fill("本轮可见餐厅人均高于 210 元且不超过 400 元。")
    page.get_by_role("button", name="保存为我的副本").click()
    expect(ui("#status")).to_contain_text("已保存到本浏览器")
    expect(ui("#personal-entries option")).to_have_count(1)
    saved_key = ui("#library").input_value()
    page.reload()
    expect(ui("#workspace")).to_be_enabled()
    ui("#library").select_option(saved_key)
    expect(ui('#case-brief [data-role="priority"]')).to_have_value("中")
    with page.expect_download() as download:
        ui("#export").click()
    saved = folder / "edited-task-04.json"
    download.value.save_as(saved)
    data = json.loads(saved.read_text())
    spec = data["interaction"]
    assert data["passenger"]["goal"] == "先导航去宁波野生动物园。"
    assert spec["example"] == json.loads((folder / "task-04.json").read_text())["interaction"]["example"]
    assert next(i for i in spec["intents"] if i["id"] == "budget")["options"][0]["actions"][0]["args"]["price_gt"] == 210
    assert next(i for i in spec["acceptance"] if i["id"] == "filters")["expect"]["price_gt"] == 210
    ui("#file").set_input_files(saved)
    expect(ui("#library")).to_have_value(re.compile("^import/"))
    imported_key = ui("#library").input_value()
    for width in (1280, 390):
        page.set_viewport_size({"width": width, "height": 850})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
        for button in presets.get_by_role("button").all():
            expect(button).to_be_visible()
    page.set_viewport_size({"width": 1280, "height": 850})

    runs = []
    for n in range(1, 9):
        key = f"task-{n:02}"
        expected = data if n == 4 else json.loads((folder / (key + ".json")).read_text())
        if n == 4:
            ui("#library").select_option(imported_key)
        else:
            presets.get_by_role("button", name=key.upper() + " " + expected["title"], exact=True).click()
        ui("#run").click()
        expect(ui("#interaction-result")).to_be_visible()
        expect(ui("#interaction-summary")).to_contain_text(key.upper())
        run_id = ui("#interaction-replay").get_attribute("href").split("=")[-1]
        assert re.fullmatch(r"[a-f0-9]{32}", run_id)
        assert ui("#interaction-history").get_attribute("href") == "/experiments#run=" + run_id
        report = page.request.get(url + "/api/experiments/runs/" + run_id).json()
        assert report["run_id"] == run_id and report["config"]["scenario"]["script"] == expected
        journal = [r for r in report["timeline"] if r["kind"] == "user.utterance"]
        if require_execution:
            assert report["execution"]["status"] == "completed" and journal, (key, report["errors"])
        elif not journal:
            assert report["task"]["status"] != "passed"
        runs.append((key, run_id, report["execution"]["status"], report["task"]["status"], len(journal)))
    ui("#interaction-history").click()
    expect(ui("#run-id")).to_have_value(runs[-1][1])
    ui("#open-replay").click()
    expect(ui("#run-a")).to_have_value(runs[-1][1])
    assert not failures, failures
    assert len({row[1] for row in runs}) == 8
    print("Chromium", browser.version, "· 8 份模板校验导出、改价、拒绝无效区间、保存刷新、导入并试跑。")
    for row in runs:
        print(*row)
    page.close()



def check_media_choices(browser, url, verify_runtime):
    page = browser.new_page(locale="zh-CN")
    page.goto(url + "/")
    page.get_by_role("link", name="任务剧本工作台").click()
    ui = page.locator
    expect(ui("#workspace")).to_be_enabled()
    ui("#library").select_option("example/task-01")
    page.get_by_text("原始交互示例与模拟预设", exact=True).click()
    queue = ui('#case-source [data-role="media_item"]')
    expect(queue).to_have_value("tao_simple")
    another = ui('[data-intent="another"]')
    another.locator(":scope > summary").click()
    guards = another.locator('[data-role="requires"]')
    assert [guards.nth(i).input_value() for i in range(guards.count())] == ["media_queue", "", "", ""]

    def run():
        ui("#run").click()
        expect(ui("#interaction-result")).to_be_visible()
        key = ui("#interaction-history").get_attribute("href").split("=")[-1]
        report = page.request.get(url + "/api/experiments/runs/" + key).json()
        assert report["execution"]["status"] == "completed", report["errors"]
        return report

    if verify_runtime:
        seeded = run()
        assert seeded["initial_state"]["player"]["item_id"] == "tao_simple"
        assert seeded["initial_state"]["media"]["playing"] is False
        advance, = [c for c in seeded["commits"] if c["name"] == "media.next"]
        assert advance["before"]["player"]["item_id"] == "tao_simple"
        assert advance["changes"]["player"]["item_id"] == "tao_friend" and advance["changes"]["media"]["playing"]
        assert all(c["name"] != "media.play" for c in seeded["commits"])
        print("TASK-01 seed 7 · 预置队列实际切到普通朋友", seeded["run_id"])
        page.get_by_text("环境与运行边界", exact=True).click()
        for seed in (1, 8, 18):
            ui("#seed").fill(str(seed))
            song_run = run()
            assert song_run["task"]["status"] == "passed", (seed, song_run["task"])
            events = [e for e in song_run["timeline"] if e["data"].get("step_id") == "another"]
            move, = [e["data"] for e in events if e["kind"] == "user.utterance"]
            assert move["text"] == "放《普通朋友》" and move["actions"][0]["args"] == {"song": "普通朋友"}
            write, = [e["data"] for e in events if e["kind"] == "tool.commit" and e["data"].get("name") == "media.play"]
            assert write["changes"]["player"]["item_id"] == "tao_friend"
            print("TASK-01 seed", seed, "· 《普通朋友》播放已提交", song_run["run_id"])
        ui("#seed").fill("7")
    queue.select_option("")
    ui("#save").click()
    expect(ui("#status")).to_contain_text("已保存到本浏览器")
    saved = ui("#library").input_value()
    page.reload()
    expect(ui("#workspace")).to_be_enabled()
    ui("#library").select_option(saved)
    expect(queue).to_have_value("")
    if verify_runtime:
        empty = run()
        assert empty["initial_state"]["player"]["item_id"] is None
        move, = [e["data"] for e in empty["timeline"] if e["kind"] == "user.utterance" and e["data"]["step_id"] == "another"]
        assert move["option_index"] in (1, 2, 3)
        assert not any(e["kind"] == "tool.reject" and e["data"].get("code") == "no_media_queue" for e in empty["timeline"])
        assert all(c["name"] != "media.next" for c in empty["commits"])
        print("TASK-01 seed 7 · 无队列时选择", move["text"], empty["run_id"])
    page.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    parser.add_argument("--require-execution", action="store_true", help="在集成分支同时要求八次运行实际出现乘员输入")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        proc = subprocess.Popen([sys.executable, "-B", "-m", "cabin", "serve", "--port", "0",
                                 "--runs-dir", str(folder / "runs")], cwd=ROOT, stdout=subprocess.PIPE, text=True)
        try:
            url = re.search(r"http://127\.0\.0\.1:\d+", proc.stdout.readline()).group()
            with sync_playwright() as pw:
                browser = pw.chromium.launch(executable_path=args.chromium,
                                             args=["--disable-gpu", "--disable-background-networking"])
                check(browser, url, folder, args.require_execution)
                check_media_choices(browser, url, args.require_execution)
                browser.close()
        finally:
            proc.terminate()
            proc.wait(timeout=5)


if __name__ == "__main__":
    main()
