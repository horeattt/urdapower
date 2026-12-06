#!/usr/bin/env python3
"""Save a verified good content.json snapshot to sync/backups/ (local + git)."""
from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTENT = ROOT / "content.json"
BACKUP_DIR = ROOT / "sync" / "backups"
GOOD = BACKUP_DIR / "content.good.json"
META = BACKUP_DIR / "content.good.meta.json"


def is_good(data: dict) -> tuple[bool, str]:
    products = data.get("products") or []
    if len(products) < 200:
        return False, f"too few products ({len(products)})"
    rac = sum(1 for p in products if p.get("source") == "rac74")
    if rac < 100:
        return False, f"too few rac74 ({rac})"
    if not Array_is_list(data.get("rate")) or not data.get("rate"):
        return False, "rate missing"
    if not data.get("texts"):
        return False, "texts missing"
    # major appliance absurd prices
    for p in products:
        if p.get("source") != "rac74":
            continue
        try:
            pret = float(p.get("pret"))
        except (TypeError, ValueError):
            continue
        cat = p.get("cat") or ""
        name = (p.get("nume") or "").lower()
        major = cat in {
            "frigidere",
            "combine-frigorifice",
            "lazi-frigorifice",
            "spalatoare",
            "aragazuri",
            "clima",
        } or any(x in name for x in ("masina de spalat", "combina frigorifica", "frigider"))
        if major and pret < 50:
            return False, f"bad price {p.get('id')}={pret}"
    return True, "ok"


def Array_is_list(v) -> bool:
    return isinstance(v, list)


def main() -> int:
    data = json.loads(CONTENT.read_text(encoding="utf-8"))
    ok, reason = is_good(data)
    if not ok:
        print(f"SKIP good snapshot: {reason}")
        return 1
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(CONTENT, GOOD)
    meta = {
        "savedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "productCount": len(data.get("products") or []),
        "rac74Count": sum(1 for p in data.get("products") or [] if p.get("source") == "rac74"),
        "reason": reason,
    }
    META.write_text(json.dumps(meta, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"GOOD snapshot saved → {GOOD.relative_to(ROOT)} ({meta['productCount']} products)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
