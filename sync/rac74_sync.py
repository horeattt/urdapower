#!/usr/bin/env python3
"""RAC74 → URDA Power sync (separate from storefront UI).

Reads sync/queue.json (optional) + sync/sectors.json, scrapes OpenCart pages,
merges into content.json with conflict/unavailable handling, downloads media,
writes sync/report.json + sync/state.json, keeps penultimate backup.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from html import unescape
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SYNC = ROOT / "sync"
CONTENT = ROOT / "content.json"
MEDIA = ROOT / "media"
DESC_MAX = 2200


def clip_desc(text: str, limit: int = DESC_MAX) -> str:
    t = (text or "").strip()
    if len(t) <= limit:
        return t
    cut = t[:limit]
    for sep in ("\n\n", "\n", ". ", ", "):
        i = cut.rfind(sep)
        if i > limit * 0.6:
            cut = cut[: i + len(sep)].rstrip()
            break
    return cut.rstrip(" .,;:") + "…"


QUEUE = SYNC / "queue.json"
SECTORS = SYNC / "sectors.json"
STATE = SYNC / "state.json"
REPORT = SYNC / "report.json"
BACKUP_DIR = SYNC / "backups"
PREV_CONTENT = BACKUP_DIR / "content.prev.json"
UA = {"User-Agent": "UrdaPowerRac74Sync/1.0 (+https://www.urdapower.ro)"}
KNOWN_CAT_MAP = {
    "frigidere": "frigidere",
    "combine-frigorifice": "combine-frigorifice",
    "lazi-frigorifice": "lazi-frigorifice",
    "masina-de-spalat-rufe-vase-uscatoare": "spalatoare",
    "aspiratoare-si-accesorii": "aspiratoare",
    "cuptoare-cu-microunde": "microunde",
    "cuptoare-electrice": "cuptoare",
    "tv-si-accesorii": "tv",
    "radio": "cmx6mk52dqvu",
    "boxe-si-sisteme-audio": "cmx6ldbyvtnj",
    "aragazuri": "aragazuri",
    "plite": "plite",
    "aparate-de-cafea": "cafea",
    "aer-conditionat": "clima",
    "clima": "clima",
    "calorifere": "calorifere",
    "ventilatoare": "ventilatoare",
    "aeroterme": "aeroterme",
    "electrocasnice": "electrocasnice",
    "congelatoare": "lazi-frigorifice",
    "lazi": "lazi-frigorifice",
}

# Fallback category from product title when SEO path has no category segment
NAME_CAT_HINTS: list[tuple[str, str]] = [
    (r"congelator|lada\s+frigor|lad[aă]\s+frigor", "lazi-frigorifice"),
    (r"combina\s+frigor|frigider|side\s*by\s*side", "frigidere"),
    (r"ma[sș]ina\s+de\s+sp[aă]lat|usc[aă]tor\s+de\s+rufe", "spalatoare"),
    (r"aspirator", "aspiratoare"),
    (r"cuptor\s+cu\s+microunde|microunde", "microunde"),
    (r"cuptor\s+electric", "cuptoare"),
    (r"aragaz", "aragazuri"),
    (r"\bplit[aă]\b", "plite"),
    (r"espressor|cafea|râ[sș]nit", "cafea"),
    (r"aer\s+condi[tț]ionat|aparat\s+de\s+aer", "clima"),
    (r"calorifer|convector", "calorifere"),
    (r"aeroterm", "aeroterme"),
    (r"ventilator", "ventilatoare"),
    (r"\btv\b|televizor", "tv"),
    (r"\bradio\b", "cmx6mk52dqvu"),
    (r"\bbox[ae]\b|sistem\s+audio", "cmx6ldbyvtnj"),
]


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def bucharest_hour() -> int:
    # Approximate: EET UTC+2 / EEST UTC+3 via TZ if available
    try:
        from zoneinfo import ZoneInfo

        return datetime.now(ZoneInfo("Europe/Bucharest")).hour
    except Exception:
        # fallback winter-ish UTC+2
        return (datetime.now(timezone.utc).hour + 2) % 24


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def encode_url(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    path = urllib.parse.quote(urllib.parse.unquote(parts.path), safe="/")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, parts.query, parts.fragment))


def fetch(url: str, retries: int = 3) -> tuple[str, str]:
    last: Exception | None = None
    for i in range(retries):
        try:
            req = urllib.request.Request(encode_url(url), headers=UA)
            with urllib.request.urlopen(req, timeout=60) as r:
                raw = r.read()
                return raw.decode("utf-8", "replace"), r.geturl()
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.2 * (i + 1))
    raise RuntimeError(f"fetch failed {url}: {last}")



def fetch_bytes(url: str) -> bytes:
    req = urllib.request.Request(encode_url(url), headers=UA)
    with urllib.request.urlopen(req, timeout=90) as r:
        return r.read()


def clean_text(html: str) -> str:
    t = re.sub(r"(?i)<br\s*/?>", "\n", html)
    t = re.sub(r"(?i)</p>", "\n", t)
    t = re.sub(r"(?i)</li>", "\n", t)
    t = re.sub(r"<[^>]+>", " ", t)
    t = unescape(t)
    t = t.replace("\xa0", " ")
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n\s*\n+", "\n\n", t)
    return t.strip()


def parse_price(text: str) -> float | None:
    """Parse RO/EU prices: 1.299,99 RON → 1299.99; 19,99 → 19.99; 1299.99 → 1299.99."""
    if not text:
        return None
    t = unescape(str(text)).replace("\xa0", " ").strip()
    t = re.sub(r"(?i)\b(ron|lei)\b", "", t)
    t = t.replace(" ", "")
    m = re.search(
        r"(\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d{1,3}(?:\.\d{3})+|\d+(?:,\d{1,2})|\d+(?:\.\d{1,2})?|\d+)",
        t,
    )
    if not m:
        return None
    raw = m.group(1)
    if "," in raw and "." in raw:
        # 1.299,99 — dot thousands, comma decimals
        raw = raw.replace(".", "").replace(",", ".")
    elif "," in raw:
        # 19,99 or 1299,00
        raw = raw.replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(?:\.\d{3})+", raw):
        # 1.299 — thousands without decimals
        raw = raw.replace(".", "")
    try:
        val = float(raw)
    except ValueError:
        return None
    if val < 0:
        return None
    return val


def price_looks_broken(local: float | None, remote: float | None) -> bool:
    """True when local looks like a bad parse of a normal RAC74 price (e.g. 1.29 vs 1299)."""
    if local is None or remote is None:
        return False
    try:
        lp = float(local)
        rp = float(remote)
    except (TypeError, ValueError):
        return False
    if rp <= 0:
        return False
    if lp <= 0:
        return True
    # classic thousand-separator bug: 1.299,99 → 1.29
    if rp >= 100 and lp < rp * 0.05:
        return True
    if abs(lp * 1000 - rp) <= max(2.0, rp * 0.02):
        return True
    return False


def slugify(s: str) -> str:
    s = s.lower().strip()
    s = re.sub(r"[^a-z0-9ăâîșț\-]+", "-", s, flags=re.I)
    s = (
        s.replace("ă", "a")
        .replace("â", "a")
        .replace("î", "i")
        .replace("ș", "s")
        .replace("ț", "t")
    )
    s = re.sub(r"[^a-z0-9\-]+", "-", s)
    s = re.sub(r"-+", "-", s).strip("-")
    return s[:48] or "cat"


def field_hash(obj: dict[str, Any]) -> str:
    payload = {
        "nume": (obj.get("nume") or "").strip(),
        "pret": obj.get("pret"),
        "desc": (obj.get("desc") or "").strip(),
        "cod": (obj.get("rac74Cod") or obj.get("cod") or "").strip(),
        "url": (obj.get("rac74Url") or "").split("?")[0].rstrip("/"),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def content_hash_product(p: dict[str, Any]) -> str:
    return field_hash(
        {
            "nume": p.get("nume"),
            "pret": p.get("pret"),
            "desc": p.get("desc"),
            "rac74Cod": p.get("rac74Cod"),
            "rac74Url": p.get("rac74Url"),
        }
    )


def _product_id_url(product_id: str) -> str:
    return f"https://www.rac74.ro/index.php?route=product/product&product_id={product_id}"


def list_sector_entries(sector_url: str) -> list[dict[str, str]]:
    """List every product card in a RAC74 sector (id + best URL).

    OpenCart listings can omit a category segment in SEO hrefs (404) or place
    some products outside the sector path. We always keep product_id so scrape
    can fall back to the route=product URL.
    """
    base = sector_url.split("?")[0].rstrip("/")
    by_id: dict[str, dict[str, str]] = {}
    page = 1
    total_hint: int | None = None
    while page <= 40:
        if page == 1:
            url = f"{base}?limit=100"
        else:
            url = f"{base}?limit=100&page={page}"
        try:
            html, _ = fetch(url)
        except Exception:
            break
        if isinstance(html, bytes):
            break
        m_total = re.search(r"din\s*(\d+)\s*\(", html, re.I)
        if m_total:
            total_hint = int(m_total.group(1))
        # One card per product-layout / cart.add
        parts = re.split(r'(?=class="[^"]*product-layout)', html)
        page_ids = 0
        for part in parts:
            m = re.search(r"cart\.add\('(\d+)'", part)
            if not m:
                continue
            pid = m.group(1)
            page_ids += 1
            hrefs = re.findall(r'href="(https://www\.rac74\.ro/[^"#?]+)', part)
            hrefs += [
                "https://www.rac74.ro" + h
                for h in re.findall(r'href="(/[^"#?]+)', part)
                if not h.startswith("/image/")
            ]
            href = ""
            cat_hint = ""
            base_path = urllib.parse.urlparse(base).path.rstrip("/")
            for h in hrefs:
                h = h.split("?")[0].rstrip("/")
                path = urllib.parse.urlparse(h).path
                if "/image/" in path or path in ("", "/"):
                    continue
                # Prefer SEO product links; skip pure category/sector indexes
                if path.rstrip("/") == base_path:
                    continue
                href = h
                # electrocasnice/<category>/<slug> → category hint for scrape
                if path.startswith(base_path + "/"):
                    rest = path[len(base_path) :].strip("/").split("/")
                    if len(rest) >= 2:
                        cat_hint = rest[0]
                break
            if not href:
                href = _product_id_url(pid)
            entry = {"productId": pid, "url": href}
            if cat_hint:
                entry["catHint"] = cat_hint
            by_id[pid] = entry
        pages = [int(x) for x in re.findall(r"[?&]page=(\d+)", html)]
        max_page = max(pages) if pages else page
        if page_ids == 0:
            break
        if total_hint and len(by_id) >= total_hint:
            break
        if page >= max_page:
            break
        page += 1
        time.sleep(0.35)
    found = list(by_id.values())
    limit = int(os.environ.get("RAC74_LIMIT") or "0")
    if limit > 0:
        found = found[:limit]
    return found


def list_product_urls(sector_url: str) -> list[str]:
    """Backward-compatible URL list (unique, product_id fallback included)."""
    urls: list[str] = []
    seen: set[str] = set()
    for entry in list_sector_entries(sector_url):
        u = entry["url"]
        if u not in seen:
            seen.add(u)
            urls.append(u)
    return urls

def prefer_images(urls: list[str]) -> list[str]:
    scored: list[tuple[int, str]] = []
    for u in urls:
        lu = u.lower()
        if "logo" in lu or "whatsapp" in lu or "producatori" in lu:
            continue
        score = 0
        if "2200x2200" in lu:
            score = 100
        elif "1100x1100" in lu:
            score = 80
        elif "600x600" in lu:
            score = 60
        elif "/image/catalog/" in lu and "/cache/" not in lu:
            score = 90
        else:
            score = 20
        # normalize cache variants to best later by basename family
        scored.append((score, u))
    # group by filename stem without size suffix
    groups: dict[str, tuple[int, str]] = {}
    for score, u in scored:
        name = urllib.parse.unquote(u.split("/")[-1])
        stem = re.sub(r"-\d+x\d+w?\.", ".", name, flags=re.I)
        stem = re.sub(r"\.(jpg|jpeg|png|webp)$", "", stem, flags=re.I)
        prev = groups.get(stem)
        if not prev or score > prev[0]:
            groups[stem] = (score, u)
    ordered = sorted(groups.values(), key=lambda x: -x[0])
    return [u for _, u in ordered[:3]]


def infer_cat_from_name(name: str) -> str | None:
    n = (name or "").lower()
    for pat, slug in NAME_CAT_HINTS:
        if re.search(pat, n, re.I):
            return slug
    return None


def scrape_product(
    url: str,
    product_id: str | None = None,
    cat_hint: str | None = None,
) -> dict[str, Any]:
    """Scrape one RAC74 product page. Falls back to product_id route on 404 SEO links."""
    html = ""
    final = url
    last_err: Exception | None = None
    candidates: list[str] = []
    if url:
        candidates.append(url)
    pid_hint = (product_id or "").strip()
    if not pid_hint:
        m_hint = re.search(r"product_id=(\d+)", url or "")
        if m_hint:
            pid_hint = m_hint.group(1)
    if pid_hint:
        route = _product_id_url(pid_hint)
        if route not in candidates:
            candidates.append(route)
    for candidate in candidates:
        try:
            html, final = fetch(candidate)
            if isinstance(html, bytes):
                raise RuntimeError("unexpected binary")
            # Reject soft-404 / empty shells
            if not re.search(r'name="product_id"|og:title|product-price|data-price', html, re.I):
                raise RuntimeError("not a product page")
            break
        except Exception as e:  # noqa: BLE001
            last_err = e
            html = ""
            continue
    if not html:
        raise RuntimeError(f"fetch failed {url}: {last_err}")

    title = ""
    m = re.search(r'property="og:title" content="([^"]+)"', html, re.I)
    if m:
        title = unescape(m.group(1)).strip()
    if not title:
        m = re.search(r"<h1[^>]*>(.*?)</h1>", html, re.I | re.S)
        if m:
            title = clean_text(m.group(1))

    cod = ""
    m = re.search(r'class="product-model"[^>]*>.*?<span>([^<]+)</span>', html, re.I | re.S)
    if m:
        cod = clean_text(m.group(1))

    pret = None
    # Prefer machine-readable price when present (already decimal dot)
    m = re.search(r'"price"\s*:\s*"?([0-9]+(?:\.[0-9]+)?)"?', html)
    if m:
        try:
            pret = float(m.group(1))
        except ValueError:
            pret = None
    if pret is None:
        m = re.search(r'data-price="([0-9]+(?:\.[0-9]+)?)"', html, re.I)
        if m:
            try:
                pret = float(m.group(1))
            except ValueError:
                pret = None
    if pret is None:
        m = re.search(r'class="product-price"[^>]*>([^<]+)', html, re.I)
        if m:
            pret = parse_price(m.group(1))
    if pret is None:
        m = re.search(r'class="price-normal"[^>]*>([^<]+)', html, re.I)
        if m:
            pret = parse_price(m.group(1))
    pret_vechi = None
    old_m = re.search(r'class="price-old"[^>]*>([^<]+)', html, re.I)
    new_m = re.search(r'class="price-new"[^>]*>([^<]+)', html, re.I)
    if new_m:
        new_pret = parse_price(new_m.group(1))
        if new_pret is not None:
            pret = new_pret
    if old_m:
        pret_vechi = parse_price(old_m.group(1))
    if pret_vechi is not None and pret is not None and pret_vechi <= pret:
        pret_vechi = None

    stoc = "in_stoc"
    if re.search(r"product-stock[^>]*(out-of-stock|unavailable)", html, re.I) or re.search(
        r">\s*(Nu este disponibil|Stoc epuizat|Out of stock)\s*<", html, re.I
    ):
        stoc = "lipsa"
    elif re.search(r"product-stock[^>]*in-stock|>\s*In stoc\s*<", html, re.I):
        stoc = "in_stoc"

    pid = pid_hint
    m = re.search(r'name="product_id"\s+value="(\d+)"', html, re.I) or re.search(
        r"product_id=(\d+)", html
    )
    if m:
        pid = m.group(1)

    desc = ""
    m = re.search(
        r'class="product_extra-\d+\s+tab-pane\s+active"[^>]*>(.*?)(?:<div class="product_extra-|<div class="tabs-|$)',
        html,
        re.I | re.S,
    )
    if m:
        desc = clean_text(m.group(1))
    if len(desc) < 40:
        m = re.search(r'property="og:description" content="([^"]+)"', html, re.I)
        if m:
            desc = unescape(m.group(1)).strip()

    imgs: list[str] = []
    og_imgs = re.findall(
        r'property="og:image" content="(https://www\.rac74\.ro/image/[^"]+)"', html, re.I
    )
    zoom = re.findall(r'data-zoom-image="(https://www\.rac74\.ro/image/[^"]+)"', html, re.I)
    large = re.findall(r'data-largeimg="(https://www\.rac74\.ro/image/[^"]+)"', html, re.I)
    all_imgs = re.findall(
        r'(https://www\.rac74\.ro/image/(?:cache/)?catalog/[^"\s>]+\.(?:jpg|jpeg|png|webp))',
        html,
        re.I,
    )
    ordered: list[str] = []
    for u in og_imgs + zoom + large + all_imgs:
        if u not in ordered:
            ordered.append(u)

    def _img_stem(u: str) -> str:
        name = urllib.parse.unquote(u.split("/")[-1])
        name = re.sub(r"-\d+x\d+w?\.", ".", name, flags=re.I)
        return re.sub(r"\.(jpg|jpeg|png|webp)$", "", name, flags=re.I).strip().lower()

    def _img_dir(u: str) -> str:
        path = urllib.parse.unquote(urllib.parse.urlparse(u).path)
        m = re.search(r"/image/(?:cache/)?catalog/(.+)/[^/]+$", path, re.I)
        return (m.group(1).rstrip("/") if m else "").lower()

    # Keep only images from the same product family as og:image (folder or filename stem).
    # Broad year folders like A2026 alone are too wide — require stem match then.
    seed = (og_imgs or zoom or large or [None])[0]
    if seed:
        seed_stem = _img_stem(seed)
        seed_dir = _img_dir(seed)
        same: list[str] = []
        for u in ordered:
            if seed_stem and seed_stem in _img_stem(u):
                same.append(u)
                continue
            udir = _img_dir(u)
            # subdirectory product folders (not just A2025/A2026)
            if seed_dir and "/" in seed_dir and udir == seed_dir:
                same.append(u)
        if same:
            ordered = same
        else:
            ordered = [seed]
    imgs = prefer_images(ordered)

    # Canonical SEO URL when available (avoids storing index.php?route=…)
    canon = ""
    m = re.search(r'rel="canonical" href="([^"]+)"', html, re.I)
    if m:
        canon = m.group(1).split("?")[0].rstrip("/")
    if not canon:
        m = re.search(r'property="og:url" content="([^"]+)"', html, re.I)
        if m:
            canon = m.group(1).split("?")[0].rstrip("/")
    if canon and "route=product" not in canon:
        final_url = canon
    else:
        final_url = final.split("?")[0].rstrip("/")
        if "index.php" in final_url and pid:
            # keep a stable absolute route URL rather than empty path
            final_url = _product_id_url(pid)

    path = urllib.parse.urlparse(final_url if "route=" not in (final_url or "") else final).path.strip("/")
    parts = [p for p in path.split("/") if p and p != "index.php"]
    cat_slug = (cat_hint or "").strip()
    cat_name = ""
    if not cat_slug and len(parts) >= 3 and parts[0] == "electrocasnice":
        cat_slug = parts[1]
    if not cat_slug:
        inferred = infer_cat_from_name(title)
        if inferred:
            cat_slug = inferred
    if not cat_slug:
        cat_slug = "electrocasnice"
    # Never use a product slug as category
    if cat_slug not in KNOWN_CAT_MAP and (
        len(cat_slug) > 40
        or re.search(r"\d{3,}", cat_slug)
        or cat_slug == slugify(title)[:48]
        or (parts and cat_slug == parts[-1])
    ):
        inferred = infer_cat_from_name(title)
        cat_slug = inferred or "electrocasnice"
    if not cat_name:
        cat_name = cat_slug.replace("-", " ").strip().title()
        if cat_slug == "electrocasnice":
            cat_name = "Electrocasnice"

    return {
        "rac74Url": final_url,
        "rac74Id": pid,
        "rac74Cod": cod,
        "nume": title,
        "pret": pret,
        "pretVechi": pret_vechi,
        "desc": clip_desc(desc),
        "dotari": "",
        "stoc": stoc,
        "imgsRemote": imgs,
        "catSlug": cat_slug,
        "catName": cat_name,
    }


def ensure_category(site: dict[str, Any], slug: str, name: str) -> str:
    mapped = KNOWN_CAT_MAP.get(slug)
    cats = site.setdefault("cats", [])
    if mapped and any(c.get("id") == mapped for c in cats):
        for c in cats:
            if c.get("id") == mapped:
                c["hub"] = "electro"
                c.setdefault("ico", "electro")
        return mapped
    # existing by id slug
    sid = slugify(slug)[:40]
    for c in cats:
        if c.get("id") == sid or c.get("id") == mapped:
            c["hub"] = "electro"
            c.setdefault("ico", "electro")
            return c["id"]
    # create
    new_id = mapped or sid
    if any(c.get("id") == new_id for c in cats):
        return new_id
    cats.append(
        {
            "id": new_id,
            "nume": name or slug.replace("-", " ").title(),
            "ico": "electro",
            "hub": "electro",
        }
    )
    return new_id


def _upgrade_image_url(url: str) -> list[str]:
    """Try larger RAC74 cache variants before the original URL."""
    variants = [url]
    # …-250x250.jpg → …-2200x2200.jpg / …-1100x1100.jpg
    bigger = re.sub(r"-\d+x\d+w?\.(jpg|jpeg|png|webp)$", r"-2200x2200.\1", url, flags=re.I)
    mid = re.sub(r"-\d+x\d+w?\.(jpg|jpeg|png|webp)$", r"-1100x1100.\1", url, flags=re.I)
    for v in (bigger, mid):
        if v != url and v not in variants:
            variants.insert(0, v)
    # non-cache catalog original
    nocache = url.replace("/image/cache/catalog/", "/image/catalog/")
    nocache = re.sub(r"-\d+x\d+w?\.(jpg|jpeg|png|webp)$", r".\1", nocache, flags=re.I)
    if nocache != url and nocache not in variants:
        variants.insert(0, nocache)
    return variants


def download_images(remote_urls: list[str], stem: str) -> list[str]:
    MEDIA.mkdir(parents=True, exist_ok=True)
    out: list[str] = []
    for i, url in enumerate(remote_urls[:3]):
        data = b""
        for candidate in _upgrade_image_url(url):
            try:
                data = fetch_bytes(candidate)
            except Exception:
                data = b""
                continue
            if len(data) >= 800:  # skip tiny placeholders
                break
            data = b""
        if len(data) < 800:
            continue
        ext = "jpg"
        path_ext = Path(urllib.parse.urlparse(url).path).suffix.lower().lstrip(".")
        if path_ext in ("jpg", "jpeg", "png", "webp"):
            ext = "jpg" if path_ext == "jpeg" else path_ext
        # magic
        if data[:3] == b"\xff\xd8\xff":
            ext = "jpg"
        elif data[:8] == b"\x89PNG\r\n\x1a\n":
            ext = "png"
        elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            ext = "webp"
        h = hashlib.sha1(data).hexdigest()[:10]
        name = f"media/rac74-{stem}-{i}-{h}.{ext}"
        (ROOT / name).write_bytes(data)
        out.append(name)
        time.sleep(0.12)
    return out


def backup_content(site: dict[str, Any]) -> None:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    if CONTENT.exists():
        # rotate: current prev becomes older marker once
        if PREV_CONTENT.exists():
            older = BACKUP_DIR / "content.prev2.json"
            older.write_bytes(PREV_CONTENT.read_bytes())
        PREV_CONTENT.write_text(json.dumps(site, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def find_by_rac74(products: list[dict[str, Any]], remote: dict[str, Any]) -> dict[str, Any] | None:
    """Match existing row: product_id first, then URL, then SKU only if ids don't conflict."""
    url = (remote.get("rac74Url") or "").rstrip("/")
    cod = (remote.get("rac74Cod") or "").strip().lower()
    rid = (remote.get("rac74Id") or "").strip()
    by_url: dict[str, Any] | None = None
    by_cod: dict[str, Any] | None = None
    for p in products:
        if rid and str(p.get("rac74Id") or "") == rid:
            return p
        if url and (p.get("rac74Url") or "").rstrip("/") == url:
            by_url = p
        if cod and (p.get("rac74Cod") or "").strip().lower() == cod:
            existing_rid = str(p.get("rac74Id") or "").strip()
            # Same SKU text can appear on different RAC74 products — don't collide when ids differ
            if not rid or not existing_rid or existing_rid == rid:
                by_cod = p
    return by_url or by_cod


