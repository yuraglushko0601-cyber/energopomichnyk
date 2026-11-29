"""Refresh Advanto and Comfy offers from product JSON-LD and preserve the previous values."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from html.parser import HTMLParser
import json
from pathlib import Path
import subprocess
import tempfile
from urllib.parse import urljoin, urlsplit

ROOT = Path(__file__).resolve().parent
HOST = "advanto.com.ua"
COMFY_SKUS = {
    "BLUETTI|Elite 200 V2": "3658300",
    "BLUETTI|EB3A": "2532735",
    "Powerness|Hiker U1000 (EU)": "2309568",
    "BLUETTI|Elite 300": "4067615",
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


def read_offer(html, url, sku=None):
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
            if sku is not None and str(node.get("sku")) != sku:
                continue
            offer_url = offer.get("url") or ""
            if sku is not None:
                offer_url = urljoin(url, offer_url)
            if offer.get("@type") == "Offer" and offer_url == url:
                matches.append(offer)
    if len(matches) != 1 or matches[0].get("priceCurrency") != "UAH":
        raise ValueError("Expected one UAH offer linked to the exact product URL")
    offer = matches[0]
    price = float(offer["price"])
    status = AVAILABILITY.get(offer.get("availability", "").rsplit("/", 1)[-1])
    if not 0 < price <= 10_000_000 or status is None:
        raise ValueError("Unrecognized price or availability")
    return price, status


def target(key, offer):
    url = urlsplit(offer["url"])
    if key in COMFY_SKUS and url.scheme == "https" and url.netloc == "comfy.ua":
        return True
    return (offer["shop"] == "Advanto" and url.scheme == "https"
            and url.netloc == HOST and url.path.startswith("/product/"))


def fetch_offer(url, sku=None):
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
    return read_offer(raw.decode("utf-8"), url, sku)


def refresh(key, previous, checked_on):
    updated = dict(previous)
    try:
        updated["uah"], updated["status"] = fetch_offer(previous["url"], COMFY_SKUS.get(key))
    except (ValueError, OSError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as error:
        if key in COMFY_SKUS and previous.get("availabilitySourceAge") != "структуровані дані сторінки":
            print(f"{key}: initial Comfy check failed: {error}")
            return key, previous
        updated["status"] = "unknown"
        updated["stockCheckNote"] = (
            f"Наявність не підтверджено {checked_on}. Збережено останню відому ціну."
        )
        print(f"{key}: {error}")
    else:
        updated.update(date=checked_on, availabilityCheckedOn=checked_on,
                       availabilitySourceAge="структуровані дані сторінки")
        updated.pop("stockCheckNote", None)
        updated.pop("sourceAgeDays", None)

    if (updated["uah"], updated["status"]) != (previous["uah"], previous["status"]):
        snapshot = {field: value for field, value in previous.items() if field != "history"}
        updated["history"] = [snapshot, *previous.get("history", [])]
    print(f"{key}: {updated['uah']:g} грн, {updated['status']}")
    return key, updated


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Run without writing prices.json")
    args = parser.parse_args()
    path = ROOT / "prices.json"
    original = json.loads(path.read_text(encoding="utf-8"))
    selected = [(key, offer) for key, offer in original.items() if target(key, offer)]
    if not selected:
        raise SystemExit("No supported offers configured")
    checked_on = datetime.now(timezone.utc).date().isoformat()
    with ThreadPoolExecutor(max_workers=3) as workers:
        results = dict(workers.map(lambda item: refresh(*item, checked_on), selected))
    if args.check:
        return int(any(offer["status"] == "unknown" for offer in results.values()))
    with tempfile.NamedTemporaryFile("w", dir=ROOT, encoding="utf-8", delete=False) as temporary:
        temporary.write(json.dumps(original | results, ensure_ascii=False, indent=2) + "\n")
    Path(temporary.name).replace(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
