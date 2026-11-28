import json
import re
from datetime import datetime, timezone
from urllib.parse import urljoin, urlencode, urlparse, parse_qs, urlunparse
import requests
from bs4 import BeautifulSoup

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9"
}

AFFILIATE_PARAMS = {
    "ticketmaster.com": {"camefrom": "CFC_BUYAT_YOUR_ID"},
    "stubhub.com": {"gcid": "YOUR_STUBHUB_ID"},
    "vividseats.com": {"wsUser": "YOUR_VIVID_ID"},
    "seatgeek.com": {"aid": "YOUR_SEATGEEK_ID"},
}

MONTH_MAP = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6,
    "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12
}

NOISE_TITLES = {
    "events", "event", "all events", "tickets", "buy tickets", "get tickets",
    "more info", "details", "info", "rsvp", "sold out", "view event",
    "calendar", "shows", "upcoming events", "learn more", "read more",
    "google calendar", "ics", "map", "view map"
}

def is_valid_title(title: str) -> bool:
    if not title:
        return False
    clean = re.sub(r"\s+", " ", title).strip()
    if len(clean) < 3 or len(clean) > 140:
        return False
    low = clean.lower().strip("•|/-: ")
    if low in NOISE_TITLES or low.startswith("events"):
        return False
    if infer_iso_date(clean) and len(clean) < 22:
        return False
    return True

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

def infer_iso_date(text: str) -> str | None:
    if not text:
        return None
    m_iso = re.search(r"\b(20\d{2})-(\d{2})-(\d{2})\b", text)
    if m_iso:
        return f"{m_iso.group(1)}-{m_iso.group(2)}-{m_iso.group(3)}"

    m_word = re.search(
        r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(20\d{2}))?\b",
        text,
        re.IGNORECASE
    )
    if m_word:
        month = MONTH_MAP[m_word.group(1).lower().rstrip(".")]
        day = int(m_word.group(2))
        now = datetime.now(timezone.utc)
        year = int(m_word.group(3)) if m_word.group(3) else now.year
        if not m_word.group(3):
            try:
                candidate = datetime(year, month, day, tzinfo=timezone.utc)
                if (now - candidate).days > 30:
                    year += 1
            except ValueError:
                return None
        try:
            return datetime(year, month, day).strftime("%Y-%m-%d")
        except ValueError:
            return None

    m_slash = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(20\d{2}|\d{2}))?\b", text)
    if m_slash:
        month, day = int(m_slash.group(1)), int(m_slash.group(2))
        now = datetime.now(timezone.utc)
        if m_slash.group(3):
            y = int(m_slash.group(3))
            year = y + 2000 if y < 100 else y
        else:
            year = now.year
            try:
                if (now - datetime(year, month, day, tzinfo=timezone.utc)).days > 30:
                    year += 1
            except ValueError:
                return None
        try:
            return datetime(year, month, day).strftime("%Y-%m-%d")
        except ValueError:
            return None

    return None

def build_event(venue: dict, date_iso: str, title: str, ticket_url: str, sold_out: bool = False) -> dict:
    clean_title = re.sub(r"\s+", " ", title).strip()
    slug = re.sub(r"[^a-z0-9]+", "-", clean_title.lower()).strip("-")[:40]
    return {
        "id": f"{venue['id']}-{date_iso}-{slug}",
        "venue_id": venue["id"],
        "venue_name": venue["name"],
        "city": venue["city"],
        "region": venue["region"],
        "date": date_iso,
        "artist": clean_title,
        "ticket_url": apply_affiliate(urljoin(venue["calendar_url"], ticket_url or venue["calendar_url"])),
        "sold_out": sold_out or ("SOLD OUT" in clean_title.upper())
    }

def extract_jsonld_events(soup: BeautifulSoup, venue: dict) -> list[dict]:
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

            if not is_valid_title(title) or not start_raw:
                continue

            date_iso = start_raw[:10]
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", date_iso):
                continue

            status = str(item.get("eventStatus", ""))
            if "Cancelled" in status or "CANCELLED" in title.upper():
                continue

            found.append(build_event(venue, date_iso, title, ticket_url, "SoldOut" in status))
    return found

def extract_squarespace_events(soup: BeautifulSoup, venue: dict) -> list[dict]:
    """Dedicated parser for Squarespace event lists (e.g., The Horseshoe Tavern)."""
    found = []
    seen = set()
    for item in soup.select(".eventlist-event"):
        title_el = item.select_one(".eventlist-title, .eventlist-title-link, h1, h2")
        if not title_el:
            continue
        title = title_el.get_text(" ", strip=True)
        if not is_valid_title(title):
            continue

        time_el = item.select_one("time[datetime]")
        date_iso = time_el["datetime"][:10] if time_el and time_el.get("datetime") else infer_iso_date(item.get_text(" ", strip=True))
        if not date_iso or not re.match(r"^\d{4}-\d{2}-\d{2}$", date_iso):
            continue

        link = item.select_one("a[href*='ticket'], a[href*='showclix'], a[href*='eventbrite'], a[href*='dice'], a.eventlist-button, .eventlist-title-link")
        ticket_url = link["href"] if link and link.get("href") else venue["calendar_url"]

        key = (date_iso, title.lower())
        if key not in seen:
            seen.add(key)
            found.append(build_event(venue, date_iso, title, ticket_url, "sold out" in item.get_text(" ", strip=True).lower()))
    return found

