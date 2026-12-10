"""From the cockpit, run eight authored cases and two failing assistants in real Chromium."""

import argparse
import json
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from browser_experiments import download, run, serve

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cabin.interaction import verify_replay


def check(page, folder):
    ids, errors, external, verdicts = {}, [], [], []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    def local(route):
        if route.request.url.startswith(origin + "/"):
            route.continue_()
        else:
            external.append(route.request.url)
            route.abort()
    page.route("**/*", local)
    with serve(folder) as origin:
        for number in range(1, 9):
            case = f"task-{number:02}"
            page.goto(origin)
            page.get_by_role("link", name="任务剧本工作台").click()
            page.locator("#library").select_option("example/" + case)
            expect(page.locator("#interaction-editor")).to_be_visible()
            page.locator("#user-mode").select_option("dynamic")
            page.locator("#compare-user").click()
            expect(page.locator("#scene option:checked")).to_contain_text("当前用户剧本")
            expect(page.locator("#compatibility")).to_contain_text("合成确定性模式")
            if number == 1:
                page.locator("#seeds").fill("7,15")
            if number in (7, 8):
                page.locator("#add-arm").click()
                page.locator("[name=preset]").nth(1).select_option("premature")
            rows = run(page, 2 if number in (1, 7, 8) else 1)
            for row in rows:
                page.locator("#history button[data-run-id='" + row["run_id"] + "']").click()
                expect(page.locator("#run-id")).to_have_value(row["run_id"])
                if number == 4:
                    expect(page.locator("#candidate-list li")).to_have_count(2)
                    expect(page.locator("#candidate-list")).to_contain_text("nb_tide_house")
                    expect(page.locator("#candidate-list")).not_to_contain_text("nb_banquet")
                report = download(page, folder)
                assert verify_replay(report)["matches"], (case, row)
                assert row["execution"] == "completed", (case, row)
                key = case + "/" + row["assistant"]
                if number == 1 and report["config"]["user"]["seed"] == 15:
                    key += "/seed-15"
                    assert [c["name"] for c in report["commits"] if c["name"].startswith("map.")] == [
                        "map.set_view", "map.zoom"]
                ids[key] = row["run_id"]
                page.locator("#report").get_by_role("link", name="评测与回放").click()
                expect(page.locator("#run-a")).to_have_value(row["run_id"])
                expect(page.locator("#replay-content")).to_be_visible()
                if row["task"] != ("unfulfilled" if row["assistant"] == "premature" else "passed"):
                    verdicts.append((key, [(c["id"], c["reason"]) for c in report["task"]["score"]["checks"]
                                           if c["status"] != "passed"]))
                page.locator("#outcomes article").first.get_by_role("link", name="返回实验详情").click()
                expect(page.locator("#run-id")).to_have_value(row["run_id"])
    # Open the archived result through the lookup form on a fresh server using the same SQLite directory.
    with serve(folder) as origin:
        page.goto(origin)
        page.get_by_role("link", name="实验运行台").click()
        page.locator("#run-id").fill(ids["task-08/outdoors"])
        page.locator("#lookup button").click()
        expect(page.locator("#identity")).to_contain_text(ids["task-08/outdoors"])
        assert verify_replay(download(page, folder))["matches"]
    assert not errors and not external and not verdicts, (errors, external, verdicts)
    print(json.dumps(ids, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--chromium", type=Path)
    parser.add_argument("--artifacts", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        folder = (args.artifacts or Path(tmp)).resolve()
        folder.mkdir(parents=True, exist_ok=True)
        browser = pw.chromium.launch(executable_path=str(args.chromium.resolve()) if args.chromium else None,
                                     headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
        try:
            check(browser.new_page(locale="zh-CN"), folder)
        finally:
            browser.close()
