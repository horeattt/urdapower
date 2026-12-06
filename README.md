# URDA Power Center

Site static pentru [urdapower.ro](https://www.urdapower.ro) (GitHub Pages).

Catalogul Electrocasnice se importă din [RAC74](https://www.rac74.ro/electrocasnice) (toate cele **212** produse: preț, descriere, poze). Site-ul public citește doar `content.json` de pe server; Admin (Sebi) salvează prin GitHub Contents API, fără auto-publish la refresh.

## Rulare locală

```bash
python3 -m http.server 8765 --bind 127.0.0.1
# deschide http://127.0.0.1:8765
```

## Sync RAC74

```bash
# import / refresh electrocasnice
python3 - <<'PY'
import json, hashlib, time
from pathlib import Path
Path("sync/queue.json").write_text(json.dumps({
  "action": "sync_all",
  "requestId": hashlib.sha1(str(time.time()).encode()).hexdigest()[:12],
  "requestedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
}, indent=1) + "\n")
PY
python3 sync/rac74_sync.py

# verificare prețuri vs RAC74 live
python3 sync/rac74_sync.py --verify-prices
```

## SEO / indexare (Google, Bing, ChatGPT Search)

Fișiere publice:

- `robots.txt` — permite OAI-SearchBot, GPTBot, ChatGPT-User, Googlebot, Bingbot etc.
- `sitemap.xml` — homepage, FAQ, categorii, produse (`?p=` / `?cat=`)
- `catalog-seo.html` — catalog HTML static (fără JS) pentru crawleri
- `llms.txt` — rezumat pentru asistenți AI
- cheie IndexNow: `indexnow-key.txt` + `{cheie}.txt` (înregistrare în [Bing Webmaster](https://www.bing.com/webmasters) / IndexNow)

Regenerare după sync catalog:

```bash
python3 scripts/build-seo.py
```

Pași manuali (o singură dată):

1. [Google Search Console](https://search.google.com/search-console) → proprietate `https://www.urdapower.ro/` → trimite `sitemap.xml`
2. [Bing Webmaster Tools](https://www.bing.com/webmasters) → același sitemap + IndexNow cu cheia din `indexnow-key.txt`

## Audit înainte de publicare (obligatoriu)

```bash
npm install
npm run audit
```

Verifică:

- `content.json` (≥200 produse, ≥200 RAC74, poze, fără prețuri absurde pe electrocasnice mari)
- markere critice în `index.html` + sintaxă JS
- smoke test: hub-uri, Filtre, DETALII, Rate, navigare, fără erori JS

Dacă auditul eșuează → **nu face push** pe `main`.

Copii de siguranță: `sync/backups/content.good.json` (+ `content.prev.json`). Workflow-ul `guard-catalog` restaurează catalogul dacă scade sub 200 produse.