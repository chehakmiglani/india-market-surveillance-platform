"""Generate the Power BI project (PBIP: TMDL model + PBIR report) from measures.dax and theme.json.

    python powerbi/build_report.py      ->  powerbi/IndiaMarket.pbip

Open the .pbip in Power BI Desktop, Refresh, then File > Save as > .pbix. Standard library only.
Re-running overwrites the generated folders, so save edits made in Desktop under another name.
"""
from __future__ import annotations

import json
import re
import shutil
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAME = "IndiaMarket"
SERVER, DATABASE = "localhost:5432", "market"
SCHEMA = "https://developer.microsoft.com/json-schemas/fabric"
BASE_THEME = "Fluent2-CY26SU08"
M = "_Measures"


def uid(*parts: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "/".join(("india-market", *parts))))


def hid(*parts: str) -> str:
    return uid(*parts).replace("-", "")[:20]


# ---------------------------------------------------------------- semantic model
I, D, S, B, DT = "int64", "double", "string", "boolean", "dateTime"
TABLES: dict[str, dict[str, str]] = {
    "dim_date": dict(date_key=I, date_day=DT, year=I, quarter=I, month=I, month_name=S, year_month=S, day_of_week=I,
                     day_name=S, is_weekend=B, is_holiday=B, holiday_name=S, is_trading_day=B, fiscal_year=I,
                     fiscal_quarter=I),
    "dim_stock": dict(stock_sk=S, symbol=S, isin=S, company_name=S, sector=S, industry=S, valid_from=DT, valid_to=DT,
                      is_current=B, recorded_at=DT),
    "dim_fund": dict(scheme_code=I, scheme_name=S, isin_growth=S, amc=S, category=S, asset_class=S, plan=S,
                     option_type=S),
    "fact_stock_daily": dict(date_key=I, trade_date=DT, symbol=S, stock_sk=S, open=D, high=D, low=D, close=D,
                             prev_close=D, volume=I, turnover=D, trades=I, deliv_qty=I, deliv_per=D, cum_factor=D,
                             adj_open=D, adj_high=D, adj_low=D, adj_close=D, adj_volume=D, raw_return=D, adj_return=D,
                             direction=I),
    "fact_fund_nav": dict(date_key=I, nav_date=DT, scheme_code=I, nav=D, daily_return=D),
    "fact_portfolio_txn": dict(txn_id=S, date_key=I, owner=S, txn_date=DT, instrument=S, asset_type=S, txn_type=S,
                               signed_quantity=D, adj_price=D, signed_amount=D, cash_flow=D),
    "fact_corporate_action": dict(date_key=I, ex_date=DT, symbol=S, action_type=S, adj_factor=D, subject=S),
    # `metrics` (jsonb) is a technical column and is not imported
    "fact_surveillance_alert": dict(date_key=I, trade_date=DT, symbol=S, stock_sk=S, rule=S, score=I, reason=S,
                                    symbol_day_max_score=I),
    "mart_portfolio_holdings": dict(owner=S, instrument=S, asset_type=S, quantity=D, avg_cost=D, last_price=D,
                                    price_date=DT, invested=D, market_value=D, unrealised_pnl=D, unrealised_pnl_pct=D,
                                    weight=D),
    "mart_fund_performance": dict(scheme_code=I, as_of=DT, nav_now=D, return_1m=D, return_3m=D, return_6m=D,
                                  return_1y=D, ann_volatility=D, max_drawdown=D, sharpe_1y=D, observations_1y=I),
    "mart_market_daily": dict(date_key=I, trade_date=DT, sector=S, stocks=I, advances=I, declines=I, unchanged=I,
                              avg_return=D, turnover=D, volume=D),
    "mart_pipeline_health": dict(step=S, business_date=DT, status=S, rows=I, started_at=DT, latest_trade_date=DT),
}
RELATIONSHIPS = [  # many -> one, single direction
    ("fact_stock_daily.date_key", "dim_date.date_key"), ("fact_stock_daily.stock_sk", "dim_stock.stock_sk"),
    ("fact_fund_nav.date_key", "dim_date.date_key"), ("fact_fund_nav.scheme_code", "dim_fund.scheme_code"),
    ("mart_fund_performance.scheme_code", "dim_fund.scheme_code"),
    ("fact_surveillance_alert.stock_sk", "dim_stock.stock_sk"),
    ("fact_surveillance_alert.date_key", "dim_date.date_key"), ("mart_market_daily.date_key", "dim_date.date_key"),
    ("fact_portfolio_txn.date_key", "dim_date.date_key"), ("fact_portfolio_txn.owner", "Owners.owner"),
    ("mart_portfolio_holdings.owner", "Owners.owner"),
    ("fact_corporate_action.symbol", "dim_stock.symbol"),  # many-to-many: dim_stock is SCD2
]
SORT_BY = {("dim_date", "month_name"): "month", ("dim_date", "day_name"): "day_of_week"}
HIDDEN = {"date_key", "stock_sk", "cum_factor", "recorded_at"}
RUPEE = r"\₹#,##0"
MONEY = {"turnover", "invested", "market_value", "unrealised_pnl", "signed_amount", "cash_flow"}
PCT = {"unrealised_pnl_pct", "weight", "return_1m", "return_3m", "return_6m", "return_1y", "ann_volatility",
       "max_drawdown", "avg_return", "raw_return", "adj_return", "daily_return"}
