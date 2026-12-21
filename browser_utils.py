import os
import platform
import shutil
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service


def _find_chrome_binary() -> str | None:
    explicit = os.getenv("CHROME_BIN")

    candidates = [
        explicit,
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
        "/usr/bin/google-chrome",
        "/usr/bin/google-chrome-stable",
    ]

    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return candidate

    for command in (
        "chromium",
        "chromium-browser",
        "google-chrome",
        "google-chrome-stable",
    ):
        found = shutil.which(command)
        if found:
            return found

    return None


def _find_chromedriver() -> str | None:
    explicit = (
        os.getenv("CHROMEDRIVER_PATH")
        or os.getenv("SE_CHROMEDRIVER")
    )

    candidates = [
        explicit,
        "/usr/bin/chromedriver",
        "/usr/local/bin/chromedriver",
    ]

    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return candidate

    return shutil.which("chromedriver")


def build_options() -> Options:
    options = Options()

    options.add_argument("--headless=new")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-gpu")
    options.add_argument("--disable-extensions")
    options.add_argument("--disable-background-networking")
    options.add_argument("--disable-default-apps")
    options.add_argument("--disable-notifications")
    options.add_argument("--disable-popup-blocking")
    options.add_argument("--disable-sync")
    options.add_argument("--no-first-run")
    options.add_argument("--window-size=1920,1400")
    options.add_argument("--disable-blink-features=AutomationControlled")

    # IMPORTANT:
    # DO NOT disable browser images here.
    # WilsonJackets requires gallery images to actually render in Chrome,
    # because protected image URLs can return HTTP 403 outside the browser.
    options.page_load_strategy = "normal"

    binary = _find_chrome_binary()

    if binary:
        options.binary_location = binary

    return options


def create_driver():
    options = build_options()

    chrome_binary = _find_chrome_binary()
    driver_path = _find_chromedriver()

    is_linux = platform.system().lower() == "linux"

    if is_linux:
        if not chrome_binary:
            raise RuntimeError(
                "Chromium was not found on Linux. "
                "Add 'chromium' to packages.txt."
            )

        if not driver_path:
            raise RuntimeError(
                "ChromeDriver was not found on Linux. "
                "Add 'chromium-driver' to packages.txt."
            )

        driver = webdriver.Chrome(
            service=Service(driver_path),
            options=options,
        )

    else:
        if driver_path:
            driver = webdriver.Chrome(
                service=Service(driver_path),
                options=options,
            )
        else:
            driver = webdriver.Chrome(options=options)

    driver.set_page_load_timeout(40)
    driver.set_script_timeout(20)

    return driver
