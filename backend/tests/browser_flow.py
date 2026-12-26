"""Run from backend using python -m tests.browser_flow [path to Vite dist]."""
import os
import sqlite3
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import uvicorn
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from playwright.sync_api import expect, sync_playwright


def walkthrough(page, url):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.set_default_timeout(10000)
    page.route("https://**", lambda route: route.abort())
    page.goto(url)

    def click(text):
        page.get_by_role("button", name=text, exact=True).click()

    def question(i):
        page.locator("button").filter(has_text="B.").first.click()
        click("下一题" if i != 4 else "查看结果")

    page.get_by_placeholder("请输入实验代码").fill("DEMO2026")
    click("加入实验")
    for option in ["男", "18-24岁", "本科", "无投资经验", "稳健型 - 愿意承担适度风险"]:
        click(option)
        click("开始测试" if option.startswith("稳健") else "下一步")
    question(0)
    page.reload()
    for i in range(1, 5):
        question(i)
    click("准备出发 →")
    for i in range(10):
        with page.expect_response("**/api/racecar/predict") as response:
            page.get_by_role("button", name="车辆走右侧").click()
        assert response.value.json()["round_number"] == i + 1
        if i in (1, 9):
            page.reload()
    click("查看个性化分析 →")
    expect(page.get_by_role("button", name="开始交易")).to_be_visible()
    page.reload()
    click("开始交易")
    print("Questionnaire, race and feedback restored")
    for rnd in [1, 2]:
        for i in range(22):
            if rnd == 2 and i >= 2:
                click("提交预测")
                if i == 2:
                    page.get_by_role("button", name="继续交易").wait_for()
                    page.reload()
                else:
                    click("继续交易")
            with page.expect_response("**/api/trading/action") as response:
                click("下一期" if i < 2 else "买入" if i == 2 else "观望")
            assert response.value.json()["new_period"] == i + 1
            if i == 4:
                page.goto(url)
                click("继续上次实验")
        page.get_by_text("最终资产", exact=True).wait_for()
        page.reload()
        expect(page.get_by_text("96,094.00" if rnd == 1 else "97,424.00", exact=True)).to_be_visible()
        print("Round", rnd, "settlement restored")
        if rnd == 1:
            click("继续测试")
            for i in range(5):
                question(i)
            click("进入学习")
            click("开始第二轮交易")
        else:
            click("查看最终结果")
    page.get_by_text("实验报告", exact=True).wait_for()
    page.get_by_text("20 次", exact=True).wait_for()
    page.goto(url + "/admin/login")
    page.get_by_placeholder("用户名").fill("admin")
    page.get_by_placeholder("密码").fill("admin123")
    click("登录")
    page.get_by_text("演示实验", exact=True).click()
    page.locator("tbody").get_by_text("已完成", exact=True).wait_for()
    assert not errors, errors
    print("Report and admin completion verified")


def main():
    web = Path(sys.argv[1] if len(sys.argv) > 1 else "../frontend/dist").resolve()
    with tempfile.TemporaryDirectory() as temp:
        os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{temp}/browser.db"
        os.environ["SECRET_KEY"] = "local-browser-test"
        for cmd in [["alembic", "upgrade", "head"], ["app.seed"]]:
            subprocess.run([sys.executable, "-m", *cmd], check=True)
        from app.main import app

        app.mount("/assets", StaticFiles(directory=web / "assets"))
        @app.get("/{path:path}")
        async def spa(path: str):
            return FileResponse(web / "index.html")

        # Fill the other three groups so the next balanced assignment is deterministic.
        with sqlite3.connect(Path(temp) / "browser.db") as db:
            db.executemany(
                """INSERT INTO participants (id, experiment_id, session_token, current_step, "group")
                SELECT ?, id, ?, 'joined', ? FROM experiments WHERE code='DEMO2026'""",
                [(group, group, group) for group in ["control", "feedback", "feedback_guidance"]],
            )
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            url = f"http://127.0.0.1:{sock.getsockname()[1]}"
            server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
            thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
            thread.start()
            try:
                for _ in range(100):
                    if server.started:
                        break
                    time.sleep(0.05)
                with sync_playwright() as pw:
                    browser = pw.chromium.launch()
                    page = browser.new_page()
                    try:
                        walkthrough(page, url)
                    except Exception:
                        print(page.url, page.locator("body").inner_text()[:600])
                        raise
                    finally:
                        browser.close()
            finally:
                server.should_exit = True
                thread.join(10)


if __name__ == "__main__":
    main()