MEASURE_FORMATS = {
    "Total Turnover": RUPEE, "Turnover (Cr)": '#,##0.00" Cr"', "Avg Daily Return": "0.00%",
    "Advance Decline Ratio": "0.00", "Latest Trade Date": "dd mmm yyyy", "Last Close": "#,##0.00",
    "Period Return %": "0.00%", "FYTD Return %": "0.00%", "MTD Return %": "0.00%", "Volatility 20D (ann.)": "0.0%",
    "Avg Delivery %": "0.0", "Adj Close": "#,##0.00", "Raw Close": "#,##0.00", "Adj Volume": "#,##0",
    "Sector Avg Return": "0.00%", "Invested": RUPEE, "Market Value": RUPEE, "Unrealised P&L": RUPEE,
    "Unrealised P&L %": "0.00%", "Portfolio XIRR": "0.00%", "Cumulative Invested": RUPEE, "Fund Return 1Y": "0.00%",
    "Fund Volatility": "0.00%", "Fund Max Drawdown": "0.00%", "Fund Sharpe 1Y": "0.00", "Latest NAV": "#,##0.00",
    "NAV": "#,##0.00",
}


def parse_measures(text: str) -> list[tuple[str, str, list[str]]]:
    """measures.dax -> [(folder, name, expression lines)]. A measure starts at column 0 with `Name =`."""
    out, folder = [], ""
    for raw in text.splitlines():
        if m := re.match(r"// -+ \[(.+?)\]", raw):
            folder = m[1]
            continue
        line = re.sub(r"\s*//.*$", "", raw).rstrip()
        if not line:
            continue
        m = re.match(r"(?!VAR\b|RETURN\b)([A-Z][^=]*?) =(?:\s+(.*))?$", line)
        if m:
            out.append((folder, m[1], [m[2]] if m[2] else []))
        else:
            out[-1][2].append(line)
    return out


def column_tmdl(table: str, col: str, typ: str) -> str:
    fmt = {DT: "dd mmm yyyy", I: "0"}.get(typ)
    if col in ("volume", "trades", "deliv_qty", "adj_volume", "rows"):
        fmt = "#,##0"
    elif col in MONEY:
        fmt = RUPEE
    elif col in PCT:
        fmt = "0.00%"
    elif typ == D:
        fmt = "#,##0.00"
    if col == "started_at":
        fmt = "dd mmm yyyy hh:nn"
    out = [f"\tcolumn {col}", f"\t\tdataType: {typ}"]
    if fmt:
        out.append(f"\t\tformatString: {fmt}")
    if col in HIDDEN:
        out.append("\t\tisHidden")
    if (table, col) == ("dim_date", "date_day"):
        out.append("\t\tisKey")
    out += [f"\t\tlineageTag: {uid(table, col)}", "\t\tsummarizeBy: none", f"\t\tsourceColumn: {col}"]
    if s := SORT_BY.get((table, col)):
        out.append(f"\t\tsortByColumn: {s}")
    return "\n".join(out) + "\n"


