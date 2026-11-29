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

# Strict blacklist for any accidental non-event text
TEXT_BLACKLIST = {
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
    'what\'s happening at the beer garden', 'our location', 'beer garden hours'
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
        
        # Look specifically for links that point to events/shows/tickets
        for a in soup.find_all('a', href=True):
            href = a['href']
            text = a.get_text(strip=True)
            
            if not text or len(text) < 5:
                continue
                
            clean_lower = text.lower()
            if clean_lower in TEXT_BLACKLIST:
                continue
                
            # The Magic Filter: Real event links contain event-related keywords in their URL path
            href_lower = href.lower()
            is_event_link = any(kw in href_lower for kw in ['/event', '/show', '/concert', '/ticket', 'event/', 'shows/'])
            
            # If the URL doesn't look like an event page, skip it entirely (stops nav links)
            if not is_event_link:
                continue
                
            if text not in seen_titles:
                seen_titles.add(text)
                event_url = urljoin(url, href)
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
