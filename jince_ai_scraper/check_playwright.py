"""Playwright environment check. Usage: python check_playwright.py"""
from __future__ import annotations

import os
import platform
import subprocess
import sys
import time
from pathlib import Path
from typing import Any


def spawn_chrome(cmd: list[str]) -> subprocess.Popen[Any]:
    """部分 Windows 上 nul 设备不可用，DEVNULL 会报 FileNotFoundError。"""
    try:
        return subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (FileNotFoundError, OSError):
        return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def find_chrome() -> Path | None:
    base = Path(os.environ.get("LOCALAPPDATA", "")) / "ms-playwright"
    for pattern in ("chromium-*/chrome-win64/chrome.exe", "chromium-*/chrome-win/chrome.exe"):
        matches = sorted(base.glob(pattern), reverse=True)
        if matches:
            return matches[0]
    for exe in (
        Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("PROGRAMFILES", "")) / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("PROGRAMFILES", "")) / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Google/Chrome/Application/chrome.exe",
    ):
        if exe.is_file():
            return exe
    return None


def try_cdp() -> bool:
    from playwright.sync_api import sync_playwright

    chrome = find_chrome()
    if not chrome:
        print("CDP: chrome.exe not found")
        return False
    port = 9223
    cmd = [
        str(chrome),
        f"--remote-debugging-port={port}",
        "--headless=new",
        "--no-sandbox",
        "--disable-gpu",
        "--no-first-run",
        "--user-data-dir=" + str(Path(os.environ.get("TEMP", ".")) / "jince_cdp_test"),
    ]
    print(f"\n=== CDP test (subprocess + connect_over_cdp) ===")
    proc = spawn_chrome(cmd)
    ok = False
    try:
        with sync_playwright() as p:
            deadline = time.time() + 20
            last = None
            while time.time() < deadline:
                try:
                    browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
                    page = browser.contexts[0].pages[0] if browser.contexts and browser.contexts[0].pages else browser.new_page()
                    page.goto("about:blank", timeout=15000)
                    print("OK: CDP mode works (use use_cdp=true in config.json)")
                    browser.close()
                    ok = True
                    break
                except Exception as exc:
                    last = exc
                    time.sleep(0.4)
            if not ok:
                print(f"FAIL CDP: {last}")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
    return ok


def try_playwright_launch() -> bool:
    from playwright.sync_api import sync_playwright

    print("\n=== Playwright launch() test ===")
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=["--no-sandbox", "--disable-gpu"])
            page = browser.new_page()
            page.goto("about:blank", timeout=15000)
            print("OK: Playwright launch() works")
            browser.close()
            return True
    except Exception as exc:
        print(f"FAIL launch(): {exc}")
        return False


def main() -> int:
    print("Python:", sys.version.split()[0])
    print("OS:", platform.platform())
    ver = subprocess.run(
        [sys.executable, "-m", "playwright", "--version"],
        capture_output=True,
        text=True,
        errors="replace",
    )
    print("playwright:", (ver.stdout or ver.stderr or "").strip())

    chrome = find_chrome()
    if chrome:
        print("chrome:", chrome)
        rc = subprocess.run(
            [str(chrome), "--headless=new", "--no-sandbox", "--disable-gpu", "--dump-dom", "about:blank"],
            capture_output=True,
            text=True,
            timeout=20,
            errors="replace",
        )
        print("direct chrome.exe exit:", rc.returncode)
        if rc.returncode != 0:
            print("FAIL: chrome.exe cannot start")
            return 2
    else:
        print("WARN: chrome.exe not found")

    if try_playwright_launch():
        print("\nALL OK (normal launch)")
        return 0
    if try_cdp():
        print("\nALL OK (CDP fallback - set use_cdp true in config.json)")
        return 0

    print("\nFAIL: run fix_playwright.bat as Administrator")
    return 3


if __name__ == "__main__":
    raise SystemExit(main())
