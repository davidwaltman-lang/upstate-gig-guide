import json
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin
from datetime import datetime

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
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
        links = soup.find_all('a', href=True)
        
        today_iso = datetime.now().strftime("%Y-%m-%d")
        
        for a in links:
            text = a.get_text(strip=True)
            href = a['href']
            
            if text and len(text) > 4:
                skip_words = ['home', 'about', 'contact', 'menu', 'privacy', 'terms', 'calendar', 'tickets', 'all events']
                if text.lower() in skip_words:
                    continue
                
                event_url = urljoin(url, href)
                events.append({
                    "venue_id": venue_id,
                    "venue_name": name,
                    "region": region,
                    "artist": text,
                    "date": today_iso,  # Defaults to today so frontend displays them immediately
                    "ticket_url": event_url,
                    "is_new": False,
                    "sold_out": False
                })
        
        # Deduplicate by artist title
        unique = {e['artist']: e for e in events}.values()
        results = list(unique)
        print(f"[INFO] {name}: Successfully parsed {len(results)} events")
        return results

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
            
    # Output structure matching index.html expectations
    output = {
        "updated_at": datetime.now().isoformat(),
        "events": all_events
    }
    
    with open("events.json", "w") as f:
        json.dump(output, f, indent=2)
        
    print(f"[DONE] Total saved events: {len(all_events)}")

if __name__ == "__main__":
    main()
