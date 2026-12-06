#!/usr/bin/env python3
"""Static pre-publish checks for URDA Power (no browser). Exit 0 only if all pass."""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FAILS: list[str] = []
OKS: list[str] = []


def ok(msg: str) -> None:
    OKS.append(msg)
    print(f"  OK  {msg}")


def fail(msg: str) -> None:
    FAILS.append(msg)
    print(f" FAIL {msg}")


def check_content() -> None:
    path = ROOT / "content.json"
    if not path.exists():
        fail("content.json lipsește")
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        fail(f"content.json invalid JSON: {e}")
        return
    products = data.get("products") or []
    cats = data.get("cats") or []
    texts = data.get("texts") or {}
    if len(products) < 200:
        fail(f"prea puține produse în content.json: {len(products)} (min 200)")
    else:
        ok(f"content.json are {len(products)} produse")
    rac = sum(1 for p in products if p.get("source") == "rac74")
    if rac < 200:
        fail(f"prea puține produse RAC74: {rac} (așteptat ≥200 din electrocasnice)")
    else:
        ok(f"{rac} produse importate RAC74")
    ids = [p.get("id") for p in products]
    if len(ids) != len(set(ids)):
        fail("content.json are id-uri de produs duplicate")
    else:
        ok("fără id-uri duplicate")
    missing_img = [
        p.get("id")
        for p in products
        if p.get("source") == "rac74"
        and not ((p.get("imgs") or []) or p.get("img"))
    ]
    if missing_img:
        fail(f"produse RAC74 fără poză: {missing_img[:8]}")
    else:
        ok("toate produsele RAC74 au poză")
    if not cats:
        fail("lipsă categorii")
    else:
        ok(f"{len(cats)} categorii")
    if not (texts.get("anunt") or "").strip():
        fail("lipsă texts.anunt")
    else:
        ok("texts.anunt prezent")
    bad_ids = [p.get("id") for p in products if not p.get("id") or not p.get("nume")]
    if bad_ids:
        fail(f"produse fără id/nume: {len(bad_ids)}")
    else:
        ok("toate produsele au id + nume")
    # broken thousand-separator style prices on major appliances
    broken = []
    for p in products:
        if p.get("source") != "rac74":
            continue
        try:
            pret = float(p.get("pret"))
        except (TypeError, ValueError):
            continue
        name = (p.get("nume") or "").lower()
        cat = p.get("cat") or ""
        major = cat in {
            "frigidere",
            "combine-frigorifice",
            "lazi-frigorifice",
            "spalatoare",
            "aragazuri",
            "clima",
        } or any(x in name for x in ("masina de spalat", "combina frigorifica", "frigider"))
        if major and pret < 50:
            broken.append((p.get("id"), pret, p.get("nume")))
    if broken:
        fail(f"prețuri suspecte pe electrocasnice mari: {broken[:5]}")
    else:
        ok("fără prețuri tip 1–2 lei pe electrocasnice mari")


def check_index_markers() -> None:
    path = ROOT / "index.html"
    if not path.exists():
        fail("index.html lipsește")
        return
    html = path.read_text(encoding="utf-8", errors="replace")
    required = [
        'id="produse"',
        'id="grid"',
        'id="filtersBox"',
        'data-act="togglef"',
        'data-act="hub"',
        'data-act="prod"',
        "function openHub",
        "function scrollToProductGrid",
        "function renderGrid",
        "document.addEventListener(\"click\"",
        "mergeDraftOntoRemote",
        "draftWouldWipeRemote",
        "fetchRemoteContentRetry",
        "fetchGithubContentJson",
        "PUBLICARE BLOCATĂ",
        "NICIODATĂ auto-publish",
        "rate e ARRAY",
    ]
    if "if(ADMIN&&HAS_UNPUBLISHED&&hasPublishToken()" in html and "queuePublish()" in html[html.find("(async function boot"): html.find("(async function boot")+800]:
        fail("boot încă apelează queuePublish (interzis)")
    else:
        ok("boot fără auto-publish")
    for marker in required:
        if marker not in html:
            fail(f"index.html lipsește marker: {marker}")
        else:
            ok(f"marker prezent: {marker}")


def check_js_syntax() -> None:
    html = (ROOT / "index.html").read_text(encoding="utf-8", errors="replace")
    scripts = re.findall(r"<script(?![^>]*src)[^>]*>([\s\S]*?)</script>", html, re.I)
    if not scripts:
        fail("niciun <script> inline în index.html")
        return
    main = max(scripts, key=len)
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
        f.write(main)
        tmp = f.name
    try:
        r = subprocess.run(["node", "--check", tmp], capture_output=True, text=True)
        if r.returncode != 0:
            fail(f"JS syntax error: {r.stderr.strip() or r.stdout.strip()}")
        else:
            ok("JS inline trece node --check")
    except FileNotFoundError:
        fail("node nu e instalat — nu pot verifica sintaxa JS")
    finally:
        Path(tmp).unlink(missing_ok=True)


def main() -> int:
    print("=== URDA static audit ===")
    check_content()
    check_index_markers()
    check_js_syntax()
    print("---")
    print(f"passed={len(OKS)} failed={len(FAILS)}")
    if FAILS:
        print("STATIC AUDIT FAILED")
        for m in FAILS:
            print(" -", m)
        return 1
    print("STATIC AUDIT PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
