from __future__ import annotations
import json
import re
import time
from datetime import datetime, timezone
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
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
    "calendar", "shows", "upcoming events", "learn more", "read more"
}

def is_valid_title(title: str) -> bool:
    if not title:
        return False
    clean = re.sub(r"\s+", " ", title).strip()
    if len(clean) < 3 or len(clean) > 140:
        return False
    if clean.lower() in NOISE_TITLES:
        return False
    
    lower = clean.lower()
    date_patterns = [
        r"^(monday|tuesday|wednesday|thursday|friday|saturday|sunday)",
        r"^(january|february|march|april|may|june|july|august|september|october|november|december)",
        r"^(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\.?\s+\d{1,2}",
        r"^\d{1,2}[/\-]\d{1,2}"
    ]
    if any(re.search(pat, lower) for pat in date_patterns):
        return False
        
    return True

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
    return None

def build_event(venue: dict, date_iso: str, title: str, ticket_url: str) -> dict:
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
        "ticket_url": urljoin(venue["calendar_url"], ticket_url or venue["calendar_url"]),
        "sold_out": "SOLD OUT" in clean_title.upper()
    }

def extract_anthology_events(soup: BeautifulSoup, venue: dict) -> list[dict]:
    found = []
    seen = set()
    items = soup.select(".w-dyn-item, [role='listitem'], article, .show-item")
    if not items:
        items = soup.find_all("div")

    for item in items:
        text = item.get_text(" | ", strip=True)
        if len(text) < 12 or len(text) > 900:
            continue

        date_iso = infer_iso_date(text)
        if not date_iso:
            continue

        title = ""
        for el in item.find_all(["h1", "h2", "h3", "h4", "a", "div", "p"]):
            if el.name == "div" and len(el.find_all()) > 0:
                continue
            cand = re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()
            if (
                is_valid_title(cand)
                and not infer_iso_date(cand)
                and "inside of a div block" not in cand.lower()
                and not re.match(r"^\d{1,2}:\d{2}\s*(am|pm)$", cand, re.I)
            ):
                title = cand
                break

        if not title:
            continue

        tix_link = item.find("a", href=re.compile(r"opendate|thundertix|ticket|etix|eventbrite", re.I))
        if not tix_link:
            for a in item.find_all("a", href=True):
                if "buy ticket" in a.get_text(" ", strip=True).lower():
                    tix_link = a
                    break
        if not tix_link:
            tix_link = item.find("a", href=True)

        ticket_url = tix_link["href"] if tix_link else venue["calendar_url"]

        key = (date_iso, title.lower())
        if key not in seen:
            seen.add(key)
            found.append(build_event(venue, date_iso, title, ticket_url))

    return found

def extract_eventbrite_events(soup: BeautifulSoup, venue: dict) -> list[dict]:
    found = []
    seen = set()
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
            items = data if isinstance(data, list) else [data]
            for item in items:
                if item.get("@type") == "ItemList" and "itemListElement" in item:
                    for element in item["itemListElement"]:
                        ev = element.get("item", {})
                        if ev.get("@type") == "Event":
                            name = ev.get("name")
                            start_date = ev.get("startDate")
                            url = ev.get("url")
                            if name and start_date:
                                date_iso = start_date[:10]
                                if is_valid_title(name):
                                    key = (date_iso, name.lower())
                                    if key not in seen:
                                        seen.add(key)
                                        found.append(build_event(venue, date_iso, name, url))
        except Exception:
            continue

    if not found:
        for card in soup.select("div[class*='event-card'], article, div.search-main-content__events-list > div"):
            text = card.get_text(" | ", strip=True)
            date_iso = infer_iso_date(text)
            if not date_iso:
                continue
            heading = card.find(["h2", "h3", "h4", "a"])
            if not heading:
                continue
            title = heading.get_text(" ", strip=True)
            if not is_valid_title(title):
                continue
            link = card.find("a", href=True)
            ticket_url = link["href"] if link else venue["calendar_url"]

            key = (date_iso, title.lower())
            if key not in seen:
                seen.add(key)
                found.append(build_event(venue, date_iso, title, ticket_url))
                
    return found

