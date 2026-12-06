#!/usr/bin/env python3
"""
Upstate Gig Guide scraper.

For each venue in venues.json it tries these sources, in order, and uses the
first one that yields valid events:

  1. tribe   - WordPress "The Events Calendar" REST API (/wp-json/tribe/events/v1/events)
  2. jsonld  - schema.org Event data embedded in the page
  3. html    - <time datetime=...> elements, title taken from the nearest heading
  4. css     - explicit selectors you provide per venue (use for odd sites)
  5. linkcards - finds event detail links, then the card around each one
               (best for sites with no structured data). Config:
               "linkcards": {"link": "a[href*='/event/']", "venue_filter": "Montage Music Hall"}

    linkcards options: "stop_at": "Past Events" (ignore links after that heading)

Debug a venue:  python scrape_events.py --inspect <venue-id>
Test any address: python scrape_events.py --inspect https://example.com/events

Optional per-venue keys in venues.json:
  "method": "tribe" | "jsonld" | "html" | "css"     (force one source)
  "api_url": "https://.../wp-json/tribe/events/v1/events"
  "ticketmaster": {"venue_id": "KovZ...", "classification": "music"}   (needs env TICKETMASTER_API_KEY;
                    find ids with: python scrape_events.py --find-venue "History" CA)
  "calendar_id": "abc123@group.calendar.google.com"   (public Google Calendar; or "ical_url": "https://.../x.ics")
  "method": "wppage", "wp_page": {"slug": "events-calendar"}   (hand-typed WordPress page read via /wp-json/,
                    lines like "11.28.26 / Band Name / 5pm-8pm")
  "strip_suffix": [" \u2013 Sportsmens"]   (remove this ending from every title)
  "exclude": ["trivia", "open mic"]     (skip titles containing any of these words)
  "css": {"item": ".card", "title": "h3", "date": "time", "link": "a",
          "strip_date": true}     ("title" may be omitted when the item itself is the title)
  "page_param": "pno", "max_pages": 4    (also fetch ?pno=2, ?pno=3... for css/linkcards)

If a venue returns nothing, its events from the previous events.json are kept
so a broken site never makes a venue vanish. A per-venue report is written to
scrape_report.json.
"""
import html
import json
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
from datetime import time as dtime
from urllib.parse import quote, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}
TIMEOUT = 20
MAX_TITLE_LEN = 120
HORIZON_DAYS = 400

# Exact-match (case-insensitive) titles that are never real events.
BAD_TITLES = {
    "home", "about", "contact", "menu", "events", "event", "calendar",
    "events calendar", "event calendar", "month", "photo", "summary", "list",
    "day", "week", "map", "today", "more info", "tickets", "buy tickets",
    "events & tickets", "all events", "view all", "continue reading",
    "read more", "filter events", "search",
}
# Substring/regex patterns that mark a listing as not a show.
EXCLUDE_RE = re.compile(r"\bclosed for\b|\bprivate (?:event|party)\b", re.I)

MONTHS = (r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|"
          r"Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)")
MONTH_NUM = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
# (?![a-z]) instead of \b so "DEC12" works but "MARTINELLI 12" does not.
TEXT_DATE = re.compile(
    rf"\b({MONTHS})(?![a-z])\.?\s*(\d{{1,2}})(?:st|nd|rd|th)?(?!\d)(?:,?\s*(\d{{4}}))?", re.I)
NUM_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b")
WALLCLOCK = re.compile(r"(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2}))?")
WEEKDAYS = r"(?:mon(?:day)?|tue(?:s(?:day)?)?|wed(?:nesday)?|thu(?:r(?:s(?:day)?)?)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)"
WEEKDAY_BEFORE = re.compile(rf"\b({WEEKDAYS})\b\.?,?\s*$", re.I)
STRIP_DATE = re.compile(rf"(?:\b{WEEKDAYS}\b\.?,?\s*)?{TEXT_DATE.pattern}", re.I)
WEEKDAY_NUM = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


# ----------------------------------------------------------------- helpers
def clean_text(s):
    s = html.unescape(s or "").replace("\xa0", " ")
    return re.sub(r"\s+", " ", s).strip()


