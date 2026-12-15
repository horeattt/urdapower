#!/usr/bin/env python3
"""Rebuild robots.txt, sitemap.xml, llms.txt, catalog-seo.html from content.json."""
from __future__ import annotations
import json, secrets
from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
BASE = "https://www.urdapower.ro"


def main() -> int:
    c = json.loads((ROOT / "content.json").read_text(encoding="utf-8"))
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    texts = c.get("texts") or {}
    cats = {x["id"]: x.get("nume") or x["id"] for x in (c.get("cats") or [])}
    products = [
        p
        for p in (c.get("products") or [])
        if p.get("activ") is not False and p.get("stoc") != "indisponibil"
    ]
    products = sorted(products, key=lambda p: (p.get("cat") or "", p.get("nume") or ""))

    key_path = ROOT / "indexnow-key.txt"
    if key_path.exists():
        indexnow = key_path.read_text(encoding="utf-8").strip()
    else:
        indexnow = secrets.token_hex(16)
        key_path.write_text(indexnow + "\n", encoding="utf-8")
    (ROOT / f"{indexnow}.txt").write_text(indexnow, encoding="utf-8")

    (ROOT / "robots.txt").write_text(
        f"""# URDA Power Center — indexing for search engines and AI crawlers
User-agent: OAI-SearchBot
Allow: /

User-agent: GPTBot
Allow: /

User-agent: ChatGPT-User
Allow: /

User-agent: Google-Extended
Allow: /

User-agent: Googlebot
Allow: /

User-agent: Bingbot
Allow: /

User-agent: PerplexityBot
Allow: /

User-agent: ClaudeBot
Allow: /

User-agent: anthropic-ai
Allow: /

User-agent: *
Allow: /

Disallow: /sync/
Disallow: /scripts/
Disallow: /node_modules/

Sitemap: {BASE}/sitemap.xml
""",
        encoding="utf-8",
    )

    urls = [
        (f"{BASE}/", "1.0", "daily"),
        (f"{BASE}/catalog-seo.html", "0.9", "daily"),
        (f"{BASE}/#produse", "0.9", "daily"),
        (f"{BASE}/#despre", "0.7", "monthly"),
        (f"{BASE}/#faq", "0.8", "monthly"),
        (f"{BASE}/#contact", "0.7", "monthly"),
        (f"{BASE}/#rate", "0.6", "monthly"),
        (f"{BASE}/#blog", "0.6", "weekly"),
        (f"{BASE}/llms.txt", "0.4", "weekly"),
    ]
    for cid, _name in sorted(cats.items(), key=lambda x: x[1]):
        urls.append((f"{BASE}/?cat={cid}", "0.7", "weekly"))
    for p in products:
        urls.append((f"{BASE}/?p={p['id']}", "0.6", "weekly"))
    seen, out = set(), []
    for row in urls:
        if row[0] in seen:
            continue
        seen.add(row[0])
        out.append(row)
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ]
    for u, prio, freq in out:
        lines += [
            "  <url>",
            f"    <loc>{escape(u)}</loc>",
            f"    <lastmod>{now}</lastmod>",
            f"    <changefreq>{freq}</changefreq>",
            f"    <priority>{prio}</priority>",
            "  </url>",
        ]
    lines.append("</urlset>")
    (ROOT / "sitemap.xml").write_text("\n".join(lines) + "\n", encoding="utf-8")

    by_cat: dict[str, list] = {}
    for p in products:
        by_cat.setdefault(p.get("cat") or "altele", []).append(p)
    llms = [
        "# URDA Power Center",
        "",
        "> Showroom de mobilitate electrică și electrocasnice din Lipova, județul Arad, România.",
        "",
        f"- Site: {BASE}/",
        f"- Catalog HTML: {BASE}/catalog-seo.html",
        f"- Sitemap: {BASE}/sitemap.xml",
        f"- Contact: {texts.get('telefon','')} · {texts.get('email','')}",
        f"- Adresă: {texts.get('adresa','')}",
        f"- Partener: {texts.get('partener','Partener RDB & RTS')}",
        "",
        "## Despre",
        (texts.get("despre") or "").strip() or "Showroom URDA Power Center.",
        "",
        "## Ce vindem",
        "- Vehicule electrice: scutere, tricicluri, trotinete, biciclete, ATV, utilitare",
        "- Electrocasnice: frigidere, mașini de spălat, aragazuri, TV, aspiratoare și altele",
        "- Rate, livrare în județul Arad, service și piese",
        "",
        "## Categorii și produse active",
    ]
    for cid, plist in sorted(by_cat.items(), key=lambda x: cats.get(x[0], x[0])):
        llms.append(f"### {cats.get(cid, cid)} ({len(plist)})")
        for p in plist[:40]:
            pret = p.get("pret")
            pret_s = f"{pret:g} lei" if isinstance(pret, (int, float)) else "preț la cerere"
            llms.append(f"- [{p.get('nume','')}]({BASE}/?p={p['id']}) — {pret_s}")
        if len(plist) > 40:
            llms.append(f"- … și încă {len(plist)-40} modele")
        llms.append("")
    (ROOT / "llms.txt").write_text("\n".join(llms) + "\n", encoding="utf-8")

    rows = []
    for cid, plist in sorted(by_cat.items(), key=lambda x: cats.get(x[0], x[0])):
        rows.append(f'<h2 id="{escape(cid)}">{escape(cats.get(cid, cid))}</h2><ul>')
        for p in plist:
            pret = p.get("pret")
            pret_s = f"{pret:g} lei" if isinstance(pret, (int, float)) else "preț la cerere"
            desc = (p.get("desc") or "")[:220].replace("\n", " ")
            cod = p.get("voltaromCod") or p.get("rac74Cod") or ""
            rows.append(
                f'<li><a href="{BASE}/?p={escape(p["id"])}"><strong>{escape(p.get("nume"))}</strong></a> — {escape(pret_s)}'
                + (f" · cod {escape(cod)}" if cod else "")
                + (f"<br><span>{escape(desc)}…</span>" if desc else "")
                + "</li>"
            )
        rows.append("</ul>")
    html = f"""<!DOCTYPE html>
<html lang="ro">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Catalog URDA Power Center — vehicule electrice și electrocasnice | Lipova, Arad</title>
<meta name="description" content="Catalog complet URDA Power Center din Lipova: scutere electrice, tricicluri, trotinete, ATV, biciclete și electrocasnice.">
<link rel="canonical" href="{BASE}/catalog-seo.html">
<meta name="robots" content="index,follow,max-image-preview:large">
<style>
body{{font-family:system-ui,Segoe UI,sans-serif;line-height:1.5;max-width:920px;margin:0 auto;padding:24px 16px;color:#152018;background:#f7f8f5}}
a{{color:#2d6b0e}} h1,h2{{line-height:1.15}} ul{{padding-left:1.2em}} li{{margin:10px 0}}
.nav a{{margin-right:12px}} .mut{{color:#5c6b62}}
</style>
</head>
<body>
<header>
  <p class="nav"><a href="{BASE}/">URDA Power Center</a> · <a href="{BASE}/#contact">Contact</a> · <a href="{BASE}/sitemap.xml">Sitemap</a></p>
  <h1>Catalog URDA Power Center</h1>
  <p>Showroom în Lipova, județul Arad — mobilitate electrică și electrocasnice. Pagină HTML statică pentru indexare.</p>
  <p class="mut">{escape(texts.get("adresa"))} · Tel. {escape(texts.get("telefon"))} · {escape(texts.get("email"))}</p>
</header>
<main>
{''.join(rows)}
</main>
<footer class="mut" style="margin-top:40px"><p>© URDA Power Center · <a href="{BASE}/">Site</a> · <a href="{BASE}/llms.txt">llms.txt</a></p></footer>
</body>
</html>
"""
    (ROOT / "catalog-seo.html").write_text(html, encoding="utf-8")
    print(f"SEO rebuilt: {len(out)} sitemap URLs, {len(products)} products, indexnow={indexnow}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
