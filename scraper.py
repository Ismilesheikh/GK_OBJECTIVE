import hashlib
import json
import os
import re
import sys
import time
from urllib.parse import urljoin

import cloudscraper
from bs4 import BeautifulSoup
from google import genai
from google.genai import types

BASE_GH_PAGES = "https://ismilesheikh.github.io/GK_OBJECTIVE"
MASTER_FILE = "jobs_HbUn_H.json"
JOBS_DIR = "apps/jobs"
HOME_URL = "https://www.sarkariresult.com/"
MAX_NEW_PER_TAB = 3
MODEL_NAME = "gemini-2.5-flash"
GEMINI_RETRIES = 3

SECTION_MAP = {
    "Latest Job": {"tab": "New Apply", "folder": "new_apply"},
    "Admit Card": {"tab": "Admits", "folder": "admits"},
    "Result": {"tab": "Results", "folder": "results"},
    "Syllabus": {"tab": "syllabus", "folder": "syllabus"},
}

ALLOWED_COLORS = {"#6C5CE7", "#00B894", "#E17055"}
DEFAULT_COLOR = "#6C5CE7"
ALLOWED_BLOCK_TYPES = {
    "heading", "banner", "stats", "chips", "note",
    "table", "bullets", "faq", "button",
}

SYSTEM_PROMPT = """
You are an AI agent converting raw Indian government job/exam HTML data into a strict JSON array of Server-Driven UI blocks for a bilingual (English + Hindi) mobile app.

Every user-facing string MUST be bilingual separated by a newline: "English Text\\nहिंदी टेक्स्ट".
Output ONLY a valid JSON array matching this exact component sequence:

1. {"type": "heading", "heading": "Title\\nशीर्षक", "left": "Department/Org\\nविभाग", "right": "Status (e.g., Form Live / Admit Card Out)\\nस्थिति"}
2. {"type": "banner", "title": "Highlight (e.g., 1250 Posts Out)\\nमुख्य बिंदु", "subtitle": "Last Date / Key Info\\nअंतिम तिथि", "color": "#6C5CE7", "height": 140, "url": "<official_or_apply_url>"}
3. {"type": "stats", "items": [
     {"value": "<Vacancy or N/A>", "label": "Vacancies\\nरिक्तियां", "color": "#6C5CE7"},
     {"value": "<Age e.g. 18-30>", "label": "Age Limit\\nआयु सीमा", "color": "#00B894"},
     {"value": "<Last Date DD Mon>", "label": "Last Date\\nअंतिम तिथि", "color": "#E17055"}
   ]}
4. {"type": "chips", "items": ["Dates\\nतिथियां", "Fee\\nशुल्क", "Vacancy\\nपद", "Official Site\\nआधिकारिक साइट"], "urls": ["", "", "", "<official_url>"]}
5. {"type": "note", "style": "warning", "title": "Important Note\\nमहत्वपूर्ण सूचना", "data": "<1-2 sentence bilingual summary of the notification>"}
6. {"type": "table", "title": "Important Dates\\nमहत्वपूर्ण तिथियां", "headers": ["Event\\nइवेंट", "Date / Status\\nतिथि / स्थिति"], "rows": [["Event En\\nइवेंट हिं", "Date En\\nतिथि हिं"]]}
7. {"type": "table", "title": "Application Fee\\nआवेदन शुल्क", "headers": ["Category\\nवर्ग", "Fee\\nशुल्क"], "rows": [["Gen / OBC / EWS\\nसामान्य / ओबीसी", "₹..."], ["SC / ST / Female\\nआरक्षित / महिला", "₹..."]]}
8. {"type": "bullets", "title": "Eligibility & Selection\\nपात्रता व चयन", "items": ["Qualification En\\nयोग्यता हिं", "Selection stages En\\nचयन चरण हिं"]}
9. {"type": "table", "title": "Post-Wise Vacancy\\nपदवार रिक्तियां", "headers": ["Post Name\\nपद का नाम", "Posts\\nपद"], "rows": [["Post En\\nपद हिं", "Count"]]}
10. {"type": "faq", "title": "Quick FAQs\\nत्वरित प्रश्न", "items": [{"title": "Question En?\\nप्रश्न हिं?", "data": "Answer En.\\nउत्तर हिं."}]}
11. {"type": "button", "label": "Apply Online / Official Link\\nआवेदन / आधिकारिक लिंक", "url": "<primary_action_url>"}

Rules:
- Use real URLs extracted from the input links. Never invent fake URLs.
- Keep colors strictly from: "#6C5CE7", "#00B894", "#E17055".
- If a section (like Application Fee on an Admit Card page) is not applicable, omit that specific block rather than hallucinating numbers.
"""