def fmt_time(h, m):
    if h == 0 and m == 0:
        return None  # almost always an "all day"/no-time placeholder
    return f"{h % 12 or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"


UTC_SUFFIX = re.compile(r"T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?\s*(?:Z|[+-]00:?00)\s*$", re.I)


def _nth_sunday(year, month, n):
    first = date(year, month, 1)
    first += timedelta(days=(6 - first.weekday()) % 7)
    return first + timedelta(weeks=n - 1)


def utc_to_eastern(dt):
    """Naive UTC datetime -> naive US Eastern (handles daylight saving)."""
    dst_start = datetime.combine(_nth_sunday(dt.year, 3, 2), dtime(7))   # 2am EST
    dst_end = datetime.combine(_nth_sunday(dt.year, 11, 1), dtime(6))    # 2am EDT
    return dt - timedelta(hours=4 if dst_start <= dt < dst_end else 5)


def parse_wallclock(s):
    """'2026-12-02T20:00:00-05:00' -> (date, '8:00 PM').
    Times with an offset or no timezone are taken as local wall-clock time.
    Times in UTC ('...Z' or '+00:00') are converted to US Eastern, because a
    7:30 PM show is stored as 00:30 UTC the next day."""
    s = s or ""
    m = WALLCLOCK.search(s)
    if not m:
        return None, None
    y, mo, d, h, mi = m.groups()
    try:
        if h is not None and UTC_SUFFIX.search(s.strip()):
            local = utc_to_eastern(datetime(int(y), int(mo), int(d), int(h), int(mi)))
            return local.date(), fmt_time(local.hour, local.minute)
        dt = date(int(y), int(mo), int(d))
    except ValueError:
        return None, None
    return dt, (fmt_time(int(h), int(mi)) if h else None)


def _infer(month, day, year, today):
    try:
        if year:
            y = int(year)
            return date(y + 2000 if y < 100 else y, month, day)
        c = date(today.year, month, day)
        if c < today - timedelta(days=30):
            c = date(today.year + 1, month, day)
        return c
    except ValueError:
        return None


def _infer_weekday(month, day, weekday, today):
    """Year whose month/day falls on this weekday, nearest to today."""
    best = None
    for y in (today.year - 1, today.year, today.year + 1):
        try:
            c = date(y, month, day)
        except ValueError:
            continue
        if c.weekday() == weekday and (best is None or abs((c - today).days) < abs((best - today).days)):
            best = c
    return best


def parse_text_date(text, today):
    text = text or ""
    m = TEXT_DATE.search(text)
    if m:
        month, day = MONTH_NUM[m.group(1)[:3].lower()], int(m.group(2))
        if not m.group(3):
            w = WEEKDAY_BEFORE.search(text[max(0, m.start() - 12):m.start()])
            if w:
                d = _infer_weekday(month, day, WEEKDAY_NUM[w.group(1)[:3].lower()], today)
                if d:
                    return d
        return _infer(month, day, m.group(3), today)
    m = NUM_DATE.search(text or "")
    if m:
        return _infer(int(m.group(1)), int(m.group(2)), m.group(3), today)
    return None


def decode(resp):
    try:
        return resp.content.decode("utf-8")
    except UnicodeDecodeError:
        return resp.content.decode(resp.apparent_encoding or "latin-1", errors="replace")


def fetch(url, **kw):
    r = requests.get(url, headers=HEADERS, timeout=TIMEOUT, **kw)
    r.raise_for_status()
    return r


def href(el, base):
    if el is None:
        return None
    a = el if el.name == "a" else (el.find("a", href=True) or el.find_parent("a"))
    if a is not None and a.get("href") and not a["href"].startswith(("#", "javascript:")):
        return urljoin(base, a["href"])
    return None


