#!/usr/bin/env python3
"""Sync vehicle catalog from rdbeco.ro into content.json. Leaves electro products untouched."""
import json, re, time, urllib.request
from html import unescape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTENT = ROOT / "content.json"
STATE = Path(__file__).resolve().parent / "rdbeco_state.json"
UA = {"User-Agent": "Mozilla/5.0 (compatible; URDA-Power-catalog/1.0)"}

CATS = [
    ("cargo", "Tricicluri electrice tip Cargo", "cargo", "https://www.rdbeco.ro/tricicluri-electrice-tip-cargo"),
    ("harley", "Scutere electrice tip Harley", "scuter", "https://www.rdbeco.ro/scutere-electrice-tip-harley"),
    ("ebike", "Scutere electrice tip e-bike", "scuter", "https://www.rdbeco.ro/scutere-electrice-tip-e-bike"),
    ("scuterbenz", "Scutere benzină", "scuter", "https://www.rdbeco.ro/scutere-benzina"),
    ("scutere", "Scutere electrice", "scuter", "https://www.rdbeco.ro/scutere-electrice"),
    ("trotinete", "Trotinete electrice", "scuter", "https://www.rdbeco.ro/trotinete-electrice"),
    ("cargo", "Tricicluri electrice tip Cargo", "cargo", "https://www.rdbeco.ro/tricicluri-electrice-tip-cargo"),
    ("tricicluri", "Tricicluri electrice", "tri", "https://www.rdbeco.ro/tricicluri-electrice"),
    ("masini", "Mașini electrice", "cab", "https://www.rdbeco.ro/ma-ini-electrice"),
    ("atv", "ATV electric", "atv", "https://www.rdbeco.ro/atv-electric"),
    ("atvbenz", "ATV benzină", "atv", "https://www.rdbeco.ro/atv-benzina"),
    ("biciclete", "Biciclete", "alt", "https://www.rdbeco.ro/biciclete"),
]
# unique preserve order
_seen = set()
CATS_U = []
for row in CATS:
    if row[0] in _seen:
        continue
    _seen.add(row[0])
    CATS_U.append(row)


def get(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=45) as r:
        return r.read().decode("utf-8", "replace")


def ron(s):
    if not s:
        return None
    s = unescape(s)
    s = re.sub(r"[^\d,.\s]", "", s).strip().replace(" ", "")
    if not s:
        return None
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    elif s.count(".") == 1 and len(s.split(".")[-1]) == 3:
        s = s.replace(".", "")
    elif s.count(".") > 1:
        s = s.replace(".", "")
    try:
        n = float(s)
    except ValueError:
        return None
    return int(round(n))


def bigger_img(url):
    """Keep the image the shop already serves (srcset). Do not invent a cache size."""
    if not url:
        return ""
    return unescape(url).split(" ")[0]