def default_master():
    return [
        {
            "years": "2026",
            "banner": "100",
            "native": "10",
            "tabs": "New Apply",
            "title": [],
            "subtitle": [],
            "status": [],
            "links": [],
        },
        {"tabs": "Admits", "title": [], "subtitle": [], "status": [], "links": []},
        {"tabs": "Results", "title": [], "subtitle": [], "status": [], "links": []},
        {"tabs": "syllabus", "title": [], "subtitle": [], "status": [], "links": []},
        {"tabs": "Others", "title": [], "subtitle": [], "status": [], "links": []},
    ]


def get_client():
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        print("ERROR: GEMINI_API_KEY is not set. Add it under "
              "Settings > Secrets and variables > Actions.")
        sys.exit(1)
    return genai.Client(api_key=key)


def slugify(text, taken=None):
    cleaned = re.sub(r"[^a-zA-Z0-9\s]", "", text.lower())
    words = cleaned.split()[:5]
    base = "_".join(words) or "post"
    digest = hashlib.md5(text.encode("utf-8")).hexdigest()[:6]
    name = base + ".json"
    if taken is not None and name in taken:
        name = base + "_" + digest + ".json"
    return name


def load_master():
    data = None
    if os.path.exists(MASTER_FILE):
        try:
            with open(MASTER_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            print("Master file unreadable (" + str(e) + "); starting fresh.")
    if not isinstance(data, list) or not data:
        return default_master(), True

    data = [item for item in data if isinstance(item, dict) and item.get("tabs")]
    if not data:
        return default_master(), True

    existing = {item["tabs"] for item in data}
    for tab in default_master():
        if tab["tabs"] not in existing:
            data.append(tab)
    return data, False


def clean_parallel_arrays(tab_obj):
    titles = tab_obj.get("title") or []
    subtitles = tab_obj.get("subtitle") or []
    statuses = tab_obj.get("status") or []
    links = tab_obj.get("links") or []

    def at(arr, i):
        return str(arr[i]).strip() if i < len(arr) and arr[i] is not None else ""

    ct, cs, cst, cl = [], [], [], []
    for i, t in enumerate(titles):
        if t and str(t).strip():
            ct.append(str(t).strip())
            cs.append(at(subtitles, i))
            cst.append(at(statuses, i))
            cl.append(at(links, i))

    tab_obj["title"] = ct
    tab_obj["subtitle"] = cs
    tab_obj["status"] = cst
    tab_obj["links"] = cl


def parse_homepage_sections():
    res = scraper.get(HOME_URL, timeout=25)
    res.raise_for_status()
    soup = BeautifulSoup(res.text, "html.parser")

    grouped = {sec: [] for sec in SECTION_MAP}

    for heading in soup.find_all(["h1", "h2", "h3", "h4", "strong", "b", "div"]):
        heading_text = heading.get_text(" ", strip=True)
        if heading_text in SECTION_MAP and not grouped[heading_text]:
            ul = heading.find_next("ul")
            if not ul:
                continue
            for li in ul.find_all("li", recursive=False):
                a_tag = li.find("a", href=True)
                if not a_tag:
                    continue
                title = a_tag.get_text(" ", strip=True)
                link = urljoin(HOME_URL, a_tag["href"])
                if title and link.startswith("http"):
                    grouped[heading_text].append({"title": title, "url": link})

    return grouped


def extract_page_context(detail_url):
    res = scraper.get(detail_url, timeout=25)
    res.raise_for_status()
    soup = BeautifulSoup(res.text, "html.parser")

    tables_text = []
    for table in soup.select("table"):
        txt = table.get_text(" | ", strip=True)
        if any(k in txt for k in [
            "Important Dates", "Application Fee", "Age Limit",
            "Vacancy", "Eligibility",
        ]):
            tables_text.append(txt)

    extracted_links = {}
    for row in soup.select("table tr"):
        a_tag = row.find("a", href=True)
        if a_tag:
            label = row.get_text(" ", strip=True).replace("Click Here", "").strip()
            href = urljoin(detail_url, a_tag["href"])
            if label and href.startswith("http"):
                extracted_links[label] = href

    if not extracted_links:
        for a_tag in soup.select(".entry-content a[href], article a[href]"):
            label = a_tag.get_text(" ", strip=True)
            href = urljoin(detail_url, a_tag["href"])
            if label and href.startswith("http") and "sarkariresult.com" not in href:
                extracted_links[label] = href

    content_root = soup.select_one(".entry-content, article") or soup
    raw_content = (
        "\n".join(tables_text)
        if tables_text
        else content_root.get_text(" ", strip=True)[:7000]
    )
    return raw_content[:8000], extracted_links


# ---------- validation / sanitising of Gemini output ----------

def _s(value, default=""):
    if value is None:
        return default
    return str(value).strip()


def _url(value):
    v = _s(value)
    return v if v.startswith("http://") or v.startswith("https://") else ""


def _color(value):
    v = _s(value)
    return v if v in ALLOWED_COLORS else DEFAULT_COLOR


def sanitize_block(block):
    """Return a clean block the Flutter renderer can safely parse, or None."""
    if not isinstance(block, dict):
        return None
    t = _s(block.get("type"))
    if t not in ALLOWED_BLOCK_TYPES:
        return None

    if t == "heading":
        return {
            "type": "heading",
            "heading": _s(block.get("heading")),
            "left": _s(block.get("left")),
            "right": _s(block.get("right")),
        }

    if t == "banner":
        try:
            height = int(block.get("height", 140))
        except (TypeError, ValueError):
            height = 140
        return {
            "type": "banner",
            "title": _s(block.get("title")),
            "subtitle": _s(block.get("subtitle")),
            "color": _color(block.get("color")),
            "height": height,
            "url": _url(block.get("url")),
        }

    if t == "stats":
        items = []
        for it in block.get("items") or []:
            if not isinstance(it, dict):
                continue
            items.append({
                "value": _s(it.get("value"), "N/A") or "N/A",
                "label": _s(it.get("label")),
                "color": _color(it.get("color")),
            })
        # scraper reads items[0] (vacancy) and items[2] (last date)
        while len(items) < 3:
            items.append({"value": "N/A", "label": "", "color": DEFAULT_COLOR})
        return {"type": "stats", "items": items[:3]}

    if t == "chips":
        items = [_s(x) for x in (block.get("items") or [])]
        urls = [_url(x) for x in (block.get("urls") or [])]
        urls = (urls + [""] * len(items))[:len(items)]
        if not items:
            return None
        return {"type": "chips", "items": items, "urls": urls}

    if t == "note":
        return {
            "type": "note",
            "style": _s(block.get("style"), "warning") or "warning",
            "title": _s(block.get("title")),
            "data": _s(block.get("data")),
        }

    if t == "table":
        headers = [_s(h) for h in (block.get("headers") or [])]
        rows = []
        for row in block.get("rows") or []:
            if isinstance(row, (list, tuple)):
                cells = [_s(c) for c in row]
            else:
                continue
            if headers:
                cells = (cells + [""] * len(headers))[:len(headers)]
            rows.append(cells)
        if not headers or not rows:
            return None
        return {
            "type": "table",
            "title": _s(block.get("title")),
            "headers": headers,
            "rows": rows,
        }

    if t == "bullets":
        items = [_s(x) for x in (block.get("items") or []) if _s(x)]
        if not items:
            return None
        return {"type": "bullets", "title": _s(block.get("title")), "items": items}

    if t == "faq":
        items = []
        for it in block.get("items") or []:
            if isinstance(it, dict) and _s(it.get("title")):
                items.append({"title": _s(it.get("title")), "data": _s(it.get("data"))})
        if not items:
            return None
        return {"type": "faq", "title": _s(block.get("title")), "items": items}

    if t == "button":
        return {
            "type": "button",
            "label": _s(block.get("label"), "Open Link"),
            "url": _url(block.get("url")),
        }

    return None


def parse_blocks(text):
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text).strip()
    data = json.loads(text)
    if isinstance(data, dict):
        # model sometimes wraps the array: {"blocks": [...]} / {"content": [...]}
        for v in data.values():
            if isinstance(v, list):
                data = v
                break
    if not isinstance(data, list):
        raise ValueError("Gemini did not return a JSON array")
    blocks = [b for b in (sanitize_block(x) for x in data) if b]
    if not blocks:
        raise ValueError("No valid UI blocks in Gemini response")
    return blocks