def table_tmdl(table: str, cols: dict[str, str]) -> str:
    mtype = {I: "Int64.Type", D: "type number", S: "type text", B: "type logical", DT: "type datetime"}
    names = ", ".join(f'"{c}"' for c in cols)
    types = ", ".join(f'{{"{c}", {"type date" if t == DT and c not in ("started_at", "recorded_at") else mtype[t]}}}'
                      for c, t in cols.items())
    head = f"table {table}\n\tlineageTag: {uid(table)}\n"
    if table == "dim_date":
        head += "\tdataCategory: Time\n"
    return (head + "\n" + "\n".join(column_tmdl(table, c, t) for c, t in cols.items()) + f"""
\tpartition {table} = m
\t\tmode: import
\t\tsource =
\t\t\t\tlet
\t\t\t\t    Source = PostgreSQL.Database("{SERVER}", "{DATABASE}"),
\t\t\t\t    Data = Source{{[Schema="marts", Item="{table}"]}}[Data],
\t\t\t\t    Selected = Table.SelectColumns(Data, {{{names}}}),
\t\t\t\t    Typed = Table.TransformColumnTypes(Selected, {{{types}}})
\t\t\t\tin
\t\t\t\t    Typed
""")


def measures_tmdl() -> str:
    out = [f"table {M}\n\tlineageTag: {uid(M)}\n"]
    for folder, name, expr in parse_measures((HERE / "measures.dax").read_text(encoding="utf-8")):
        body = f" {expr[0]}" if len(expr) == 1 else "\n" + "\n".join("\t\t\t\t" + e for e in expr)
        out.append(f"\tmeasure '{name}' ={body}\n")
        if name in MEASURE_FORMATS:
            out.append(f"\t\tformatString: {MEASURE_FORMATS[name]}\n")
        elif "Colour" not in name:
            out.append("\t\tformatString: #,##0\n")
        out.append(f"\t\tdisplayFolder: {folder}\n\t\tlineageTag: {uid(M, name)}\n\n")
    out.append(f"""\tcolumn Placeholder
\t\tdataType: string
\t\tisHidden
\t\tlineageTag: {uid(M, 'Placeholder')}
\t\tsummarizeBy: none
\t\tsourceColumn: Placeholder

\tpartition {M} = m
\t\tmode: import
\t\tsource = #table(type table [Placeholder = text], {{}})
""")
    return "".join(out)


OWNERS = f"""table Owners
\tlineageTag: {uid('Owners')}

\tcolumn owner
\t\tdataType: string
\t\tlineageTag: {uid('Owners', 'owner')}
\t\tsummarizeBy: none
\t\tisNameInferred
\t\tsourceColumn: [owner]

\tpartition Owners = calculated
\t\tmode: import
\t\tsource = SELECTCOLUMNS ( DISTINCT ( UNION ( VALUES ( fact_portfolio_txn[owner] ), VALUES ( mart_portfolio_holdings[owner] ) ) ), "owner", [owner] )
"""


def build_model(root: Path) -> None:
    d = root / "definition"
    tables = [*TABLES, "Owners", M]
    write(d / "database.tmdl", "database\n\tcompatibilityLevel: 1606\n")
    write(d / "model.tmdl", "model Model\n\tculture: en-US\n\tdefaultPowerBIDataSourceVersion: powerBI_V3\n"
          "\tsourceQueryCulture: en-US\n\tdataAccessOptions\n\t\tlegacyRedirects\n\t\treturnErrorValuesAsNull\n\n"
          "annotation __PBI_TimeIntelligenceEnabled = 0\n\n"
          + "".join(f"ref table {t}\n" for t in tables) + "\nref role 'Sample only'\n")
    for t, cols in TABLES.items():
        write(d / "tables" / f"{t}.tmdl", table_tmdl(t, cols))
    write(d / "tables" / "Owners.tmdl", OWNERS)
    write(d / "tables" / f"{M}.tmdl", measures_tmdl())
    write(d / "roles" / "Sample only.tmdl", "role 'Sample only'\n\tmodelPermission: read\n\n"
          '\ttablePermission Owners = Owners[owner] = "sample"\n')
    rel = ""
    for a, b in RELATIONSHIPS:
        many = "\ttoCardinality: many\n" if b == "dim_stock.symbol" else ""
        rel += f"relationship {uid(a, b)}\n{many}\tfromColumn: {a}\n\ttoColumn: {b}\n\n"
    write(d / "relationships.tmdl", rel)
    dump(root / "definition.pbism", {"version": "4.2", "settings": {}})
    platform(root, "SemanticModel")


