import json
import logging
import random
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from io import BytesIO

import requests
from bs4 import BeautifulSoup
from PIL import Image
from selenium import webdriver
from selenium.common.exceptions import TimeoutException, WebDriverException
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.support.ui import WebDriverWait
from webdriver_manager.chrome import ChromeDriverManager

from scraping.measurement import measure
from scraping.product_parser import ProductPageParseError, parse_product_page
from scraping.request_policy import (
    CHALLENGE_SELECTOR, CHALLENGE_TITLES, ScrapeRequestError, ScrapeStopped,
    check_cooldown, check_http_response, run_with_retry, stop_for_challenge,
)
from scraping.scraping_selectors import ScrapingSelectorsEnum as Selectors
from utilities.common import ProductPartialParams
from fake_useragent import UserAgent

logging.basicConfig(level=logging.INFO)

PAGE_LOAD_TIMEOUT = 30
OFFER_TIMEOUT = 10
IMAGE_TIMEOUT = (5, 15)
TRANSIENT_NAVIGATION_ERRORS = (
    "net::ERR_CONNECTION_RESET", "net::ERR_CONNECTION_CLOSED", "net::ERR_TIMED_OUT", "net::ERR_CONNECTION_TIMED_OUT",
)

ua = UserAgent()
user_agents = [
    ua.random,
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/58.0.3029.110 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:55.0) Gecko/20100101 Firefox/55.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Safari/537.36 Edge/91.0.864.59"
]


def get_random_user_agent():
    return random.choice(user_agents)


def setup_driver() -> webdriver.Chrome:
    user_agent = get_random_user_agent()
    options = Options()
    options.add_argument("--headless=new")
    options.add_argument("--window-size=1920,1080")
    options.add_argument(f"user-agent={user_agent}")
    options.set_capability("goog:loggingPrefs", {"performance": "ALL"})
    return webdriver.Chrome(service=Service(ChromeDriverManager().install()), options=options)


@contextmanager
def open_product_browser() -> Iterator[webdriver.Chrome]:
    check_cooldown()
    with measure("chrome_start"):
        try:
            driver = setup_driver()
        except (OSError, ValueError, requests.exceptions.RequestException, WebDriverException) as exc:
            logging.error("Chrome startup failed (%s)", type(exc).__name__)
            raise ScrapeStopped("Avvio di Chrome non riuscito.", status_code=503, reason="browser_start") from exc
    try:
        yield driver
    finally:
        with measure("chrome_close"):
            driver.quit()


def fetch_product_data(
    product_data: ProductPartialParams, *, download_image: bool = True, driver: webdriver.Chrome | None = None
) -> dict[str, object]:
    check_cooldown()
    with (open_product_browser() if driver is None else nullcontext(driver)) as active_driver:
        html = load_product_page(active_driver, product_data.url)

    try:
        with measure("parse_html"):
            result, image_url = parse_product_page(html, product_data)
    except ProductPageParseError as exc:
        logging.error("Could not parse product page: %s", exc)
        raise

    result["image"] = get_product_image(image_url) if download_image else None
    logging.info(f"Product data: {result}")
    return result


def load_product_page(driver: webdriver.Chrome, url: str) -> str:
    driver.set_page_load_timeout(PAGE_LOAD_TIMEOUT)
    run_with_retry(lambda: navigate_product_page(driver, url))
    complete_offer = (
        f"{Selectors.OFFER_ROWS.value}"
        f":has({Selectors.TABLE_PRICES.value}):has({Selectors.TABLE_AVAILABILITIES.value})"
    )
    try:
        with measure("offer_wait"):
            WebDriverWait(driver, OFFER_TIMEOUT).until(lambda browser: product_page_ready(browser, complete_offer))
    except TimeoutException as exc:
        raise ScrapeRequestError("Tabella delle offerte non disponibile entro il timeout.", status_code=504) from exc
    with measure("html_snapshot"):
        return driver.page_source