def parse_block(block, cat_id):
    mid = re.search(r'name="product_id" value="(\d+)"', block) or re.search(r"product_id=(\d+)", block)
    if not mid:
        return None
    pid = mid.group(1)
    name_m = re.search(r'class="name"><a[^>]*>(.*?)</a>', block, re.S)
    name = re.sub(r"\s+", " ", unescape(re.sub("<[^>]+>", "", name_m.group(1)))).strip() if name_m else ""
    if not name:
        return None
    href_m = re.search(r'class="name"><a href="([^"]+)"', block)
    href = unescape(href_m.group(1)) if href_m else f"https://www.rdbeco.ro/index.php?route=product/product&product_id={pid}"
    href = href.split("?")[0]
    img_m = re.search(r'data-srcset="([^"]+)"', block) or re.search(r'data-src="([^"]+)"', block)
    img = ""
    if img_m:
        parts = [p.strip().split(" ")[0] for p in unescape(img_m.group(1)).split(",")]
        img = bigger_img(parts[-1] if parts else "")
    desc_m = re.search(r'class="description">(.*?)</div>', block, re.S)
    desc = re.sub(r"\s+", " ", unescape(re.sub("<[^>]+>", "", desc_m.group(1)))).strip() if desc_m else ""
    desc = re.sub(r"\.{3,}$", "", desc).strip()
    new_m = re.search(r'class="price-new">([^<]+)', block)
    old_m = re.search(r'class="price-old">([^<]+)', block)
    norm_m = re.search(r'class="price-normal">([^<]+)', block)
    pret = ron(new_m.group(1) if new_m else (norm_m.group(1) if norm_m else ""))
    pret_vechi = ron(old_m.group(1)) if old_m else None
    if pret_vechi and pret and pret_vechi <= pret:
        pret_vechi = None
    blob = unescape(re.sub("<[^>]+>", " ", block)).lower()
    fara = "fără permis" in blob or "fara permis" in blob
    if cat_id == "biciclete" and re.search(r"electric", name, re.I):
        cat_id = "bicelectro"
    return {
        "id": "rdb" + pid,
        "source": "rdbeco",
        "sourceId": pid,
        "sourceUrl": href,
        "nume": name,
        "cat": cat_id,
        "pret": pret,
        "pretVechi": pret_vechi,
        "putere": None,
        "autonomie": None,
        "viteza": None,
        "faraPermis": fara,
        "activ": True,
        "exemplu": False,
        "img": img,
        "imgs": [img] if img else [],
        "desc": desc,
        "dotari": "",
        "stoc": "in_stoc",
    }


def plain(html):
    return re.sub(r"\s+", " ", unescape(re.sub("<[^>]+>", " ", html))).strip()