# ---------------------------------------------------------------- report helpers
def lit(v) -> dict:
    s = str(v).lower() if isinstance(v, bool) else f"{v}D" if isinstance(v, (int, float)) else f"'{v}'"
    return {"expr": {"Literal": {"Value": s}}}


def color(c: str) -> dict:
    return {"solid": {"color": lit(c)}}


def field(ref: str) -> dict:
    """'table.column' or '[Measure]'"""
    if ref.startswith("["):
        return {"Measure": {"Expression": {"SourceRef": {"Entity": M}}, "Property": ref[1:-1]}}
    t, c = ref.split(".", 1)
    return {"Column": {"Expression": {"SourceRef": {"Entity": t}}, "Property": c}}


def qref(ref: str) -> str:
    return f"{M}.{ref[1:-1]}" if ref.startswith("[") else ref


def proj(ref: str, label: str | None = None) -> dict:
    p = {"field": field(ref), "queryRef": qref(ref), "nativeQueryRef": label or qref(ref).split(".", 1)[1]}
    if label:
        p["displayName"] = label
    if not ref.startswith("["):
        p["active"] = True
    return p


def visual(kind, box, roles=None, title=None, sort=None, objects=None, filters=None) -> dict:
    x, y, w, h = box
    v: dict = {"visualType": kind, "drillFilterOtherVisuals": True}
    if roles:
        v["query"] = {"queryState": {
            r: {"projections": [proj(*(f if isinstance(f, tuple) else (f,))) for f in fs]} for r, fs in roles.items()}}
        if sort:
            v["query"]["sortDefinition"] = {"sort": [{"field": field(sort[0]), "direction": sort[1]}],
                                            "isDefaultSort": False}
    if objects:
        v["objects"] = objects
    if title:
        v["visualContainerObjects"] = {"title": [{"properties": {"show": lit(True), "text": lit(title), "fontSize": lit(12)}}],
                                       "subTitle": [{"properties": {"show": lit(False)}}]}
    else:
        v["visualContainerObjects"] = {"title": [{"properties": {"show": lit(False)}}]}
    out = {"position": {"x": x, "y": y, "z": 0, "width": w, "height": h, "tabOrder": 0}, "visual": v}
    if filters:
        out["filterConfig"] = {"filters": filters}
    return out


def text(box, value, size=20, bold=True, col="#0b0b0b") -> dict:
    style = {"fontSize": f"{size}pt", "color": col}
    if bold:
        style["fontWeight"] = "bold"
    return visual("textbox", box, objects={"general": [{"properties": {
        "paragraphs": [{"textRuns": [{"value": value, "textStyle": style}]}]}}]})


def cards(refs, y=112, h=94, colours=None) -> list[dict]:
    w = (1240 - 10 * (len(refs) - 1)) / len(refs)
    out = []
    for i, r in enumerate(refs):
        c = (colours or {}).get(r)
        label = {"fontSize": lit(22)}
        if c:
            label["color"] = {"solid": {"color": {"expr": field(c)}}}
        out.append(visual("card", (20 + i * (w + 10), y, w, h), {"Values": [r]},
                          objects={"labels": [{"properties": label}]}))
    return out


def slicer(box, ref, title, mode="Dropdown", single=False) -> dict:
    o = {"data": [{"properties": {"mode": lit(mode)}}], "header": [{"properties": {"show": lit(False)}}]}
    if single:
        o["selection"] = [{"properties": {"singleSelect": lit(True)}}]
    return visual("slicer", box, {"Values": [ref]}, title, objects=o)


def top_n(ref: str, measure: str, n: int, largest: bool) -> dict:
    t, c = ref.split(".")
    col = {"Column": {"Expression": {"SourceRef": {"Source": "t"}}, "Property": c}}
    src = {"Name": "t", "Entity": t, "Type": 0}
    order = {"Measure": {"Expression": {"SourceRef": {"Source": "m"}}, "Property": measure}}
    sub = {"Version": 2, "From": [src, {"Name": "m", "Entity": M, "Type": 0}], "Select": [{**col, "Name": "field"}],
           "OrderBy": [{"Direction": 2 if largest else 1, "Expression": order}], "Top": n}
    return {"name": hid("topn", ref, measure, str(largest)), "field": field(ref), "type": "TopN", "filter": {
        "Version": 2, "From": [{"Name": "subquery", "Expression": {"Subquery": {"Query": sub}}, "Type": 2}, src],
        "Where": [{"Condition": {"In": {"Expressions": [col], "Table": {"SourceRef": {"Source": "subquery"}}}}}]}}


