# ===========================================================
# Nottingham Planning Portal Downloader (FAST v6 🚀 + Robust Search)
# ===========================================================

import os
import re
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse, parse_qs
from concurrent.futures import ThreadPoolExecutor, as_completed

import urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

import requests
from bs4 import BeautifulSoup


# -----------------------------------------------------------
# 1. CONSTANTS & SETUP
# -----------------------------------------------------------

BASE_URL = "https://publicaccess.nottinghamcity.gov.uk/online-applications/"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0 Safari/537.36"
    )
}

DOWNLOAD_ROOT = Path("downloads")
DOWNLOAD_ROOT.mkdir(exist_ok=True)


def get_session():
    """Create a session with browser headers + cookie setup."""
    session = requests.Session()
    session.headers.update(HEADERS)
    session.verify = False
    try:
        session.get(BASE_URL, timeout=15)
    except:
        print("⚠️  Initial handshake failed — continuing...")
    return session


# -----------------------------------------------------------
# 2. SEARCH FOR APPLICATION — NOW WITH FALLBACK
# -----------------------------------------------------------

def search_application(session, ref):
    """Try 3 search strategies before failing."""

    # ---- Strategy 1: normal simple search
    search_url = urljoin(BASE_URL, "simpleSearchResults.do")
    params = {
        "action": "firstPage",
        "searchType": "Application",
        "searchCriteria.simpleSearchString": ref,
        "searchCriteria.simpleSearch": "true",
    }

    for attempt in range(1, 3):
        try:
            r = session.get(search_url, params=params, timeout=15)
            if r.status_code != 500:
                break
        except Exception:
            pass
        print(f"🔁 Retry search {attempt}/2...")
        time.sleep(2)

    soup = BeautifulSoup(r.text, "lxml")
    link = soup.find("a", href=lambda h: h and "applicationDetails.do" in h)

    # ---- Strategy 2: Direct reference filter (fix for your error)
    if not link:
        print("⚠️ Primary search failed — using fallback method...")
        alt = f"{BASE_URL}search.do?action=search&searchCriteria.reference={ref}"
        try:
            r = session.get(alt, timeout=15)
            soup = BeautifulSoup(r.text, "lxml")
            link = soup.find("a", href=lambda h: h and "applicationDetails.do" in h)
        except:
            pass

    # ---- Strategy 3: Direct guess URL
    if not link:
        guess = f"{BASE_URL}applicationDetails.do?searchCriteria.simpleSearchString={ref}"
        try:
            r = session.get(guess, timeout=15)
            soup = BeautifulSoup(r.text, "lxml")
            link = soup.find("a", href=lambda h: h and "applicationDetails.do" in h)
        except:
            pass

    if not link:
        raise ValueError(f"❌ Still no result for: {ref}")

    details_url = urljoin(BASE_URL, link["href"])
    key_val = parse_qs(urlparse(details_url).query).get("keyVal", [None])[0]

    if not key_val:
        raise ValueError("❌ keyVal missing — website changed?")

    return key_val, details_url


# -----------------------------------------------------------
# 3. SUMMARY INFO
# -----------------------------------------------------------

def fetch_summary(session, key):
    url = f"{BASE_URL}applicationDetails.do?activeTab=summary&keyVal={key}"
    try:
        r = session.get(url, timeout=20)
        r.raise_for_status()
    except:
        print("⚠️ Summary failed, skipping.")
        return {}

    soup = BeautifulSoup(r.text, "lxml")
    data = {}
    for row in soup.select("table tr"):
        th, td = row.find("th"), row.find("td")
        if th and td:
            data[th.get_text(strip=True)] = td.get_text(" ", strip=True)
    return data


# -----------------------------------------------------------
# 4. GET DOCUMENT LIST
# -----------------------------------------------------------