def make_id(remote: dict[str, Any]) -> str:
    base = remote.get("rac74Id") or hashlib.sha1(remote["rac74Url"].encode()).hexdigest()[:10]
    return f"r74{base}"


def detect_duplicates(products: list[dict[str, Any]]) -> list[dict[str, Any]]:
    notes = []
    by_cod: dict[str, list[str]] = {}
    by_sig: dict[str, list[str]] = {}
    for p in products:
        if p.get("activ") is False:
            continue
        cod = (p.get("rac74Cod") or "").strip().lower()
        if cod:
            by_cod.setdefault(cod, []).append(p.get("id") or "")
        sig = hashlib.sha1(
            (
                (p.get("nume") or "").strip().lower()
                + "|"
                + (p.get("desc") or "").strip()[:400]
                + "|"
                + (p.get("img") or "")
            ).encode("utf-8")
        ).hexdigest()[:12]
        by_sig.setdefault(sig, []).append(p.get("id") or "")
    for cod, ids in by_cod.items():
        if len(set(ids)) > 1:
            notes.append({"type": "cod", "key": cod, "ids": sorted(set(ids))})
    for sig, ids in by_sig.items():
        if len(set(ids)) > 1:
            notes.append({"type": "continut", "key": sig, "ids": sorted(set(ids))})
    return notes