def generate_ui_blocks(client, title, detail_url, raw_text, links_dict):
    user_payload = (
        "Post Title: " + title
        + "\nSource Page: " + detail_url
        + "\nExtracted Links: " + json.dumps(links_dict, ensure_ascii=False)
        + "\n\nRaw Page Content:\n" + raw_text
    )

    last_err = None
    for attempt in range(1, GEMINI_RETRIES + 1):
        try:
            response = client.models.generate_content(
                model=MODEL_NAME,
                contents=user_payload,
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_PROMPT,
                    response_mime_type="application/json",
                    temperature=0.2,
                ),
            )
            return parse_blocks(response.text)
        except Exception as e:  # network, quota, bad JSON, empty reply
            last_err = e
            print("  Gemini attempt", attempt, "failed:", e)
            time.sleep(5 * attempt)
    raise last_err


def build_subtitle(ui_blocks):
    for block in ui_blocks:
        if block.get("type") == "stats":
            items = block.get("items", [])
            vac = items[0].get("value", "") if len(items) > 0 else ""
            last_dt = items[2].get("value", "") if len(items) > 2 else ""
            parts = []
            if vac and vac != "N/A":
                parts.append("Posts: " + str(vac))
            if last_dt and last_dt != "N/A":
                parts.append("Last Date: " + str(last_dt))
            return " | ".join(parts)
    return ""


