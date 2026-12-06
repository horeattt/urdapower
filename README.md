# URDA Power Center

Site static pentru [urdapower.ro](https://www.urdapower.ro) (GitHub Pages).

## Rulare locală

```bash
python3 -m http.server 8765 --bind 127.0.0.1
# deschide http://127.0.0.1:8765
```

## Audit înainte de publicare (obligatoriu)

Nu publica pe live până nu trece auditul:

```bash
npm install
npm run audit
```

Verifică:

- `content.json` (minim 200 produse, import RAC74, fără prețuri absurde pe electrocasnice mari)
- markere critice în `index.html` + sintaxă JS
- smoke test în Chrome: hub-uri, Filtre, DETALII, Rate, navigare, fără erori JS

Dacă auditul eșuează → **nu face push** pe `main`.

La audit OK se salvează automat ultima versiune bună în:

- `content.json` (live / GitHub)
- `sync/backups/content.good.json` (copie de siguranță în proiect)
- `sync/backups/content.prev.json` + `content.prev2.json` (istoric sync)

Dacă catalogul scade sub 200 produse, workflow-ul `guard-catalog` îl restaurează din `content.good.json`.
