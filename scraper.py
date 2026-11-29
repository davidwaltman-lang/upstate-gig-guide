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
        seen_titles = set()
        
        # Look for anchor tags that look like event links or headings
        for tag in soup.find_all(['a', 'h2', 'h3', 'h4']):
            text = tag.get_text(strip=True)
            if not text or len(text) < 3:
                continue
                
            # Filter out common UI boilerplate text
            skip_words = ['tickets', 'buy tickets', 'calendar', 'home', 'contact', 'menu', 'about', 'faq', 'privacy', 'terms']
            if text.lower() in skip_words:
                continue
                
            # If it's a link, try to grab its href
            link = url
            if tag.name == 'a' and tag.has_attr('href'):
                link = urljoin(url, tag['href'])
            elif tag.find_parent('a', href=True):
                link = urljoin(url, tag.find_parent('a')['href'])

            if text not in seen_titles:
                seen_titles.add(text)
                events.append({
                    "venue": venue["name"],
                    "city": venue["city"],
                    "title": text,
                    "url": link
                })
        
        print(f"[INFO] {venue['name']}: {len(events)} events parsed")
        return events
    except Exception as e:
        print(f"[WARN] Failed scraping {venue['name']}: {e}")
        return []

def main():
    venues = load_venues()
    all_events = []
    
    for venue in venues:
        if not venue.get("active", True):
            continue
        venue_events = scrape_generic(venue)
        all_events.extend(venue_events)
            
    with open("events.json", "w") as f:
        json.dump(all_events, f, indent=2)
        
    print(f"[DONE] Saved {len(all_events)} active shows across all venues.")

if __name__ == "__main__":
    main()
