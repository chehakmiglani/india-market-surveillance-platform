"""Build webdemo/data.json for the public dashboard.

Uses the project's own demo generator, cleaning code and surveillance rules, without Postgres.
Company names are replaced: the demo plants a pump-and-dump, which must not be shown against a
real company. Run from the repository root:  python webdemo/build_data.py
"""
from __future__ import annotations

import json
import sys
import tempfile
from datetime import date
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline"))

from imp.demo import write_demo_bronze  # noqa: E402
from imp.surveillance.rules import evaluate  # noqa: E402
from imp.transform.silver_pandas import build_silver  # noqa: E402
from imp.transform.silver_small import build_corp_actions  # noqa: E402

START, END = date(2024, 6, 3), date(2025, 7, 31)
NAMES = {
    "RELIANCE": "Sample Energy", "TCS": "Sample Software A", "INFY": "Sample Software B",
    "HDFCBANK": "Sample Bank A", "SBIN": "Sample Bank B", "ITC": "Sample Foods", "MRF": "Sample Tyres",
    "YESBANK": "Sample Bank C", "SUZLON": "Sample Wind Power", "IRFC": "Sample Rail Finance",
}


def build() -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        bronze, silver = Path(tmp) / "bronze", Path(tmp) / "silver"
        write_demo_bronze(bronze, START, END)
        build_silver(bronze, silver, START, END)
        build_corp_actions(bronze, silver)
        parts = []
        for f in sorted((silver / "equity_daily").glob("trade_date=*/*.parquet")):
            p = pd.read_parquet(f)
            p["trade_date"] = date.fromisoformat(f.parent.name.split("=")[1])
            parts.append(p)
        df = pd.concat(parts, ignore_index=True)
        actions = pd.read_parquet(silver / "corp_actions.parquet")

    # Same adjustment as dbt/models/intermediate/int_equity_adjusted.sql
    df["factor"] = 1.0
    for a in actions[actions["adj_factor"] != 1].itertuples():
        before = (df["symbol"] == a.symbol) & (df["trade_date"] < a.ex_date)
        df.loc[before, "factor"] *= a.adj_factor
    for c in ("open", "high", "low", "close"):
        df[f"adj_{c}"] = df[c].astype(float) / df["factor"]
    df["adj_volume"] = df["volume"].astype(float) * df["factor"]
    df = df.sort_values(["symbol", "trade_date"]).reset_index(drop=True)
    df["adj_return"] = df.groupby("symbol")["adj_close"].pct_change()
    df["mkt_return"] = df.groupby("trade_date")["adj_return"].transform("mean")
    alerts = pd.concat([evaluate(g) for _, g in df.groupby("symbol")], ignore_index=True)

    dates = sorted(df["trade_date"].unique())
    index = {d: i for i, d in enumerate(dates)}
    stocks = []
    for sym, g in df.groupby("symbol"):
        assert len(g) == len(dates), f"{sym} has missing days"
        stocks.append({
            "name": NAMES[sym],
            "raw": [round(float(x), 2) for x in g["close"]],
            "adj": [round(float(x), 2) for x in g["adj_close"]],
            "vol": [int(x) for x in g["adj_volume"]],
            "deliv": [round(float(x), 1) for x in g["deliv_per"]],
            "actions": [{"i": index[a.ex_date], "type": a.action_type, "factor": float(a.adj_factor)}
                        for a in actions[(actions["symbol"] == sym) & (actions["adj_factor"] != 1)].itertuples()],
        })
    stocks.sort(key=lambda s: s["name"])
    return {
        "dates": [d.isoformat() for d in dates],
        "stocks": stocks,
        "alerts": [{"i": index[a.trade_date], "stock": NAMES[a.symbol], "rule": a.rule, "score": int(a.score),
                    "reason": a.reason} for a in alerts.sort_values("trade_date").itertuples()],
    }


if __name__ == "__main__":
    data = build()
    out = ROOT / "webdemo" / "data.json"
    out.write_text(json.dumps(data, separators=(",", ":")), encoding="utf8")
    print(len(data["dates"]), "days,", len(data["stocks"]), "stocks,", len(data["alerts"]), "alerts,", out.stat().st_size, "bytes")
    print(pd.Series([a["rule"] for a in data["alerts"]]).value_counts().to_dict())
