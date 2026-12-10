"""Refresh merchant offers from product JSON-LD and preserve the previous values."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from html import unescape
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import subprocess
import tempfile
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
HOST = "advanto.com.ua"
VERIFIED_PRODUCT_URLS = {
    "BLUETTI|AC70P": "https://www.foxtrot.com.ua/uk/shop/portativniye_zaryadniye_stancii_bluetti_ac70p_1000w_864wh_lifepo4_portable_power_station.html",
    "BLUETTI|AC50P": "https://bluetti.energy/zaryadna-stantsiya-bluetti-ac50p-504wh-700w-eu-1416593",
    "Anker|535 PowerHouse": "https://atl.ua/ua/product/zaryadnaya-stanciya-anker-powerhouse-535-512wh-500w-a1751311-113626",
    "BLUETTI|AC60": "https://icenter.in.ua/gadzheti-i-drugoe-381/zaryadni-stanciyi/zaryadna-stantsiya-bluetti-ac60-600w-403wh",
    "Anker|SOLIX C800 Plus": "https://lifovolt.com/uk/product/zariadna-stantsiia-anker-solix-c800-plus-768-vt-hod-1200-vt-40567/",
    "BLUETTI|EB55": "https://avtolebedka.com.ua/zaryadna-stanciya-bluetti-700w-eb55",
    "BLUETTI|AC200P": "https://www.optics-pro.com.ua/ua/zaryadnye-stancii/zaryadnaya-stanciya-bluetti-ac200p",
    "BLUETTI|EB70": "https://www.optics-pro.com.ua/ua/zaryadnye-stancii/zaryadnaya-stanciya-bluetti-poweroak-eb70-1000w-716wh",
    "FOSSiBOT|F2400": "https://fossi-bot.com.ua/ua/products/f2400",
    "FOSSiBOT|F1200": "https://fossi-bot.com.ua/ua/products/f1200",
}
VERIFIED_ALTERNATIVE_URLS = {
    "BLUETTI|AC70P": (
        "https://bluetti.energy/zaryadna-stantsiya-bluetti-ac70p-864wh-1000w-eu-1242417",
        "https://prom.ua/ua/m5758488365455486446-portativnaya-zaryadnaya-stantsiya.html",
    ),
    "BLUETTI|EB3A": (
        "https://lifovolt.com/uk/product/zariadna-stantsiia-bluetti-eb3a-268-vt-hod-600-vt-40544/",
        "https://prom.ua/ua/m-98624899927195772-zaryadnaya-stantsiya-bluetti.html",
    ),
    "EcoFlow|RIVER 2 Max": (
        "https://lifovolt.com/uk/product/zariadna-stantsiia-ecoflow-river-2-max-512-vt-hod-500-vt-40522/",
        "https://prom.ua/ua/m8482438170727610035-zaryadnaya-stantsiya-ecoflow.html",
    ),
    "EcoFlow|RIVER 3 Plus": (
        "https://komarov.com.ua/zariadna-stantsiiaecoflow-river-3-plus",
        "https://lifovolt.com/uk/product/zariadna-stantsiia-ecoflow-river-3-plus-286-vt-hod-600-vt-40526/",
    ),
    "Jackery|Explorer 300 Plus": ('https://prom.ua/ua/m-1196428183872870271-zaryadnaya-stantsiya-jackery.html',),

    "EcoFlow|DELTA 3 Classic": ('https://lifovolt.com/uk/product/zariadna-stantsiia-ecoflow-delta-3-classic-1024-vt-hod-1800-vt-40533/',),
    "BLUETTI|EB55": ('https://www.optics-pro.com.ua/zaryadnye-stancii/zaryadnaya-stanciya-bluetti-eb55-537wh',),
    "BLUETTI|AC50P": ('https://lifovolt.com/uk/product/zariadna-stantsiia-bluetti-ac50p-504-vt-hod-700-vt-40545/',),
    "Anker|SOLIX C1000 Gen 2": ('https://lifovolt.com/uk/product/zariadna-stantsiia-anker-solix-c1000-gen-2-1024-vt-hod-2000-vt-40571/',),
    "FOSSiBOT|F1800": ('https://fossi-bot.com.ua/ua/products/f1800', 'https://www.motoblok.biz/ua/catalog/14543/zaryadni-stanciyi/87767/zaryadna-stanciya-fossibot-f1800.html', 'https://openshop.ua/zaryadna-stanciya-fossibot-f1800/',),
}
MARKETPLACE_SELLERS = {
    "https://openshop.ua/zaryadna-stanciya-fossibot-f1800/": 'Карамба',
    "https://prom.ua/ua/m8482438170727610035-zaryadnaya-stantsiya-ecoflow.html": 'Linka - для зв’язку, інтернету та автономності',
    "https://prom.ua/ua/m-98624899927195772-zaryadnaya-stantsiya-bluetti.html": 'ECO-X',
    "https://prom.ua/ua/m5758488365455486446-portativnaya-zaryadnaya-stantsiya.html": '"Твій Дім" - Інтернет-гіпермаркет',
}
MAX_BYTES = 1_000_000
AVAILABILITY = {
    "InStock": "in_stock",
    "OutOfStock": "out_of_stock",
    "SoldOut": "out_of_stock",
    "PreOrder": "expected",
    "PreSale": "expected",
    "BackOrder": "expected",
}


class StructuredData(HTMLParser):
    def __init__(self):
        super().__init__()
        self.current = None
        self.documents = []

    def handle_starttag(self, tag, attrs):
        if tag == "script" and dict(attrs).get("type") == "application/ld+json":
            self.current = []

    def handle_data(self, data):
        if self.current is not None:
            self.current.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self.current is not None:
            self.documents.append("".join(self.current))
            self.current = None


def read_offer(html, url):
    parser = StructuredData()
    parser.feed(html)
    matches = []
    for document in parser.documents:
        data = json.loads(document)
        nodes = data if isinstance(data, list) else data.get("@graph", [data])
        for node in nodes:
            offer = node.get("offers")
            if node.get("@type") != "Product" or not isinstance(offer, dict):
                continue
            if offer.get("@type") == "Offer" and offer.get("url") == url:
                matches.append(offer)
    if len(matches) != 1 or matches[0].get("priceCurrency") != "UAH":
        raise ValueError("Expected one UAH offer linked to the exact product URL")
    offer = matches[0]
    if expected_seller := MARKETPLACE_SELLERS.get(url):
        seller = unescape(offer.get("seller", {}).get("name", "")).strip()
        if seller != expected_seller:
            raise ValueError("Marketplace page no longer identifies the verified seller")
        if offer.get("itemCondition", "").rsplit("/", 1)[-1] != "NewCondition":
            raise ValueError("Marketplace page no longer confirms a new product")
    price = float(offer["price"])
    status = AVAILABILITY.get(offer.get("availability", "").rsplit("/", 1)[-1])
    if not 0 < price <= 10_000_000 or status is None:
        raise ValueError("Unrecognized price or availability")
    return price, status


def target(key, offer):
    if VERIFIED_PRODUCT_URLS.get(key) == offer["url"]:
        return True
    url = urlsplit(offer["url"])
    return (offer["shop"] == "Advanto" and url.scheme == "https"
            and url.netloc == HOST and url.path.startswith("/product/"))


def fetch_offer(url):
    response = subprocess.run(
        ["curl", "--silent", "--show-error", "--fail", "--max-time", "15",
         "--max-filesize", str(MAX_BYTES), "--write-out", "\n%{http_code}", url],
        check=True, capture_output=True, timeout=20,
    )
    raw, _, status = response.stdout.rpartition(b"\n")
    if status != b"200":
        raise ValueError("Unexpected redirect or HTTP status")
    if len(raw) > MAX_BYTES:
        raise ValueError("Product page too large")
    return read_offer(raw.decode("utf-8"), url)


def refresh(key, previous, checked_on):
    updated = dict(previous)
    try:
        updated["uah"], updated["status"] = fetch_offer(previous["url"])
    except (ValueError, OSError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as error:
        updated["status"] = "unknown"
        updated["stockCheckNote"] = (
            f"Наявність не підтверджено {checked_on}. Збережено останню відому ціну."
        )
        detail = str(error)
        if isinstance(error, subprocess.CalledProcessError) and error.stderr:
            detail = error.stderr.decode("utf-8", errors="replace").strip()
        print(f"{key} ({updated['shop']}): {detail}")
    else:
        updated.update(date=checked_on, availabilityCheckedOn=checked_on,
                       availabilitySourceAge="структуровані дані сторінки")
        updated.pop("stockCheckNote", None)
        updated.pop("sourceAgeDays", None)

    if (updated["uah"], updated["status"]) != (previous["uah"], previous["status"]):
        snapshot = {field: value for field, value in previous.items() if field not in {"history", "alternatives"}}
        updated["history"] = [snapshot, *previous.get("history", [])]
    print(f"{key} ({updated['shop']}): {updated['uah']:g} грн, {updated['status']}")
    return updated


def report_refresh(selected, results):
    failures = []
    price_changes = 0
    stock_changes = 0
    for (key, _, previous), updated in zip(selected, results, strict=True):
        if updated["status"] == "unknown":
            failures.append(f"{key.replace('|', ' ')} ({updated['shop']})")
        price_changes += updated["uah"] != previous["uah"]
        stock_changes += updated["status"] != previous["status"]

    lines = [
        "### Перевірка цін і наявності",
        "",
        f"- Пропозицій перевірено: {len(results)}",
        f"- Дані отримано: {len(results) - len(failures)}",
        f"- Дані не отримано: {len(failures)}",
        f"- Змінилася ціна: {price_changes}",
        f"- Змінився статус наявності: {stock_changes}",
    ]
    if failures:
        lines.extend([
            "",
            "Останню відому ціну збережено. Наявність не підтверджено.",
            "",
            *(f"- {offer}" for offer in failures),
        ])

    summary = "\n".join(lines)
    print(summary)
    if summary_path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(summary_path).open("a", encoding="utf-8") as output:
            output.write(f"{summary}\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Run without writing prices.json")
    args = parser.parse_args()
    path = ROOT / "prices.json"
    original = json.loads(path.read_text(encoding="utf-8"))
    selected = [(key, None, offer) for key, offer in original.items() if target(key, offer)]
    selected.extend(
        (key, index, alternative)
        for key, offer in original.items()
        for index, alternative in enumerate(offer.get("alternatives", []))
        if alternative["url"] in VERIFIED_ALTERNATIVE_URLS.get(key, ())
    )
    if not selected:
        raise SystemExit("No supported offers configured")
    checked_on = datetime.now(timezone.utc).date().isoformat()
    with ThreadPoolExecutor(max_workers=3) as workers:
        results = list(workers.map(lambda item: refresh(item[0], item[2], checked_on), selected))
    report_refresh(selected, results)
    if args.check:
        return int(any(offer["status"] == "unknown" for offer in results))
    for (key, index, _), offer in zip(selected, results, strict=True):
        if index is None:
            original[key] = offer
        else:
            original[key]["alternatives"][index] = offer
    with tempfile.NamedTemporaryFile("w", dir=ROOT, encoding="utf-8", delete=False) as temporary:
        temporary.write(json.dumps(original, ensure_ascii=False, indent=2) + "\n")
    Path(temporary.name).replace(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