def gradient(ref: str, low: str, mid: str | None, high: str) -> dict:
    stops = {"min": {"color": lit(low)["expr"]}, "max": {"color": lit(high)["expr"]}}
    if mid:
        stops["mid"] = {"color": lit(mid)["expr"], "value": lit(0)["expr"]}
    stops["nullColoringStrategy"] = {"strategy": lit("asZero")["expr"]}
    rule = {"linearGradient3" if mid else "linearGradient2": stops}
    return {"values": [{"properties": {"backColor": {"solid": {"color": {"expr": {
        "FillRule": {"Input": field(ref), "FillRule": rule}}}}}},
        "selector": {"data": [{"dataViewWildcard": {"matchingOption": 1}}], "metadata": qref(ref)}}]}


DATE, SYM = "dim_date.date_day", "dim_stock.symbol"
DASHED = {"lineStyles": [{"properties": {"lineStyle": lit("dashed")}, "selector": {"metadata": f"{M}.Raw Close"}}]}


def slicer_row(*specs) -> list[dict]:
    w = (1240 - 10 * (len(specs) - 1)) / len(specs)
    return [slicer((20 + i * (w + 10), 36, w, 76), *s) for i, s in enumerate(specs)]


def pages() -> dict[str, list[dict]]:
    date = (DATE, "Date range", "Between")
    p: dict[str, list[dict]] = {}
    p["Market overview"] = [
        *slicer_row(date, ("dim_stock.sector", "Sector")),
        *cards(["[Turnover (Cr)]", "[Advances]", "[Declines]", "[Advance Decline Ratio]", "[Latest Trade Date]"]),
        visual("lineChart", (20, 210, 700, 240), {"Category": [DATE], "Y": ["[Avg Daily Return]"]},
               "Average daily return", (DATE, "Ascending")),
        visual("clusteredBarChart", (730, 210, 260, 240), {"Category": [SYM], "Y": ["[Period Return %]"]},
               "Top 10 by period return", ("[Period Return %]", "Descending"),
               filters=[top_n(SYM, "Period Return %", 10, True)]),
        visual("clusteredBarChart", (1000, 210, 260, 240), {"Category": [SYM], "Y": ["[Period Return %]"]},
               "Bottom 10 by period return", ("[Period Return %]", "Ascending"),
               filters=[top_n(SYM, "Period Return %", 10, False)]),
        visual("pivotTable", (20, 460, 1240, 240), {"Rows": ["mart_market_daily.sector"],
               "Columns": ["dim_date.year_month"], "Values": ["[Sector Avg Return]"]},
               "Average daily return by sector and month",
               objects=gradient("[Sector Avg Return]", "#e8a3a2", "#ffffff", "#9cc3ee")),
    ]
    p["Stock deep-dive"] = [
        *slicer_row((SYM, "Symbol", "Dropdown", True), date),
        *cards(["[Last Close]", "[Period Return %]", "[FYTD Return %]", "[Volatility 20D (ann.)]"]),
        visual("lineChart", (20, 210, 780, 240), {"Category": [DATE], "Y": ["[Adj Close]", "[Raw Close]"]},
               "Adjusted close vs raw close (dashed)", (DATE, "Ascending"), DASHED),
        visual("tableEx", (810, 210, 450, 240), {"Values": [
            ("fact_corporate_action.ex_date", "Ex-date"), ("fact_corporate_action.action_type", "Action"),
            ("fact_corporate_action.adj_factor", "Factor"), ("fact_corporate_action.subject", "Details")]},
            "Corporate actions"),
        visual("clusteredColumnChart", (20, 460, 780, 240), {"Category": [DATE], "Y": ["[Adj Volume]"]},
               "Adjusted volume", (DATE, "Ascending")),
        visual("lineChart", (810, 460, 450, 240), {"Category": [DATE], "Y": ["[Avg Delivery %]"]}, "Delivery %",
               (DATE, "Ascending")),
    ]
    h = "mart_portfolio_holdings."
    p["My portfolio"] = [
        *slicer_row(("Owners.owner", "Owner"), (h + "asset_type", "Asset type")),
        *cards(["[Invested]", "[Market Value]", "[Unrealised P&L]", "[Unrealised P&L %]", "[Portfolio XIRR]"]),
        visual("donutChart", (20, 210, 340, 240), {"Category": [h + "asset_type"], "Y": ["[Market Value]"]},
               "Weight by asset type"),
        visual("clusteredBarChart", (370, 210, 440, 240), {"Category": [h + "instrument"], "Y": ["[Unrealised P&L]"]},
               "Unrealised P&L by instrument", ("[Unrealised P&L]", "Descending")),
        visual("lineChart", (820, 210, 440, 240), {"Category": [DATE], "Y": ["[Cumulative Invested]"]},
               "Cumulative amount invested", (DATE, "Ascending")),
        visual("tableEx", (20, 460, 1240, 240), {"Values": [
            (h + "owner", "Owner"), (h + "instrument", "Instrument"), (h + "asset_type", "Type"), (h + "quantity", "Quantity"),
            (h + "avg_cost", "Avg cost"), (h + "last_price", "Last price"),
            (h + "invested", "Invested amount"), (h + "market_value", "Current value"),
            (h + "unrealised_pnl", "P&L"), (h + "unrealised_pnl_pct", "P&L %")]},
            "Holdings", (h + "market_value", "Descending")),
    ]
    f = "mart_fund_performance."
    p["Mutual fund analyzer"] = [
        *slicer_row(("dim_fund.amc", "AMC"), ("dim_fund.plan", "Plan"), ("dim_fund.category", "Category")),
        visual("scatterChart", (20, 130, 610, 290), {"Category": ["dim_fund.scheme_name"],
               "Series": ["dim_fund.asset_class"], "X": ["[Fund Volatility]"], "Y": ["[Fund Return 1Y]"],
               "Size": ["[Latest NAV]"]}, "Risk vs 1-year return (bubble = latest NAV)"),
        visual("lineChart", (640, 130, 620, 290), {"Category": [DATE], "Y": ["[NAV]"],
               "Series": ["dim_fund.scheme_name"]}, "NAV by date", (DATE, "Ascending")),
        visual("tableEx", (20, 425, 1240, 275), {"Values": [
            ("dim_fund.scheme_name", "Fund"), (f + "return_1m", "1M"), (f + "return_3m", "3M"), (f + "return_6m", "6M"),
            (f + "return_1y", "1Y"), (f + "sharpe_1y", "Sharpe 1Y"), (f + "max_drawdown", "Max drawdown")]},
            "Fund performance"),
    ]
    a = "fact_surveillance_alert."
    p["Surveillance center"] = [
        *slicer_row(date, (a + "rule", "Rule"), (SYM, "Symbol")),
        *cards(["[Alerts (Latest Day)]", "[Alerts]", "[Flagged Stocks]", "[High-Risk Alerts]"]),
        visual("tableEx", (20, 210, 780, 460), {"Values": [
            (a + "trade_date", "Date"), (SYM, "Symbol"), (a + "rule", "Rule"), (a + "score", "Score"),
            (a + "reason", "Reason")]}, "Alerts by score", (a + "score", "Descending"),
            gradient(a + "score", "#ffffff", None, "#e8a3a2")),
        visual("clusteredBarChart", (810, 210, 450, 225), {"Category": [a + "rule"], "Y": ["[Alerts]"]},
               "Alerts by rule", ("[Alerts]", "Descending")),
        visual("clusteredColumnChart", (810, 445, 450, 225), {"Category": [DATE], "Y": ["[Alerts]"]}, "Alerts per day",
               (DATE, "Ascending")),
        text((20, 675, 1240, 35), "Statistical signals, not evidence of wrongdoing.", 10, False, "#52514e"),
    ]
    k = "mart_pipeline_health."
    p["Data health"] = [
        *cards(["[Data Age (days)]", "[Failed Steps]", "[Latest Trade Date]"], y=60,
               colours={"[Data Age (days)]": "[Data Age Colour]"}),
        visual("tableEx", (20, 160, 1240, 540), {"Values": [
            (k + "step", "Step"), (k + "status", "Status"), (k + "business_date", "Business date"), (k + "rows", "Rows"),
            (k + "started_at", "Started at")]}, "Pipeline runs", (k + "started_at", "Descending")),
    ]
    return p