def extract_bugjar_events(soup: BeautifulSoup, venue: dict) -> list[dict]:
    found = []
    seen = set()
    for item in soup.select("article, .post, .event, div"):
        text = item.get_text(" | ", strip=True)
        date_iso = infer_iso_date(text)
        if not date_iso:
            continue
        
        candidates = []
        for el in item.find_all(["h2", "h3", "h4", "a", "p", "strong"]):
            t_text = el.get_text(" ", strip=True)
            if is_valid_title(t_text) and not infer_iso_date(t_text):
                candidates.append(t_text)
                
        title = ""
        for c in candidates:
            if len(c) > 3 and not any(day in c.lower() for day in ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]):
                title = c
                break
                
        if not title:
            continue

        link = item.find("a", href=True)
        ticket_url = link["href"] if link else venue["calendar_url"]

        key = (date_iso, title.lower())
        if key not in seen:
            seen.add(key)
            found.append(build_event(venue, date_iso, title, ticket_url))
    return found

def extract_generic_cards(soup: BeautifulSoup, venue: dict) -> list[dict]:
    found = []
    seen = set()
    for card in soup.select("article, .event, .show, .concert, [class*='event'], [class*='show'], div"):
        text = card.get_text(" | ", strip=True)
        if len(text) < 10 or len(text) > 800:
            continue
        date_iso = infer_iso_date(text)
        if not date_iso:
            continue

        heading = card.find(["h1", "h2", "h3", "h4", "strong"])
        if not heading:
            continue
        title = heading.get_text(" ", strip=True)
        if not is_valid_title(title):
            continue

        link = card.find("a", href=re.compile(r"ticket|eventbrite|etix|tixr|show|event", re.I)) or card.find("a", href=True)
        ticket_url = link["href"] if link else venue["calendar_url"]

        key = (date_iso, title.lower())
        if key not in seen:
            seen.add(key)
            found.append(build_event(venue, date_iso, title, ticket_url))
    return found

def scrape_venue(venue: dict) -> list[dict]:
    try:
        time.sleep(1.0)
        resp = requests.get(venue["calendar_url"], headers=HEADERS, timeout=25)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")

        found = []
        if venue.get("parser") == "webflow_anthology" or venue["id"] == "anthology-roc":
            found = extract_anthology_events(soup, venue)
        elif venue["id"] in ["water-street-roc", "photo-city-roc"]:
            found = extract_eventbrite_events(soup, venue)
        elif venue["id"] == "bug-jar-roc":
            found = extract_bugjar_events(soup, venue)
            
        if not found:
            found = extract_generic_cards(soup, venue)
            
        return found
    except Exception as exc:
        print(f"[WARN] Failed scraping {venue['name']}: {exc}")
        return []

def main():
    today_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    try:
        with open("venues.json", "r", encoding="utf-8") as f:
            content = f.read().strip()
            venues = json.loads(content) if content else []
    except Exception as e:
        print(f"[ERROR] Could not load venues.json: {e}")
        return

    existing_events = {}
    try:
        with open("events.json", "r", encoding="utf-8") as f:
            content = f.read().strip()
            if content:
                existing_data = json.loads(content)
                existing_events = {e["id"]: e for e in existing_data.get("events", [])}
    except Exception:
        existing_events = {}

    merged = {eid: ev for eid, ev in existing_events.items() if ev.get("date", "") >= today_iso}
    new_count = 0

    for venue in venues:
        if not venue.get("active", True):
            continue
        scraped = scrape_venue(venue)
        print(f"[INFO] {venue['name']}: {len(scraped)} events parsed")
        for ev in scraped:
            if ev["date"] < today_iso or not is_valid_title(ev["artist"]):
                continue
            if ev["id"] not in merged:
                ev["first_seen"] = today_iso
                ev["is_new"] = True
                new_count += 1
            else:
                ev["first_seen"] = merged[ev["id"]].get("first_seen", today_iso)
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

    print(f"[DONE] Saved {len(sorted_events)} active shows.")

if __name__ == "__main__":
    main()