def verify_products(products: list[dict[str, Any]], cat_ids: set[str]) -> list[dict[str, Any]]:
    issues = []
    for p in products:
        if p.get("source") != "rac74":
            continue
        pid = p.get("id")
        if not (p.get("nume") or "").strip():
            issues.append({"id": pid, "err": "lipsă denumire"})
        if p.get("cat") not in cat_ids:
            issues.append({"id": pid, "err": "categorie invalidă"})
        imgs = [x for x in (p.get("imgs") or []) if x] or ([p.get("img")] if p.get("img") else [])
        if not imgs:
            issues.append({"id": pid, "err": "lipsă poză"})
        else:
            for im in imgs[:3]:
                if isinstance(im, str) and im.startswith("media/"):
                    if not (ROOT / im.split("?")[0]).exists():
                        issues.append({"id": pid, "err": f"fișier lipsă {im}"})
        if p.get("pret") is not None:
            try:
                pret = float(p["pret"])
            except Exception:
                issues.append({"id": pid, "err": "preț invalid"})
                pret = None
            if pret is not None and pret < 5:
                cat = (p.get("cat") or "")
                name = (p.get("nume") or "").lower()
                accessory = cat in {
                    "becuri-led",
                    "accesorii-telefoane",
                    "prelungitoare",
                    "microfoane",
                } or any(x in name for x in ("cablu", "bec ", "lampa led tip"))
                if not accessory:
                    issues.append(
                        {
                            "id": pid,
                            "err": f"preț suspect de mic ({pret} lei) — verifică vs RAC74",
                            "pret": pret,
                        }
                    )
    return issues


