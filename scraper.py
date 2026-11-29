import json
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
}

def load_venues():
    try:
        with open("venues.json", "r") as f:
            venues = json.load(f)
            print(f"[INFO] Loaded {len(venues)} venues from venues.json")
            return venues
    except Exception as e:
        print(f"[ERROR] Could not load venues.json: {e}")
        return []

def scrape_venue(venue):
    events = []
    url = venue.get("calendar_url")
    name = venue.get("name", "Unknown Venue")
    
    if not url:
        print(f"[WARN] Venue '{name}' has no calendar_url")
        return events

    try:
        print(f"[DEBUG] Fetching {name} at {url}...")
        response = requests.get(url, headers=HEADERS, timeout=15)
        print(f"[DEBUG] {name} status code: {response.status_code}, HTML length: {len(response.text)}")
        
        if response.status_code != 200:
            print(f"[WARN] Failed scraping {name}: Status {response.status_code}")
            return events
        
        soup = BeautifulSoup(response.text, "html.parser")
        
        # Grab all links on the page as a baseline test
        links = soup.find_all('a', href=True)
        print(f"[DEBUG] Found {len(links)} total links on {name} page")
        
        for a in links:
            text = a.get_text(strip=True)
            href = a['href']
            
            # Look for anything with event-like keywords or reasonable length
            if text and len(text) > 4:
                skip_words = ['home', 'about', 'contact', 'menu', 'privacy', 'terms', 'calendar', 'tickets']
                if text.lower() in skip_words:
                    continue
                
                event_url = urljoin(url, href)
                events.append({
                    "venue": name,
                    "city": venue.get("city", "Rochester, NY"),
                    "title": text,
                    "url": event_url
                })
        
        # Deduplicate by title
        unique = {e['title']: e for e in events}.values()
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
            print(f"[INFO] Skipping inactive venue: {venue.get('name')}")
            continue
        venue_events = scrape_venue(venue)
        all_events.extend(venue_events)
            
    with open("events.json", "w") as f:
        json.dump(all_events, f, indent=2)
        
    print(f"[DONE] Total saved events: {len(all_events)}")

if __name__ == "__main__":
    main()