# ----------------------------------------------------------------- sources
# Each returns a list of (title, date, time_or_None, url_or_None) tuples.
def scrape_tribe(venue, today):
    base = venue.get("api_url")
    if not base:
        p = urlparse(venue["calendar_url"])
        base = f"{p.scheme}://{p.netloc}/wp-json/tribe/events/v1/events"
    params = {"per_page": 50, "start_date": today.isoformat(), "page": 1}
    out = []
    for _ in range(10):  # safety cap on pages
        data = fetch(base, params=params).json()
        if not isinstance(data, dict) or "events" not in data:
            raise ValueError("not a Tribe API response")
        for ev in data["events"]:
            d, tm = parse_wallclock(ev.get("start_date", ""))
            if ev.get("all_day"):
                tm = None
            out.append((ev.get("title"), d, tm, ev.get("website") or ev.get("url")))
        if not data.get("next_rest_url"):
            break
        params["page"] += 1
    return out


DOT_DATE = re.compile(r"\b(\d{1,2})[./](\d{1,2})[./](\d{2,4})\b")
TIME_RANGE = re.compile(r"\b\d{1,2}(?::\d{2})?\s*[ap]\.?m\.?(?:\s*[-\u2013\u2014to]+\s*\d{1,2}(?::\d{2})?\s*[ap]\.?m\.?)?", re.I)


def scrape_wppage(venue, today):
    """Hand-typed event list on a WordPress page, read through the site's REST API
    (for sites that block the normal page but not /wp-json/). Looks for lines with a
    date like 11.28.26, then takes the title (and time) from that line or the next ones."""
    cfg = venue.get("wp_page") or {}
    p = urlparse(venue["calendar_url"])
    slug = cfg.get("slug") or p.path.strip("/").split("/")[-1]
    api = cfg.get("api_url") or f"{p.scheme}://{p.netloc}/wp-json/wp/v2/pages"
    # Some firewalls reject the full browser-style headers; a bare UA is what worked in testing.
    r = requests.get(api, params={"slug": slug}, headers={"User-Agent": "Mozilla/5.0"}, timeout=TIMEOUT)
    r.raise_for_status()
    pages = r.json()
    if not pages:
        raise ValueError(f"no page with slug {slug!r}")
    soup = BeautifulSoup(pages[0]["content"]["rendered"], "html.parser")
    lines = [clean_text(x) for x in soup.get_text("\n").split("\n")]
    lines = [x for x in lines if x]
    rows, i = [], 0
    while i < len(lines):
        m = DOT_DATE.search(lines[i])
        if not m:
            i += 1
            continue
        mo, dy, yr = int(m.group(1)), int(m.group(2)), m.group(3)
        d = _infer(mo, dy, yr, today)
        rest = (lines[i][:m.start()] + " " + lines[i][m.end():]).strip(" -\u2013\u2014:|,")
        chunk, j = [rest] if rest else [], i + 1
        while j < len(lines) and not DOT_DATE.search(lines[j]) and len(chunk) < 3:
            chunk.append(lines[j])
            j += 1
        blob = " ".join(chunk)
        t = find_time(blob)
        title = ""
        for c in chunk:
            c2 = TIME_RANGE.sub("", c)
            c2 = re.sub(r"[(\[]\s*[)\]]", "", c2)          # leftover "()" after the time is removed
            c2 = clean_text(c2).strip(" -\u2013\u2014:|,@")
            if c2:
                title = c2
                break
        if d and title:
            rows.append((title, d, t, venue["calendar_url"]))
        i = j if j > i else i + 1
    return rows


def _jsonld_nodes(soup):
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or tag.get_text())
        except ValueError:
            continue
        stack = [data]
        while stack:
            node = stack.pop()
            if isinstance(node, list):
                stack.extend(node)
            elif isinstance(node, dict):
                yield node
                for key in ("@graph", "itemListElement", "item", "subEvent"):
                    if key in node:
                        stack.append(node[key])


def scrape_jsonld(soup, base):
    out = []
    for n in _jsonld_nodes(soup):
        types = n.get("@type", [])
        types = [types] if isinstance(types, str) else types
        if not any("Event" in t for t in types if isinstance(t, str)):
            continue
        d, tm = parse_wallclock(str(n.get("startDate", "")))
        offers = n.get("offers")
        if isinstance(offers, list):
            offers = offers[0] if offers else None
        url = (offers or {}).get("url") if isinstance(offers, dict) else None
        url = url or n.get("url")
        out.append((n.get("name"), d, tm, urljoin(base, url) if url else None))
    return out