def price_is_suspicious_local(p: dict[str, Any]) -> bool:
    """Local price that must be re-checked against RAC74 (too low / invalid)."""
    try:
        pret = float(p.get("pret")) if p.get("pret") is not None else None
    except (TypeError, ValueError):
        return True
    if pret is None or pret <= 0:
        return True
    cat = p.get("cat") or ""
    name = (p.get("nume") or "").lower()
    accessory = cat in {
        "becuri-led",
        "accesorii-telefoane",
        "prelungitoare",
        "microfoane",
    } or any(x in name for x in ("cablu", "bec ", "lampa led tip", "mini mixer", "mini ventilator"))
    if accessory:
        return pret < 1
    major = cat in {
        "frigidere",
        "combine-frigorifice",
        "lazi-frigorifice",
        "spalatoare",
        "aragazuri",
        "cuptoare",
        "clima",
        "tv",
    } or any(
        x in name
        for x in (
            "combina frigorifica",
            "frigider",
            "masina de spalat",
            "uscator",
            "aragaz",
            "aer conditionat",
            "side by side",
        )
    )
    if major and pret < 100:
        return True
    if pret < 5:
        return True
    return False


def verify_fix_prices(
    site: dict[str, Any],
    report: dict[str, Any],
    dry_run: bool = False,
    only_suspicious: bool = False,
) -> None:
    """Re-check imported product prices against live RAC74 and auto-fix mismatches."""
    products = site.get("products") or []
    fixes: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    ok_count = 0
    checked = 0
    for i, p in enumerate(products, 1):
        if p.get("source") != "rac74":
            continue
        if only_suspicious and not price_is_suspicious_local(p):
            continue
        url = (p.get("rac74Url") or "").strip()
        if not url:
            errors.append({"id": p.get("id"), "err": "lipsă rac74Url"})
            continue
        checked += 1
        try:
            remote = scrape_product(url)
        except Exception as e:  # noqa: BLE001
            errors.append({"id": p.get("id"), "url": url, "err": str(e)})
            time.sleep(0.2)
            continue
        rp = remote.get("pret")
        lp = p.get("pret")
        try:
            lp_f = float(lp) if lp is not None else None
        except (TypeError, ValueError):
            lp_f = None
        try:
            rp_f = float(rp) if rp is not None else None
        except (TypeError, ValueError):
            rp_f = None
        if rp_f is None or rp_f <= 0:
            errors.append({"id": p.get("id"), "url": url, "err": "RAC74 fără preț valid", "local": lp_f})
            time.sleep(0.2)
            continue
        needs = lp_f is None or abs(lp_f - rp_f) >= 0.5 or price_looks_broken(lp_f, rp_f)
        if needs:
            entry = {
                "id": p.get("id"),
                "nume": p.get("nume"),
                "old": lp_f,
                "new": rp_f,
                "url": url,
                "brokenParse": price_looks_broken(lp_f, rp_f),
            }
            if not dry_run:
                p["pret"] = rp_f
                # Keep other Sebi edits; only price is aligned to RAC74 for safety
                p["rac74LastApplied"] = content_hash_product(p)
                p.pop("rac74Conflict", None)
                pending = p.get("rac74Pending")
                if isinstance(pending, dict) and "pret" in pending:
                    pending["pret"] = rp_f
            fixes.append(entry)
            print(f"  price fix [{checked}] {p.get('id')}: {lp_f} → {rp_f} | {(p.get('nume') or '')[:48]}")
        else:
            ok_count += 1
        time.sleep(0.2)
    report["priceFixes"] = fixes
    report["priceCheckOk"] = ok_count
    report["priceChecked"] = checked
    report["priceErrors"] = errors
    for f in fixes:
        report.setdefault("notifications", []).append(
            {
                "level": "warn" if f.get("brokenParse") else "info",
                "kind": "price_fix",
                "text": f"Preț corectat vs RAC74: {f.get('nume')} ({f.get('old')} → {f.get('new')} lei)",
                "productId": f.get("id"),
            }
        )
    for e in errors:
        report.setdefault("notifications", []).append(
            {
                "level": "error",
                "kind": "price_check",
                "text": f"Verificare preț eșuată: {e.get('id')} — {e.get('err')}",
                "productId": e.get("id"),
            }
        )


