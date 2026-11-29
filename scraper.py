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

NAV_BLACKLIST = {
    'home', 'about', 'contact', 'menu', 'privacy', 'terms', 'calendar', 
    'tickets', 'buy tickets', 'all events', 'skip to main content', 'skip to content', 
    'close search', 'event calendar', 'season pass', 'private events', 
    'bookings & rentals', 'venue info', 'products', 'straight bourbon',
    'special reserve', 'double oaked', 'apple pie', 'maple bacon', 'beers', 
    'hours & directions', 'facebook', 'instagram', 'email us', 'call us', 
    'board & staff', 'membership', 'visit ithaca', 'mission, history & restoration',
    'our crew', 'catering', 'your event', 'order online', 'order now', 'merch',
    'memberships', 'location & hours', 'sponsorship', 'in the news', 'past artists',
    'cmac experience', 'opportunities', 'store', 'venues', 'directions', 'mural contest',
    'list', 'today', 'live music'
}

def load_venues():
    try:
        with open("venues.json", "r") as f:
            return json.load(f)
    except Exception as e:
        print(f"[ERROR] Could not load venues.json: {e}")
        return []

def parse_date_from_text(text):
    match = re.search(r'(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)[A-Z]*\s+\d{1,2}', text, re.IGNORECASE)
    if match:
        try:
            date_str = match.group(0)
            current_year = datetime.now().year
            parsed_date = datetime.strptime(f"{date_str} {current_year}", "%B %d %Y" if len(date_str) > 6 else "%b %d %Y")
            return parsed_date.strftime("%Y-%m-%d")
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
        
        # Target containers or elements likely to hold gigs rather than raw site nav
        selectors = ['article', '.event', '.show', '.gig', '.calendar-item', 'li', 'h3', 'h4']
        
        candidates = []
        for sel in selectors:
            candidates.extend(soup.select(sel))
            
        # Fallback to all links if specific selectors return nothing
        if not candidates:
            candidates = soup.find_all('a', href=True)

        for el in candidates:
            # If it's a container, find its title link or text
            a_tag = el if el.name == 'a' else el.find('a', href=True)
            text_source = el if el.name in ['h3', 'h4', 'a'] else (el.find(['h2', 'h3', 'h4', 'a']) or el)
            
            text = text_source.get_text(strip=True) if text_source else ""
            if not text or len(text) < 5:
                continue
                
            clean_text_lower = text.lower()
            
            # Filter out navigation noise
            if clean_text_lower in NAV_BLACKLIST or any(nav in clean_text_lower for nav in ['http', 'www.', '@', 'skip to']):
                continue
                
            if len(text.split()) < 2 and not any(char.isdigit() for char in text):
                continue

            if text not in seen_titles:
                seen_titles.add(text)
                event_url = urljoin(url, a_tag['href']) if a_tag and a_tag.has_attr('href') else url
                event_date = parse_date_from_text(text)
                
                events.append({
                    "venue_id": venue_id,
                    "venue_name": name,
                    "region": region,
                    "artist": text,
                    "date": event_date,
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