def fetch_documents(session, key_val):
    print("\n📄 Fetching document list...")

    url = f"{BASE_URL}applicationDetails.do?activeTab=documents&keyVal={key_val}"
    try:
        r = session.get(url, timeout=20)
        r.raise_for_status()
    except:
        raise RuntimeError("❌ Failed to access documents tab.")

    soup = BeautifulSoup(r.text, "lxml")
    table = soup.find("table")
    if not table:
        raise RuntimeError("❌ Failed: No documents table.")

    docs = []
    for row in table.find_all("tr"):
        cells = row.find_all("td")
        if len(cells) < 6:
            continue

        doc_type = cells[2].get_text(strip=True)
        desc = cells[4].get_text(strip=True)
        label = " - ".join([v for v in (doc_type, desc) if v])

        link = cells[-1].find("a", href=True)
        if link:
            full = urljoin(BASE_URL, link["href"])
            docs.append((label, full))
            print(f"    ✔️ {label}")

    print(f"\n📁 Total documents: {len(docs)}\n")
    return docs


# -----------------------------------------------------------
# 5. NAME CLEANING
# -----------------------------------------------------------

def safe_filename(name, ext=".pdf"):
    name = re.sub(r"[^a-zA-Z0-9\-_.() ]+", "", name).strip()
    name = name.replace(" ", "_")
    if not os.path.splitext(name)[1]:
        name += ext
    return name


def safe_folder(ref):
    return re.sub(r"[^a-zA-Z0-9\-]+", "_", ref)


# -----------------------------------------------------------
# 6. DOWNLOAD DOCUMENT
# -----------------------------------------------------------

def download_file(session, label, url, folder, retries=3):
    """Download file with retry + longer timeouts."""
    for attempt in range(1, retries + 1):
        try:
            r = session.get(url, timeout=45)
            r.raise_for_status()

            ctype = r.headers.get("Content-Type", "").lower()
            ext = (
                ".pdf" if "pdf" in ctype
                else ".docx" if "word" in ctype
                else ".xlsx" if "excel" in ctype or "sheet" in ctype
                else os.path.splitext(urlparse(url).path)[1] or ".pdf"
            )

            fpath = folder / safe_filename(label, ext)
            folder.mkdir(parents=True, exist_ok=True)

            with open(fpath, "wb") as f:
                f.write(r.content)

            print(f"   💾 Saved: {fpath.name}")
            return fpath

        except Exception as e:
            print(f"   🔁 Retry {attempt}/{retries} for {label} ({e})")
            time.sleep(2)  # small pause before retry

    print(f"   🚫 GAVE UP: {label}")
    return None


# -----------------------------------------------------------
# 7. MAIN WITH PARALLEL DOWNLOADS 🚀
# -----------------------------------------------------------

def import_nottingham_application(ref):
    session = get_session()
    key, details = search_application(session, ref)

    print(f"\n🔑 KEY: {key}")

    summary = fetch_summary(session, key)
    print("\n📌 SUMMARY:")
    for k, v in summary.items():
        print(f"  - {k}: {v}")

    docs = fetch_documents(session, key)
    app_folder = DOWNLOAD_ROOT / safe_folder(ref)

    print("\n⚡ Downloading files (8 at a time)...\n")
    results = []

    with ThreadPoolExecutor(max_workers=8) as ex:
        futures = {
            ex.submit(download_file, session, label, url, app_folder): label
            for label, url in docs
        }
        for fut in as_completed(futures):
            if fut.result():
                results.append(fut.result())

    return summary, results, app_folder


# -----------------------------------------------------------
# 8. CLI ENTRY POINT
# -----------------------------------------------------------

if __name__ == "__main__":
    ref = input("\nEnter Nottingham reference (e.g. 23/01897/PFUL3): ").strip()
    summary, files, folder = import_nottingham_application(ref)

    print(f"\n🎉 DONE — {len(files)} documents downloaded.")
    print(f"📁 Saved in: {folder.resolve()}\n")