def extract_eventbrite_org(html: str, soup: BeautifulSoup, venue: dict) -> list[dict]:
    found = []
    seen = set()
    for m in re.finditer(r'"name"\s*:\s*"([^"]{3,120})".*?"start_date"\s*:\s*"(20\d{2}-\d{2}-\d{2})".*?"url"\s*:\s*"(https://www\.eventbrite\.com/e/[^"]+)"', html):
        title, date_iso, url = m.group(1), m.group(2), m.group(3)
        if is_valid_title(title) and (date_iso, title.lower()) not in seen:
            seen.add((date_iso, title.lower()))
            found.append(build_event(venue, date_iso, title, url))

    if found:
        return found

    for a in soup.find_all("a", href=re.compile(r"eventbrite\.com/e/")):
        href = a["href"].split("?")[0]
        container = a.find_parent(["article", "section", "li", "div"])
        for _ in range(3):
            if container and container.parent and len(container.get_text(" ", strip=True)) < 450:
                container = container.parent
        blob = container.get_text(" | ", strip=True) if container else a.get_text(" ", strip=True)
        date_iso = infer_iso_date(blob)
        heading = container.find(["h1", "h2", "h3", "h4"]) if container else None
        title = heading.get_text(" ", strip=True) if heading else a.get_text(" ", strip=True)
        if date_iso and is_valid_title(title) and (date_iso, title.lower()) not in seen:
            seen.add((date_iso, title.lower()))
            found.append(build_event(venue, date_iso, title, href, "sold out" in blob.lower()))
    return found

def extract_webflow_anthology(soup: BeautifulSoup, venue: dict) -> list[dict]:
    found = []
    seen = set()
    for item in soup.select(".w-dyn-item"):
        full_text = item.get_text(" | ", strip=True)
        date_iso = infer_iso_date(full_text)
        if not date_iso:
            continue
        segments = [s.strip() for s in full_text.split("|") if s.strip()]
        title = ""
        for seg in segments:
            if not is_valid_title(seg):
                continue
            if re.match(r"^\d{1,2}:\d{2}\s*(am|pm)$", seg.lower()):
                continue
            title = seg
            break
        if not title:
            continue
        link = item.find("a", href=re.compile(r"eventbrite|ticketweb|theticketing|dice|tixr|etix|ticket", re.I)) or item.find("a", href=True)
        ticket_url = link["href"] if link else venue["calendar_url"]
        key = (date_iso, title.lower())
        if key not in seen:
            seen.add(key)
            found.append(build_event(venue, date_iso, title, ticket_url, "sold out" in full_text.lower()))
    return found

def extract_generic_cards(soup: BeautifulSoup, venue: dict) -> list[dict]:
    found = []
    seen = set()
    # Notice: 'li' removed so nav/tag lists never pollute results
    selectors = [
        "article", ".type-tribe_events", ".tribe-events-calendar-list__event",
        "[class*='event-item']", "[class*='event-card']",
        "[class*='show-item']", "[class*='concert']", ".tw-section"
    ]
    for card in soup.select(", ".join(selectors)):
        text = card.get_text(" | ", strip=True)
        if len(text) < 12 or len(text) > 1200:
            continue
        date_iso = infer_iso_date(text)
        if not date_iso:
            continue

        title = ""
        for tag in card.find_all(["h1", "h2", "h3", "h4", "strong", "a"]):
            candidate = tag.get_text(" ", strip=True)
            if is_valid_title(candidate):
                title = candidate
                break

        if not title:
            continue

        link = card.find("a", href=re.compile(r"ticket|eventbrite|etix|tixr|ticketmaster|seetickets|dice|show|event", re.I)) or card.find("a", href=True)
        ticket_url = link["href"] if link else venue["calendar_url"]

        key = (date_iso, title.lower())
        if key in seen:
            continue
        seen.add(key)
        found.append(build_event(venue, date_iso, title, ticket_url, "sold out" in text.lower()))
    return found

def scrape_venue(venue: dict) -> list[dict]:
    try:
        resp = requests.get(venue["calendar_url"], headers=HEADERS, timeout=25)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")

        # 1. Squarespace check first (Horseshoe Tavern) so JSON-LD/generic doesn't grab nav tags
        if soup.select_one(".eventlist-event"):
            sq_events = extract_squarespace_events(soup, venue)
            if sq_events:
                return sq_events

        events = extract_jsonld_events(soup, venue)
        if not events and venue.get("parser") == "eventbrite_org":
            events = extract_eventbrite_org(resp.text, soup, venue)
        if not events and venue.get("parser") == "webflow_anthology":
            events = extract_webflow_anthology(soup, venue)
        if not events:
            events = extract_generic_cards(soup, venue)
        return events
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

    # Rebuild cleanly from fresh scrape while preserving first_seen timestamps
    first_seen_map = {eid: ev.get("first_seen", today_iso) for eid, ev in existing_events.items()}
    merged = {}
    new_count = 0

    for venue in venues:
        if not venue.get("active", True):
            continue
        scraped = scrape_venue(venue)
        print(f"[INFO] {venue['name']}: {len(scraped)} events parsed")
        for ev in scraped:
            if ev["date"] < today_iso or not is_valid_title(ev["artist"]):
                continue
            if ev["id"] not in first_seen_map:
                ev["first_seen"] = today_iso
                ev["is_new"] = True
                new_count += 1
            else:
                ev["first_seen"] = first_seen_map[ev["id"]]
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