def scrape_html(soup, base):
    out, seen = [], set()
    for t in soup.find_all("time", attrs={"datetime": True}):
        d, tm = parse_wallclock(t["datetime"])
        if not d:
            continue
        node, heading = t, None
        for _ in range(6):  # smallest ancestor that contains a heading = the card
            node = node.parent
            if node is None:
                break
            heading = node.find(["h1", "h2", "h3", "h4", "h5"])
            if heading and clean_text(heading.get_text(" ")):
                break
            heading = None
        if heading is None or id(heading) in seen:
            continue
        seen.add(id(heading))
        out.append((heading.get_text(" ", strip=True), d, tm, href(heading, base) or href(node, base)))
    return out


def scrape_css(venue, soup, base, today):
    cfg, out = venue["css"], []
    for item in soup.select(cfg["item"]):
        sel_t = cfg.get("title")
        t = item if not sel_t or sel_t == "self" else item.select_one(sel_t)
        if t is None:
            continue
        title = t.get_text(" ", strip=True)
        d = tm = None
        if cfg.get("date"):
            de = item.select_one(cfg["date"])
            if de is not None:
                if de.get("datetime"):
                    d, tm = parse_wallclock(de["datetime"])
                else:
                    d = parse_text_date(de.get_text(" ", strip=True), today)
        else:
            d = parse_text_date(item.get_text(" ", strip=True), today)
        if cfg.get("strip_date"):
            title = STRIP_DATE.sub("", title, count=1)
            title = re.sub(r"^[\s.,:\-–|]+|[\s.,:\-–|]+$", "", title)
        link = item.select_one(cfg["link"]) if cfg.get("link") else (t if t.name == "a" else item)
        out.append((title, d, tm, href(link, base)))
    return out


def _ics_text(v):
    return (v.replace("\\n", " ").replace("\\N", " ").replace("\\,", ",")
             .replace("\\;", ";").replace("\\\\", "\\").strip())


def _ics_when(params, value):
    m = re.match(r"(\d{4})(\d{2})(\d{2})(?:T(\d{2})(\d{2})(\d{2})?)?(Z)?", value.strip())
    if not m:
        return None, None
    y, mo, d, h, mi, _sec, z = m.groups()
    try:
        if h is None:
            return date(int(y), int(mo), int(d)), None      # all-day
        if z:                                               # UTC -> Eastern
            local = utc_to_eastern(datetime(int(y), int(mo), int(d), int(h), int(mi)))
            return local.date(), fmt_time(local.hour, local.minute)
        return date(int(y), int(mo), int(d)), fmt_time(int(h), int(mi))
    except ValueError:
        return None, None


def scrape_ical(venue, today):
    """Public Google Calendar (or any .ics feed). Config: "calendar_id" or "ical_url"."""
    url = venue.get("ical_url") or (
        "https://calendar.google.com/calendar/ical/%s/public/basic.ics" % quote(venue["calendar_id"]))
    text = decode(fetch(url))
    if "BEGIN:VCALENDAR" not in text:
        raise ValueError("not an iCal feed (calendar may not be public)")
    text = re.sub(r"\r?\n[ \t]", "", text)                  # unfold wrapped lines
    out, repeating = [], 0
    for block in re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", text, re.S):
        props = {}
        for line in re.split(r"\r?\n", block):
            if ":" not in line:
                continue
            head, _, value = line.partition(":")
            props.setdefault(head.split(";")[0].upper(), (head, value))
        if props.get("STATUS", ("", ""))[1].strip().upper() == "CANCELLED":
            continue
        if "RRULE" in props:
            repeating += 1
            continue
        if "DTSTART" not in props:
            continue
        d, tm = _ics_when(*props["DTSTART"])
        title = _ics_text(props.get("SUMMARY", ("", ""))[1])
        link = None
        if "URL" in props:
            link = props["URL"][1].strip() or None
        if not link:
            desc = _ics_text(props.get("DESCRIPTION", ("", ""))[1])
            links = re.findall(r"https?://[^\s<>\"'\\]+", desc)
            link = next((x for x in links if "ticket" in x.lower()), links[0] if links else None)
        out.append((title, d, tm, link))
    if repeating:
        print(f"  [{venue['name']}] ical: skipped {repeating} repeating event series")
    return out


