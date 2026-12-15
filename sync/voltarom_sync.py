#!/usr/bin/env python3
"""Voltarom → URDA Power vehicle sync (mirrors RAC74 electrocasnice flow).

Does NOT touch RAC74 / electrocasnice products. Uses source=voltarom and
voltarom* fields. Sectors: sync/voltarom_sectors.json
Queue: sync/voltarom_queue.json
Report/state: sync/voltarom_report.json, sync/voltarom_state.json
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
import urllib.parse
from datetime import datetime, timezone
from html import unescape
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

# Reuse battle-tested helpers from RAC74 sync (fetch, prices, images, backup)
from sync.rac74_sync import (  # noqa: E402
    BACKUP_DIR,
    CONTENT,
    MEDIA,
    ROOT,
    SYNC,
    backup_content,
    bucharest_hour,
    clean_text,
    download_images,
    fetch,
    load_json,
    now_iso,
    parse_price,
    price_looks_broken,
    save_json,
)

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


QUEUE = SYNC / "voltarom_queue.json"
SECTORS = SYNC / "voltarom_sectors.json"
STATE = SYNC / "voltarom_state.json"
REPORT = SYNC / "voltarom_report.json"

DEFAULT_SECTORS = [
    {
        "key": "scutere",
        "url": "https://www.voltarom.ro/catalog/scutere-electrice-317",
        "label": "Scutere electrice",
        "catId": "scutere",
        "hub": "vehicule",
        "ico": "scuter",
    }
]


def field_hash(obj: dict[str, Any]) -> str:
    payload = {
        "nume": (obj.get("nume") or "").strip(),
        "pret": obj.get("pret"),
        "desc": (obj.get("desc") or "").strip(),
        "cod": (obj.get("voltaromCod") or obj.get("cod") or "").strip(),
        "url": (obj.get("voltaromUrl") or "").split("?")[0].rstrip("/"),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def content_hash_product(p: dict[str, Any]) -> str:
    return field_hash(
        {
            "nume": p.get("nume"),
            "pret": p.get("pret"),
            "desc": p.get("desc"),
            "voltaromCod": p.get("voltaromCod"),
            "voltaromUrl": p.get("voltaromUrl"),
        }
    )


def ensure_vehicle_category(site: dict[str, Any], sector: dict[str, Any]) -> str:
    cats = site.setdefault("cats", [])
    cat_id = sector.get("catId") or sector.get("key") or "scutere"
    name = sector.get("label") or cat_id.replace("-", " ").title()
    hub = sector.get("hub") or "vehicule"
    ico = sector.get("ico") or "scuter"
    for c in cats:
        if c.get("id") == cat_id:
            c["hub"] = "vehicule"
            c.setdefault("ico", ico)
            if name and not c.get("nume"):
                c["nume"] = name
            return cat_id
    cats.append({"id": cat_id, "nume": name, "ico": ico, "hub": hub})
    return cat_id


def list_catalog_urls(catalog_url: str) -> list[str]:
    """Collect unique /cumpara/ product URLs from a Voltarom catalog page."""
    base = catalog_url.split("?")[0].rstrip("/")
    found: list[str] = []
    seen: set[str] = set()
    page = 1
    while page <= 30:
        url = base if page == 1 else f"{base}?page={page}"
        try:
            html, _ = fetch(url)
        except Exception:
            break
        links = re.findall(r'href="(https://www\.voltarom\.ro/cumpara/[^"?#]+)', html)
        links += [
            "https://www.voltarom.ro" + m
            for m in re.findall(r'href="(/cumpara/[^"?#]+)', html)
        ]
        new = 0
        for L in links:
            L = L.split("?")[0].rstrip("/")
            if L not in seen:
                seen.add(L)
                found.append(L)
                new += 1
        pages = [int(x) for x in re.findall(r"[?&]page=(\d+)", html)]
        max_page = max(pages) if pages else page
        if new == 0 and page >= max_page:
            break
        if page >= max_page:
            # some catalogs load all on page 1
            if page == 1 and not pages:
                break
            break
        page += 1
        time.sleep(0.6)
    limit = int(os.environ.get("VOLTAROM_LIMIT") or "0")
    if limit > 0:
        found = found[:limit]
    return found


def _parse_ld_products(html: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in re.finditer(
        r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>',
        html,
        re.I | re.S,
    ):
        try:
            data = json.loads(m.group(1))
        except Exception:
            continue
        items = data if isinstance(data, list) else [data]
        for it in items:
            if isinstance(it, dict) and it.get("@type") == "Product":
                out.append(it)
    return out


def prefer_voltarom_images(urls: list[str]) -> list[str]:
    scored: list[tuple[int, str]] = []
    for u in urls:
        lu = u.lower()
        if "favicon" in lu or "logo" in lu:
            continue
        score = 20
        if "/p/l/" in lu:
            score = 100
        elif "/p/m/" in lu:
            score = 70
        elif "/p/s/" in lu:
            score = 30
        scored.append((score, u))
    groups: dict[str, tuple[int, str]] = {}
    for score, u in scored:
        name = urllib.parse.unquote(u.split("/")[-1])
        stem = re.sub(r"~\d+\.", ".", name, flags=re.I)
        stem = re.sub(r"\.(jpg|jpeg|png|webp)$", "", stem, flags=re.I)
        prev = groups.get(stem)
        if not prev or score > prev[0]:
            groups[stem] = (score, u)
    ordered = sorted(groups.values(), key=lambda x: -x[0])
    return [u for _, u in ordered[:3]]


def scrape_product(url: str, cat_id: str | None = None) -> dict[str, Any]:
    html, final = fetch(url)
    products = _parse_ld_products(html)
    ld = products[0] if products else {}

    title = unescape(str(ld.get("name") or "")).strip()
    if not title:
        m = re.search(r'property="og:title" content="([^"]+)"', html, re.I)
        if m:
            title = unescape(m.group(1)).strip()

    cod = str(ld.get("sku") or "").strip()
    if not cod:
        m = re.search(
            r'info-label">\s*Cod produs\s*</span>\s*<span class="info-value">([^<]+)',
            html,
            re.I,
        )
        if m:
            cod = clean_text(m.group(1))

    pret = None
    offers = ld.get("offers") if isinstance(ld.get("offers"), dict) else {}
    if offers.get("price") is not None:
        try:
            pret = float(offers["price"])
        except (TypeError, ValueError):
            pret = None
    if pret is None:
        m = re.search(r'"price"\s*:\s*([0-9]+(?:\.[0-9]+)?)', html)
        if m:
            try:
                pret = float(m.group(1))
            except ValueError:
                pret = None
    if pret is None:
        m = re.search(r"(\d{1,3}(?:\.\d{3})+,\d{2}|\d+,\d{2})\s*RON", html)
        if m:
            pret = parse_price(m.group(1))

    stoc = "in_stoc"
    avail = str((offers or {}).get("availability") or "")
    if "OutOfStock" in avail or "SoldOut" in avail:
        stoc = "lipsa"
    elif re.search(r"stoc\s*epuizat|indisponibil", html, re.I):
        stoc = "lipsa"

    # product numeric id from URL suffix …-3300
    pid = ""
    m = re.search(r"-(\d{3,6})$", urllib.parse.urlparse(final).path.rstrip("/"))
    if m:
        pid = m.group(1)

    desc = ""
    m = re.search(
        r'id="description"[^>]*>(.*?)</div>\s*(?:</div>|<div class=")',
        html,
        re.I | re.S,
    )
    if m:
        desc = clean_text(m.group(1))
    if len(desc) < 40:
        desc = unescape(str(ld.get("description") or "")).strip()
    if len(desc) < 40:
        m = re.search(r'property="og:description" content="([^"]+)"', html, re.I)
        if m:
            desc = unescape(m.group(1)).strip()

    imgs: list[str] = []
    if ld.get("image"):
        im = ld["image"]
        if isinstance(im, list):
            imgs.extend(str(x) for x in im)
        else:
            imgs.append(str(im))
    imgs += re.findall(
        r'(https://c\.cdnmp\.net/\d+/p/[lms]/\d+/[^"\s>]+\.(?:jpg|jpeg|png|webp))',
        html,
        re.I,
    )
    # upgrade /p/m/ → /p/l/ when possible
    upgraded = []
    for u in imgs:
        upgraded.append(u.replace("/p/m/", "/p/l/").replace("/p/s/", "/p/l/"))
    imgs = prefer_voltarom_images(list(dict.fromkeys(upgraded + imgs)))

    final_url = (ld.get("url") or final).split("?")[0].rstrip("/")

    return {
        "voltaromUrl": final_url,
        "voltaromId": pid,
        "voltaromCod": cod,
        "nume": title,
        "pret": pret,
        "desc": clip_desc(desc),
        "dotari": "",
        "stoc": stoc,
        "imgsRemote": imgs,
        "catId": cat_id or "scutere",
    }


def find_by_voltarom(products: list[dict[str, Any]], remote: dict[str, Any]) -> dict[str, Any] | None:
    url = (remote.get("voltaromUrl") or "").rstrip("/")
    cod = (remote.get("voltaromCod") or "").strip().lower()
    rid = (remote.get("voltaromId") or "").strip()
    by_url = by_cod = None
    for p in products:
        if p.get("source") == "rac74":
            continue
        if rid and str(p.get("voltaromId") or "") == rid:
            return p
        if url and (p.get("voltaromUrl") or "").rstrip("/") == url:
            by_url = p
        if cod and (p.get("voltaromCod") or "").strip().lower() == cod:
            existing_rid = str(p.get("voltaromId") or "").strip()
            if not rid or not existing_rid or existing_rid == rid:
                by_cod = p
    return by_url or by_cod


def make_id(remote: dict[str, Any]) -> str:
    base = remote.get("voltaromId") or hashlib.sha1(
        (remote.get("voltaromUrl") or "").encode()
    ).hexdigest()[:10]
    return f"vt{base}"


def merge_sector(
    site: dict[str, Any],
    sector: dict[str, Any],
    remotes: list[dict[str, Any]],
    report: dict[str, Any],
    dry_run: bool,
) -> None:
    products = site.setdefault("products", [])
    sector_key = sector.get("key") or "sector"
    remote_urls = {(r.get("voltaromUrl") or "").rstrip("/") for r in remotes if r.get("voltaromUrl")}
    remote_ids = {str(r.get("voltaromId") or "") for r in remotes if r.get("voltaromId")}
    created = updated = conflicts = skipped = 0
    cat_id = ensure_vehicle_category(site, sector)

    for remote in remotes:
        if not remote.get("nume"):
            skipped += 1
            continue
        existing = find_by_voltarom(products, remote)
        incoming_preview = {
            "nume": remote["nume"],
            "pret": remote["pret"],
            "desc": remote["desc"],
            "voltaromCod": remote.get("voltaromCod"),
            "voltaromUrl": remote["voltaromUrl"],
        }
        incoming_hash = field_hash(incoming_preview)

        if existing:
            # never overwrite a RAC74 product if somehow matched
            if existing.get("source") == "rac74":
                skipped += 1
                continue
            last = existing.get("voltaromLastApplied") or ""
            current = content_hash_product(existing)
            seb_edited = bool(last) and current != last
            rac_changed = (not last) or incoming_hash != last

            def _norm(s: Any) -> str:
                return re.sub(r"\s+", " ", str(s or "").strip().lower())

            meaningful = _norm(existing.get("nume")) != _norm(remote.get("nume")) or _norm(
                (existing.get("desc") or "")[:800]
            ) != _norm((remote.get("desc") or "")[:800])
            if seb_edited and rac_changed and meaningful:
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
                    "voltaromCod": remote.get("voltaromCod"),
                    "voltaromUrl": remote["voltaromUrl"],
                    "voltaromId": remote.get("voltaromId"),
                    "voltaromLastApplied": incoming_hash,
                }
                existing["voltaromConflict"] = True
                existing["voltaromPending"] = pending
                existing["source"] = "voltarom"
                existing["voltaromSector"] = sector_key
                if remote.get("pret") is not None:
                    existing["pret"] = remote["pret"]
                conflicts += 1
                report.setdefault("conflicts", []).append(
                    {
                        "id": existing.get("id"),
                        "nume": existing.get("nume"),
                        "message": "Schimbat pe Voltarom, dar ai editat pe URDA. Păstrezi editarea sau iei versiunea Voltarom?",
                        "voltaromUrl": remote["voltaromUrl"],
                    }
                )
                continue

            if not rac_changed and not seb_edited:
                skipped += 1
                existing["voltaromMissing"] = False
                continue
            if seb_edited and not rac_changed:
                skipped += 1
                existing["voltaromMissing"] = False
                continue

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
            existing["desc"] = remote["desc"]
            existing["cat"] = cat_id
            existing["voltaromCod"] = remote.get("voltaromCod")
            existing["voltaromUrl"] = remote["voltaromUrl"]
            existing["voltaromId"] = remote.get("voltaromId")
            existing["source"] = "voltarom"
            existing["voltaromSector"] = sector_key
            existing["voltaromMissing"] = False
            existing.pop("voltaromConflict", None)
            existing.pop("voltaromPending", None)
            if remote.get("stoc") == "lipsa":
                existing["stoc"] = "indisponibil"
            elif existing.get("stoc") == "indisponibil" and remote.get("stoc") == "in_stoc":
                existing["stoc"] = "in_stoc"
            # vehicle hints from name
            name_l = (remote.get("nume") or "").lower()
            if "fara permis" in name_l or "fără permis" in name_l:
                existing["faraPermis"] = True
            existing["voltaromLastApplied"] = incoming_hash
            updated += 1
        else:
            pid = make_id(remote)
            if not dry_run:
                imgs = download_images(remote.get("imgsRemote") or [], pid)
            else:
                imgs = []
            stoc = "indisponibil" if remote.get("stoc") == "lipsa" else (remote.get("stoc") or "in_stoc")
            name_l = (remote.get("nume") or "").lower()
            products.append(
                {
                    "id": pid,
                    "nume": remote["nume"],
                    "cat": cat_id,
                    "pret": remote["pret"],
                    "pretVechi": None,
                    "spec": "",
                    "putere": None,
                    "autonomie": None,
                    "viteza": None,
                    "faraPermis": ("fara permis" in name_l or "fără permis" in name_l),
                    "activ": True,
                    "exemplu": False,
                    "img": imgs[0] if imgs else "",
                    "imgs": imgs,
                    "stoc": stoc,
                    "desc": remote["desc"],
                    "dotari": "",
                    "source": "voltarom",
                    "voltaromSector": sector_key,
                    "voltaromUrl": remote["voltaromUrl"],
                    "voltaromId": remote.get("voltaromId"),
                    "voltaromCod": remote.get("voltaromCod"),
                    "voltaromLastApplied": incoming_hash,
                    "voltaromMissing": False,
                }
            )
            created += 1

    missing_list = []
    for p in products:
        if p.get("source") != "voltarom" or p.get("voltaromSector") != sector_key:
            continue
        url = (p.get("voltaromUrl") or "").rstrip("/")
        rid = str(p.get("voltaromId") or "")
        still = (url and url in remote_urls) or (rid and rid in remote_ids)
        if not still:
            p["stoc"] = "indisponibil"
            p["voltaromMissing"] = True
            missing_list.append({"id": p.get("id"), "nume": p.get("nume"), "voltaromUrl": url})

    report.setdefault("sectors", {})[sector_key] = {
        "url": sector.get("url"),
        "remoteCount": len(remotes),
        "created": created,
        "updated": updated,
        "conflicts": conflicts,
        "skipped": skipped,
        "missing": len(missing_list),
    }
    report["unavailable"] = [
        u for u in report.get("unavailable", []) if u.get("sector") != sector_key
    ] + [{**m, "sector": sector_key} for m in missing_list]


def verify_fix_prices(site: dict[str, Any], report: dict[str, Any], dry_run: bool = False) -> None:
    products = site.get("products") or []
    fixes: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    ok_count = 0
    checked = 0
    for p in products:
        if p.get("source") != "voltarom":
            continue
        url = (p.get("voltaromUrl") or "").strip()
        if not url:
            errors.append({"id": p.get("id"), "err": "lipsă voltaromUrl"})
            continue
        checked += 1
        try:
            remote = scrape_product(url, cat_id=p.get("cat"))
        except Exception as e:  # noqa: BLE001
            errors.append({"id": p.get("id"), "url": url, "err": str(e)})
            time.sleep(0.35)
            continue
        try:
            lp_f = float(p["pret"]) if p.get("pret") is not None else None
        except (TypeError, ValueError):
            lp_f = None
        try:
            rp_f = float(remote["pret"]) if remote.get("pret") is not None else None
        except (TypeError, ValueError):
            rp_f = None
        if rp_f is None or rp_f <= 0:
            errors.append({"id": p.get("id"), "url": url, "err": "Voltarom fără preț valid", "local": lp_f})
            time.sleep(0.35)
            continue
        needs = lp_f is None or abs(lp_f - rp_f) >= 0.5 or price_looks_broken(lp_f, rp_f)
        if needs:
            entry = {"id": p.get("id"), "nume": p.get("nume"), "old": lp_f, "new": rp_f, "url": url}
            if not dry_run:
                p["pret"] = rp_f
                p["voltaromLastApplied"] = content_hash_product(p)
                p.pop("voltaromConflict", None)
            fixes.append(entry)
            print(f"  price fix {p.get('id')}: {lp_f} → {rp_f}")
        else:
            ok_count += 1
        time.sleep(0.35)
    report["priceFixes"] = fixes
    report["priceCheckOk"] = ok_count
    report["priceChecked"] = checked
    report["priceErrors"] = errors


def apply_decisions(site: dict[str, Any], queue: dict[str, Any], report: dict[str, Any]) -> None:
    products = site.setdefault("products", [])
    by_id = {p.get("id"): p for p in products}
    for d in queue.get("decisions") or []:
        pid = d.get("productId")
        choice = d.get("choice")
        p = by_id.get(pid)
        if not p or p.get("source") != "voltarom":
            continue
        if choice == "keep_local":
            p["voltaromLastApplied"] = content_hash_product(p)
            p.pop("voltaromConflict", None)
            report.setdefault("resolvedConflicts", []).append({"id": pid, "choice": choice})
        elif choice == "take_voltarom" or choice == "take_rac74":
            pending = p.get("voltaromPending")
            if isinstance(pending, dict):
                for k in ("nume", "pret", "desc", "dotari", "stoc", "imgs", "img", "cat"):
                    if k in pending:
                        p[k] = pending[k]
                p["voltaromLastApplied"] = pending.get("voltaromLastApplied") or content_hash_product(p)
                p["voltaromCod"] = pending.get("voltaromCod", p.get("voltaromCod"))
                p["voltaromUrl"] = pending.get("voltaromUrl", p.get("voltaromUrl"))
                p["voltaromId"] = pending.get("voltaromId", p.get("voltaromId"))
            p.pop("voltaromPending", None)
            p.pop("voltaromConflict", None)
            report.setdefault("resolvedConflicts", []).append({"id": pid, "choice": choice})
        elif choice == "hide":
            p["activ"] = False
            p["voltaromMissing"] = False
            report.setdefault("resolvedMissing", []).append({"id": pid, "choice": choice})
        elif choice == "delete":
            site["products"] = [x for x in products if x.get("id") != pid]
            products = site["products"]
            by_id = {x.get("id"): x for x in products}
            report.setdefault("resolvedMissing", []).append({"id": pid, "choice": choice})
        elif choice == "keep_visible":
            p["voltaromMissing"] = False
            report.setdefault("resolvedMissing", []).append({"id": pid, "choice": choice})


def run(dry_run: bool = False, force_cron: bool = False, verify_prices_only: bool = False) -> int:
    SYNC.mkdir(parents=True, exist_ok=True)
    queue = load_json(QUEUE, {})
    sectors = load_json(SECTORS, DEFAULT_SECTORS)
    state = load_json(STATE, {"sectors": {}})
    site = load_json(CONTENT, {"products": [], "cats": []})
    report: dict[str, Any] = {
        "ok": True,
        "source": "voltarom",
        "startedAt": now_iso(),
        "dryRun": dry_run,
        "conflicts": [],
        "unavailable": [],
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
    if force_cron and not action:
        if bucharest_hour() != 0 and os.environ.get("VOLTAROM_IGNORE_HOUR") != "1":
            report["skipped"] = "not_midnight_bucharest"
            report["finishedAt"] = now_iso()
            save_json(REPORT, report)
            print("skip: not midnight Bucharest")
            return 0
        action = "sync_all"

    if action in ("resolve_conflict", "resolve_missing", "apply_decisions"):
        apply_decisions(site, queue, report)
        action = queue.get("then") or "sync_none"

    if action in ("sync_sector", "sync_all", "refresh"):
        if action == "sync_all":
            targets = list(sectors)
        else:
            key = (queue.get("sectorKey") or "").strip()
            url = (queue.get("url") or "").strip()
            if key:
                targets = [s for s in sectors if s.get("key") == key]
            elif url:
                targets = [s for s in sectors if s.get("url") == url] or [
                    {
                        "key": "custom",
                        "url": url,
                        "label": "Voltarom",
                        "catId": "scutere",
                        "hub": "vehicule",
                        "ico": "scuter",
                    }
                ]
            else:
                targets = list(sectors)

        if not dry_run:
            backup_content(site)

        # Deduplicate URLs across overlapping catalogs (keep first sector assignment)
        seen_urls: set[str] = set()
        for sector in targets:
            url = sector["url"]
            print("listing", url)
            urls = list_catalog_urls(url)
            urls = [u for u in urls if u not in seen_urls]
            for u in urls:
                seen_urls.add(u)
            print(" found", len(urls), "products")
            remotes = []
            for i, u in enumerate(urls, 1):
                try:
                    remotes.append(scrape_product(u, cat_id=sector.get("catId")))
                    got = remotes[-1]
                    print(
                        f"  [{i}/{len(urls)}] ok",
                        got.get("pret"),
                        "lei |",
                        (got.get("voltaromCod") or got.get("nume") or "")[:40],
                        f"| imgs={len(got.get('imgsRemote') or [])}",
                    )
                except Exception as e:  # noqa: BLE001
                    print(f"  [{i}/{len(urls)}] FAIL", u, e)
                    report.setdefault("scrapeErrors", []).append({"url": u, "err": str(e)})
                time.sleep(0.55)
            merge_sector(site, sector, remotes, report, dry_run=dry_run)
            state.setdefault("sectors", {})[sector["key"]] = {
                "url": url,
                "lastSyncAt": now_iso(),
                "remoteCount": len(remotes),
            }

    if action == "verify_prices" or (force_cron and action == "sync_all") or action in (
        "sync_all",
        "refresh",
        "sync_sector",
    ):
        full = action == "verify_prices" or (force_cron and action == "sync_all")
        print("verifying Voltarom prices…" if full else "spot-checking Voltarom prices…")
        if full:
            verify_fix_prices(site, report, dry_run=dry_run)
            state["lastPriceCheckAt"] = now_iso()
            state["lastPriceFixCount"] = len(report.get("priceFixes") or [])

    for c in report.get("conflicts") or []:
        report["notifications"].append(
            {
                "level": "warn",
                "kind": "conflict",
                "text": f"Conflict Voltarom: {c.get('nume')}",
                "productId": c.get("id"),
            }
        )
    for u in report.get("unavailable") or []:
        report["notifications"].append(
            {
                "level": "info",
                "kind": "unavailable",
                "text": f"Indisponibil Voltarom: {u.get('nume')}",
                "productId": u.get("id"),
            }
        )

    report["finishedAt"] = now_iso()
    report["productCount"] = len(site.get("products") or [])
    report["voltaromCount"] = sum(1 for p in (site.get("products") or []) if p.get("source") == "voltarom")
    report["queueAction"] = action

    if not dry_run:
        site.setdefault("texts", {})
        if isinstance(site["texts"], dict):
            site["texts"]["_ping"] = datetime.now(timezone.utc).strftime("%y%m%d%H%M%S")
        # compact content to stay under GitHub 1MB
        CONTENT.write_text(
            json.dumps(site, ensure_ascii=False, separators=(",", ":")) + "\n",
            encoding="utf-8",
        )
        nprod = len(site.get("products") or [])
        if nprod >= 200:
            BACKUP_DIR.mkdir(parents=True, exist_ok=True)
            (BACKUP_DIR / "content.good.json").write_text(
                json.dumps(site, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
            )
        save_json(SECTORS, sectors)
        save_json(STATE, state)
        save_json(REPORT, report)
        save_json(
            QUEUE,
            {"action": "", "processedAt": now_iso(), "lastRequestId": queue.get("requestId")},
        )
    else:
        save_json(REPORT, report)
        print("DRY RUN — content.json not written")

    print(
        json.dumps(
            {
                k: report.get(k)
                for k in ("ok", "sectors", "priceFixes", "priceCheckOk", "priceErrors", "voltaromCount")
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
    if "--sector-key" in argv:
        i = argv.index("--sector-key")
        key = argv[i + 1]
        save_json(
            QUEUE,
            {
                "action": "sync_sector",
                "sectorKey": key,
                "requestId": hashlib.sha1(f"{key}{now_iso()}".encode()).hexdigest()[:12],
                "requestedAt": now_iso(),
            },
        )
    return run(dry_run=dry, force_cron=force_cron, verify_prices_only=verify_prices_only)


if __name__ == "__main__":
    # Jobul programat cheamă acest fișier. Catalogul de vehicule vine din rdbeco.ro.
    if os.environ.get("VOLTAROM_FORCE") != "1":
        import runpy
        print("Actualizare vehicule din rdbeco.ro")
        runpy.run_path(str(Path(__file__).with_name("rdbeco_sync.py")), run_name="__main__")
        raise SystemExit(0)
    raise SystemExit(main(sys.argv[1:]))