def apply_decisions(site: dict[str, Any], queue: dict[str, Any], report: dict[str, Any]) -> None:
    products = site.setdefault("products", [])
    by_id = {p.get("id"): p for p in products}
    for d in queue.get("decisions") or []:
        pid = d.get("productId")
        choice = d.get("choice")
        p = by_id.get(pid)
        if not p:
            continue
        if choice == "keep_local":
            # accept local as new baseline
            p["rac74LastApplied"] = content_hash_product(p)
            p.pop("rac74Conflict", None)
            report.setdefault("resolvedConflicts", []).append({"id": pid, "choice": choice})
        elif choice == "take_rac74":
            pending = p.get("rac74Pending")
            if isinstance(pending, dict):
                for k in ("nume", "pret", "desc", "dotari", "stoc", "imgs", "img", "cat"):
                    if k in pending:
                        p[k] = pending[k]
                p["rac74LastApplied"] = pending.get("rac74LastApplied") or content_hash_product(p)
                p["rac74Cod"] = pending.get("rac74Cod", p.get("rac74Cod"))
                p["rac74Url"] = pending.get("rac74Url", p.get("rac74Url"))
                p["rac74Id"] = pending.get("rac74Id", p.get("rac74Id"))
            p.pop("rac74Pending", None)
            p.pop("rac74Conflict", None)
            report.setdefault("resolvedConflicts", []).append({"id": pid, "choice": choice})
        elif choice == "hide":
            p["activ"] = False
            p["rac74Missing"] = False
            p["stoc"] = p.get("stoc") or "indisponibil"
            report.setdefault("resolvedMissing", []).append({"id": pid, "choice": choice})
        elif choice == "delete":
            site["products"] = [x for x in products if x.get("id") != pid]
            products = site["products"]
            by_id = {x.get("id"): x for x in products}
            report.setdefault("resolvedMissing", []).append({"id": pid, "choice": choice})
        elif choice == "keep_visible":
            p["rac74Missing"] = False
            # leave stoc/activ as Sebi wants; clear missing flag only
            report.setdefault("resolvedMissing", []).append({"id": pid, "choice": choice})


