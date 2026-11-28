from enum import Enum


class ScrapingSelectorsEnum(Enum):
    PRODUCT_NAME = "div.page-title-container > div.flex-fill > h1"
    SEALED_TOTAL_AVAILABILITY = "#tabContent-info > div > div > div > div.info-list-container > dl > dd:nth-child(3)"
    SINGLES_TOTAL_AVAILABILITY = "#tabContent-info > div > div > div > div.info-list-container > dl > dd:nth-child(12)"
    PRODUCT_INFO = "#tabContent-info .info-list-container dl"
    OFFER_ROWS = "#table .table-body > .article-row"
    TABLE_PRICES = "div.col-offer > div.price-container span.color-primary.fw-bold"
    TABLE_AVAILABILITIES = "div.col-offer > div.amount-container > span"
    SEALED_IMAGE = "#image > div > img"
    SINGLES_IMAGE = "#image > div > div > div:nth-child(2) > div > img"
    CARD_NUMBER = "#tabContent-info > div > div > div > div.info-list-container > dl > dd.d-md-block.col-6.col-xl-7"
    SET_NAME = "#tabContent-info > div > div > div > div.info-list-container > dl > dd:nth-child(6) > div > a.mb-2"
    POKEMON_SPECIES = "#tabContent-info > div > div > div > div.info-list-container > dl > dd:nth-child(10) > a"

    # Species and TotalAvailability
