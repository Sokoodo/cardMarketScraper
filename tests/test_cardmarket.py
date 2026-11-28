import unittest
from datetime import datetime
from unittest.mock import Mock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from database.db_operations import save_product_batch
from database.models.models import Base, ScrapeData
from scraping.product_parser import ProductPageParseError, parse_saved_product
from scraping.request_policy import ScrapeStopped, check_http_response
from scraping import scraper


OFFER = """<!doctype html><meta charset="utf-8">
<meta property="og:url" content="https://www.cardmarket.com/it/Pokemon/Products/Booster-Boxes/Box?language=5&amp;minCondition=2">
<div class="page-title-container"><div class="flex-fill"><h1>Box</h1></div></div>
<div id="tabContent-info"><div class="info-list-container"><dl>
<dt>Articoli disponibili</dt><dd>100</dd></dl></div></div>
<div id="table"><div class="table-body"><div class="article-row"><div class="col-offer">
<div class="price-container"><div><div><span class="color-primary"></span>
<span class="color-primary fw-bold">49,95 €</span></div><div><span>3,90 €</span></div></div></div>
<div class="amount-container"><span>2</span></div></div></div></div></div>"""


class CaptureTests(unittest.TestCase):
    def test_filtered_offers_exclude_shipping(self) -> None:
        data = parse_saved_product(OFFER.encode())
        self.assertEqual(data["avg_price"], 49.95)
        self.assertEqual(data["min_price"], 49.95)
        self.assertEqual(data["max_price"], 49.95)
        self.assertEqual(data["language"], "5")
        self.assertEqual(data["condition"], "2")
        self.assertEqual(data["total_availability"], 100)
        self.assertEqual(data["detailed_availability"], 2)

    def test_missing_condition_does_not_label_unfiltered_offers(self) -> None:
        data = parse_saved_product(OFFER.replace("&amp;minCondition=2", "").encode())
        self.assertEqual(data["condition"], "")

    def test_invalid_captures(self) -> None:
        for html in (
            "<title>Just a moment...</title>", OFFER.replace("49,95 €", "N/A"),
            OFFER.replace("www.cardmarket.com", "wrong.example"), OFFER.replace("og:url", "og:image"),
            OFFER.replace("article-row", "no-offers"),
        ):
            with self.subTest(html=html[:30]), self.assertRaises(ProductPageParseError):
                parse_saved_product(html.encode())

    def test_capture_preserves_existing_url_and_checks_filters(self) -> None:
        url = "https://www.cardmarket.com/it/Pokemon/Products/Booster-Boxes/Box?minCondition=2&language=5"
        self.assertEqual(parse_saved_product(OFFER.encode(), url)["id_url"], url)
        with self.assertRaises(ProductPageParseError):
            parse_saved_product(OFFER.encode(), url.replace("language=5", "language=1"))

    def test_retry_keeps_original_observation(self) -> None:
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        data = parse_saved_product(OFFER.encode())
        observed = datetime(2025, 11, 20, 16, 30)
        with Session(engine) as session:
            batch = {data["id_url"]: (observed, data)}
            save_product_batch(session, batch, skip_existing=True)
            save_product_batch(session, batch, skip_existing=True)
            self.assertEqual(session.query(ScrapeData).one().scrape_date, observed)

    def test_challenge_surfaces_ray_id(self) -> None:
        with self.assertRaises(ScrapeStopped) as context:
            check_http_response(403, {"CF-Mitigated": "challenge", "CF-Ray": "ab123-MXP"}, product_page=True)
        self.assertEqual(context.exception.reason, "captcha")
        self.assertIn("ab123-MXP", str(context.exception))


class InteractiveTests(unittest.TestCase):
    url = "https://www.cardmarket.com/it/Pokemon/Products/Booster-Boxes/Box?language=5&minCondition=2"

    def test_ready_after_manual_check_uses_same_navigation(self) -> None:
        driver = Mock(current_url=self.url, page_source=OFFER)
        challenge = scraper.stop_for_challenge("ab123-MXP")
        with (patch.object(scraper, "INTERACTIVE_BROWSER", True),
              patch.object(scraper, "navigate_product_page", side_effect=challenge) as navigate,
              patch.object(scraper, "get_page_state", return_value="ready"),
              patch.object(scraper, "main_document_response", return_value=(200, {}))):
            self.assertEqual(scraper.load_product_page(driver, self.url), OFFER)
            navigate.assert_called_once_with(driver, self.url)

    def test_headless_challenge_stops_immediately(self) -> None:
        with (patch.object(scraper, "INTERACTIVE_BROWSER", False),
              patch.object(scraper, "navigate_product_page", side_effect=scraper.stop_for_challenge()),
              patch.object(scraper, "WebDriverWait") as wait, self.assertRaises(ScrapeStopped)):
            scraper.load_product_page(Mock(), self.url)
        wait.assert_not_called()

    def test_manual_verification_checks_filters_and_rate_limits(self) -> None:
        driver = Mock(current_url=self.url.replace("language=5", "language=1"))
        with (patch.object(scraper, "navigate_product_page"),
              patch.object(scraper, "get_page_state", return_value="ready"),
              self.assertRaises(ScrapeStopped) as mismatch):
            scraper.load_product_page(driver, self.url)
        self.assertEqual(mismatch.exception.reason, "url_changed")
        with (patch.object(scraper, "get_page_state", return_value="challenge"),
              patch.object(scraper, "main_document_response", return_value=(429, {"Retry-After": "10"})),
              patch("scraping.request_policy._pause_until", 0.0), self.assertRaises(ScrapeStopped) as limited):
            scraper.verified_offers_ready(driver, ".offer")
        self.assertEqual(limited.exception.reason, "rate_limit")