TM_BASE = "https://app.ticketmaster.com/discovery/v2"


def _tm_get(path, params):
    """Ticketmaster call that never leaks the API key into error messages/logs."""
    try:
        r = requests.get(f"{TM_BASE}/{path}", params=params, headers=HEADERS, timeout=TIMEOUT)
        r.raise_for_status()
        return r.json()
    except requests.HTTPError as e:
        raise ValueError(f"Ticketmaster API HTTP {e.response.status_code}") from None
    except (requests.RequestException, ValueError) as e:
        raise ValueError(f"Ticketmaster request failed ({type(e).__name__})") from None


def scrape_ticketmaster(venue, today):
    """Ticketmaster Discovery API. Needs env var TICKETMASTER_API_KEY.
    Config: "ticketmaster": {"venue_id": "KovZ...", "classification": "music"}"""
    key = os.environ.get("TICKETMASTER_API_KEY")
    if not key:
        raise ValueError("TICKETMASTER_API_KEY is not set")
    cfg = venue["ticketmaster"]
    params = {"apikey": key, "venueId": cfg["venue_id"], "size": 200, "sort": "date,asc",
              "startDateTime": today.isoformat() + "T00:00:00Z", "page": 0}
    if cfg.get("classification"):
        params["classificationName"] = cfg["classification"]
    out = []
    for _ in range(5):
        data = _tm_get("events.json", params)
        for ev in (data.get("_embedded") or {}).get("events", []):
            dates = ev.get("dates") or {}
            start = dates.get("start") or {}
            if (dates.get("status") or {}).get("code", "").lower() in ("cancelled", "canceled", "postponed"):
                continue
            if start.get("dateTBA") or start.get("dateTBD") or not start.get("localDate"):
                continue
            stamp = start["localDate"] + (("T" + start["localTime"]) if start.get("localTime") else "")
            d, tm = parse_wallclock(stamp)
            out.append((ev.get("name"), d, tm, ev.get("url")))
        if params["page"] + 1 >= (data.get("page") or {}).get("totalPages", 1):
            break
        params["page"] += 1
    return out


def find_ticketmaster_venue(keyword, country=None):
    key = os.environ.get("TICKETMASTER_API_KEY")
    if not key:
        sys.exit("Set your key first, e.g.:  TICKETMASTER_API_KEY=yourkey python3 scrape_events.py --find-venue History CA")
    params = {"apikey": key, "keyword": keyword, "size": 10}
    if country:
        params["countryCode"] = country
    try:
        data = _tm_get("venues.json", params)
    except ValueError as e:
        sys.exit(str(e))
    venues = (data.get("_embedded") or {}).get("venues", [])
    if not venues:
        sys.exit("No venues found.")
    for v in venues:
        city = (v.get("city") or {}).get("name", "")
        state = (v.get("state") or {}).get("stateCode", "")
        street = (v.get("address") or {}).get("line1", "")
        print(f'{v["id"]}  |  {v.get("name")}  |  {city} {state}  |  {street}')


def find_time(text):
    m = (re.search(r"show:?\s*(\d{1,2})(?::(\d{2}))?\s*([ap])\.?m", text, re.I)
         or re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*([ap])\.?m\b", text, re.I))
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2) or 0)
    if not 1 <= h <= 12:
        return None
    return f"{h}:{mi:02d} {m.group(3).upper()}M"


def find_card(a, sel, today):
    """Climb from a detail-page link to the smallest ancestor that holds a date
    but does not yet contain a *different* event link."""
    node = a
    for _ in range(7):
        if node is None or node.name in ("body", "html", "[document]"):
            return None
        hrefs = {x.get("href") for x in node.select(sel)}
        if node.name == "a" and node.get("href"):
            hrefs.add(node.get("href"))
        if len(hrefs) > 1:
            return None
        if parse_text_date(node.get_text(" ", strip=True), today):
            return node
        node = node.parent
    return None