def merge_sector(
    site: dict[str, Any],
    sector: dict[str, Any],
    remotes: list[dict[str, Any]],
    report: dict[str, Any],
    dry_run: bool,
) -> None:
    products = site.setdefault("products", [])
    sector_key = sector.get("key") or "sector"
    remote_urls = {(r.get("rac74Url") or "").rstrip("/") for r in remotes if r.get("rac74Url")}
    remote_ids = {str(r.get("rac74Id") or "") for r in remotes if r.get("rac74Id")}
    created = updated = conflicts = skipped = 0

    for remote in remotes:
        if not remote.get("nume"):
            skipped += 1
            continue
        cat_id = ensure_category(site, remote["catSlug"], remote["catName"])
        existing = find_by_rac74(products, remote)
        incoming_preview = {
            "nume": remote["nume"],
            "pret": remote["pret"],
            "desc": remote["desc"],
            "rac74Cod": remote.get("rac74Cod"),
            "rac74Url": remote["rac74Url"],
        }
        incoming_hash = field_hash(incoming_preview)

        if existing:
            last = existing.get("rac74LastApplied") or ""
            current = content_hash_product(existing)
            seb_edited = bool(last) and current != last
            rac_changed = (not last) or incoming_hash != last

            def _norm(s: Any) -> str:
                return re.sub(r"\s+", " ", str(s or "").strip().lower())

            # Conflict doar dacă Sebi a schimbat numele sau descrierea față de RAC74.
            # Drift pe hash (poze, truncate desc, preț auto) → update automat, fără banner.
            meaningful = _norm(existing.get("nume")) != _norm(remote.get("nume")) or _norm(
                (existing.get("desc") or "")[:800]
            ) != _norm((remote.get("desc") or "")[:800])

            if seb_edited and rac_changed and meaningful:
                # conflict: notify, don't overwrite
                pending_imgs = existing.get("imgs") or []
                if not dry_run:
                    stem = existing.get("id") or make_id(remote)
                    pending_imgs = download_images(remote.get("imgsRemote") or [], stem) or pending_imgs
                pending = {
                    "nume": remote["nume"],
                    "pret": remote["pret"],
                    "desc": remote["desc"],
                    "dotari": "",
                    "stoc": "indisponibil" if remote.get("stoc") == "lipsa" else remote.get("stoc") or "in_stoc",
                    "imgs": pending_imgs,
                    "img": (pending_imgs[0] if pending_imgs else existing.get("img") or ""),
                    "cat": cat_id,
                    "rac74Cod": remote.get("rac74Cod"),
                    "rac74Url": remote["rac74Url"],
                    "rac74Id": remote.get("rac74Id"),
                    "rac74LastApplied": incoming_hash,
                }
                if remote.get("stoc") == "lipsa":
                    pending["stoc"] = "indisponibil"
                existing["rac74Conflict"] = True
                existing["rac74Pending"] = pending
                existing["source"] = "rac74"
                existing["rac74Sector"] = sector_key
                # Prețul de pe RAC74 e sursa de adevăr la comandă — îl aliniem mereu
                if remote.get("pret") is not None:
                    existing["pret"] = remote["pret"]
                existing["pretVechi"] = remote.get("pretVechi")
                conflicts += 1
                report.setdefault("conflicts", []).append(
                    {
                        "id": existing.get("id"),
                        "nume": existing.get("nume"),
                        "message": "Schimbat pe rac74, dar ai editat pe URDA. Păstrezi editarea sau iei versiunea rac74?",
                        "rac74Url": remote["rac74Url"],
                    }
                )
                continue

            if not rac_changed and not seb_edited:
                skipped += 1
                existing["rac74Missing"] = False
                existing["pretVechi"] = remote.get("pretVechi")
                if remote.get("pret") is not None:
                    existing["pret"] = remote["pret"]
                continue

            if seb_edited and not rac_changed:
                skipped += 1
                existing["rac74Missing"] = False
                existing["pretVechi"] = remote.get("pretVechi")
                if remote.get("pret") is not None:
                    existing["pret"] = remote["pret"]
                continue

            # auto update from rac74
            if not dry_run:
                stem = existing.get("id") or make_id(remote)
                imgs = download_images(remote.get("imgsRemote") or [], stem)
            else:
                imgs = existing.get("imgs") or []
            if imgs:
                existing["imgs"] = imgs
                existing["img"] = imgs[0]
            existing["nume"] = remote["nume"]
            existing["pret"] = remote["pret"]
            existing["pretVechi"] = remote.get("pretVechi")
            existing["desc"] = remote["desc"]
            existing["cat"] = cat_id
            existing["rac74Cod"] = remote.get("rac74Cod")
            existing["rac74Url"] = remote["rac74Url"]
            existing["rac74Id"] = remote.get("rac74Id")
            existing["source"] = "rac74"
            existing["rac74Sector"] = sector_key
            existing["rac74Missing"] = False
            existing.pop("rac74Conflict", None)
            existing.pop("rac74Pending", None)
            if remote.get("stoc") == "lipsa":
                existing["stoc"] = "indisponibil"
            elif existing.get("stoc") == "indisponibil" and remote.get("stoc") == "in_stoc":
                existing["stoc"] = "in_stoc"
            existing["rac74LastApplied"] = incoming_hash
            updated += 1
        else:
            pid = make_id(remote)
            if not dry_run:
                imgs = download_images(remote.get("imgsRemote") or [], pid)
            else:
                imgs = []
            stoc = "indisponibil" if remote.get("stoc") == "lipsa" else (remote.get("stoc") or "in_stoc")
            products.append(
                {
                    "id": pid,
                    "nume": remote["nume"],
                    "cat": cat_id,
                    "pret": remote["pret"],
                    "pretVechi": remote.get("pretVechi"),
                    "spec": "",
                    "putere": None,
                    "autonomie": None,
                    "viteza": None,
                    "faraPermis": False,
                    "activ": True,
                    "exemplu": False,
                    "img": imgs[0] if imgs else "",
                    "imgs": imgs,
                    "stoc": stoc,
                    "desc": remote["desc"],
                    "dotari": "",
                    "source": "rac74",
                    "rac74Sector": sector_key,
                    "rac74Url": remote["rac74Url"],
                    "rac74Id": remote.get("rac74Id"),
                    "rac74Cod": remote.get("rac74Cod"),
                    "rac74LastApplied": incoming_hash,
                    "rac74Missing": False,
                }
            )
            created += 1

    # missing on rac74 → indisponibil momentan (match URL or product id)
    missing_list = []
    for p in products:
        if p.get("source") != "rac74" or p.get("rac74Sector") != sector_key:
            continue
        url = (p.get("rac74Url") or "").rstrip("/")
        rid = str(p.get("rac74Id") or "")
        still_there = (url and url in remote_urls) or (rid and rid in remote_ids)
        if not still_there:
            p["stoc"] = "indisponibil"
            p["rac74Missing"] = True
            missing_list.append({"id": p.get("id"), "nume": p.get("nume"), "rac74Url": url})

    report.setdefault("sectors", {})[sector_key] = {
        "url": sector.get("url"),
        "remoteCount": len(remotes),
        "created": created,
        "updated": updated,
        "conflicts": conflicts,
        "skipped": skipped,
        "missing": len(missing_list),
    }
    report.setdefault("unavailable", [])
    # replace unavailable entries for this sector
    report["unavailable"] = [
        u for u in report.get("unavailable", []) if u.get("sector") != sector_key
    ] + [{**m, "sector": sector_key} for m in missing_list]