def save_master(master_data):
    tmp = MASTER_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(master_data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, MASTER_FILE)


def run():
    client = get_client()
    master_data, bootstrapped = load_master()
    tab_map = {item["tabs"]: item for item in master_data}
    for item in master_data:
        clean_parallel_arrays(item)
    total_added = 0

    print("Fetching homepage:", HOME_URL)
    try:
        sections = parse_homepage_sections()
    except Exception as e:
        print("Could not fetch homepage:", e)
        if bootstrapped:
            save_master(master_data)
        return

    for sec_name, config in SECTION_MAP.items():
        tab_obj = tab_map.get(config["tab"])
        if tab_obj is None:
            continue

        existing_titles = set(tab_obj["title"])
        folder_path = os.path.join(JOBS_DIR, config["folder"])
        os.makedirs(folder_path, exist_ok=True)
        taken_files = set(os.listdir(folder_path))

        scraped_list = sections.get(sec_name, [])
        print("Found", len(scraped_list), "links under", sec_name)
        added_for_tab = 0

        for entry in scraped_list:
            if added_for_tab >= MAX_NEW_PER_TAB:
                break
            if entry["title"] in existing_titles:
                continue

            try:
                print("Processing:", entry["title"])
                raw_text, links_dict = extract_page_context(entry["url"])
                ui_blocks = generate_ui_blocks(
                    client, entry["title"], entry["url"], raw_text, links_dict
                )

                filename = slugify(entry["title"], taken_files)
                local_file_path = os.path.join(folder_path, filename)
                public_json_url = "/".join(
                    [BASE_GH_PAGES, JOBS_DIR, config["folder"], filename]
                )

                with open(local_file_path, "w", encoding="utf-8") as f:
                    json.dump(ui_blocks, f, indent=2, ensure_ascii=False)
                taken_files.add(filename)

                # only one "focus" item per tab: the newest
                if added_for_tab == 0:
                    tab_obj["status"] = [
                        "" if s == "focus" else s for s in tab_obj["status"]
                    ]

                tab_obj["title"].insert(0, entry["title"])
                tab_obj["subtitle"].insert(0, build_subtitle(ui_blocks))
                tab_obj["status"].insert(0, "focus" if added_for_tab == 0 else "")
                tab_obj["links"].insert(0, public_json_url)

                existing_titles.add(entry["title"])
                added_for_tab += 1
                total_added += 1
                time.sleep(2)
            except Exception as e:
                print("Failed on", entry["title"], ":", e)

    if total_added > 0 or bootstrapped:
        save_master(master_data)
        print("Updated", MASTER_FILE, "with", total_added, "new posts.")
    else:
        print("No new items found.")


scraper = cloudscraper.create_scraper(
    browser={"browser": "chrome", "platform": "windows", "mobile": False}
)

if __name__ == "__main__":
    run()