def pick_title(card):
    h = card.find(re.compile(r"^h[1-6]$"))
    if h is not None and clean_text(h.get_text(" ")):
        return h.get_text(" ", strip=True)
    for s in card.stripped_strings:
        s = clean_text(s)
        if len(s) < 3 or s.lower().startswith("http"):
            continue
        if TEXT_DATE.search(s) and len(s) <= 20:
            continue
        if re.fullmatch(r"(?i)(buy tickets|more info|tickets|rsvp|sold out)", s):
            continue
        return s
    return None


def pick_ticket(card, base, fallback):
    for a in card.find_all("a", href=True):
        if re.search(r"\btickets?\b", a.get_text(" ", strip=True), re.I):
            return urljoin(base, a["href"])
    return fallback


def scrape_linkcards(venue, soup, base, today):
    cfg = venue["linkcards"]
    sel = cfg["link"]
    flt = (cfg.get("venue_filter") or venue.get("venue_filter") or "").lower()
    out, seen = [], set()
    anchors = soup.select(sel)
    stop = (cfg.get("stop_at") or "").lower()
    if stop:  # ignore everything after a heading such as "Past Events"
        marker = soup.find(lambda t: t.name in ("h1", "h2", "h3", "h4", "h5", "h6")
                           and clean_text(t.get_text(" ")).lower().startswith(stop))
        if marker is not None:
            before = {id(x) for x in marker.find_all_previous()}
            anchors = [a for a in anchors if id(a) in before]
    for a in anchors:
        card = find_card(a, sel, today)
        if card is None or id(card) in seen:
            continue
        seen.add(id(card))
        text = card.get_text(" ", strip=True)
        if flt and flt not in text.lower():
            continue
        title = pick_title(card)
        if not title:
            continue
        if (card.find("img", alt=re.compile(r"sold\s*out", re.I))
                or any(re.fullmatch(r"sold[\s-]*out!?", x.strip(), re.I) for x in card.stripped_strings)):
            title += " SOLD OUT"
        out.append((title, parse_text_date(text, today), find_time(text),
                    pick_ticket(card, base, urljoin(base, a["href"]))))
    return out