def navigate_product_page(driver: webdriver.Chrome, url: str) -> None:
    navigation_error = None
    with measure("navigation"):
        try:
            driver.get(url)
        except TimeoutException as exc:
            navigation_error = exc
        except WebDriverException as exc:
            if not any(code in (exc.msg or "") for code in TRANSIENT_NAVIGATION_ERRORS):
                raise
            navigation_error = exc

        status, headers = main_document_response(driver)
        challenge = bool((status >= 400 or navigation_error) and get_page_state(driver) == "challenge")
        check_http_response(status, headers, product_page=True, challenge=challenge)
        if isinstance(navigation_error, TimeoutException):
            raise ScrapeRequestError("Caricamento di Cardmarket scaduto.", status_code=504, retryable=True) from navigation_error
        if navigation_error is not None:
            raise ScrapeRequestError("Connessione a Cardmarket interrotta.", retryable=True) from navigation_error


def main_document_response(driver: webdriver.Chrome) -> tuple[int, dict[str, str]]:
    frame = driver.execute_cdp_cmd("Page.getFrameTree", {})["frameTree"]["frame"]
    for entry in reversed(driver.get_log("performance")):
        event = json.loads(entry["message"])["message"]
        if event["method"] != "Network.responseReceived":
            continue
        params = event["params"]
        if (params.get("type") == "Document" and params.get("frameId") == frame["id"]
                and params.get("loaderId") == frame["loaderId"]):
            response = params["response"]
            return response["status"], response["headers"]
    return 0, {}


def get_page_state(driver: webdriver.Chrome, complete_offer: str | None = None) -> str:
    return driver.execute_script(
        """
        const [challengeSelector, challengeTitles, offerSelector] = arguments;
        if (document.querySelector(challengeSelector) || challengeTitles.includes(document.title.trim().toLowerCase())) {
            return 'challenge';
        }
        return offerSelector && document.querySelector(offerSelector) ? 'ready' : 'waiting';
        """,
        CHALLENGE_SELECTOR, list(CHALLENGE_TITLES), complete_offer,
    )


def product_page_ready(driver: webdriver.Chrome, complete_offer: str) -> bool:
    state = get_page_state(driver, complete_offer)
    if state == "challenge":
        raise stop_for_challenge()
    return state == "ready"


def get_product_image(image_url: str | None) -> bytes | None:
    if image_url is None:
        logging.warning("Image element not found")
        return None

    headers = {
        "User-Agent": get_random_user_agent(),
        "Referer": "https://www.cardmarket.com/it/Pokemon",
    }
    try:
        content = run_with_retry(lambda: download_product_image(image_url, headers))
    except ScrapeStopped:
        raise
    except ScrapeRequestError as exc:
        logging.warning("Image download failed: %s", exc)
        return None

    try:
        with measure("image_encode"), Image.open(BytesIO(content)) as image, BytesIO() as buffer:
            image.save(buffer, format="PNG")
            return buffer.getvalue()
    except (OSError, ValueError) as exc:
        logging.error("Error processing image: %s", exc)
        return None


def download_product_image(image_url: str, headers: dict[str, str]) -> bytes:
    try:
        with measure("image_download"):
            response = requests.get(image_url, headers=headers, allow_redirects=True, timeout=IMAGE_TIMEOUT)
    except requests.exceptions.SSLError as exc:
        raise ScrapeRequestError("Verifica TLS dell’immagine fallita.") from exc
    except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as exc:
        raise ScrapeRequestError("Connessione al server delle immagini interrotta.", retryable=True) from exc

    challenge = False
    if "text/html" in response.headers.get("Content-Type", "").lower():
        page = BeautifulSoup(response.content, "html.parser")
        title = page.title.get_text(strip=True).lower() if page.title else ""
        challenge = title in CHALLENGE_TITLES or page.select_one(CHALLENGE_SELECTOR) is not None
    check_http_response(response.status_code, response.headers, product_page=False, challenge=challenge)
    if response.status_code != 200:
        raise ScrapeRequestError(f"Il server delle immagini ha risposto con HTTP {response.status_code}.")
    return response.content