def build_report(root: Path) -> None:
    d = root / "definition"
    order = []
    for title, visuals in pages().items():
        pid = hid("page", title)
        order.append(pid)
        page: dict = {"$schema": f"{SCHEMA}/item/report/definition/page/2.1.0/schema.json", "name": pid,
                      "displayName": title, "displayOption": "FitToPage", "height": 720, "width": 1280}
        if title == "Stock deep-dive":  # right-click a symbol on any page > Drill through
            page["filterConfig"] = {"filters": [{"name": "drillSymbol", "field": field(SYM), "type": "Categorical",
                                                 "howCreated": "Drillthrough"}]}
            page["pageBinding"] = {"name": hid("binding", title), "type": "Drillthrough",
                                   "parameters": [{"name": "Param_drillSymbol", "boundFilter": "drillSymbol"}]}
        dump(d / "pages" / pid / "page.json", page)
        for i, v in enumerate([text((20, 0, 1240, 38), title), *visuals]):
            vid = hid(title, str(i))
            v["position"].update(z=i * 1000, tabOrder=i * 1000)
            dump(d / "pages" / pid / "visuals" / vid / "visual.json", {
                "$schema": f"{SCHEMA}/item/report/definition/visualContainer/2.1.0/schema.json", "name": vid, **v})
    dump(d / "pages" / "pages.json", {"$schema": f"{SCHEMA}/item/report/definition/pagesMetadata/1.0.0/schema.json",
                                      "pageOrder": order, "activePageName": order[0]})
    dump(d / "version.json", {"$schema": f"{SCHEMA}/item/report/definition/versionMetadata/1.0.0/schema.json",
                              "version": "2.0.0"})
    at = {"visual": "2.12.0", "report": "3.4.0", "page": "2.3.1"}
    dump(d / "report.json", {
        "$schema": f"{SCHEMA}/item/report/definition/report/3.3.0/schema.json",
        "themeCollection": {
            "baseTheme": {"name": BASE_THEME, "reportVersionAtImport": at, "type": "SharedResources"},
            "customTheme": {"name": "IMPMarket.json", "reportVersionAtImport": at, "type": "RegisteredResources"}},
        "resourcePackages": [
            {"name": "SharedResources", "type": "SharedResources", "items": [
                {"name": BASE_THEME, "path": f"BaseThemes/{BASE_THEME}.json", "type": "BaseTheme"}]},
            {"name": "RegisteredResources", "type": "RegisteredResources", "items": [
                {"name": "IMPMarket.json", "path": "IMPMarket.json", "type": "CustomTheme"}]}],
        "settings": {"useStylableVisualContainerHeader": True, "exportDataMode": "AllowSummarized",
                     "defaultDrillFilterOtherVisuals": True, "useEnhancedTooltips": True}})
    res = root / "StaticResources"
    write(res / "SharedResources" / "BaseThemes" / f"{BASE_THEME}.json",
          (HERE / "assets" / f"{BASE_THEME}.json").read_text(encoding="utf-8-sig"))
    write(res / "RegisteredResources" / "IMPMarket.json", (HERE / "theme.json").read_text(encoding="utf-8"))
    dump(root / "definition.pbir", {"version": "4.0",
                                    "datasetReference": {"byPath": {"path": f"../{NAME}.SemanticModel"}}})
    platform(root, "Report")


def platform(root: Path, kind: str) -> None:
    dump(root / ".platform", {"$schema": f"{SCHEMA}/gitIntegration/platformProperties/2.0.0/schema.json",
                              "metadata": {"type": kind, "displayName": NAME},
                              "config": {"version": "2.0", "logicalId": uid(kind)}})


def write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")


def dump(path: Path, obj: dict) -> None:
    write(path, json.dumps(obj, indent=2, ensure_ascii=False) + "\n")


def main() -> None:
    report, model = HERE / f"{NAME}.Report", HERE / f"{NAME}.SemanticModel"
    for folder in (report / "definition", report / "StaticResources", model / "definition"):
        if folder.exists():
            shutil.rmtree(folder)
    build_model(model)
    build_report(report)
    dump(HERE / f"{NAME}.pbip", {"version": "1.0", "artifacts": [{"report": {"path": f"{NAME}.Report"}}],
                                 "settings": {"enableAutoRecovery": True}})
    print(f"wrote {HERE / (NAME + '.pbip')}")


if __name__ == "__main__":
    main()
