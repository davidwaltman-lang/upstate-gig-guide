import json
import requests
from bs4 import BeautifulSoup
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

def parse_date(date_str):
    if not date_str:
        return None
    try:
        if 'T' in date_str:
            date_str = date_str.split('T')[0]
        dt = datetime.strptime(date_str[:10], "%Y-%m-%d")
        return dt.strftime("%Y-%m-%d")
    except:
        return None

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

        # Extract strictly from JSON-LD Event Schemas to ensure zero navigation junk
        for script in soup.find_all('script', type='application/ld+json'):
            try:
                data = json.loads(script.string or '')
                items = data if isinstance(data, list) else [data]
                for item in items:
                    if item.get('@type') in ['Event', 'MusicEvent']:
                        event_name = item.get('name')
                        start_date = parse_date(item.get('startDate'))
                        event_url = item.get('url', url)
                        
                        # Only include valid future or current events with real names
                        if event_name and start_date and start_date >= today_iso:
                            if event_name not in seen_titles:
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
        
        print(f"[INFO] {name}: Successfully parsed {len(events)} clean schema events")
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
