from datetime import datetime, timezone
import json
import os
import re
import time
from urllib.parse import urljoin
from bs4 import BeautifulSoup
from google import genai
from google.genai import types
import requests

# ==========================================
# 1. REPOSITORY CONFIGURATION
# ==========================================
BASE_GH_PAGES = "https://github.io"
MASTER_FILE = "jobs_HbUn_H.json"
JOBS_DIR = "apps/jobs"
MAX_NEW_PER_TAB = 3  # Processes up to 3 new posts per tab each night

TAB_SOURCES = {
    "New Apply": {
        "url": "https://sarkariresult.com",
        "folder": "new_apply",
    },
    "Admits": {
        "url": "https://www.sarkariresult.com/admitcard/",
        "folder": "admits",
    },
    "Results": {
        "url": "https://www.sarkariresult.com/result/",
        "folder": "results",
    },
    "syllabus": {
        "url": "https://sarkariresult.com",
        "folder": "syllabus",
    },
}

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    )
}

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


# ==========================================
# 2. HELPER FUNCTIONS
# ==========================================
def slugify(text):
  """Generates a clean filename like railway_group_d_2026.json."""
  text = re.sub(r"[^a-zA-Z0-9\s]", "", text.lower())
  words = text.split()[:5]
  return "_".join(words) + ".json"


def load_master():
  """Loads existing master JSON or creates the default tab structure."""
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
  """Ensures title, subtitle, status, and links arrays remain strictly aligned."""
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


def extract_page_context(detail_url):
  """Fetches an individual post page and extracts raw table text and action URLs."""
  res = requests.get(detail_url, headers=HEADERS, timeout=20)
  res.raise_for_status()
  soup = BeautifulSoup(res.text, "html.parser")

  tables_text = []
  for table in soup.select("table"):
    txt = table.get_text(" | ", strip=True)
    if any(
        k in txt
        for k in ["Important Dates", "Application Fee", "Age Limit", "Vacancy"]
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

  raw_content = (
      "\n".join(tables_text)
      if tables_text
      else soup.get_text(" ", strip=True)[:6000]
  )
  return raw_content[:8000], extracted_links


def generate_ui_blocks(title, detail_url, raw_text, links_dict):
  """Calls Gemini 2.5 Flash to convert raw scraped HTML into bilingual SDUI blocks."""
  user_payload = f"""
Post Title: {title}
Source Page: {detail_url}
Extracted Links: {json.dumps(links_dict, ensure_ascii=False)}

Raw Page Content:
{raw_text}
"""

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


def parse_category_links(url):
  """Scrapes the list of links from a SarkariResult category page."""
  res = requests.get(url, headers=HEADERS, timeout=20)
  res.raise_for_status()
  soup = BeautifulSoup(res.text, "html.parser")

  found = []
  for li in soup.select("#post ul li, .post ul li, table ul li"):
    a_tag = li.find("a", href=True)
    if not a_tag:
      continue
    title = a_tag.get_text(" ", strip=True)
    link = urljoin(url, a_tag["href"])
    full_text = li.get_text(" ", strip=True)

    last_date = ""
    if "Last Date" in full_text:
      last_date = "Last Date: " + full_text.split("Last Date")[-1].strip(" :|-")

    if title and link:
      found.append({"title": title, "url": link, "subtitle": last_date})
  return found


# ==========================================
# 3. MAIN EXECUTION
# ==========================================
def run():
  master_data = load_master()
  tab_map = {item["tabs"]: item for item in master_data}
  total_added = 0

  for tab_name, config in TAB_SOURCES.items():
      if tab_name not in tab_map:
          continue

      tab_obj = tab_map[tab_name]
      clean_parallel_arrays(tab_obj)

      existing_titles = set(tab_obj["title"])
      folder_path = os.path.join(JOBS_DIR, config["folder"])
      os.makedirs(folder_path, exist_ok=True)

      try:
          scraped_list = parse_category_links(config["url"])
      except Exception as e:
          print(f"Error fetching category {tab_name}: {e}")
          continue

      added_for_tab = 0

      for entry in scraped_list:
          if (
              entry["title"] in existing_titles
              or added_for_tab >= MAX_NEW_PER_TAB
          ):
              continue

          try:
              print(f"[{tab_name}] AI Processing: {entry['title']}")
              raw_text, links_dict = extract_page_context(entry["url"])
              ui_blocks = generate_ui_blocks(
                  entry["title"], entry["url"], raw_text, links_dict
              )

              filename = slugify(entry["title"])
              local_file_path = os.path.join(folder_path, filename)
              public_json_url = (
                  f"{BASE_GH_PAGES}/{JOBS_DIR}/{config['folder']}/{filename}"
              )

              with open(local_file_path, "w", encoding="utf-8") as f:
                  json.dump(ui_blocks, f, indent=2, ensure_ascii=False)

              # Pull vacancy count from the generated stats block for the master subtitle
              subtitle_str = entry["subtitle"]
              for block in ui_blocks:
                  if block.get("type") == "stats" and block.get("items"):
                      vac = block["items"][0].get("value", "")
                      if vac and vac != "N/A":
                          subtitle_str = (
                              f"Posts: {vac} | {subtitle_str}".strip(" |")
                          )
                      break

              # Prepend new entry to parallel arrays
              tab_obj["title"].insert(0, entry["title"])
              tab_obj["subtitle"].insert(0, subtitle_str)
              tab_obj["status"].insert(
                  0, "focus" if added_for_tab == 0 else ""
              )
              tab_obj["links"].insert(0, public_json_url)
              existing_titles.add(entry["title"])
              added_for_tab += 1
              total_added += 1
              time.sleep(2)
          except Exception as e:
              print(f"Failed on {entry['title']}: {e}")

  if total_added > 0:
      with open(MASTER_FILE, "w", encoding="utf-8") as f:
          json.dump(master_data, f, indent=2, ensure_ascii=False)
      print(f"Successfully updated {MASTER_FILE} with {total_added} posts.")
  else:
      print("No new items found.")


if __name__ == "__main__":
  run()