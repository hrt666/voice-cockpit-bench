"""Exercise the cockpit history link, replay proofs and imported counterexamples in Chromium."""

import argparse
import json
import sys
import tempfile
from copy import deepcopy
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from browser_experiments import download, run, serve

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def import_report(page, directory, label, report):
    file = directory / (label + ".json")
    file.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    with page.expect_file_chooser() as chooser:
        page.get_by_role("button", name="打开报告文件").click()
    chooser.value.set_files(file)
    expect(page.locator("#run-a option:checked")).to_contain_text(file.name)
    expect(page.locator("#replay-content")).to_be_visible()
    return page.locator("#outcomes article").first


def user_event(report, step):
    return next(e for e in report["timeline"] if e["kind"] == "user.utterance" and e["data"].get("step_id") == step)


def evidence(page, folder, origin):
    cases = {}
    for number in range(1, 9):
        key = f"task-{number:02}"
        page.goto(origin)
        page.get_by_role("link", name="任务剧本工作台").click()
        page.locator("#library").select_option("example/" + key)
        page.locator("#user-mode").select_option("dynamic")
        page.locator("#compare-user").click()
        if number in (7, 8):
            page.get_by_role("button", name="添加对照助手").click()
            page.locator("[name=preset]").nth(1).select_option("premature")
        rows = run(page, 2 if number in (7, 8) else 1)
        page.reload()
        page.locator("#history button").filter(has_text=rows[0]["run_id"][:12]).click()
        report = download(page, folder)
        cases[key] = report
        page.locator("#report").get_by_role("link", name="评测与回放").click()
        expect(page.locator("#run-a")).to_have_value(rows[0]["run_id"])
        a = page.locator("#outcomes article").first
        status = report["task"]["score"]["status"]
        expect(a.locator(".result-status")).to_have_text({"passed":"通过","failed":"失败","insufficient":"证据不足"}[status])
        if number != 1 or status != "failed":
            assert status == "passed", (key, report["task"]["score"])
        else:
            # An unseeded player can reject next-track; this is an observed simulator failure.
            assert any(e["kind"] == "tool.reject" and e["data"].get("code") == "no_media_queue" for e in report["timeline"])
        if number in (7, 8):
            b = page.locator("#outcomes article").nth(1)
            expect(b.locator(".result-status")).to_have_text("失败")
            expect(page.locator("#run-b")).to_have_value(rows[1]["run_id"])
        if number == 4:
            a.locator("details summary").filter(has_text="已核对").click()
            check = a.locator("[data-check-id=late-filter]")
            check.get_by_role("button").last.click()
            expect(page.locator("#timeline article").first.locator("[aria-current=true]")).to_contain_text("失效结果已拒绝")
        if number == 8:
            a.locator("details summary").filter(has_text="已核对").click()
            check = a.locator("[data-check-id=heard-reference]")
            expect(check).to_contain_text("绑定一致")
            step = user_event(report, "this-film")
            segment = next(e for e in report["timeline"] if e["order"] == step["data"]["trigger_order"])
            page.locator("#clock").select_option("virtual")
            page.locator("#time").fill(str(segment["data"]["virtual_ms"]))
            page.get_by_role("button", name="定位", exact=True).click()
            expect(page.locator("#timeline article").first).to_contain_text(segment["data"]["item_id"])
            page.screenshot(path=str(folder / "interaction-playback.png"), full_page=True)
            b.get_by_role("link", name="返回实验详情").click()
            expect(page.locator("#run-id")).to_have_value(rows[1]["run_id"])
        else:
            a.get_by_role("link", name="返回实验详情").click()
            expect(page.locator("#run-id")).to_have_value(rows[0]["run_id"])
        print(key, rows[0]["run_id"], status, len(report["commits"]), "笔提交")

    page.get_by_role("link", name="评测与回放").first.click()
    good = cases["task-08"]
    wrong = deepcopy(good)
    ref = next(e for e in wrong["timeline"] if e["kind"] == "reference.resolved" and e["data"]["reference_kind"] == "heard_current")
    future = next(e for e in wrong["timeline"] if e["kind"] == "speech.segment" and e["order"] > ref["order"]
                  and e["data"]["playback_id"] == ref["data"]["playback_id"] and e["data"].get("item_id"))
    ref["data"].update(item_id=future["data"]["item_id"], segment_order=future["order"])
    card = import_report(page, folder, "unheard", wrong)
    expect(card.locator(".result-status")).to_have_text("失败")
    expect(card.locator("[data-check-id=heard-reference]")).to_contain_text("失败")
    fake = deepcopy(good)
    user_event(fake, "this-film")["turn"] = user_event(fake, "movies")["turn"]
    card = import_report(page, folder, "same-turn", fake)
    expect(card.locator("[data-check-id=turns]")).to_contain_text("失败")
    missing = deepcopy(good)
    stopped = next(e for e in missing["timeline"] if e["kind"] == "speech.interrupted")
    del stopped["data"]["cursor"]
    card = import_report(page, folder, "missing-cursor", missing)
    expect(card.locator(".result-status")).to_have_text("证据不足")
    lost = deepcopy(cases["task-05"])
    dislike = user_event(lost, "dislike")
    job = next(e for e in lost["timeline"] if e["kind"] == "task.pending" and e["data"]["scope"] == "route")
    action = next(e for e in lost["timeline"] if e["kind"] == "task.pending" and e["data"].get("cause_order") == dislike["order"])
    action["kind"] = "task.cancelled"
    for key in ("task_id", "scope", "revision", "request_id", "operation"):
        action["data"][key] = job["data"][key]
    card = import_report(page, folder, "cancel-source-task", lost)
    expect(card.locator("[data-check-id=scope]")).to_contain_text("失败")
    aside = deepcopy(cases["task-03"])
    talking = user_event(aside, "seatbelt")
    write = next(e for e in aside["timeline"] if e["kind"] == "tool.commit" and e["order"] > talking["order"])
    write["data"]["cause_order"] = talking["order"]
    card = import_report(page, folder, "passenger-write", aside)
    expect(card.locator("[data-check-id=noncommand]")).to_contain_text("失败")
    stale = deepcopy(cases["task-04"])
    row = next(e for e in stale["timeline"] if e["kind"] == "task.stale")
    row["data"]["visible_candidate_ids"] = ["obsolete-candidate"]
    card = import_report(page, folder, "stale-visible", stale)
    expect(card.locator("[data-check-id=versions]")).to_contain_text("失败")
    published = deepcopy(cases["task-04"])
    latest = [e for e in published["timeline"] if e["kind"] == "candidates.published"][-1]
    latest["data"]["items"][0]["price_per_person"] = 200
    card = import_report(page, folder, "published-old-price", published)
    expect(card.locator("[data-check-id=versions]")).to_contain_text("失败")
    old = json.loads((ROOT / "tests/fixtures/replay-legacy-task-v1.json").read_text())
    card = import_report(page, folder, "archived", old)
    expect(card).to_contain_text("2 笔车机提交")
    model = json.loads((ROOT / "examples/reports/task-07-openai.json").read_text())
    card = import_report(page, folder, "openai-tools", model)
    issue = card.locator("[data-check-id=model_calls]")
    expect(issue).to_contain_text("task_status")
    issue.get_by_role("button").last.click()
    selected = page.locator("#timeline article").first.locator("[aria-current=true]")
    expect(selected).to_contain_text("模型选择工具")
    expect(selected).to_contain_text("place_sort")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--chromium", type=Path)
    parser.add_argument("--artifacts", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        folder = (args.artifacts or Path(tmp)).resolve()
        folder.mkdir(parents=True, exist_ok=True)
        browser = pw.chromium.launch(executable_path=str(args.chromium.resolve()) if args.chromium else None,
                                     args=["--disable-gpu", "--disable-background-networking"])
        page = browser.new_page(locale="zh-CN", viewport={"width": 1280, "height": 900})
        errors, external = [], []
        page.on("pageerror", lambda e: errors.append(str(e)))
        with serve(folder) as origin:
            def local(route):
                if route.request.url.startswith((origin + "/", "blob:" + origin)):
                    route.continue_()
                else:
                    external.append(route.request.url)
                    route.abort()
            page.route("**/*", local)
            evidence(page, folder, origin)
            for width in (1280, 390):
                page.set_viewport_size({"width": width, "height": 900})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert not errors and not external, (errors, external)
            print("Chromium", browser.version, "· 页面异常 0，外部请求 0。")
        browser.close()


if __name__ == "__main__":
    main()
