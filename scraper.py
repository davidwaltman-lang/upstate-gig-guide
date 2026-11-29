import json
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin

# Standard browser headers to prevent 403 Forbidden blocks across all venues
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
            print(f"[WARN] Failed scraping {venue['name']}: Status {response.status_code}")
            return events
        
        soup = BeautifulSoup(response.text, "html.parser")
        
        # Look for event cards or list containers
        for item in soup.find_all(['article', 'div', 'li'], class_=lambda c: c and any(k in c.lower() for k in ['event', 'show', 'gig', 'concert', 'item'])):
            title_tag = item.find(['h2', 'h3', 'h4', 'a'])
            if title_tag:
                title = title_tag.get_text(strip=True)
                link_tag = item.find('a', href=True) or (title_tag if title_tag.name == 'a' else None)
                link = urljoin(url, link_tag['href']) if link_tag and link_tag.has_attr('href') else url
                
                if title and len(title) > 2 and title.lower() not in ['tickets', 'buy tickets', 'more info']:
                    events.append({
                        "venue": venue["name"],
                        "city": venue["city"],
                        "title": title,
                        "url": link
                    })
        
        # Deduplicate events by title for this venue
        unique_events = {e['title']: e for e in events}.values()
        results = list(unique_events)
        print(f"[INFO] {venue['name']}: {len(results)} events parsed")
        return results
    except Exception as e:
        print(f"[WARN] Failed scraping {venue['name']}: {e}")
        return []

def scrape_custom_venue_a(venue):
    # Placeholder if a specific venue needs bespoke BeautifulSoup rules later
    return scrape_generic(venue)

def main():
    venues = load_venues()
    all_events = []
    
    for venue in venues:
        if not venue.get("active", True):
            continue
            
        parser_type = venue.get("parser", "generic")
        
        # Route to specific parsers based on venues.json config
        if parser_type == "custom_a":
            venue_events = scrape_custom_venue_a(venue)
        else:
            venue_events = scrape_generic(venue)
            
        all_events.extend(venue_events)
            
    # Save output to events.json
    with open("events.json", "w") as f:
        json.dump(all_events, f, indent=2)
        
    print(f"[DONE] Saved {len(all_events)} active shows across all venues.")

if __name__ == "__main__":
    main()
