from __future__ import annotations

from urllib.parse import urljoin

from bs4 import BeautifulSoup
from fastapi import HTTPException

from scraping.request_policy import CHALLENGE_SELECTOR, CHALLENGE_TITLES
from scraping.scraper_utilities import calculate_final_prices, sum_table_availabilities
from scraping.scraping_selectors import ScrapingSelectorsEnum as Selectors
from utilities.common import ProductPartialParams, get_url_partial_params, matches_product_url


class ProductPageParseError(ValueError):
    """The page is missing required product or offer data."""


def parse_product_page(html: str, product: ProductPartialParams) -> tuple[dict[str, object], str | None]:
    return parse_offers(BeautifulSoup(html, "html.parser"), product)


def parse_saved_product(html: bytes, product_url: str | None = None) -> dict[str, object]:
    page = BeautifulSoup(html, "html.parser")
    title = page.title.get_text(strip=True).casefold() if page.title else ""
    if title in CHALLENGE_TITLES or page.select_one(CHALLENGE_SELECTOR):
        raise ProductPageParseError("Il file contiene la verifica CAPTCHA. Salva la pagina con le offerte visibili.")
    metadata = page.find("meta", property="og:url")
    url = metadata.get("content") if metadata else None
    if not isinstance(url, str) or not url:
        raise ProductPageParseError("URL del prodotto e dei filtri assente nel file (og:url).")
    try:
        product = get_url_partial_params(url)
        if product_url is not None:
            tracked_product = get_url_partial_params(product_url)
            if not matches_product_url(url, product_url):
                raise ProductPageParseError("Il prodotto o i filtri nel file non corrispondono all’URL richiesto.")
            product = tracked_product
    except HTTPException as exc:
        raise ProductPageParseError("L’HTML non identifica un prodotto Cardmarket.") from exc
    data, _ = parse_offers(page, product)
    data["image"] = None
    return data


def parse_offers(page: BeautifulSoup, product: ProductPartialParams) -> tuple[dict[str, object], str | None]:
    heading = page.select_one(Selectors.PRODUCT_NAME.value)
    if heading is None:
        raise ProductPageParseError("Product heading not found")

    subtitle = heading.find("span")
    subtitle_text = subtitle.extract().get_text(strip=True) if subtitle is not None else ""
    title = heading.get_text(strip=True)
    if not title:
        raise ProductPageParseError("Product title is empty")

    single = product.product_type == "Singles"
    total_availability = get_total_availability(page, single)
    price_texts, availability_texts = get_offer_texts(page)
    try:
        average, minimum, maximum = calculate_final_prices(price_texts)
    except ValueError as exc:
        raise ProductPageParseError("Prezzo di un’offerta non riconosciuto.") from exc

    image_selector = Selectors.SINGLES_IMAGE if single else Selectors.SEALED_IMAGE
    image = page.select_one(image_selector.value)
    image_src = image.get("src") if image is not None else None
    image_url = urljoin(product.url, image_src) if isinstance(image_src, str) and image_src else None

    return {
        "id_url": product.url,
        "product_name": product.product_name,
        "title": title,
        "subtitle": subtitle_text,
        "product_type": product.product_type,
        "set_name": get_text(page, Selectors.SET_NAME) if single else "",
        "card_number": get_text(page, Selectors.CARD_NUMBER) if single else "",
        "language": product.language,
        "condition": product.condition or "",
        "tcg_name": product.tcg_name,
        "pokemon_species": get_text(page, Selectors.POKEMON_SPECIES) if single and product.tcg_name == "Pokemon" else "",
        "avg_price": average,
        "min_price": minimum,
        "max_price": maximum,
        "detailed_availability": sum_table_availabilities(availability_texts),
        "total_availability": total_availability,
    }, image_url


def get_text(page: BeautifulSoup, selector: Selectors) -> str:
    element = page.select_one(selector.value)
    return element.get_text(strip=True) if element is not None else ""


def get_total_availability(page: BeautifulSoup, single: bool) -> int:
    for label in page.select(f"{Selectors.PRODUCT_INFO.value} > dt"):
        if label.get_text(" ", strip=True).casefold() in {"articoli disponibili", "available items"}:
            value = label.find_next_sibling()
            if value is not None and value.name == "dd":
                return parse_availability(value.get_text(strip=True))

    selector = Selectors.SINGLES_TOTAL_AVAILABILITY if single else Selectors.SEALED_TOTAL_AVAILABILITY
    return parse_availability(get_text(page, selector))


def parse_availability(text: str) -> int:
    if not text.isdecimal():
        raise ProductPageParseError("Product availability is missing or invalid")
    return int(text)


def get_offer_texts(page: BeautifulSoup) -> tuple[list[str], list[str]]:
    rows = page.select(Selectors.OFFER_ROWS.value)
    if not rows:
        raise ProductPageParseError("Offer rows not found")

    price_texts = []
    availability_texts = []
    for row in rows:
        prices = [price.get_text(strip=True) for price in row.select(Selectors.TABLE_PRICES.value)]
        amounts = [amount.get_text(strip=True) for amount in row.select(Selectors.TABLE_AVAILABILITIES.value)]
        if len(prices) != 1 or not prices[0] or len(amounts) != 1 or not amounts[0].isdecimal():
            raise ProductPageParseError("An offer row is missing price or availability")
        price_texts.extend(prices)
        availability_texts.extend(amounts)
    return price_texts, availability_texts
