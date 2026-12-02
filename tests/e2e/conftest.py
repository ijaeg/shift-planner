"""Server fixture and helpers for the Playwright end-to-end tests (NFR-8, D-40).

Each test starts its own Streamlit server with the scripted model (D-27), so the
MarkerClassifier stands in for the input screening model and neither an API key
nor HF_TOKEN nor a model download is needed.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Locator, Page, expect
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

REPO_ROOT = Path(__file__).resolve().parents[2]
APP_PATH = REPO_ROOT / "src" / "shift_planner" / "ui" / "app.py"
_E2E_DIR = Path(__file__).resolve().parent

#: Expectations that wait on a CP-SAT solve need more than Playwright's default
#: timeout; every other expectation keeps that default.
SOLVER_TIMEOUT_MS = 90_000


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    for item in items:
        if _E2E_DIR in item.path.resolve().parents:
            item.add_marker(pytest.mark.e2e)


def _free_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def _wait_until_healthy(
    base_url: str, process: subprocess.Popen[bytes], log_path: Path, timeout_s: float = 60.0
) -> None:
    deadline = time.monotonic() + timeout_s
    health_url = f"{base_url}/_stcore/health"
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(
                f"streamlit server exited early (code {process.returncode}):\n"
                f"{log_path.read_text()}"
            )
        try:
            with urllib.request.urlopen(health_url, timeout=2) as response:
                if response.status == 200:
                    return
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(0.5)
    raise RuntimeError(
        f"streamlit server did not become healthy within {timeout_s:g}s:\n{log_path.read_text()}"
    )


def _terminate(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


@pytest.fixture
def start_app(tmp_path: Path) -> Iterator[Callable[[list], str]]:
    processes: list[subprocess.Popen[bytes]] = []

    def _start(turns: list) -> str:
        script_path = tmp_path / "script.json"
        script_path.write_text(json.dumps(turns))

        port = _free_port()
        base_url = f"http://127.0.0.1:{port}"
        log_path = tmp_path / "server.log"

        env = os.environ.copy()
        env["SHIFT_PLANNER_SCRIPTED_MODEL"] = str(script_path)
        env["SHIFT_PLANNER_DB_DIR"] = str(tmp_path / "store")
        env["LANGSMITH_TRACING"] = "false"

        with log_path.open("w") as log_file:
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "streamlit",
                    "run",
                    str(APP_PATH),
                    "--server.headless",
                    "true",
                    "--server.port",
                    str(port),
                    "--browser.gatherUsageStats",
                    "false",
                ],
                env=env,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                cwd=REPO_ROOT,
            )
        processes.append(process)

        try:
            _wait_until_healthy(base_url, process, log_path)
        except Exception:
            _terminate(process)
            raise

        return base_url

    yield _start

    for process in processes:
        _terminate(process)


def _select_combobox(page: Page, key: str, option_name: str, attempts: int = 20) -> None:
    # Streamlit 1.67's selectbox is a react-aria combobox (an <input role="combobox">
    # plus a separate toggle button), not a BaseWeb Select, so the combobox role
    # inside the .st-key-<key> container is clicked, not the container itself
    # (deviation from a literal ".st-key-*" click, see the report). Choosing
    # "three_venues" changes the Scope selectbox's options, which remounts it
    # once more after the rerun; the open listbox then closes mid-click, so the
    # combobox is reopened and the option re-clicked until one attempt lands
    # inside a stable render.
    box = page.locator(f".st-key-{key}").get_by_role("combobox")
    for _ in range(attempts):
        try:
            box.click(timeout=1000)
            page.get_by_role("option", name=option_name, exact=True).click(timeout=1000)
            return
        except PlaywrightTimeoutError:
            continue
    box.click()
    page.get_by_role("option", name=option_name, exact=True).click()


def open_service_scope(page: Page, base_url: str) -> None:
    page.goto(base_url)
    expect(page.locator(".st-key-config").get_by_role("combobox")).to_be_visible()
    _select_combobox(page, "config", "Three venues")
    _select_combobox(page, "scope", "Service")


def send_chat(page: Page, text: str) -> None:
    chat_input = page.get_by_test_id("stChatInputTextArea")
    chat_input.fill(text)
    chat_input.press("Enter")


def assert_no_app_errors(page: Page) -> None:
    expect(page.get_by_test_id("stException")).to_have_count(0)
    expect(page.get_by_test_id("stAlertContentError")).to_have_count(0)


def click_key_button(page: Page, key: str) -> None:
    page.locator(f".st-key-{key}").get_by_role("button").click()


def chat_message(page: Page, text: str) -> Locator:
    return page.get_by_test_id("stChatMessage").filter(has_text=text)
