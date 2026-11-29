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

# Strict blacklist for any fallback link scraping
NAV_BLACKLIST = {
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
    'open mic night', 'bourbon tastings', 'wine\'s', 'cask strength', 'x-twitter'
}

def load_venues():
    try:
        with open("venues.json", "r") as f:
            return json.load(f)
    except Exception as e:
        print(f"[ERROR] Could not load venues.json: {e}")
        return []

def parse_date(date_str):
    """Safely parse various date formats into YYYY-MM-DD"""
    if not date_str:
        return datetime.now().strftime("%Y-%m-%d")
    try:
        # Try ISO format first (from JSON-LD)
        if 'T' in date_str:
            date_str = date_str.split('T')[0]
        dt = datetime.strptime(date_str[:10], "%Y-%m-%d")
        return dt.strftime("%Y-%m-%d")
    except:
        pass
    
    # Try text parsing like "Nov 27" or "November 27"
    match = re.search(r'(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)[A-Z]*\s+\d{1,2}', date_str, re.IGNORECASE)
    if match:
        try:
            d_str = match.group(0)
            cur_year = datetime.now().year
            dt = datetime.strptime(f"{d_str} {cur_year}", "%B %d %Y" if len(d_str) > 6 else "%b %d %Y")
            return dt.strftime("%Y-%m-%d")
        except:
            pass
            
    return datetime.now().strftime("%Y-%m-%d")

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

        # Strategy 1: Extract hidden JSON-LD Event Schemas (The cleanest source)
        for script in soup.find_all('script', type='application/ld+json'):
            try:
                data = json.loads(script.string or '')
                items = data if isinstance(data, list) else [data]
                for item in items:
                    if item.get('@type') in ['Event', 'MusicEvent']:
                        event_name = item.get('name')
                        start_date = parse_date(item.get('startDate'))
                        event_url = item.get('url', url)
                        
                        if event_name and event_name not in seen_titles:
                            seen_titles.add(event_name)
                            events.append({
                                "venue_id": venue_id,
                                "venue_name": name,
                                "region": region,
                                "artist": event_name.strip(),
                                "date": start_date,
                                "ticket_url": event_url,
                                "is_new": False,
                                "sold_out": False
                            })
            except:
                continue

        # Strategy 2: Fallback to targeted DOM elements if JSON-LD didn't yield everything
        if len(events) < 2:
            candidates = soup.select('.event-title, .show-title, article h3, article h2, .cal-title, h3 a')
            if not candidates:
                candidates = soup.find_all(['h3', 'h4'], limit=30)

            for el in candidates:
                a_tag = el if el.name == 'a' else (el.find('a', href=True) or el.parent if el.parent.name == 'a' else None)
                text = el.get_text(strip=True)
                
                if not text or len(text) < 4:
                    continue
                    
                clean_lower = text.lower()
                if clean_lower in NAV_BLACKLIST or any(b in clean_lower for b in ['http', 'www.', '@', 'pm', 'am', 'bourbon', 'menu']):
                    continue
                    
                if text not in seen_titles:
                    seen_titles.add(text)
                    event_url = urljoin(url, a_tag['href']) if a_tag and a_tag.has_attr('href') else url
                    
                    events.append({
                        "venue_id": venue_id,
                        "venue_name": name,
                        "region": region,
                        "artist": text,
                        "date": datetime.now().strftime("%Y-%m-%d"),
                        "ticket_url": event_url,
                        "is_new": False,
                        "sold_out": False
                    })
        
        print(f"[INFO] {name}: Successfully parsed {len(events)} events")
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
