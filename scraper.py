import json
import re
from datetime import datetime, timezone
from urllib.parse import urljoin, urlencode, urlparse, parse_qs, urlunparse
import requests
from bs4 import BeautifulSoup

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; UpstateGigGuideBot/1.0; +https://upstate-gig-guide.davidwaltman.workers.dev)"
}

# Optional affiliate tags (fill in once approved on Impact / CJ / Partnerize)
AFFILIATE_PARAMS = {
    "ticketmaster.com": {"camefrom": "CFC_BUYAT_YOUR_ID"},
    "stubhub.com": {"gcid": "YOUR_STUBHUB_ID"},
    "vividseats.com": {"wsUser": "YOUR_VIVID_ID"},
    "seatgeek.com": {"aid": "YOUR_SEATGEEK_ID"},
}

def apply_affiliate(url: str) -> str:
    if not url:
        return ""
    parsed = urlparse(url)
    host = parsed.netloc.lower().replace("www.", "")
    for domain, params in AFFILIATE_PARAMS.items():
        if domain in host and not any("YOUR_" in v for v in params.values()):
            query = parse_qs(parsed.query)
            for k, v in params.items():
                query[k] = [v]
            return urlunparse(parsed._replace(query=urlencode(query, doseq=True)))
    return url

def extract_jsonld_events(soup: BeautifulSoup, venue: dict) -> list[dict]:
    """Extracts Schema.org Event / MusicEvent JSON-LD blocks used by Eventbrite, WordPress Events, Ticketmaster, and Etix."""
    found = []
    for script in soup.find_all("script", type="application/ld+json"):
        raw = script.string or ""
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue

        items = data if isinstance(data, list) else data.get("@graph", [data])
        for item in items:
            if not isinstance(item, dict):
                continue
            item_type = item.get("@type", "")
            types = item_type if isinstance(item_type, list) else [item_type]
            if not any(t in ("Event", "MusicEvent", "ComedyEvent", "Festival") for t in types):
                continue

            title = (item.get("name") or "").strip()
            start_raw = (item.get("startDate") or "").strip()
            ticket_url = (item.get("url") or "").strip()
            offers = item.get("offers")
            if isinstance(offers, dict) and offers.get("url"):
                ticket_url = offers["url"]
            elif isinstance(offers, list) and offers and isinstance(offers[0], dict) and offers[0].get("url"):
                ticket_url = offers[0]["url"]

            if not title or not start_raw:
                continue

            date_iso = start_raw[:10]
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", date_iso):
                continue

            status = item.get("eventStatus", "")
            sold_out = "SoldOut" in str(status) or "SOLD OUT" in title.upper()
            cancelled = "Cancelled" in str(status) or "CANCELLED" in title.upper()
            if cancelled:
                continue

            found.append({
                "id": f"{venue['id']}-{date_iso}-{re.sub(r'[^a-z0-9]+', '-', title.lower()).strip('-')[:40]}",
                "venue_id": venue["id"],
                "venue_name": venue["name"],
                "city": venue["city"],
                "region": venue["region"],
                "date": date_iso,
                "artist": re.sub(r"\s+", " ", title),
                "ticket_url": apply_affiliate(urljoin(venue["calendar_url"], ticket_url or venue["calendar_url"])),
                "sold_out": sold_out
            })
    return found

def scrape_venue(venue: dict) -> list[dict]:
    try:
        resp = requests.get(venue["calendar_url"], headers=HEADERS, timeout=20)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        return extract_jsonld_events(soup, venue)
    except Exception as exc:
        print(f"[WARN] Failed scraping {venue['name']}: {exc}")
        return []

def main():
    today_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    with open("venues.json", "r", encoding="utf-8") as f:
        venues = json.load(f)

    try:
        with open("events.json", "r", encoding="utf-8") as f:
            existing_data = json.load(f)
            existing_events = {e["id"]: e for e in existing_data.get("events", [])}
    except FileNotFoundError:
        existing_events = {}

    merged = {}
    # Keep existing future shows in case a venue page temporarily hiccups
    for eid, ev in existing_events.items():
        if ev.get("date", "") >= today_iso:
            merged[eid] = ev

    new_count = 0
    for venue in venues:
        if not venue.get("active", True):
            continue
        scraped = scrape_venue(venue)
        print(f"[INFO] {venue['name']}: {len(scraped)} events parsed")
        for ev in scraped:
            if ev["date"] < today_iso:
                continue
            if ev["id"] not in merged:
                ev["first_seen"] = today_iso
                ev["is_new"] = True
                new_count += 1
            else:
                ev["first_seen"] = merged[ev["id"]].get("first_seen", today_iso)
                # Keep "NEW" badge for 7 days after first discovery
                days_old = (datetime.strptime(today_iso, "%Y-%m-%d") - datetime.strptime(ev["first_seen"], "%Y-%m-%d")).days
                ev["is_new"] = days_old <= 7
            merged[ev["id"]] = ev

    sorted_events = sorted(merged.values(), key=lambda x: (x["date"], x["venue_name"], x["artist"]))

    output = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "total_events": len(sorted_events),
        "new_today": new_count,
        "events": sorted_events
    }

    with open("events.json", "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)

    print(f"[DONE] Saved {len(sorted_events)} active shows ({new_count} newly added).")

if __name__ == "__main__":
    main()
