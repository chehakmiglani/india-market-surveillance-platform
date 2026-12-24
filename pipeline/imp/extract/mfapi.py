"""Mutual fund NAV HISTORY -> Bronze, from mfapi.in (free, unofficial mirror of AMFI data).

AMFI itself serves only the latest NAVs, so this one-off source fills in the past; the daily AMFI
pipeline carries on from there. One JSON file per scheme: {"meta": {...}, "data": [{"date", "nav"}]}.
"""
from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

from .bronze import record, write_atomic
from .http import Client

URL = "https://api.mfapi.in/mf/{code}"


def extract_nav_history(schemes: list[str], d: date, bronze: Path, client: Client) -> list[dict]:
    if not schemes:
        raise ValueError("set MF_SCHEMES: NAV history is downloaded per scheme, not for all ~15k")
    out = []
    for code in schemes:
        blob = client.get(URL.format(code=code), nse=False)
        path = bronze / "mfapi_nav" / f"scheme_code={code}" / "history.json"
        if blob is None:
            out.append(record(bronze, "mfapi_nav", d, "not_published", note=f"scheme {code}"))
            continue
        n = len(parse_history(blob))  # fail fast on an error page
        write_atomic(path, blob)
        out.append(record(bronze, "mfapi_nav", d, "ok", path, rows=n, note=f"scheme {code}"))
    return out


def parse_history(blob: bytes | str) -> list[dict]:
    doc = json.loads(blob)
    m = doc["meta"]
    rows = []
    for r in doc["data"]:
        nav = float(r["nav"])
        if nav > 0:
            rows.append({"scheme_code": int(m["scheme_code"]), "isin_growth": m.get("isin_growth"),
                         "scheme_name": m["scheme_name"], "nav": nav,
                         "nav_date": datetime.strptime(r["date"], "%d-%m-%Y").date(), "amc": m["fund_house"],
                         "category": f"{m['scheme_type']}({m['scheme_category']})"})
    return rows
