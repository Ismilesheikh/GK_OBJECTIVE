from datetime import datetime, timezone
import json
import os
import re
import time
from urllib.parse import urljoin
from bs4 import BeautifulSoup
import cloudscraper
from google import genai
from google.genai import types

BASE_GH_PAGES = "https://ismilesheikh.github.io/GK_OBJECTIVE"
MASTER_FILE = "jobs_HbUn_H.json"
JOBS_DIR = "apps/jobs"
HOME_URL = "https://sarkariresult.com"
MAX_NEW_PER_TAB = 3

SECTION_MAP = {
    "Latest Job": {"tab": "New Apply", "folder": "new_apply"},
    "Admit Card": {"tab": "Admits", "folder": "admits"},
    "Result": {"tab": "Results", "folder": "results"},
    "Syllabus": {"tab": "syllabus", "folder": "syllabus"},
}

scraper = cloudscraper.create_scraper(
    browser={"browser": "chrome", "platform": "windows", "mobile": False}
)

client = genai.Client(api_key=os.environ.get("GEMINI_API_KEY"))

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


def slugify(text):
  text = re.sub(r"[^a-zA-Z0-9\s]", "", text.lower())
  words = text.split()[:5]
  return "_".join(words) + ".json"


def load_master():
  if os.path.exists(MASTER_FILE):
    with open(MASTER_FILE, "r", encoding="utf-8") as f:
      return json.load(f)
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
      {
          "tabs": "Admits",
          "title": [],
          "subtitle": [],
          "status": [],
          "links": [],
      },
      {
          "tabs": "Results",
          "title": [],
          "subtitle": [],
          "status": [],
          "links": [],
      },
      {
          "tabs": "syllabus",
          "title": [],
          "subtitle": [],
          "status": [],
          "links": [],
      },
      {
          "tabs": "Others",
          "title": [],
          "subtitle": [],
          "status": [],
          "links": [],
      },
  ]


def clean_parallel_arrays(tab_obj):
  titles = tab_obj.get("title", [])
  subtitles = tab_obj.get("subtitle", [])
  statuses = tab_obj.get("status", [])
  links = tab_obj.get("links", [])

  ct, cs, cst, cl = [], [], [], []
  for i, t in enumerate(titles):
    if t and t.strip():
      ct.append(t.strip())
      cs.append(subtitles[i].strip() if i < len(subtitles) else "")
      cst.append(statuses[i].strip() if i < len(statuses) else "")
      cl.append(links[i].strip() if i < len(links) else "")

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
    if any(
        k in txt
        for k in [
            "Important Dates",
            "Application Fee",
            "Age Limit",
            "Vacancy",
            "Eligibility",
        ]
    ):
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


def generate_ui_blocks(title, detail_url, raw_text, links_dict):
  user_payload = (
      "Post Title: "
      + title
      + "\nSource Page: "
      + detail_url
      + "\nExtracted Links: "
      + json.dumps(links_dict, ensure_ascii=False)
      + "\n\nRaw Page Content:\n"
      + raw_text
  )

  response = client.models.generate_content(
      model="gemini-2.5-flash",
      contents=user_payload,
      config=types.GenerateContentConfig(
          system_instruction=SYSTEM_PROMPT,
          response_mime_type="application/json",
          temperature=0.2,
      ),
  )
  return json.loads(response.text)


def run():
  master_data = load_master()
  tab_map = {item["tabs"]: item for item in master_data}
  total_added = 0

  print("Fetching homepage:", HOME_URL)
  sections = parse_homepage_sections()

  for sec_name, config in SECTION_MAP.items():
    tab_name = config["tab"]
    if tab_name not in tab_map:
      continue

    tab_obj = tab_map[tab_name]
    clean_parallel_arrays(tab_obj)

    existing_titles = set(tab_obj["title"])
    folder_path = os.path.join(JOBS_DIR, config["folder"])
    os.makedirs(folder_path, exist_ok=True)

    scraped_list = sections.get(sec_name, [])
    print("Found", len(scraped_list), "links under", sec_name)
    added_for_tab = 0

    for entry in scraped_list:
      if (
          entry["title"] in existing_titles
          or added_for_tab >= MAX_NEW_PER_TAB
      ):
        continue

      try:
        print("Processing:", entry["title"])
        raw_text, links_dict = extract_page_context(entry["url"])
        ui_blocks = generate_ui_blocks(
            entry["title"], entry["url"], raw_text, links_dict
        )

        filename = slugify(entry["title"])
        local_file_path = os.path.join(folder_path, filename)
        public_json_url = (
            BASE_GH_PAGES
            + "/"
            + JOBS_DIR
            + "/"
            + config["folder"]
            + "/"
            + filename
        )

        with open(local_file_path, "w", encoding="utf-8") as f:
          json.dump(ui_blocks, f, indent=2, ensure_ascii=False)

        sub_parts = []
        subtitle_str = ""
        for block in ui_blocks:
          if block.get("type") == "stats" and block.get("items"):
            items = block["items"]
            vac = items[0].get("value", "") if len(items) > 0 else ""
            last_dt = items[2].get("value", "") if len(items) > 2 else ""
            if vac and vac != "N/A":
              sub_parts.append("Posts: " + str(vac))
            if last_dt and last_dt != "N/A":
              sub_parts.append("Last Date: " + str(last_dt))
            subtitle_str = " | ".join(sub_parts)
        tab_obj["title"].insert(0, entry["title"])
        tab_obj["subtitle"].insert(0, subtitle_str)
        tab_obj["status"].insert(0, "focus" if added_for_tab == 0 else "")
        tab_obj["links"].insert(0, public_json_url)
        existing_titles.add(entry["title"])
        added_for_tab += 1
        total_added += 1
        time.sleep(2)
      except Exception as e:
        print("Failed on", entry["title"], ":", e)

  if total_added > 0:
    with open(MASTER_FILE, "w", encoding="utf-8") as f:
      json.dump(master_data, f, indent=2, ensure_ascii=False)
    print("Successfully updated", MASTER_FILE, "with", total_added, "posts.")
  else:
    print("No new items found.")


if __name__ == "__main__":
  run()
