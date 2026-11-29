import json
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin
from datetime import datetime
import re

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9"
}

# Strict blacklist for any UI boilerplate, site layout, or navigation text
UI_BLACKLIST = {
    'home', 'about', 'contact', 'menu', 'privacy', 'terms', 'calendar', 
    'tickets', 'buy tickets', 'all events', 'skip to main content', 'skip to content', 
    'close search', 'event calendar', 'season pass', 'private events', 
    'bookings & rentals', 'venue info', 'products', 'straight bourbon',
    'special reserve', 'double oaked', 'apple pie', 'maple bourbon', 'beers', 
    'hours & directions', 'facebook', 'instagram', 'email us', 'call us', 
    'board & staff', 'membership', 'visit ithaca', 'mission, history & restoration',
    'our crew', 'catering', 'your event', 'order online', 'order now', 'merch',
    'memberships', 'location & hours', 'sponsorship', 'in the news', 'past artists',
    'cmac experience', 'opportunities', 'store', 'venues', 'directions', 'mural contest',
    'list', 'today', 'live music', 'rent the theatre', 'box office', 'gift cards', 
    'virtual tour', 'accessibility', 'ticketing markets', 'closed for a private event',
    'open mic night', 'bourbon tastings', 'wine\'s', 'cask strength', 'x-twitter',
    'babeville twitter', 'filter events', 'rochester entertainment', 'please enter your age',
    'what\'s happening at the beer garden', 'our location', 'beer garden hours',
    'more info', 'events & tickets', 'events', 'month', 'photo', 'summary', 'tickets info',
    'buy ticketsmore info'
}

def load_venues():
    try:
        with open("venues.json", "r") as f:
            return json.load(f)
    except Exception as e:
        print(f"[ERROR] Could not load venues.json: {e}")
        return []

def clean_and_parse_event(text, url):
    """Clean smashed text strings, extract date, and format artist name"""
    if not text or len(text) < 4:
        return None, None

    # Remove jammed-together UI words at the end
    cleaned = re.sub(r'(BUY TICKETS|TICKETS|MORE INFO|CORE INFO).*$', '', text, flags=re.IGNORECASE).strip()
    
    # Try to extract month and day (e.g., "DEC 12", "DECEMBER 12", "JAN 7")
    date_match = re.search(r'(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)[A-Z]*\s*0?(\d{1,2})', cleaned, re.IGNORECASE)
    
    event_date = None
    if date_match:
        try:
            m_str, d_str = date_match.groups()
            cur_year = datetime.now().year
            # If month is Jan/Feb and we are in Nov/Dec, it's next year
            if datetime.now().month >= 11 and m_str.upper() in ['JAN', 'FEB']:
                cur_year += 1
            
            parsed_dt = datetime.strptime(f"{m_str} {d_str} {cur_year}", "%b %d %Y" if len(m_str) == 3 else "%B %d %Y")
            event_date = parsed_dt.strftime("%Y-%m-%d")
            
            # Strip the date part out of the artist title string so it looks clean
            cleaned = cleaned.replace(date_match.group(0), "").strip()
        except:
            pass

    # Clean up leading/trailing junk characters or timestamps like "12:30 PM"
    cleaned = re.sub(r'^\d{1,2}:\d{2}\s*(PM|AM)?', '', cleaned, flags=re.IGNORECASE).strip()
    cleaned = re.sub(r'^[A-Z]{3}\s*\d{1,2}\s*', '', cleaned).strip() # remove leading date codes like DEC12
    cleaned = re.sub(r'^[:\-–\s]+|[:\-–\s]+$', '', cleaned).strip()

    if not cleaned or cleaned.lower() in UI_BLACKLIST or len(cleaned) < 3:
        return None, None

    return cleaned, event_date

def scrape_venue(venue):
    events = []
    url = venue.get("calendar_url")
    name = venue.get("name", "Unknown Venue")
    venue_id = venue.get("id", name.lower().replace(" ", "-"))
    region = venue.get("region", "ROC")
    
    if not url:
        return events

    try:
        response = requests.get(url, headers=HEADERS, timeout=15)
        if response.status_code != 200:
            print(f"[WARN] Failed scraping {name}: Status {response.status_code}")
            return events
        
        soup = BeautifulSoup(response.text, "html.parser")
        seen_titles = set()
        today_iso = datetime.now().strftime("%Y-%m-%d")
        
        # Target specific content elements or links
        candidates = soup.find_all(['a', 'h3', 'h4', 'div'], class_=re.compile('event|show|title|gig', re.I))
        if not candidates:
            candidates = soup.find_all('a', href=True)

        for el in candidates:
            a_tag = el if el.name == 'a' else (el.find('a', href=True) or el.parent if el.parent and el.parent.name == 'a' else None)
            raw_text = el.get_text(strip=True)
            
            artist, event_date = clean_and_parse_event(raw_text, url)
            if not artist or not event_date:
                continue

            # Must be today or in the future
            if event_date < today_iso:
                continue

            if artist not in seen_titles:
                seen_titles.add(artist)
                event_url = urljoin(url, a_tag['href']) if a_tag and a_tag.has_attr('href') else url
                
                events.append({
                    "venue_id": venue_id,
                    "venue_name": name,
                    "region": region,
                    "artist": artist,
                    "date": event_date,
                    "ticket_url": event_url,
                    "is_new": False,
                    "sold_out": False
                })
        
        print(f"[INFO] {name}: Successfully parsed {len(events)} clean events")
        return events

    except Exception as e:
        print(f"[ERROR] Exception while scraping {name}: {e}")
        return []

def main():
    venues = load_venues()
    all_events = []
    
    for venue in venues:
        if not venue.get("active", True):
            continue
        venue_events = scrape_venue(venue)
        all_events.extend(venue_events)
            
    output = {
        "updated_at": datetime.now().isoformat(),
        "events": all_events
    }
    
    with open("events.json", "w") as f:
        json.dump(output, f, indent=2)
        
    print(f"[DONE] Total saved events: {len(all_events)}")

if __name__ == "__main__":
    main()