def inspect_venue(venue_id, today):
    from collections import Counter
    if venue_id.startswith("http"):  # ad-hoc test of any web address
        v = {"id": "adhoc", "name": "Ad-hoc test", "calendar_url": venue_id, "region": "ROC"}
        if ".ics" in venue_id:
            v["ical_url"] = venue_id
        venue_id = "adhoc"
    else:
        venues = json.load(open("venues.json"))
        v = next((x for x in venues if x.get("id") == venue_id), None)
        if v is None:
            sys.exit("Unknown id. Choices: " + ", ".join(x.get("id", "?") for x in venues))
    url = v["calendar_url"]
    print(f"== {v['name']}  {url}")
    if v.get("method") == "wppage":
        try:
            rows = scrape_wppage(v, today)
        except Exception as e:
            sys.exit(f"FETCH FAILED: {type(e).__name__}: {e}")
        print(f"{len(rows)} rows read from the WordPress API:")
        for t, d, tm, _ in rows:
            print(f"  {d}  {tm or '-':9}  {t}")
        return
    try:
        r = fetch(url)
    except Exception as e:
        sys.exit(f"FETCH FAILED: {type(e).__name__}: {e}")
    page = decode(r)
    soup = BeautifulSoup(page, "html.parser")
    fn = f"debug_{venue_id}.html"
    with open(fn, "w", encoding="utf-8") as f:
        f.write(page)
    vis = len(soup.get_text(" ", strip=True))
    print(f"HTTP {r.status_code}, {len(page):,} chars, saved to {fn}")
    print("page title:", soup.title.get_text(strip=True) if soup.title else "(none)")
    redirect = re.search(r"location\.href\s*=\s*[\"']([^\"']+)", page)
    if redirect:
        print(f"REDIRECTS to: {redirect.group(1)}   (parked or moved page)")
    print(f"visible text: {vis:,} chars" + ("  <-- very little: probably built by JavaScript" if vis < 1500 else ""))
    n_ld = len(scrape_jsonld(soup, url))
    n_time = len(soup.find_all("time", attrs={"datetime": True}))
    print(f"JSON-LD Event nodes: {n_ld}   <time datetime> tags: {n_time}")

    cache = {"soup": soup}
    print("\nValid events per method:")
    for m in ("tribe", "jsonld", "html", "css", "linkcards", "ical"):
        if m in ("css", "linkcards") and not v.get(m):
            continue
        if m == "ical" and not (v.get("ical_url") or v.get("calendar_id")):
            continue
        try:
            evs = validate(run_method(m, v, cache, today), v, today)
            print(f"  {m:10s} {len(evs)}")
            for e in evs[:3]:
                print(f"      {e['date']} {e['time'] or '--':>8}  {e['artist']}")
        except Exception as e:
            print(f"  {m:10s} failed ({type(e).__name__}: {e})")

    host = urlparse(url).netloc
    pat, sample = Counter(), {}
    for a in soup.find_all("a", href=True):
        p = urlparse(urljoin(url, a["href"]))
        parts = [x for x in p.path.split("/") if x]
        if p.netloc != host or len(parts) < 2:
            continue
        seg = "/" + parts[0] + "/"
        pat[seg] += 1
        sample.setdefault(seg, a)
    print("\nLink patterns (same-site links with a 2nd path segment, likely detail pages):")
    for seg, c in pat.most_common(5):
        print(f"  {c:4d} x {seg}   e.g. {sample[seg]['href']}")
    for seg, c in pat.most_common(5):
        if c < 3:
            continue
        sel = f"a[href*='{seg}']"
        card = find_card(sample[seg], sel, today)
        if card is not None:
            print(f"\nFirst card found around {sel}:\n{str(card)[:1800]}")
            break
    else:
        print("\n(no card with a date found around any link pattern)")


# ----------------------------------------------------------------- pipeline
def run_method(method, venue, cache, today):
    if method == "ticketmaster":
        return scrape_ticketmaster(venue, today)
    if method == "ical":
        return scrape_ical(venue, today)
    if method == "tribe":
        return scrape_tribe(venue, today)
    if method == "wppage":
        return scrape_wppage(venue, today)
    if "soup" not in cache:
        cache["soup"] = BeautifulSoup(decode(fetch(venue["calendar_url"])), "html.parser")
    soup, base = cache["soup"], venue["calendar_url"]
    if method == "jsonld":
        return scrape_jsonld(soup, base)
    if method == "html":
        return scrape_html(soup, base)
    if method in ("css", "linkcards"):
        scraper = scrape_css if method == "css" else scrape_linkcards
        rows = scraper(venue, soup, base, today)
        param = venue.get("page_param")
        for n in range(2, venue.get("max_pages", 5) + 1) if param else []:
            url = f"{base}{'&' if '?' in base else '?'}{param}={n}"
            try:
                page = BeautifulSoup(decode(fetch(url)), "html.parser")
            except Exception:
                break
            new = [r for r in scraper(venue, page, base, today) if r not in rows]
            if not new:
                break
            rows.extend(new)
        return rows
    raise ValueError(f"unknown method {method!r}")