def ensure_stoc_support(site: dict[str, Any]) -> None:
    # content-level nothing; STOC labels live in index.html
    pass


def run(
    dry_run: bool = False,
    force_cron: bool = False,
    verify_prices_only: bool = False,
) -> int:
    SYNC.mkdir(parents=True, exist_ok=True)
    queue = load_json(QUEUE, {})
    sectors = load_json(
        SECTORS,
        [
            {
                "key": "electrocasnice",
                "url": "https://www.rac74.ro/electrocasnice",
                "label": "Electrocasnice",
            }
        ],
    )
    state = load_json(STATE, {"sectors": {}})
    site = load_json(CONTENT, {"products": [], "cats": []})
    report: dict[str, Any] = {
        "ok": True,
        "startedAt": now_iso(),
        "dryRun": dry_run,
        "conflicts": [],
        "unavailable": [],
        "duplicates": [],
        "verifyIssues": [],
        "notifications": [],
        "sectors": {},
        "resolvedConflicts": [],
        "resolvedMissing": [],
        "priceFixes": [],
        "priceErrors": [],
    }

    action = (queue.get("action") or "").strip()
    if verify_prices_only:
        action = "verify_prices"
    # Cron gate: when triggered by schedule without queue action, only at 00:00 Bucharest
    if force_cron and not action:
        if bucharest_hour() != 0 and os.environ.get("RAC74_IGNORE_HOUR") != "1":
            report["ok"] = True
            report["skipped"] = "not_midnight_bucharest"
            report["finishedAt"] = now_iso()
            save_json(REPORT, report)
            print("skip: not midnight Bucharest")
            return 0
        # Midnight job: full sync then price audit against live RAC74
        action = "sync_all"

    if action in ("resolve_conflict", "resolve_missing", "apply_decisions"):
        apply_decisions(site, queue, report)
        action = queue.get("then") or "sync_none"

    if action in ("sync_sector", "sync_all", "refresh"):
        targets = []
        if action == "sync_sector" or action == "refresh":
            url = (queue.get("url") or "").strip()
            key = (queue.get("sectorKey") or "").strip()
            if url:
                # add/update sector registry
                path = urllib.parse.urlparse(url).path.strip("/").split("/")[0] or "sector"
                key = key or path
                label = queue.get("label") or key.replace("-", " ").title()
                existing = next((s for s in sectors if s.get("key") == key or s.get("url") == url), None)
                if existing:
                    existing["url"] = url
                    existing["label"] = label or existing.get("label")
                else:
                    sectors.append({"key": key, "url": url, "label": label})
                targets = [s for s in sectors if s.get("key") == key]
            elif key:
                targets = [s for s in sectors if s.get("key") == key]
            else:
                targets = [s for s in sectors if s.get("key") == "electrocasnice"] or sectors[:1]
        else:
            targets = list(sectors)

        if not dry_run:
            backup_content(site)

        for sector in targets:
            url = sector["url"]
            print("listing", url)
            entries = list_sector_entries(url)
            print(" found", len(entries), "products")
            remotes = []
            for i, entry in enumerate(entries, 1):
                u = entry.get("url") or ""
                pid = entry.get("productId") or ""
                cat_hint = entry.get("catHint") or ""
                try:
                    remotes.append(
                        scrape_product(u, product_id=pid or None, cat_hint=cat_hint or None)
                    )
                    got = remotes[-1]
                    print(
                        f"  [{i}/{len(entries)}] ok",
                        got.get("pret"),
                        "lei |",
                        (got.get("rac74Cod") or got.get("nume") or "")[:40],
                        f"| imgs={len(got.get('imgsRemote') or [])}",
                    )
                except Exception as e:  # noqa: BLE001
                    print(f"  [{i}/{len(entries)}] FAIL", u or pid, e)
                    report.setdefault("scrapeErrors", []).append(
                        {"url": u, "productId": pid, "err": str(e)}
                    )
                time.sleep(0.25)
            merge_sector(site, sector, remotes, report, dry_run=dry_run)
            state.setdefault("sectors", {})[sector["key"]] = {
                "url": url,
                "lastSyncAt": now_iso(),
                "remoteCount": len(remotes),
            }

    # Price audit vs live RAC74
    # - --verify-prices / midnight cron: every imported product
    # - after normal sync: only still-suspicious leftovers
    full_price_audit = action == "verify_prices" or (force_cron and action == "sync_all")
    if full_price_audit or action in ("sync_all", "refresh", "sync_sector", "verify_prices"):
        print(
            "verifying ALL imported prices vs live RAC74…"
            if full_price_audit
            else "re-checking suspicious prices vs live RAC74…"
        )
        if not dry_run and action == "verify_prices":
            backup_content(site)
        verify_fix_prices(
            site,
            report,
            dry_run=dry_run,
            only_suspicious=not full_price_audit,
        )
        state["lastPriceCheckAt"] = now_iso()
        state["lastPriceFixCount"] = len(report.get("priceFixes") or [])

    # Always recompute duplicate + verify notifications after changes
    report["duplicates"] = detect_duplicates(site.get("products") or [])
    cat_ids = {c.get("id") for c in site.get("cats") or []}
    report["verifyIssues"] = verify_products(site.get("products") or [], cat_ids)

    for c in report["conflicts"]:
        report["notifications"].append(
            {
                "level": "warn",
                "kind": "conflict",
                "text": f"Conflict: {c.get('nume')} — schimbat pe rac74, editat pe URDA.",
                "productId": c.get("id"),
            }
        )
    for u in report.get("unavailable") or []:
        report["notifications"].append(
            {
                "level": "info",
                "kind": "unavailable",
                "text": f"Indisponibil momentan: {u.get('nume')}",
                "productId": u.get("id"),
            }
        )
    for d in report["duplicates"]:
        report["notifications"].append(
            {
                "level": "warn",
                "kind": "duplicate",
                "text": f"Posibil duplicat ({d.get('type')}): {', '.join(d.get('ids') or [])}",
                "ids": d.get("ids"),
            }
        )
    for v in report["verifyIssues"]:
        report["notifications"].append(
            {
                "level": "error",
                "kind": "verify",
                "text": f"Verificare: {v.get('id')} — {v.get('err')}",
                "productId": v.get("id"),
            }
        )

    report["finishedAt"] = now_iso()
    report["productCount"] = len(site.get("products") or [])
    report["queueAction"] = action

    if not dry_run:
        # bump ping for cache bust
        site.setdefault("texts", {})
        if isinstance(site["texts"], dict):
            site["texts"]["_ping"] = datetime.now(timezone.utc).strftime("%y%m%d%H%M%S")
        save_json(CONTENT, site)
        # Keep a verified good snapshot for restore (local project + git)
        try:
            nprod = len(site.get("products") or [])
            if nprod >= 200:
                good = BACKUP_DIR / "content.good.json"
                BACKUP_DIR.mkdir(parents=True, exist_ok=True)
                good.write_text(json.dumps(site, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
                (BACKUP_DIR / "content.good.meta.json").write_text(
                    json.dumps(
                        {"savedAt": now_iso(), "productCount": nprod, "source": "rac74_sync"},
                        ensure_ascii=False,
                        indent=1,
                    )
                    + "\n",
                    encoding="utf-8",
                )
        except Exception as e:  # noqa: BLE001
            print("good snapshot skip", e)
        save_json(SECTORS, sectors)
        save_json(STATE, state)
        save_json(REPORT, report)
        # clear queue after processing
        save_json(
            QUEUE,
            {
                "action": "",
                "processedAt": now_iso(),
                "lastRequestId": queue.get("requestId"),
            },
        )
    else:
        save_json(REPORT, report)
        print("DRY RUN — content.json not written")

    print(
        json.dumps(
            {
                k: report.get(k)
                for k in (
                    "ok",
                    "sectors",
                    "duplicates",
                    "verifyIssues",
                    "priceFixes",
                    "priceCheckOk",
                    "priceErrors",
                )
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if report.get("ok") else 1


def main(argv: list[str]) -> int:
    dry = "--dry-run" in argv
    force_cron = "--cron" in argv
    verify_prices_only = "--verify-prices" in argv
    if "--sector-url" in argv:
        i = argv.index("--sector-url")
        url = argv[i + 1]
        save_json(
            QUEUE,
            {
                "action": "sync_sector",
                "url": url,
                "sectorKey": urllib.parse.urlparse(url).path.strip("/").split("/")[0],
                "requestId": hashlib.sha1(f"{url}{now_iso()}".encode()).hexdigest()[:12],
                "requestedAt": now_iso(),
            },
        )
    return run(dry_run=dry, force_cron=force_cron, verify_prices_only=verify_prices_only)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
