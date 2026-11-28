import base64
import logging
from dataclasses import dataclass
from urllib.parse import urlparse, parse_qs
from fastapi import HTTPException
from sqlalchemy import func
from collections import defaultdict

from database.models.models import Product, OwnedProduct, ScrapeData


@dataclass
class ProductPartialParams:
    url: str
    product_name: str
    product_type: str
    language: str
    condition: str
    tcg_name: str


def encode_product_image(image_binary: bytes) -> str | None:
    if image_binary:
        return base64.b64encode(image_binary).decode('utf-8')
    return None


def get_url_partial_params(product_url: str) -> ProductPartialParams:
    try:
        parsed_url = urlparse(product_url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="URL Cardmarket non valido.") from exc
    parts = parsed_url.path.strip("/").split("/")
    if (parsed_url.scheme != "https" or parsed_url.netloc.lower() not in {"www.cardmarket.com", "cardmarket.com"}
            or len(parts) < 5 or parts[2] != "Products" or not all(parts)
            or len(parts) != (6 if parts[3] == "Singles" else 5)):
        raise HTTPException(status_code=400, detail="È richiesto l’URL HTTPS di un prodotto Cardmarket.")
    query = parse_qs(parsed_url.query)
    return ProductPartialParams(
        product_url, "/".join(parts[4:]), parts[3], query.get("language", [""])[0],
        query.get("minCondition", [""])[0], parts[1],
    )


def matches_product_url(observed_url: str, requested_url: str) -> bool:
    try:
        get_url_partial_params(observed_url)
    except HTTPException:
        return False
    observed, requested = urlparse(observed_url), urlparse(requested_url)
    return (observed.path.rstrip("/") == requested.path.rstrip("/")
            and parse_qs(observed.query, keep_blank_values=True) == parse_qs(requested.query, keep_blank_values=True))


def get_product_urls(sess):
    products = sess.query(Product.id_url).all()  # Make sure `Product.id_url` is the correct column for URLs
    return [product[0] for product in products]


def get_product_urls_by_product_type(sess, product_type: str):
    """
    Get product URLs from the database filtered by product type.
    """
    if product_type == "Singles":
        products = sess.query(Product.id_url).filter(Product.product_type == "Singles").all()
    else:
        products = sess.query(Product.id_url).filter(Product.product_type != "Singles").all()
    return [product[0] for product in products]


def get_total_current_price(sess, product_type: str):
    my_condition = lambda: Product.product_type == "Singles" if product_type == "Singles" \
        else Product.product_type != "Singles"
    # logging.info(f"Query {my_condition}")

    owned_entries = (
        sess.query(OwnedProduct)
        .join(Product, OwnedProduct.product_id == Product.id_url)
        .filter(my_condition())
        .all()
    )

    product_ownership_counts = defaultdict(int)
    for owned in owned_entries:
        product_ownership_counts[owned.product_id] += 1

    total_price = 0.0
    for product_id_url, count in product_ownership_counts.items():
        all_scrapes = (
            sess.query(ScrapeData)
            .filter_by(product_id_url=product_id_url)
            .order_by(ScrapeData.scrape_date.desc())
            .all()
        )
        latest_scrape = all_scrapes[0] if all_scrapes else None

        if latest_scrape and latest_scrape.min_price:
            total_price += count * latest_scrape.min_price

    # logging.info(f"Query {product_ownership_counts}")

    return total_price


def get_total_bought_price(sess, product_type: str):
    my_condition = lambda: Product.product_type == "Singles" if product_type == "Singles" \
        else Product.product_type != "Singles"
    logging.info(f"Query {my_condition}")

    owned_entries = (
        sess.query(OwnedProduct)
        .join(Product, OwnedProduct.product_id == Product.id_url)
        .filter(my_condition())
        .all()
    )

    total_price = 0.0
    for owned in owned_entries:
        total_price += owned.buy_price

    logging.info(f"Query {owned_entries}")

    return total_price
