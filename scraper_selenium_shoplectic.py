import re
import time
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

from browser_utils import create_driver


def scrape_shoplectic_images(url):
    driver = create_driver()
    try:
        driver.get(url)
        WebDriverWait(driver, 8).until(EC.presence_of_element_located((By.TAG_NAME, "body")))
        driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
        time.sleep(0.8)

        from bs4 import BeautifulSoup
        from gallery_images import gallery
        return gallery(BeautifulSoup(driver.page_source, "lxml"), driver.current_url or url)
    finally:
        try:
            driver.quit()
        except Exception:
            pass
