import json
import requests
from bs4 import BeautifulSoup

# Standard browser headers so venues don't block the scraper with 403 errors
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

def scrape_generic(venue):
    events = []
    url = venue["calendar_url"]
    try:
        response = requests.get(url, headers=HEADERS, timeout=15)
        if response.status_code != 200:
            print(f"[WARN] Failed scraping {venue['name']}: {response.status_code} Client Error for url: {url}")
            return events
        
        soup = BeautifulSoup(response.text, "html.parser")
        
        # Generic fallback scraper looking for common event card selectors
        for item in soup.find_all(['article', 'div'], class_=['event', 'show', 'gig', 'concert']):
            title_tag = item.find(['h2', 'h3', 'h4', 'a'])
            if title_tag:
                title = title_tag.get_text(strip=True)
                if title:
                    events.append({
                        "venue": venue["name"],
                        "city": venue["city"],
                        "title": title,
                        "url": url
                    })
        print(f"[INFO] {venue['name']}: {len(events)} events parsed")
    except Exception as e:
        print(f"[WARN] Failed scraping {venue['name']}: {e}")
    return events

def main():
    venues = load_venues()
    all_events = []
    
    for venue in venues:
        if not venue.get("active", True):
            continue
        
        parser_type = venue.get("parser", "generic")
        if parser_type == "generic":
            venue_events = scrape_generic(venue)
            all_events.extend(venue_events)
        else:
            # Placeholder for any custom venue parsers you add later
            venue_events = scrape_generic(venue)
            all_events.extend(venue_events)
            
    # Save output to events.json
    with open("events.json", "w") as f:
        json.dump(all_events, f, indent=2)
        
    print(f"[DONE] Saved {len(all_events)} active shows.")

if __name__ == "__main__":
    main()
