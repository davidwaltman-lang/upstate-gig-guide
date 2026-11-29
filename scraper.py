import json
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin
from datetime import datetime

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9"
}

def load_venues():
    try:
        with open("venues.json", "r") as f:
            return json.load(f)
    except Exception as e:
        print(f"[ERROR] Could not load venues.json: {e}")
        return []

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
        
        # Look for anchor tags that point to shows/events or are inside event cards
        for a in soup.find_all('a', href=True):
            text = a.get_text(strip=True)
            href = a['href']
            
            if not text or len(text) < 4:
                continue
                
            # Filter out UI boilerplate, navigation, and menu junk
            skip_words = [
                'home', 'about', 'contact', 'menu', 'privacy', 'terms', 'calendar', 
                'tickets', 'all events', 'skip to main content', 'skip to content', 
                'close search', 'event calendar', 'season pass', 'private events', 
                'bookings & rentals', 'venue info', 'products', 'straight bourbon',
                'special reserve', 'beers', 'hours & directions', 'facebook', 'instagram', 'email us'
            ]
            if text.lower() in skip_words or any(sw in text.lower() for sw in ['products', 'menu', 'booking']):
                continue
                
            # Look for event-like paths or meaningful text lengths
            if any(k in href.lower() for k in ['/event', '/show', '/concert', '/ticket', 'event/', 'shows/']) or len(text) > 8:
                if text not in seen_titles:
                    seen_titles.add(text)
                    event_url = urljoin(url, href)
                    events.append({
                        "venue_id": venue_id,
                        "venue_name": name,
                        "region": region,
                        "artist": text,
                        "date": today_iso,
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
        
    print(f"[DONE] Total saved clean events: {len(all_events)}")

if __name__ == "__main__":
    main()