def validate(rows, venue, today):
    vid = venue.get("id") or venue["name"].lower().replace(" ", "-")
    horizon = today + timedelta(days=HORIZON_DAYS)
    out, seen = [], {}
    for title, d, tm, url in rows:
        title = clean_text(title)
        for suf in venue.get("strip_suffix", []):      # e.g. " – Sportsmens" on every title
            if title.lower().endswith(suf.lower()):
                title = title[:-len(suf)].strip(" -\u2013\u2014:|")
        sold_out = bool(re.search(r"\bsold[\s-]*out\b", title, re.I))
        title = re.sub(r"[\s\-–:|]*\bsold[\s-]*out\b[\s\-–:|]*", " ", title, flags=re.I).strip()
        if not title or len(title) < 3 or len(title) > MAX_TITLE_LEN:
            continue
        if title.lower() in BAD_TITLES or EXCLUDE_RE.search(title):
            continue
        if any(x.lower() in title.lower() for x in venue.get("exclude", [])):
            continue
        if d is None or d < today or d > horizon:
            continue
        key = (d, title.lower())
        if key in seen:
            if tm and not seen[key]["time"]:
                seen[key]["time"] = tm
            continue
        ev = {
            "venue_id": vid,
            "venue_name": venue["name"],
            "region": venue.get("region", "ROC"),
            "artist": title,
            "date": d.isoformat(),
            "time": tm,
            "ticket_url": url or venue.get("calendar_url"),
            "is_new": False,
            "sold_out": sold_out,
        }
        seen[key] = ev
        out.append(ev)
    return out


def scrape_venue(venue, today):
    if venue.get("method"):
        order = [venue["method"]]
    elif venue.get("ticketmaster"):
        order = ["ticketmaster"]
    elif venue.get("ical_url") or venue.get("calendar_id"):
        order = ["ical"]
    else:
        order = (["linkcards"] if venue.get("linkcards") else
                 ["css"] if venue.get("css") else ["tribe", "jsonld", "html"])
    cache = {}
    for method in order:
        try:
            events = validate(run_method(method, venue, cache, today), venue, today)
        except Exception as e:
            print(f"  [{venue['name']}] {method}: failed ({type(e).__name__}: {e})")
            continue
        if events:
            return method, events
        print(f"  [{venue['name']}] {method}: 0 valid events")
    return None, []


def ev_key(e):
    return f"{e['venue_id']}|{e['date']}|{e['artist'].lower()}"


def main():
    # GitHub runs on UTC. Use US Eastern time so tonight's shows aren't dropped after ~7pm.
    now_et = utc_to_eastern(datetime.now(timezone.utc).replace(tzinfo=None))
    today = now_et.date()
    if len(sys.argv) >= 3 and sys.argv[1] == "--find-venue":
        return find_ticketmaster_venue(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None)
    if len(sys.argv) == 3 and sys.argv[1] == "--inspect":
        return inspect_venue(sys.argv[2], today)
    try:
        venues = json.load(open("venues.json"))
    except Exception as e:
        sys.exit(f"[ERROR] Could not load venues.json: {e}")

    try:
        prev = json.load(open("events.json")).get("events", [])
    except Exception:
        prev = []
    prev_keys = {ev_key(e) for e in prev}
    prev_by_venue = {}
    for e in prev:
        prev_by_venue.setdefault(e["venue_id"], []).append(e)

    all_events, report = [], {}
    for v in venues:
        if not v.get("active", True):
            continue
        vid = v.get("id") or v["name"].lower().replace(" ", "-")
        print(f"[SCRAPE] {v['name']}")
        method, events = scrape_venue(v, today)
        status = "ok"
        if events:
            if prev_keys:  # first-ever run: don't flag everything as new
                for e in events:
                    e["is_new"] = ev_key(e) not in prev_keys
        else:
            cached = [e for e in prev_by_venue.get(vid, []) if e["date"] >= today.isoformat()]
            for e in cached:
                e["is_new"] = False
            events, status = cached, ("cached" if cached else "NEEDS ATTENTION")
        report[vid] = {"name": v["name"], "method": method, "count": len(events), "status": status}
        print(f"  -> {len(events)} events via {method} [{status}]")
        all_events.extend(events)

    all_events.sort(key=lambda e: (e["date"], e["venue_name"], e["artist"]))
    with open("events.json", "w", encoding="utf-8") as f:
        json.dump({"updated_at": now_et.isoformat(), "events": all_events},
                  f, indent=2, ensure_ascii=False)
    with open("scrape_report.json", "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    print(f"\n[DONE] {len(all_events)} events")
    for vid, r in report.items():
        if r["status"] != "ok":
            print(f"  ! {r['name']}: {r['status']}")


if __name__ == "__main__":
    main()