def page_desc(url):
    html = get(url.split("?")[0])
    marketing = ""
    m = re.search(r'class="block-content "(.*?)(?:<div class="block-expand|class="block-content expand-content")', html, re.S)
    if m:
        marketing = plain(m.group(1))
    spec = ""
    sm = re.search(r'id="tab-specification"(.*?)</table>', html, re.S)
    if sm:
        cells = [plain(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", sm.group(1), re.S)]
        cells = [c for c in cells if c]
        if cells and cells[0].lower().startswith("specificati"):
            title, cells = cells[0], cells[1:]
        else:
            title = "Specificații"
        lines = [title]
        for i in range(0, len(cells) - 1, 2):
            lines.append(f"{cells[i]}: {cells[i+1]}")
        spec = "\n".join(lines)
    parts = [p for p in (marketing, spec) if len(p) > 30]
    text = "\n\n".join(parts)
    text = text.lstrip("> \n")
    text = re.sub(r"<[^>]*>", " ", text)
    text = re.sub(r"<[^>\n]*", " ", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def enrich(products):
    from concurrent.futures import ThreadPoolExecutor, as_completed
    def one(p):
        url = (p.get("sourceUrl") or p.get("rdbecoUrl") or "").split("?")[0]
        if not url.startswith("http"):
            return p["id"], ""
        try:
            return p["id"], page_desc(url)
        except Exception as e:
            print("desc fail", p["id"], e)
            return p["id"], ""
    got = {}
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = [ex.submit(one, p) for p in products]
        for n, f in enumerate(as_completed(futs), 1):
            i, d = f.result()
            got[i] = d
            if n % 50 == 0 or n == len(products):
                print("desc", n, "/", len(products))
    for p in products:
        d = got.get(p["id"]) or ""
        if len(d) > 80:
            p["desc"] = d
        p["viteza"] = None
        if p.get("rdbecoUrl"):
            p["rdbecoUrl"] = p["rdbecoUrl"].split("?")[0]


def scrape_cat(cat_id, url):
    found = {}
    for page in range(1, 12):
        page_url = url + ("&" if "?" in url else "?") + f"limit=100&page={page}"
        try:
            html = get(page_url)
        except Exception as e:
            print("FAIL", page_url, e)
            break
        blocks = re.findall(r'<div class="product-layout[\s\S]*?(?=<div class="product-layout|$)', html)
        added = 0
        for b in blocks:
            p = parse_block(b, cat_id)
            if not p or p["id"] in found:
                continue
            found[p["id"]] = p
            added += 1
        print(f"  {cat_id} page {page}: +{added} total {len(found)}")
        if added == 0 or "page=" + str(page + 1) not in html and page > 1:
            break
        if added == 0:
            break
        time.sleep(0.3)
    return found


def main():
    by_id = {}
    for cid, nume, ico, url in CATS_U:
        print("CAT", nume)
        got = scrape_cat(cid, url)
        for k, p in got.items():
            if k not in by_id:
                by_id[k] = p
    print("TOTAL", len(by_id))
    data = json.loads(CONTENT.read_text(encoding="utf-8"))
    state = {}
    if STATE.exists():
        try:
            state = json.loads(STATE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            state = {}
    seen = set(str(x) for x in (state.get("seen") or []))
    present = {p.get("id") for p in data.get("products", [])}
    old_vehicle_ids = {c["id"] for c in data.get("cats", []) if c.get("hub") == "vehicule"}
    kept = [p for p in data.get("products", []) if p.get("cat") not in old_vehicle_ids and p.get("source") != "rdbeco" and not str(p.get("id", "")).startswith("rdb")]
    prev_by_id = {p["id"]: p for p in data.get("products", []) if str(p.get("id", "")).startswith("rdb")}
    products = []
    for raw in by_id.values():
        if raw["id"] not in present and raw["id"] in seen:
            continue
        prev = prev_by_id.get(raw["id"])
        item = {
            "id": raw["id"],
            "nume": raw["nume"],
            "cat": raw["cat"],
            "pret": raw.get("pret"),
            "pretVechi": raw.get("pretVechi"),
            "putere": None,
            "autonomie": None,
            "viteza": None,
            "faraPermis": bool(raw.get("faraPermis")),
            "activ": False if prev and prev.get("keepHidden") else True,
            "keepHidden": True if prev and prev.get("keepHidden") else False,
            "exemplu": False,
            "img": raw.get("img") or "",
            "imgs": raw.get("imgs") or [],
            "stoc": "in_stoc",
            "desc": raw.get("desc") or "",
            "dotari": (prev or {}).get("dotari") or "",
            "source": "rdbeco",
            "rdbecoUrl": (raw.get("sourceUrl") or "").split("?")[0],
            "rdbecoId": raw.get("sourceId") or "",
        }
        if not item["keepHidden"]:
            item.pop("keepHidden", None)
        products.append(item)
    print("descriptions...")
    enrich(products)
    data["products"] = products + kept
    electro = [c for c in data.get("cats", []) if c.get("hub") != "vehicule"]
    vehicle = [{"id": cid, "nume": nume, "ico": ico, "hub": "vehicule"} for cid, nume, ico, url in CATS_U]
    if not any(c["id"] == "bicelectro" for c in vehicle):
        i = next((n for n, c in enumerate(vehicle) if c["id"] == "biciclete"), len(vehicle))
        vehicle.insert(i, {"id": "bicelectro", "nume": "Biciclete electrice", "ico": "alt", "hub": "vehicule"})
    data["cats"] = vehicle + electro
    CONTENT.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    state["seen"] = sorted(seen | set(by_id))
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    print("wrote", CONTENT, "vehicles", len(products), "kept_other", len(kept))
    for cid, nume, ico, url in CATS_U:
        n = sum(1 for p in products if p["cat"] == cid)
        disc = sum(1 for p in products if p["cat"] == cid and p.get("pretVechi"))
        print(f"  {nume}: {n} (reduceri {disc})")
    n = sum(1 for p in products if p["cat"] == "bicelectro")
    disc = sum(1 for p in products if p["cat"] == "bicelectro" and p.get("pretVechi"))
    print(f"  Biciclete electrice: {n} (reduceri {disc})")


def enrich_saved():
    data = json.loads(CONTENT.read_text(encoding="utf-8"))
    products = [p for p in data.get("products", []) if str(p.get("id", "")).startswith("rdb")]
    print("enrich", len(products))
    enrich(products)
    CONTENT.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print("enriched")


if __name__ == "__main__":
    import sys
    if "--enrich" in sys.argv:
        enrich_saved()
    else:
        main()
