#!/usr/bin/env python3
"""MacroPulse V4: relative eight-currency macro scoring with transparent missing inputs.

The macro score is deliberately a partial score until policy-rate expectations
and release-surprise data are connected. Missing inputs are null, never zero.
"""
import json
import csv
import io
import datetime
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
import re
import hashlib
import math
from email.utils import parsedate_to_datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from html import unescape
from html.parser import HTMLParser
import statistics

UTC = datetime.timezone.utc
now = datetime.datetime.now(UTC)
WINDOW_DAYS = 90
FF_CALENDAR_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.xml"
FF_CALENDAR_TZ = UTC  # Forex Factory weekly XML clock is UTC; display conversions are handled by the browser
cutoff = now - datetime.timedelta(days=WINDOW_DAYS)
DATA_PATH = Path("data/latest.json")

# Read the previous committed snapshot before rebuilding so score annotations
# persist across automated refreshes and only change when core inputs change.
try:
    PREVIOUS_SNAPSHOT = json.loads(DATA_PATH.read_text(encoding="utf-8")) if DATA_PATH.exists() else {}
except Exception:
    PREVIOUS_SNAPSHOT = {}
CURRENCIES = ["USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "NZD"]

FEEDS = [
    ("Federal Reserve", "https://www.federalreserve.gov/feeds/press_all.xml", "USD"),
    ("European Central Bank", "https://www.ecb.europa.eu/rss/press.html", "EUR"),
    ("Bank of England", "https://www.bankofengland.co.uk/rss/news", "GBP"),
    ("Bank of Japan", "https://www.boj.or.jp/en/rss/whatsnew.xml", "JPY"),
    ("Swiss National Bank", "https://www.snb.ch/public/en/rss/news", "CHF"),
    ("Bank of Canada", "https://www.bankofcanada.ca/content_type/press-releases/feed/", "CAD"),
    ("Reserve Bank of Australia", "https://www.rba.gov.au/rss/rss-cb-media-releases.xml", "AUD"),
    ("Reserve Bank of New Zealand", "https://www.rbnz.govt.nz/feeds/news", "NZD"),
]

# Currency area / country proxy. EUR uses the World Bank euro-area aggregate.
WB_COUNTRIES = {
    "USD": ("USA", "United States"),
    "EUR": ("EMU", "Euro area"),
    "GBP": ("GBR", "United Kingdom"),
    "JPY": ("JPN", "Japan"),
    "CHF": ("CHE", "Switzerland"),
    "CAD": ("CAN", "Canada"),
    "AUD": ("AUS", "Australia"),
    "NZD": ("NZL", "New Zealand"),
}
INDICATORS = {
    "inflation": ("FP.CPI.TOTL.ZG", "Inflation, consumer prices (annual %)"),
    "gdp_growth": ("NY.GDP.MKTP.KD.ZG", "GDP growth (annual %)"),
    "unemployment": ("SL.UEM.TOTL.ZS", "Unemployment, total (% of labour force)"),
}
WEIGHTS = {"inflation": 25.0, "gdp_growth": 20.0, "unemployment": 15.0}

# Headline policy rates checked against official central-bank publications on 10 Dec 2026.
# USD uses the upper end of the Fed target range for numeric comparisons; the
# display label preserves the full target range. These values are reviewed manually after policy decisions.
POLICY_RATES = {
    "USD": {"value": 4.25, "display": "4.00–4.25%", "basis": "Fed target range", "as_of": "2026-12-09", "url": "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261209a.htm"},
    "EUR": {"value": 2.50, "display": "2.50%", "basis": "ECB deposit facility", "as_of": "2026-09-16", "url": "https://www.ecb.europa.eu/press/pr/date/2026/html/index.en.html"},
    "GBP": {"value": 4.00, "display": "4.00%", "basis": "BoE Bank Rate", "as_of": "2026-11-05", "url": "https://www.bankofengland.co.uk/monetary-policy-summary-and-minutes/2026/november-2026"},
    "JPY": {"value": 1.25, "display": "1.25%", "basis": "BoJ short-term policy rate", "as_of": "2026-10-30", "url": "https://www.boj.or.jp/en/"},
    "CHF": {"value": 0.00, "display": "0.00%", "basis": "SNB policy rate", "as_of": "2026-09-24", "url": "https://www.snb.ch/en/"},
    "CAD": {"value": 2.75, "display": "2.75%", "basis": "BoC overnight rate target", "as_of": "2026-12-09", "url": "https://www.bankofcanada.ca/2026/12/fad-press-release-2026-12-09/"},
    "AUD": {"value": 4.85, "display": "4.85%", "basis": "RBA cash rate target", "as_of": "2026-12-09", "url": "https://www.rba.gov.au/cash-rate-target-overview.html"},
    "NZD": {"value": 3.00, "display": "3.00%", "basis": "RBNZ official cash rate", "as_of": "2026-12-09", "url": "https://www.rbnz.govt.nz/monetary-policy/about-monetary-policy/the-official-cash-rate"},
}


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "MacroPulseFXDashboard/3.3 (public-data research)"})
    with urllib.request.urlopen(req, timeout=30) as response:
        return response.read()


def parse_date(value):
    if not value:
        return None
    value = value.strip()
    try:
        dt = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            dt = parsedate_to_datetime(value)
        except (TypeError, ValueError, OverflowError):
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def clean_text(value, limit):
    value = unescape(re.sub(r"<[^>]+>", " ", value or ""))
    return re.sub(r"\s+", " ", value).strip()[:limit]


NEWS_RELEVANCE = re.compile(
    r"\b(monetary policy|policy rate|interest rate|rate decision|rate statement|"
    r"inflation|consumer price|cpi|pce|price index|gdp|gross domestic product|"
    r"economic outlook|economic forecast|growth forecast|employment|unemployment|"
    r"labour market|labor market|wage|pay growth|business survey|pmi|"
    r"financial stability|financial conditions|exchange rate|foreign exchange|"
    r"currency|bank lending|credit conditions|minutes of the monetary policy|"
    r"monetary policy meeting|governor.*speech|speech.*governor)\b", re.I
)
def relevant_news(title, summary=""):
    text = (title or "") + " " + (summary or "")
    return bool(NEWS_RELEVANCE.search(text))

NEWS_HIGH = re.compile(r"\b(rate decision|policy rate|interest rate|monetary policy decision|inflation|consumer price|cpi|pce|gdp|gross domestic product|employment|unemployment|payroll|wage growth|minutes of the monetary policy)\b", re.I)
NEWS_MEDIUM = re.compile(r"\b(outlook|forecast|economic assessment|financial stability|financial conditions|credit conditions|business survey|pmi|governor|speech|testimony|bank lending|exchange rate)\b", re.I)
NEWS_HAWKISH = re.compile(r"\b(hawkish|tightening|raise[sd]? (?:the )?(?:policy )?rate|rate hike|increase[sd]? (?:the )?(?:policy )?rate|higher for longer|restrictive policy)\b", re.I)
NEWS_DOVISH = re.compile(r"\b(dovish|eased|easing|cut[s]? (?:the )?(?:policy )?rate|rate cut|lowered (?:the )?(?:policy )?rate|accommodative policy|monetary easing)\b", re.I)

def make_news_summary(title, description="", source="the central bank", currency=""):
    """Use the feed description; otherwise provide a cautious title-based digest."""
    title = clean_text(title, 220)
    description = clean_text(description, 500)
    if description and description.casefold().strip(". ") != title.casefold().strip(". "):
        return description[:360]
    text = title.lower()
    if re.search(r"rate decision|policy rate|interest rate|monetary policy", text): topic = "monetary policy and interest rates"
    elif re.search(r"inflation|consumer price|cpi|price index", text): topic = "inflation and price developments"
    elif re.search(r"gdp|gross domestic product|growth", text): topic = "economic growth"
    elif re.search(r"employment|unemployment|labour|labor|wage|payroll", text): topic = "employment and wages"
    elif re.search(r"financial stability|financial conditions|credit", text): topic = "financial conditions and stability"
    elif re.search(r"outlook|forecast|projection", text): topic = "the economic outlook"
    else: topic = "economic and central-bank developments"
    who = source or "The central bank"
    return f"{who} published an update concerning {topic}. The feed did not include a detailed explanation; open the original release for figures, context and policy implications."

def classify_news(title, summary=""):
    text = (title or "") + " " + (summary or "")
    impact = "High" if NEWS_HIGH.search(text) else "Medium" if NEWS_MEDIUM.search(text) else "Low"
    hawkish, dovish = bool(NEWS_HAWKISH.search(text)), bool(NEWS_DOVISH.search(text))
    if hawkish and not dovish:
        bias, direction = "Hawkish wording", "Potentially supportive"
    elif dovish and not hawkish:
        bias, direction = "Dovish wording", "Potentially negative"
    else:
        bias, direction = "No clear policy bias", "Context only"
    return impact, bias, direction

def event_key(currency, link, title, published_at):
    identity = link.strip() or (title.strip() + "|" + published_at)
    return hashlib.sha256((currency + "|" + identity).encode("utf-8")).hexdigest()[:24]


def fetch_world_bank(country, indicator):
    url = (
        "https://api.worldbank.org/v2/country/"
        + urllib.parse.quote(country)
        + "/indicator/"
        + urllib.parse.quote(indicator)
        + "?format=json&per_page=20"
    )
    payload = json.loads(fetch(url).decode("utf-8"))
    if not isinstance(payload, list) or len(payload) < 2 or not payload[1]:
        return []
    values = []
    for row in payload[1]:
        value = row.get("value")
        year = row.get("date")
        if value is not None and year:
            try:
                values.append({"year": int(year), "value": float(value)})
            except (TypeError, ValueError):
                pass
    return sorted(values, key=lambda x: x["year"], reverse=True)


def clamp(value, low=-5.0, high=5.0):
    return max(low, min(high, value))


def component_score(values, direction):
    # Compare the latest reading with up to five preceding observations at the same frequency.
    if len(values) < 3:
        return None
    latest = values[0]["value"]
    history = [x["value"] for x in values[1:6]]
    if len(history) < 2:
        return None
    baseline = statistics.median(history)
    dispersion = statistics.pstdev(history)
    if dispersion < 0.05:
        dispersion = max(abs(baseline) * 0.05, 0.25)
    delta = (latest - baseline) / dispersion
    if direction == "lower_is_better":
        delta = -delta
    # Smooth and cap extreme observations; output is a -5 to +5 component.
    return round(clamp(5.0 * math.tanh(delta / 2.0)), 2)



OECD_AREAS = {
    "USD": "USA", "EUR": "EA", "GBP": "GBR", "JPY": "JPN",
    "CHF": "CHE", "CAD": "CAN", "AUD": "AUS", "NZD": "NZL",
}

def fetch_oecd_csv(url):
    raw = fetch(url).decode("utf-8-sig")
    return list(csv.DictReader(io.StringIO(raw)))

def latest_oecd_rows(rows):
    grouped = {}
    for row in rows:
        area = (row.get("REF_AREA") or row.get("Reference area") or "").strip()
        period = (row.get("TIME_PERIOD") or row.get("Time period") or "").strip()
        raw_value = row.get("OBS_VALUE") or row.get("Observation value") or ""
        try:
            value = float(raw_value)
        except (TypeError, ValueError):
            continue
        if not area or not period:
            continue
        grouped.setdefault(area, []).append({"period": period, "value": value})
    return {
        area: sorted(values, key=lambda x: x["period"])[-6:][::-1]
        for area, values in grouped.items()
    }

def fetch_us_bls_cpi():
    """Fetch official monthly U.S. CPI-U index and calculate 12-month inflation."""
    body = json.dumps({
        "seriesid": ["CUUR0000SA0"],
        "startyear": str(now.year - 2),
        "endyear": str(now.year),
    }).encode("utf-8")
    req = urllib.request.Request(
        "https://api.bls.gov/publicAPI/v2/timeseries/data/",
        data=body,
        headers={"Content-Type": "application/json", "User-Agent": "MacroPulseFXDashboard/3.5"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if payload.get("status") != "REQUEST_SUCCEEDED":
        raise RuntimeError("BLS API did not return REQUEST_SUCCEEDED")
    observations = {}
    series = payload.get("Results", {}).get("series", [])
    for item in (series[0].get("data", []) if series else []):
        period = item.get("period", "")
        if not period.startswith("M") or period == "M13":
            continue
        try:
            year = int(item["year"])
            month = int(period[1:])
            observations[(year, month)] = float(item["value"])
        except (KeyError, TypeError, ValueError):
            continue
    yoy = []
    for (year, month), value in observations.items():
        prior = observations.get((year - 1, month))
        if prior:
            yoy.append({"period": f"{year:04d}-{month:02d}", "value": (value / prior - 1.0) * 100.0})
    return sorted(yoy, key=lambda x: x["period"], reverse=True)[:6]

def fetch_eurostat_hicp(geo_code="EA21"):
    """Fetch euro-area monthly HICP annual rate of change from Eurostat."""
    url = (
        "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/prc_hicp_minr"
        f"?format=JSON&lang=EN&freq=M&coicop18=TOTAL&unit=RCH_A&geo={geo_code}&lastTimePeriod=12"
    )
    payload = json.loads(fetch(url).decode("utf-8"))
    time_index = payload.get("dimension", {}).get("time", {}).get("category", {}).get("index", {})
    values = payload.get("value", {})
    observations = []
    for period, index in time_index.items():
        raw = values.get(str(index)) if isinstance(values, dict) else (values[index] if index < len(values) else None)
        try:
            observations.append({"period": period, "value": float(raw)})
        except (TypeError, ValueError):
            continue
    return sorted(observations, key=lambda x: x["period"], reverse=True)[:6]


OECD_HIGH_FREQUENCY_CACHE = None

def fetch_oecd_high_frequency():
    """Return latest comparable monthly/quarterly CPI and quarterly real GDP YoY."""
    global OECD_HIGH_FREQUENCY_CACHE
    if OECD_HIGH_FREQUENCY_CACHE is not None:
        return OECD_HIGH_FREQUENCY_CACHE
    base = "https://sdmx.oecd.org/public/rest/data/"
    monthly_areas = "+".join(OECD_AREAS[c] for c in CURRENCIES if c not in ("AUD", "NZD", "EUR", "JPY"))
    quarterly_areas = "+".join(OECD_AREAS[c] for c in ("AUD", "NZD"))
    cpi_monthly_url = (
        base + "OECD.SDD.TPS,DSD_PRICES@DF_PRICES_ALL,1.0/"
        + monthly_areas + ".M.N.CPI.PA._T.N.GY"
        + "?startPeriod=2024-01&dimensionAtObservation=AllDimensions&format=csvfilewithlabels"
    )
    cpi_quarterly_url = (
        base + "OECD.SDD.TPS,DSD_PRICES@DF_PRICES_ALL,1.0/"
        + quarterly_areas + ".Q.N.CPI.PA._T.N.GY"
        + "?startPeriod=2024-Q1&dimensionAtObservation=AllDimensions&format=csvfilewithlabels"
    )
    japan_cpi_url = (
        base + "OECD.SDD.TPS,DSD_PRICES_COICOP2018@DF_PRICES_C2018_ALL,1.0/"
        + "CHE+JPN.M.N.CPI.PA._T.N.GY"
        + "?startPeriod=2024-01&dimensionAtObservation=AllDimensions&format=csvfilewithlabels"
    )
    euro_cpi_url = (
        base + "OECD.SDD.TPS,DSD_PRICES@DF_PRICES_HICP,/"
        + ".M.HICP.CPI.PA._T.N.GY"
        + "?startPeriod=2024-01&dimensionAtObservation=AllDimensions&format=csvfilewithlabels"
    )
    gdp_url = (
        base + "OECD.SDD.NAD,DSD_NAMAIN1@DF_QNA_EXPENDITURE_GROWTH_OECD,1.1/"
        + "Q.....B1GQ......GY."
        + "?startPeriod=2024-Q1&dimensionAtObservation=AllDimensions&format=csvfilewithlabels"
    )
    unemployment_url = (
        base + "OECD.SDD.TPS,DSD_LFS@DF_IALFS_UNE_M,1.0/"
        + "+".join(OECD_AREAS[c] for c in CURRENCIES)
        + "..._Z.Y._T.Y_GE15..M"
        + "?startPeriod=2024-01&dimensionAtObservation=AllDimensions&format=csvfilewithlabels"
    )
    result = {"inflation": {}, "gdp_growth": {}, "unemployment": {}, "errors": []}
    for label, url in (("monthly CPI", cpi_monthly_url), ("quarterly CPI", cpi_quarterly_url), ("COICOP 2018 CPI", japan_cpi_url), ("Euro area CPI", euro_cpi_url), ("quarterly GDP", gdp_url), ("monthly unemployment", unemployment_url)):
        try:
            rows = fetch_oecd_csv(url)
            parsed = latest_oecd_rows(rows)
            if label.endswith("CPI"):
                result["inflation"].update(parsed)
            elif label == "quarterly GDP":
                result["gdp_growth"].update(parsed)
            else:
                result["unemployment"].update(parsed)
            print("OECD", label, "rows:", len(rows), "areas:", len(parsed), "codes:", sorted(parsed))
        except Exception as error:
            result["errors"].append(label + ": " + str(error)[:180])
            print("OECD", label, "unavailable:", str(error)[:180])
    try:
        result["inflation"]["USA"] = fetch_us_bls_cpi()
        print("BLS U.S. CPI observations:", len(result["inflation"]["USA"]))
    except Exception as error:
        result["errors"].append("U.S. BLS CPI: " + str(error)[:180])
        print("BLS U.S. CPI unavailable:", str(error)[:180])
    try:
        result["inflation"]["EA20"] = fetch_eurostat_hicp()
        print("Eurostat euro-area HICP observations:", len(result["inflation"]["EA20"]))
    except Exception as error:
        result["errors"].append("Eurostat HICP: " + str(error)[:180])
        print("Eurostat HICP unavailable:", str(error)[:180])
    try:
        result["inflation"]["CHE"] = fetch_eurostat_hicp("CH")
        print("Eurostat Swiss HICP observations:", len(result["inflation"]["CHE"]))
    except Exception as error:
        result["errors"].append("Eurostat Swiss HICP: " + str(error)[:180])
        print("Eurostat Swiss HICP unavailable:", str(error)[:180])
    OECD_HIGH_FREQUENCY_CACHE = result
    return result

def fetch_abs_unemployment():
    """Fetch the latest Australian seasonally-adjusted unemployment rate from ABS."""
    url = "https://www.abs.gov.au/statistics/labour/employment-and-unemployment/labour-force-australia/latest-release"
    page = fetch(url).decode("utf-8", errors="replace")
    text = clean_text(page, 2000000)
    match = re.search(r"unemployment rate increased\s+(?:by\s+[0-9.]+\s*pts?\s+)?to\s+([0-9.]+)\s*%", text, re.I)
    if not match:
        match = re.search(r"unemployment rate.{0,100}?([0-9.]+)\s*per cent", text, re.I)
    if not match:
        raise RuntimeError("ABS latest release did not expose a parsable unemployment rate")
    period_match = re.search(r"Labour Force, Australia,\s*([A-Za-z]+\s+20[0-9]{2})", text, re.I)
    period = period_match.group(1) if period_match else "Latest ABS release"
    employment_match = re.search(r"employment\s+(increased|decreased)\s+by\s+([0-9,]+)\s+people", text, re.I)
    employment_change = None
    if employment_match:
        employment_change = float(employment_match.group(2).replace(",", "")) / 1000.0
        if employment_match.group(1).lower() == "decreased":
            employment_change *= -1
    release_match = re.search(r"Released\s+(\d{1,2}/\d{1,2}/20\d{2})", text, re.I)
    release_date = None
    if release_match:
        release_date = datetime.datetime.strptime(release_match.group(1), "%d/%m/%Y").date().isoformat()
    return {
        "period": period, "value": float(match.group(1)),
        "employment_change": employment_change, "release_date": release_date,
        "source": "Australian Bureau of Statistics", "url": url
    }

def build_currency(code, country, country_name):
    metrics = {}
    indicator_sources = []
    errors = []
    for key, (indicator, label) in INDICATORS.items():
        try:
            observations = fetch_world_bank(country, indicator)
            metrics[key] = {
                "value": observations[0]["value"] if observations else None,
                "year": observations[0]["year"] if observations else None,
                "history": observations[:6],
                "score": component_score(
                    observations,
                    "lower_is_better" if key in ("inflation", "unemployment") else "higher_is_better",
                ),
                "label": label,
                "source": "World Bank",
                "url": f"https://data.worldbank.org/indicator/{indicator}?locations={country}",
            }
            if not observations:
                errors.append(key + ": no observations")
        except Exception as error:
            metrics[key] = {
                "value": None, "year": None, "history": [], "score": None,
                "label": label, "source": "World Bank",
                "url": f"https://data.worldbank.org/indicator/{indicator}?locations={country}",
            }
            errors.append(key + ": " + str(error)[:120])

    # Prefer current OECD high-frequency readings. Retain World Bank annual series only
    # as a clearly dated fallback when OECD does not yet publish an observation.
    high_frequency = fetch_oecd_high_frequency()
    area = OECD_AREAS[code]
    for key in ("inflation", "gdp_growth", "unemployment"):
        lookup_area = "EA20" if key == "inflation" and code == "EUR" else area
        observations = high_frequency[key].get(lookup_area, [])
        if key == "gdp_growth" and code == "EUR" and not observations:
            observations = high_frequency[key].get("EA", [])
        if observations:
            latest = observations[0]
            metrics[key] = {
                "value": latest["value"],
                "period": latest["period"],
                "year": int(latest["period"][:4]),
                "history": observations,
                "score": component_score(observations, "lower_is_better" if key == "inflation" else "higher_is_better"),
                "label": {"inflation": "CPI inflation, year-on-year (%)", "gdp_growth": "Real GDP growth, year-on-year (%)", "unemployment": "Unemployment rate, seasonally adjusted (%)"}[key],
                "source": "BLS" if key == "inflation" and code == "USD" else "Eurostat" if key == "inflation" and code in ("EUR", "CHF") else "OECD",
                "url": "https://www.bls.gov/cpi/" if key == "inflation" and code == "USD" else "https://ec.europa.eu/eurostat/databrowser/view/prc_hicp_minr/default/table?lang=en" if key == "inflation" and code in ("EUR", "CHF") else "https://data-explorer.oecd.org/",
            }

    # Policy rates are decision-date snapshots; macro indicators come from
    # dated BLS / Eurostat / OECD series above, with World Bank annual fallbacks.
    # Policy rates remain dated decision snapshots in POLICY_RATES above.

    # Prefer Australia's latest national ABS labour-force release to the
    # harmonised OECD series, and retain the official monthly employment change.
    abs_employment_change = None
    abs_release_date = None
    abs_employment_period = None
    if code == "AUD":
        try:
            abs_latest = fetch_abs_unemployment()
            abs_employment_change = abs_latest.get("employment_change")
            abs_release_date = abs_latest.get("release_date")
            abs_employment_period = abs_latest.get("period")
            prior_history = metrics["unemployment"].get("history", [])
            combined = [abs_latest] + [x for x in prior_history if x.get("period") != abs_latest["period"]]
            combined = sorted(combined, key=lambda x: x["period"], reverse=True)[:6]
            metrics["unemployment"] = {
                "value": abs_latest["value"], "period": abs_latest["period"],
                "year": int(abs_latest["period"][-4:]) if re.search(r"20[0-9]{2}$", abs_latest["period"]) else None,
                "history": combined, "score": component_score(combined, "lower_is_better"),
                "label": "Unemployment rate, seasonally adjusted (%)",
                "source": abs_latest["source"], "url": abs_latest["url"],
            }
        except Exception as error:
            errors.append("ABS unemployment: " + str(error)[:160])

    available = [(key, metrics[key]["score"], WEIGHTS[key]) for key in WEIGHTS if metrics[key]["score"] is not None]
    score = None
    if available:
        score = round(sum(s * w for _, s, w in available) / sum(w for _, _, w in available), 2)

    years = [m["year"] for m in metrics.values() if m["year"] is not None]
    latest_year = min(years) if years else None
    if len(available) == 3 and latest_year is not None:
        confidence = "Medium"
    elif len(available) >= 2:
        confidence = "Low"
    else:
        confidence = "Low"

    return {
        "code": code,
        "score": score,
        "confidence": confidence,
        "data_status": f"Partial · {len(available)}/3 scored series · unemployment: {metrics['unemployment'].get('source', 'unknown')} ({metrics['unemployment'].get('period', metrics['unemployment'].get('year', 'period unavailable'))})",
        "country_proxy": country_name,
        "data_year": latest_year,
        "policy_rate": POLICY_RATES[code]["value"],
        "policy_rate_display": POLICY_RATES[code]["display"],
        "policy_rate_basis": POLICY_RATES[code]["basis"],
        "policy_rate_as_of": POLICY_RATES[code]["as_of"],
        "policy_rate_source": POLICY_RATES[code]["url"],
        "inflation": metrics["inflation"]["value"],
        "inflation_year": metrics["inflation"]["year"],
        "inflation_period": metrics["inflation"].get("period", str(metrics["inflation"]["year"]) if metrics["inflation"]["year"] else None),
        "gdp_growth": metrics["gdp_growth"]["value"],
        "gdp_growth_year": metrics["gdp_growth"]["year"],
        "gdp_growth_period": metrics["gdp_growth"].get("period", str(metrics["gdp_growth"]["year"]) if metrics["gdp_growth"]["year"] else None),
        "unemployment": metrics["unemployment"]["value"],
        "unemployment_year": metrics["unemployment"]["year"],
        "unemployment_period": metrics["unemployment"].get("period", str(metrics["unemployment"]["year"]) if metrics["unemployment"]["year"] else None),
        "unemployment_source": metrics["unemployment"].get("source"),
        "unemployment_source_url": metrics["unemployment"].get("url"),
        "abs_employment_change_k": abs_employment_change if code == "AUD" else None,
        "abs_employment_release_date": abs_release_date if code == "AUD" else None,
        "abs_employment_period": abs_employment_period if code == "AUD" else None,
        "metrics": metrics,
        "component_weights_available": {key: WEIGHTS[key] for key, _, _ in available},
        "available_weight_pct": sum(w for _, _, w in available),
        "summary": (
            f"Partial macro score based on {len(available)} of 3 macro indicators; "
            "policy-rate outlook and market expectations are not yet included."
        ),
        "errors": errors,
    }


def parse_ff_datetime(date_value, time_value):
    """Forex Factory weekly XML dates/times are supplied in its calendar export timezone."""
    date_value = clean_text(date_value, 40)
    time_value = clean_text(time_value, 40).replace(" ", "").lower()
    parsed_date = None
    for fmt in ("%m-%d-%Y", "%Y-%m-%d", "%b %d %Y"):
        try:
            parsed_date = datetime.datetime.strptime(date_value, fmt).date()
            break
        except ValueError:
            pass
    if parsed_date is None:
        return None, None
    if not time_value or time_value in ("tentative", " allday", "allday", "dayx", "tbd"):
        local_dt = datetime.datetime.combine(parsed_date, datetime.time(0, 0), FF_CALENDAR_TZ)
        return local_dt.astimezone(UTC), "Time not specified"
    for fmt in ("%I:%M%p", "%I%p"):
        try:
            clock = datetime.datetime.strptime(time_value, fmt).time()
            local_dt = datetime.datetime.combine(parsed_date, clock, FF_CALENDAR_TZ)
            return local_dt.astimezone(UTC), time_value
        except ValueError:
            pass
    return None, None


# Preserve prior 90-day releases when RSS feeds rotate or fail.
previous_events = []
if DATA_PATH.exists():
    try:
        previous_events = json.loads(DATA_PATH.read_text(encoding="utf-8")).get("events", [])
    except Exception:
        previous_events = []

events_by_id = {}
for event in previous_events:
    published = parse_date(event.get("published_at") or event.get("time"))
    if published and cutoff <= published <= now + datetime.timedelta(days=(8 if event.get("source") == "Forex Factory" else 1)):
        event["published_at"] = published.isoformat()
        event["time"] = published.isoformat()
        event.setdefault("event_id", event_key(event.get("currency", ""), event.get("url", ""), event.get("title", ""), published.isoformat()))
        events_by_id[event["event_id"]] = event

news_sources = []
for name, url, currency in FEEDS:
    status, feed_count, added_count = "unavailable", 0, 0
    try:
        root = ET.fromstring(fetch(url))
        status = "ok"
        items = root.findall(".//item")
        atom = False
        if not items:
            ns = {"a": "http://www.w3.org/2005/Atom"}
            items = root.findall(".//a:entry", ns)
            atom = True
        for item in items:
            def get(tag):
                element = item.find(tag)
                return "".join(element.itertext()).strip() if element is not None else ""
            title = get("title")
            if atom:
                published_raw = get("{http://www.w3.org/2005/Atom}published") or get("{http://www.w3.org/2005/Atom}updated")
                link_element = item.find("{http://www.w3.org/2005/Atom}link")
                link = link_element.attrib.get("href", "") if link_element is not None else ""
                description = get("{http://www.w3.org/2005/Atom}summary")
            else:
                published_raw = get("pubDate") or get("published") or get("date")
                link, description = get("link"), get("description") or get("summary")
            published = parse_date(published_raw)
            if not title or not published or not (cutoff <= published <= now + datetime.timedelta(days=1)):
                continue
            feed_count += 1
            published_iso = published.isoformat()
            eid = event_key(currency, link, title, published_iso)
            if eid not in events_by_id:
                events_by_id[eid] = {
                    "event_id": eid, "currency": currency, "title": clean_text(title, 220),
                    "summary": make_news_summary(title, description, name, currency), "url": link or url,
                    "time": published_iso, "published_at": published_iso, "source": name,
                }
                added_count += 1
    except Exception as error:
        status = "error: " + str(error)[:160]
    news_sources.append({
        "name": name, "url": url, "status": status, "checked_at": now.isoformat(),
        "dated_releases_in_feed_90d": feed_count, "new_releases_added": added_count,
    })

# Import scheduled macroeconomic releases from Forex Factory's weekly XML export.
ff_status, ff_count, ff_added = "unavailable", 0, 0
try:
    ff_root = ET.fromstring(fetch(FF_CALENDAR_URL))
    ff_status = "ok"
    for item in ff_root.findall(".//event"):
        def ff_get(tag):
            element = item.find(tag)
            return "".join(element.itertext()).strip() if element is not None else ""
        currency = clean_text(ff_get("country"), 8).upper()
        if currency not in CURRENCIES:
            continue
        title = clean_text(ff_get("title"), 220)
        scheduled, source_time = parse_ff_datetime(ff_get("date"), ff_get("time"))
        if not title or scheduled is None:
            continue
        if not (cutoff <= scheduled <= now + datetime.timedelta(days=8)):
            continue
        impact = clean_text(ff_get("impact"), 20).title()
        if impact not in ("High", "Medium", "Low"):
            continue
        url = clean_text(ff_get("url"), 500) or "https://www.forexfactory.com/calendar"
        actual = clean_text(ff_get("actual"), 60)
        forecast = clean_text(ff_get("forecast"), 60)
        previous = clean_text(ff_get("previous"), 60)
        scheduled_iso = scheduled.isoformat()
        eid = event_key(currency, url, title, scheduled_iso)
        summary_parts = [f"{impact}-impact scheduled economic release."]
        summary_parts.append("Actual: " + (actual if actual else "pending"))
        summary_parts.append("Forecast: " + (forecast if forecast else "not supplied"))
        summary_parts.append("Previous: " + (previous if previous else "not supplied"))
        event = {
            "event_id": eid, "currency": currency, "title": title,
            "summary": " ".join(summary_parts), "url": url,
            "time": scheduled_iso, "published_at": scheduled_iso,
            "source": "Forex Factory", "impact": impact,
            "actual": actual or None, "forecast": forecast or None,
            "previous": previous or None, "calendar_time_label": source_time,
            "event_type": "economic_calendar",
        }
        # Preserve published values already captured in an earlier snapshot.
        # Some calendar refreshes temporarily return blank actual/forecast/previous
        # fields after a release; never let an empty refresh erase known figures.
        prior = events_by_id.get(eid, {})
        for field in ("actual", "forecast", "previous"):
            if not event.get(field) and prior.get(field):
                event[field] = prior[field]
        events_by_id[eid] = event
        ff_count += 1
        ff_added += 1
except Exception as error:
    ff_status = "error: " + str(error)[:160]

# Secondary calendar verification: scrape Forex Factory's rendered weekly calendar.
# The XML export can retain forecasts while leaving actuals blank after release.
class FFCalendarHTMLParser(HTMLParser):
    CELL_FIELDS = {
        "calendar__actual": "actual",
        "calendar__forecast": "forecast",
        "calendar__previous": "previous",
    }
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows, self.row, self.cell_class, self.cell_text = [], None, None, []
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "tr" and (a.get("data-eventid") or "calendar__row" in (a.get("class") or "")):
            self.row = {"currency": (a.get("data-country") or "").upper(),
                        "title": a.get("data-eventtitle") or "",
                        "datetime": a.get("data-datetime") or "",
                        "url": a.get("data-url") or ""}
        elif tag == "td" and self.row is not None:
            self.cell_class = a.get("class") or ""
            self.cell_text = []
    def handle_data(self, data):
        if self.row is not None and self.cell_class is not None:
            self.cell_text.append(data)
    def handle_endtag(self, tag):
        if tag == "td" and self.row is not None and self.cell_class is not None:
            value = clean_text(" ".join(self.cell_text), 80)
            for css, field in self.CELL_FIELDS.items():
                if css in self.cell_class.split():
                    if value:
                        self.row[field] = value
                    break
            self.cell_class, self.cell_text = None, []
        elif tag == "tr" and self.row is not None:
            if self.row.get("currency") and self.row.get("title"):
                self.rows.append(self.row)
            self.row = None

def normalized_event_title(value):
    return re.sub(r"[^a-z0-9]+", "", (value or "").lower())

html_calendar_pages = []
week_start = now.date() - datetime.timedelta(days=now.weekday())
for week_offset in (0, 7):
    monday = week_start - datetime.timedelta(days=week_offset)
    week_label = monday.strftime("%b%d.%Y").lower()
    page_url = "https://www.forexfactory.com/calendar?week=" + urllib.parse.quote(week_label)
    try:
        page = fetch(page_url).decode("utf-8", errors="replace")
        parser = FFCalendarHTMLParser()
        parser.feed(page)
        html_calendar_pages.extend(parser.rows)
    except Exception as error:
        print("Forex Factory HTML fallback unavailable for", week_label, ":", str(error)[:120])

html_fallback_updates = 0
for row in html_calendar_pages:
    currency = row.get("currency")
    title_key = normalized_event_title(row.get("title"))
    row_time = parse_date(row.get("datetime"))
    if currency not in CURRENCIES or not title_key:
        continue
    candidates = []
    for event in events_by_id.values():
        if event.get("source") != "Forex Factory" or event.get("currency") != currency:
            continue
        if normalized_event_title(event.get("title")) != title_key:
            continue
        event_time = parse_date(event.get("time"))
        if row_time and event_time and abs((row_time - event_time).total_seconds()) > 18 * 3600:
            continue
        candidates.append(event)
    if not candidates:
        continue
    target = candidates[0]
    changed = False
    for field in ("actual", "forecast", "previous"):
        value = row.get(field)
        if value and (not target.get(field) or field == "actual"):
            if target.get(field) != value:
                target[field] = value
                changed = True
    if changed:
        target["actual_source"] = "Forex Factory rendered calendar (secondary verification)"
        target["actual_verified_at"] = now.isoformat()
        html_fallback_updates += 1

news_sources.append({
    "name": "Forex Factory Economic Calendar",
    "url": FF_CALENDAR_URL,
    "status": ff_status,
    "checked_at": now.isoformat(),
    "events_in_rolling_window": ff_count,
    "new_or_updated_events": ff_added,
    "html_secondary_rows_checked": len(html_calendar_pages),
    "html_secondary_updates": html_fallback_updates,
    "timezone_basis": "America/New_York XML export; converted to UTC and displayed in SGT",
})

macro_sources = []
currencies = []
for code in CURRENCIES:
    country, country_name = WB_COUNTRIES[code]
    item = build_currency(code, country, country_name)
    currencies.append(item)
    macro_sources.append({
        "name": f"Official / OECD macro data · {country_name}",
        "url": "https://data-explorer.oecd.org/",
        "status": "ok" if item.get("unemployment_source") in ("OECD", "Australian Bureau of Statistics") and len([k for k in INDICATORS if item["metrics"][k]["value"] is not None]) == 3 else "partial",
        "checked_at": now.isoformat(),
        "data_year": item["data_year"],
        "indicators_available": sum(1 for k in INDICATORS if item["metrics"][k]["value"] is not None),
        "unemployment_period": item.get("unemployment_period"),
        "unemployment_source": item.get("unemployment_source"),
    })
# Enrich the Australian Employment Change calendar event from the official ABS
# release when its publication date matches the scheduled calendar event.
aud_snapshot = next((item for item in currencies if item.get("code") == "AUD"), {})
abs_change = aud_snapshot.get("abs_employment_change_k")
abs_release_date = aud_snapshot.get("abs_employment_release_date")
if abs_change is not None and abs_release_date:
    for event in events_by_id.values():
        event_date = (parse_date(event.get("time")) or now).date().isoformat()
        if (event.get("currency") == "AUD"
                and re.search(r"employment change", event.get("title", ""), re.I)
                and event_date == abs_release_date
                and not event.get("actual")):
            event["actual"] = f"{abs_change:+.1f}K"
            event["actual_source"] = "Australian Bureau of Statistics"
            event["summary"] = (event.get("summary", "") +
                                f" Official ABS actual: {abs_change:+.1f}K.")
            break

news_sources.append({
    "name": "OECD Monthly Unemployment Rates",
    "url": "https://data-explorer.oecd.org/s/2ai",
    "status": "ok" if all(c["metrics"]["unemployment"].get("source") in ("OECD", "Australian Bureau of Statistics") for c in currencies) else "partial",
    "checked_at": now.isoformat(),
    "currencies_covered": [c["code"] for c in currencies if c["metrics"]["unemployment"].get("source") in ("OECD", "Australian Bureau of Statistics")],
})
news_sources.append({
    "name": "Australian Bureau of Statistics · Labour Force",
    "url": "https://www.abs.gov.au/statistics/labour/employment-and-unemployment/labour-force-australia/latest-release",
    "status": "ok" if next(c for c in currencies if c["code"] == "AUD")["metrics"]["unemployment"].get("source") == "Australian Bureau of Statistics" else "fallback",
    "checked_at": now.isoformat(),
    "reference_period": next(c for c in currencies if c["code"] == "AUD").get("unemployment_period"),
})


# V4 cross-sectional relative macro score. Economic surprises remain unavailable until
# reliable consensus-versus-actual data is connected; missing inputs are never fabricated.
INFLATION_TARGETS = {"USD": 2.0, "EUR": 2.0, "GBP": 2.0, "JPY": 2.0,
                     "CHF": 2.0, "CAD": 2.0, "AUD": 2.5, "NZD": 2.0}
V4_WEIGHTS = {"policy_rate_level": 30.0, "inflation_vs_target": 15.0,
              "gdp_growth": 20.0, "employment": 15.0, "economic_surprises": 20.0}

def robust_relative_scores(values):
    valid = {k: float(v) for k, v in values.items() if v is not None}
    if len(valid) < 3:
        return {}
    sample = list(valid.values())
    center = statistics.median(sample)
    mad = statistics.median([abs(x - center) for x in sample])
    scale = 1.4826 * mad
    if scale < 1e-9:
        scale = statistics.pstdev(sample)
    if scale < 1e-9:
        return {k: 0.0 for k in valid}
    return {k: round(clamp(((v - center) / scale) * 1.75), 2) for k, v in valid.items()}

def apply_v4_scores(items):
    # Exclude annual World Bank fallback observations from relative scoring.
    # They may be useful as historical context, but are too stale for current FX
    # momentum. Missing high-frequency observations reduce coverage rather than
    # silently making an old annual figure look current.
    def current_series_value(currency, key, value_key):
        metric = (currency.get("metrics") or {}).get(key) or {}
        if metric.get("source") == "World Bank":
            return None
        return metric.get(value_key)

    raw = {
        "policy_rate_level": {c["code"]: c.get("policy_rate") for c in items},
        "inflation_vs_target": {
            c["code"]: -abs(float(current_series_value(c, "inflation", "value")) - INFLATION_TARGETS[c["code"]])
            if current_series_value(c, "inflation", "value") is not None else None for c in items
        },
        "gdp_growth": {
            c["code"]: current_series_value(c, "gdp_growth", "value") for c in items
        },
        "employment": {
            c["code"]: -float(current_series_value(c, "unemployment", "value"))
            if current_series_value(c, "unemployment", "value") is not None else None
            for c in items
        },
    }
    component_scores = {name: robust_relative_scores(values) for name, values in raw.items()}
    for c in items:
        code = c["code"]
        parts = {name: component_scores.get(name, {}).get(code) for name in V4_WEIGHTS}
        weighted = sum(parts[name] * weight for name, weight in V4_WEIGHTS.items()
                       if parts.get(name) is not None)
        available_weight = sum(weight for name, weight in V4_WEIGHTS.items()
                               if parts.get(name) is not None)
        c["score"] = round(weighted / available_weight, 2) if available_weight else None
        c["score_components"] = parts
        c["component_weights_available"] = {
            name: V4_WEIGHTS[name] for name, value in parts.items() if value is not None
        }
        c["available_weight_pct"] = available_weight
        c["confidence"] = "Low" if available_weight < 100 else "Medium"
        unemployment_source = c.get("unemployment_source", "unknown")
        unemployment_period = c.get("unemployment_period") or c.get("unemployment_year") or "period unavailable"
        unemployment_freshness = ("annual fallback · stale for short-term analysis"
                                  if unemployment_source == "World Bank"
                                  else "latest high-frequency source captured")
        c["data_status"] = (f"Provisional · {int(available_weight)}% model weight covered · "
                            f"unemployment {unemployment_freshness} ({unemployment_period}) · "
                            "economic-surprise data not connected")
        c["summary"] = ("Relative macro score across the eight tracked currencies. "
                        "Policy-rate level is a carry proxy, not an expected policy path; "
                        "economic surprises are excluded until consensus data is available.")
        for metric_key, component_key in (("inflation", "inflation_vs_target"),
                                          ("gdp_growth", "gdp_growth"),
                                          ("unemployment", "employment")):
            if metric_key in c.get("metrics", {}):
                c["metrics"][metric_key]["score"] = parts.get(component_key)
    return items

currencies = apply_v4_scores(currencies)

events = list(events_by_id.values())

# Official Bank of Canada policy decision fallback.
# The BoC press-release RSS endpoint has returned HTTP 403, so explicitly
# preserve the verified 9-Dec-2026 decision until the feed/API path is restored.
boc_decision = {
    "event_id": "boc-policy-rate-decision-2026-12-09",
    "currency": "CAD",
    "title": "Bank of Canada raises policy rate to 2.75%",
    "summary": "Official policy decision: the Bank of Canada raised the target for the overnight rate by 25 basis points from 2.50% to 2.75% on 9 December 2026. The Bank said inflation remains too high and cost pressures elevated, while economic activity has been stronger than expected. It removed the previous statement's explicit signal that further increases might be needed; future decisions depend on incoming growth and inflation data.",
    "url": "https://www.bankofcanada.ca/2026/12/fad-press-release-2026-12-09/",
    "time": "2026-12-09T14:45:00+00:00",
    "published_at": "2026-12-09T14:45:00+00:00",
    "source": "Bank of Canada",
    "event_type": "central_bank_policy",
    "impact": "High",
    "verification_source": "https://www.bankofcanada.ca/2026/12/fad-press-release-2026-12-09/",
}
events_by_id[boc_decision["event_id"]] = boc_decision

# Official Federal Reserve policy decision fallback. The 9-Dec-2026 FOMC
# statement raised the target range to 4.00%-4.25%.
fed_decision = {
    "event_id": "fed-policy-rate-decision-2026-12-09",
    "currency": "USD",
    "title": "Federal Reserve raises federal funds target range to 4.00%-4.25%",
    "summary": "Official FOMC decision: on 9 December 2026, the Federal Reserve raised the federal funds target range by 25 basis points to 4.00%-4.25%. The Committee said economic activity is expanding at a strong pace, domestic spending is resilient and inflation remains elevated. The decision reinforces a restrictive, inflation-focused policy stance.",
    "url": "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261209a.htm",
    "time": "2026-12-09T19:00:00+00:00",
    "published_at": "2026-12-09T19:00:00+00:00",
    "source": "Federal Reserve",
    "event_type": "central_bank_policy",
    "impact": "High",
    "bias": "Hawkish tightening",
    "direction": "Potentially supportive",
    "verification_source": "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261209a.htm",
}
events_by_id[fed_decision["event_id"]] = fed_decision

# Official Reserve Bank of New Zealand policy decision fallback. The 9-Dec-2026
# Monetary Policy Committee increased the OCR by 25 basis points to 3.00%.
rbnz_decision = {
    "event_id": "rbnz-policy-rate-decision-2026-12-09",
    "currency": "NZD",
    "title": "Reserve Bank of New Zealand raises OCR to 3.00%",
    "summary": "Official RBNZ decision: on 9 December 2026, the Monetary Policy Committee increased the Official Cash Rate by 25 basis points to 3.00%. The Bank cited elevated near-term inflation risks and judged that further increases are likely to be required; timing and extent depend on the medium-term inflation outlook.",
    "url": "https://www.rbnz.govt.nz/monetary-policy/about-monetary-policy/the-official-cash-rate",
    "time": "2026-12-09T01:00:00+00:00",
    "published_at": "2026-12-09T01:00:00+00:00",
    "source": "Reserve Bank of New Zealand",
    "event_type": "central_bank_policy",
    "impact": "High",
    "bias": "Hawkish tightening",
    "direction": "Potentially supportive",
    "verification_source": "https://www.rbnz.govt.nz/monetary-policy/about-monetary-policy/the-official-cash-rate",
}
events_by_id[rbnz_decision["event_id"]] = rbnz_decision

# Official Reserve Bank of Australia December decision fallback. The Board
# held the cash rate at 4.85% on 8-Dec; the rate remained effective 9-Dec.
rba_decision = {
    "event_id": "rba-policy-rate-decision-2026-12-08",
    "currency": "AUD",
    "title": "Reserve Bank of Australia holds cash rate at 4.85%",
    "summary": "Official RBA decision: on 8 December 2026, the Board unanimously held the cash rate target at 4.85%. Inflation remains elevated and broad-based, while demand for labour has eased. The Board judged that financial conditions should remain restrictive for a time; future decisions depend on the data and evolving outlook.",
    "url": "https://www.rba.gov.au/media-releases/2026/mr-26-33.html",
    "time": "2026-12-08T03:30:00+00:00",
    "published_at": "2026-12-08T03:30:00+00:00",
    "source": "Reserve Bank of Australia",
    "event_type": "central_bank_policy",
    "impact": "High",
    "bias": "Restrictive hold",
    "direction": "Supportive but conditional",
    "verification_source": "https://www.rba.gov.au/media-releases/2026/mr-26-33.html",
}
events_by_id[rba_decision["event_id"]] = rba_decision
events = list(events_by_id.values())

# Verified correction for the 13-Nov-2026 US Core PPI release.
# Forex Factory's weekly XML can omit the published actual and retain a stale
# previous value. Confirmed against the BLS release and the published calendar:
# Actual 0.3%, consensus 0.3%, revised previous 0.8%; release at 08:30 ET
# (13:30 UTC / 21:30 Singapore time). Keep this correction through feed refreshes.
for event in events:
    if (event.get("currency") == "USD"
            and (event.get("title") or "").strip().lower() == "core ppi m/m"
            and (event.get("time") or "").startswith("2026-11-13")):
        event["time"] = "2026-11-13T13:30:00+00:00"
        event["published_at"] = event["time"]
        event["actual"] = "0.3%"
        event["forecast"] = "0.3%"
        event["previous"] = "0.8%"
        event["summary"] = "High-impact scheduled economic release. Actual: 0.3% Forecast: 0.3% Previous: 0.8%"
        event["verification_source"] = "https://www.bls.gov/news.release/ppi.nr0.htm"

# Official-source corrections for the 12-Nov-2026 UK GDP and 16-Nov-2026
# euro-area industrial production releases. Forex Factory XML may omit actuals
# and can retain unrevised previous values.
for event in events:
    title = (event.get("title") or "").strip().lower()
    stamp = event.get("time") or ""
    if event.get("currency") == "EUR" and title == "industrial production m/m" and stamp.startswith("2026-11-16"):
        event["time"] = "2026-11-16T10:00:00+00:00"
        event["published_at"] = event["time"]
        event["actual"] = "0.2%"
        event["forecast"] = "0.3%"
        event["previous"] = "-0.5%"
        event["summary"] = "Low-impact scheduled economic release. Actual: 0.2% Forecast: 0.3% Previous: -0.5%"
        event["verification_source"] = "https://ec.europa.eu/eurostat/web/products-euro-indicators/w/4-16112026-ap"
    if event.get("currency") == "GBP" and title == "gdp m/m" and stamp.startswith("2026-11-12"):
        event["time"] = "2026-11-12T07:00:00+00:00"
        event["published_at"] = event["time"]
        event["actual"] = "0.2%"
        event["forecast"] = "0.0%"
        event["previous"] = "0.0%"
        event["summary"] = "High-impact scheduled economic release. Actual: 0.2% Forecast: 0.0% Previous: 0.0% (August revised)"
        event["verification_source"] = "https://www.ons.gov.uk/economy/grossdomesticproductgdp/bulletins/gdpmonthlyestimateuk/september2026"

# Verified release override: Conference Board November 2026 Consumer Confidence.
# The official release reports 103.3, with October revised to 91.9; the calendar
# consensus retained by Forex Factory is 92.4. Keep this correction across refreshes.
for event in events:
    if (event.get("currency") == "USD"
            and (event.get("title") or "").strip().lower() == "cb consumer confidence"
            and (event.get("time") or "").startswith("2026-11-24")):
        event["actual"] = "103.3"
        event["forecast"] = "92.4"
        event["previous"] = "91.9"
        event["actual_source"] = "The Conference Board · November 2026 release"
        event["verification_source"] = "https://www.conference-board.org/topics/consumer-confidence/"
        event["actual_verified_at"] = now.isoformat()
        event["summary"] = "Medium-impact scheduled economic release. Actual: 103.3 Forecast: 92.4 Previous: 91.9 (October revised)"
        break

for event in events:
    event["summary"] = make_news_summary(event.get("title", ""), event.get("summary", ""), event.get("source", "the central bank"), event.get("currency", ""))
    if event.get("source") == "Forex Factory":
        event["bias"] = "Scheduled data release"
        event["direction"] = "Compare actual vs forecast"
        event["impact"] = event.get("impact") or "Low"
    else:
        impact, bias, direction = classify_news(event.get("title", ""), event.get("summary", ""))
        event["impact"] = impact
        event["bias"] = bias
        event["direction"] = direction
def event_sort_key(event):
    stamp = parse_date(event.get("published_at") or event.get("time")) or datetime.datetime.min.replace(tzinfo=UTC)
    if event.get("source") == "Forex Factory":
        return (0 if stamp >= now else 2, stamp.timestamp() if stamp >= now else -stamp.timestamp())
    return (1, -stamp.timestamp())
events.sort(key=event_sort_key)

# Annotate structural scores when core inputs change versus the last snapshot.
# Use the official/calendar release date where available; otherwise disclose the
# source observation period rather than inventing a publication date.
previous_by_code = {c.get("code"): c for c in PREVIOUS_SNAPSHOT.get("currencies", [])}
input_keys = ("policy_rate", "inflation", "gdp_growth", "unemployment")
period_labels = {"policy_rate": "Policy rate", "inflation": "Inflation",
                 "gdp_growth": "GDP", "unemployment": "Employment"}
event_patterns = {
    "policy_rate": r"rate decision|monetary policy|official cash rate",
    "inflation": r"cpi|consumer price|inflation|pce|ppi",
    "gdp_growth": r"gdp|gross domestic product",
    "unemployment": r"employment|unemployment|payroll|jobless",
}
def latest_metric_period(currency, key):
    if key == "policy_rate":
        return currency.get("policy_rate_as_of")
    metric = currency.get("metrics", {}).get(key, {})
    history = metric.get("history") or []
    if history:
        return history[0].get("period") or history[0].get("year")
    return metric.get("period") or metric.get("year") or currency.get(key + "_year")

def latest_metric_value(currency, key):
    if key == "policy_rate":
        return currency.get("policy_rate")
    metric = currency.get("metrics", {}).get(key, {})
    history = metric.get("history") or []
    return history[0].get("value") if history else metric.get("value")

def changed_input_date(code, key, current):
    if key == "policy_rate":
        return current.get("policy_rate_as_of"), "release date"
    period = latest_metric_period(current, key)
    pattern = event_patterns[key]
    candidates = []
    for event in events:
        if event.get("currency") != code or event.get("source") != "Forex Factory":
            continue
        title = (event.get("title") or "").lower()
        stamp = parse_date(event.get("time"))
        if stamp and stamp <= now and event.get("actual") and re.search(pattern, title):
            candidates.append(stamp)
    if candidates:
        return max(candidates).date().isoformat(), "release date"
    return (str(period) if period is not None else None), "data period"

for current in currencies:
    code = current["code"]
    previous = previous_by_code.get(code)
    changed = []
    latest_dates = []
    if previous:
        for key in input_keys:
            old_value = previous.get(key)
            new_value = current.get(key)
            old_period = latest_metric_period(previous, key)
            new_period = latest_metric_period(current, key)
            old_latest_value = latest_metric_value(previous, key)
            new_latest_value = latest_metric_value(current, key)
            if old_value != new_value or old_period != new_period or old_latest_value != new_latest_value:
                date_value, date_kind = changed_input_date(code, key, current)
                changed.append(period_labels[key])
                if date_value:
                    latest_dates.append((date_value, date_kind, period_labels[key]))
        old_score, new_score = previous.get("score"), current.get("score")
        score_changed = old_score != new_score
        if changed:
            # A new core input can change the relative score even if rounded score
            # happens to remain the same; disclose the input refresh regardless.
            current["structural_update_status"] = "core_data_updated"
            current["structural_update_note"] = "Updated: " + ", ".join(changed)
            if latest_dates:
                current["structural_update_date"], current["structural_update_date_basis"], _ = sorted(latest_dates, key=lambda x: x[0])[-1]
            else:
                current["structural_update_date"] = None
                current["structural_update_date_basis"] = "date unavailable"
        elif score_changed:
            current["structural_update_status"] = "relative_score_changed"
            current["structural_update_note"] = "Relative score changed after peer-currency data updates"
            current["structural_update_date"] = now.date().isoformat()
            current["structural_update_date_basis"] = "snapshot date"
        else:
            current["structural_update_status"] = previous.get("structural_update_status", "no_core_data_change")
            current["structural_update_note"] = previous.get("structural_update_note", "No new core-data update")
            current["structural_update_date"] = previous.get("structural_update_date")
            current["structural_update_date_basis"] = previous.get("structural_update_date_basis")
        current["previous_structural_score"] = old_score
        current["structural_score_delta"] = (
            round(float(new_score) - float(old_score), 2)
            if new_score is not None and old_score is not None else None
        )
    else:
        current["structural_update_status"] = "baseline"
        current["structural_update_note"] = "Baseline recorded; awaiting next core-data change"
        current["structural_update_date"] = None
        current["structural_update_date_basis"] = "not yet available"
        current["previous_structural_score"] = None
        current["structural_score_delta"] = None


# V5 event-driven overlay. Only released events with numeric actual AND consensus
# forecast are scored. Missing forecasts/actuals and qualitative headlines are not guessed.
def parse_release_number(value):
    if value is None:
        return None
    raw = str(value).strip().replace(",", "")
    if not raw or raw.lower() in {"pending", "n/a", "na", "-", "—"}:
        return None
    match = re.search(r"[-+]?\d*\.?\d+", raw)
    if not match:
        return None
    number = float(match.group(0))
    suffix = raw[match.end():].strip().lower()
    if suffix.startswith("k"):
        number *= 1_000
    elif suffix.startswith("m"):
        number *= 1_000_000
    elif suffix.startswith("b"):
        number *= 1_000_000_000
    return number

def release_surprise_profile(title):
    t = (title or "").lower()
    if re.search(r"policy rate|interest rate decision|cash rate|bank rate|rate decision|official cash rate", t):
        return 1.0, 0.25, "hawkish rate surprise"
    if re.search(r"cpi|consumer price|inflation|pce|price index|producer price|ppi", t):
        return 1.0, 0.10, "inflation / policy-path surprise"
    if re.search(r"unemployment|jobless claims|initial claims|continuing claims", t):
        return -1.0, 0.10, "labour-market surprise"
    if re.search(r"non.?farm|payroll|employment change|employment data|wage|earnings|retail sales|gdp|gross domestic|pmi|industrial production|business confidence|consumer confidence|trade balance", t):
        scale = 50000 if re.search(r"non.?farm|payroll|employment change", t) else (1.0 if "pmi" in t or "confidence" in t else 0.20)
        return 1.0, scale, "growth / activity surprise"
    return None, None, "not scored: no reliable directional rule"

def build_event_surprise(event):
    actual = parse_release_number(event.get("actual"))
    forecast = parse_release_number(event.get("forecast"))
    direction, scale, label = release_surprise_profile(event.get("title", ""))
    event["surprise_score"] = None
    event["surprise_raw"] = None
    event["surprise_interpretation"] = label
    if actual is None or forecast is None or direction is None:
        return
    delta = actual - forecast
    raw_score = max(-5.0, min(5.0, (delta / scale) * direction))
    impact = {"High": 1.5, "Medium": 1.0, "Low": 0.5}.get(event.get("impact"), 0.5)
    event["surprise_raw"] = round(delta, 6)
    event["surprise_score"] = round(raw_score, 2)
    event["surprise_interpretation"] = (
        ("hawkish / currency-supportive" if raw_score > 0 else
         "dovish / currency-negative" if raw_score < 0 else "in line with consensus")
        + f" · {label} · actual {actual:g} vs forecast {forecast:g}"
    )
    event["_surprise_weight"] = impact

for event in events:
    build_event_surprise(event)

event_momentum = {code: [] for code in CURRENCIES}
for event in events:
    score = event.get("surprise_score")
    if score is None:
        continue
    stamp = parse_date(event.get("published_at") or event.get("time"))
    if stamp is None:
        continue
    age_hours = max(0.0, (now - stamp).total_seconds() / 3600.0)
    if age_hours > 168:
        continue
    decay = 0.5 ** (age_hours / 36.0)
    weight = event.get("_surprise_weight", 0.5) * decay
    event_momentum[event["currency"]].append((score, weight, stamp))

def build_fundamental_momentum(currency):
    """Estimate short-term macro direction from each currency's latest dated series."""
    signals, persistence_signals, labels = [], [], []
    for key in ("gdp_growth", "unemployment", "inflation"):
        metric = (currency.get("metrics") or {}).get(key) or {}
        history = metric.get("history") or []
        valid = sorted([x for x in history if x.get("value") is not None and x.get("period")],
                       key=lambda x: str(x["period"]), reverse=True)
        if len(valid) < 2:
            continue
        def directional_change(newer, older):
            if key == "gdp_growth":
                return newer - older
            if key == "unemployment":
                return older - newer
            target = INFLATION_TARGETS.get(currency.get("code"), 2.0)
            return abs(older - target) - abs(newer - target)
        delta = directional_change(float(valid[0]["value"]), float(valid[1]["value"]))
        if abs(delta) >= 1e-9:
            direction = 1 if delta > 0 else -1
            signals.append(direction)
            labels.append(key.replace("_", " ") + (" improving" if direction > 0 else " deteriorating"))
        for idx in range(min(3, len(valid) - 1)):
            change = directional_change(float(valid[idx]["value"]), float(valid[idx + 1]["value"]))
            if abs(change) >= 1e-9:
                persistence_signals.append(1 if change > 0 else -1)
    if len(signals) < 2:
        return None, "Insufficient dated trend series (need at least two)", "Unconfirmed", "Not enough comparable recent macro history"
    score = round((sum(signals) / len(signals)) * 2.5, 2)
    dominant = 1 if score > 0 else -1 if score < 0 else 0
    aligned = sum(1 for x in persistence_signals if x == dominant)
    total = len(persistence_signals)
    ratio = aligned / total if total else 0
    if total >= 4 and ratio >= 0.75:
        persistence = "Persistent · broadening"
    elif total >= 2 and ratio >= 0.60:
        persistence = "Building · repeated trend"
    elif total and ratio < 0.5:
        persistence = "Mixed · losing alignment"
    else:
        persistence = "Early · needs confirmation"
    detail = "; ".join(labels) + f" · {aligned}/{total} recent changes aligned"
    return score, "Trend from latest dated GDP, unemployment and inflation-vs-target series", persistence, detail

for currency in currencies:
    code = currency["code"]
    trend_score, trend_status, trend_persistence, trend_detail = build_fundamental_momentum(currency)
    currency["fundamental_trend_score"] = trend_score
    currency["fundamental_trend_status"] = trend_status
    currency["fundamental_trend_persistence"] = trend_persistence
    currency["fundamental_trend_detail"] = trend_detail
    observations = event_momentum[code]
    total_weight = sum(item[1] for item in observations)
    event_score = (
        round(sum(score * weight for score, weight, _ in observations) / total_weight, 2)
        if total_weight > 0 else None
    )
    currency["event_score"] = event_score
    currency["event_surprise_count"] = len(observations)
    currency["event_score_half_life_hours"] = 36
    currency["last_event_surprise_at"] = (
        max((stamp for _, _, stamp in observations)).isoformat() if observations else None
    )
    # Short-term score combines the structural backdrop, dated macro trend and
    # verified recent event surprises. Missing components are excluded and the
    # remaining weights are renormalised; qualitative headlines are context only.
    trend_score = currency.get("fundamental_trend_score")
    short_term_parts = [
        ("structural", currency.get("score"), 0.50),
        ("recent_macro_trend", trend_score, 0.25),
        ("verified_event_surprise", event_score, 0.25),
    ]
    available_parts = [(name, float(value), weight) for name, value, weight in short_term_parts
                       if value is not None]
    available_weight = sum(weight for _, _, weight in available_parts)
    currency["short_term_score"] = (
        round(sum(value * weight for _, value, weight in available_parts) / available_weight, 2)
        if available_weight > 0 else None
    )
    currency["short_term_score_components"] = {
        name: round(value, 2) for name, value, _ in available_parts
    }
    currency["short_term_score_weights"] = {
        name: round(weight / available_weight * 100, 1)
        for name, _, weight in available_parts
    } if available_weight > 0 else {}
    currency["short_term_score_status"] = (
        "Weighted structural + macro trend + verified event surprises; available weights renormalised"
        if available_weight > 0 else "Unavailable · no verified score components"
    )
    aligned = [item for item in observations if event_score is not None and item[0] * event_score > 0]
    aligned_count = len(aligned)
    span_hours = (
        (max(item[2] for item in aligned) - min(item[2] for item in aligned)).total_seconds() / 3600.0
        if aligned_count >= 2 else 0.0
    )
    latest_age_hours = (
        max(0.0, (now - max(item[2] for item in observations)).total_seconds() / 3600.0)
        if observations else None
    )
    if not observations:
        persistence = "Unconfirmed"
        persistence_detail = "No verified event surprise in the seven-day window"
    elif latest_age_hours is not None and latest_age_hours >= 72:
        persistence = "Fading"
        persistence_detail = f"Latest scored catalyst was {latest_age_hours:.0f}h ago; event impact decays with a 36h half-life"
    elif aligned_count >= 3 and span_hours >= 48:
        persistence = "Higher · repeated over time"
        persistence_detail = f"{aligned_count} aligned surprises across {span_hours:.0f}h"
    elif aligned_count >= 2:
        persistence = "Building · repeated catalysts"
        persistence_detail = f"{aligned_count} aligned surprises; observed span {span_hours:.0f}h"
    else:
        persistence = "Low · single / mixed catalyst"
        persistence_detail = f"{aligned_count} aligned surprise(s); latest catalyst {latest_age_hours:.0f}h ago"
    currency["momentum_persistence"] = persistence
    currency["momentum_persistence_detail"] = persistence_detail
    currency["momentum_aligned_count"] = aligned_count
    currency["momentum_latest_age_hours"] = round(latest_age_hours, 1) if latest_age_hours is not None else None

for event in events:
    event.pop("_surprise_weight", None)

# Keep a visible timestamp anchor even when the feed has not supplied a numeric
# actual-versus-forecast pair. Select the latest completed macro data release,
# not speeches, minutes, auctions or future calendar entries.
def is_macro_data_release(event):
    title = (event.get("title") or "").lower()
    excluded = ("speaks", "speech", "minutes", "auction", "holiday", "bank holiday",
                "financial stability report", "meeting statement")
    if any(word in title for word in excluded):
        return False
    return bool(re.search(
        r"cpi|ppi|pce|inflation|gdp|payroll|employment|unemployment|jobless|claims|"
        r"retail sales|industrial production|pmi|trade balance|wages|earnings|"
        r"consumer confidence|business confidence|housing starts|building permits|"
        r"durable goods|manufacturing sales|services index|price index",
        title
    ))

for currency in currencies:
    code = currency["code"]
    candidates = []
    for event in events:
        if event.get("currency") != code or event.get("source") != "Forex Factory":
            continue
        stamp = parse_date(event.get("time"))
        if stamp is None or stamp > now or not is_macro_data_release(event):
            continue
        candidates.append((stamp, event))
    candidates.sort(key=lambda item: item[0], reverse=True)
    # Prefer a medium/high-impact macro release over a low-impact survey or
    # secondary indicator; fall back to the latest completed release if needed.
    major_candidates = [item for item in candidates
                        if (item[1].get("impact") or "").title() in ("High", "Medium")]
    if major_candidates:
        candidates = major_candidates
    reference = None
    if candidates:
        stamp, event = candidates[0]
        reference = {
            "title": event.get("title"),
            "time": stamp.isoformat(),
            "impact": event.get("impact"),
            "actual": event.get("actual"),
            "forecast": event.get("forecast"),
            "previous": event.get("previous"),
            "url": event.get("url"),
            "actual_captured": bool(event.get("actual")),
        }
    currency["last_release_reference"] = reference

    # Build an indicator-level release tracker from dated, published calendar actuals.
    patterns = {
        "policy_rate": (r"interest rate decision|rate decision|monetary policy decision|official cash rate|bank rate", "Policy rate"),
        "inflation": (r"cpi|consumer price|inflation|pce|ppi|producer price|price index", "Inflation"),
        "gdp_growth": (r"gross domestic product|\bgdp\b", "GDP growth"),
        "unemployment": (r"unemployment rate|employment change|nonfarm payroll|non-farm payroll|payrolls", "Employment / unemployment"),
    }
    tracker = []
    for key, (pattern, label) in patterns.items():
        matched = []
        for event in events:
            if event.get("currency") != code or event.get("source") != "Forex Factory":
                continue
            stamp = parse_date(event.get("time"))
            if stamp and stamp <= now and re.search(pattern, (event.get("title") or "").lower()) and event.get("actual"):
                matched.append((stamp, event))
        matched.sort(key=lambda item: item[0], reverse=True)
        if matched:
            stamp, event = matched[0]
            actual_text, previous_text = event.get("actual"), event.get("previous")
            def numeric_release(value):
                if value is None:
                    return None
                cleaned = str(value).replace(",", "").replace("%", "").replace("K", "").replace("M", "").strip()
                try:
                    return float(cleaned)
                except ValueError:
                    return None
            actual_num, previous_num = numeric_release(actual_text), numeric_release(previous_text)
            change = round(actual_num - previous_num, 4) if actual_num is not None and previous_num is not None else None
            tracker.append({
                "key": key, "label": label, "release_time": stamp.isoformat(),
                "actual": actual_text, "previous": previous_text, "change": change,
                "status": "new_release" if stamp >= now - datetime.timedelta(hours=48) else "latest_release", "title": event.get("title"),
                "url": event.get("url"), "source": "Forex Factory",
                "change_unit": "pp" if key in ("policy_rate", "inflation", "gdp_growth") or "unemployment" in (event.get("title") or "").lower() else "source units",
                "comparison_note": "Actual minus previous; units follow the published series."
            })
        elif key == "policy_rate":
            tracker.append({
                "key": key, "label": label, "release_date": currency.get("policy_rate_as_of"),
                "actual": currency.get("policy_rate_display"), "previous": None,
                "change": None, "status": "last_known_reading",
                "url": currency.get("policy_rate_source"), "source": currency.get("policy_rate_basis"),
                "comparison_note": "Configured decision/effective date; previous release not yet verified."
            })
        else:
            tracker.append({
                "key": key, "label": label, "release_date": None,
                "actual": None, "previous": None, "change": None,
                "status": "no_verified_release", "url": None, "source": "Forex Factory calendar",
                "comparison_note": "No dated actual release captured in the retained calendar window."
            })
    unemployment_metric = currency.get("metrics", {}).get("unemployment", {})
    if unemployment_metric.get("value") is not None:
        history = unemployment_metric.get("history", [])
        previous_value = history[1].get("value") if len(history) > 1 else None
        current_value = float(unemployment_metric["value"])
        tracker = [row for row in tracker if row.get("key") != "unemployment"]
        tracker.append({
            "key": "unemployment", "label": "Employment / unemployment",
            "release_period": unemployment_metric.get("period") or unemployment_metric.get("year"),
            "actual": f"{current_value:.1f}%",
            "previous": f"{float(previous_value):.1f}%" if previous_value is not None else None,
            "change": round(round(current_value, 1) - round(float(previous_value), 1), 1) if previous_value is not None else None,
            "status": "official_data", "url": unemployment_metric.get("url"),
            "source": unemployment_metric.get("source"),
            "comparison_note": "Latest available source observation; period is separate from snapshot refresh time."
        })
    currency["release_tracker"] = tracker


# Pair divergence history: persist pair-level bias changes across scheduled builds.
PAIR_HISTORY_PATH = Path("data/pair_divergence_history.json")
try:
    PAIR_HISTORY = json.loads(PAIR_HISTORY_PATH.read_text(encoding="utf-8")) if PAIR_HISTORY_PATH.exists() else {"schema_version": 1, "pairs": {}}
except Exception:
    PAIR_HISTORY = {"schema_version": 1, "pairs": {}}
PAIR_HISTORY.setdefault("pairs", {})
previous_currency_map = {c.get("code"): c for c in PREVIOUS_SNAPSHOT.get("currencies", [])}
current_currency_map = {c.get("code"): c for c in currencies}
pair_codes = ["EUR", "GBP", "AUD", "NZD", "USD", "CAD", "CHF", "JPY"]
pair_change_count = 0
for i, base_code in enumerate(pair_codes):
    for quote_code in pair_codes[i + 1:]:
        pair = base_code + "/" + quote_code
        base = current_currency_map.get(base_code, {})
        quote = current_currency_map.get(quote_code, {})
        base_score, quote_score = base.get("score"), quote.get("score")
        spread = round(float(base_score) - float(quote_score), 2) if base_score is not None and quote_score is not None else None
        bias = "BULLISH" if spread is not None and spread > 0.35 else "BEARISH" if spread is not None and spread < -0.35 else "NEUTRAL" if spread is not None else "UNVERIFIED"
        record = PAIR_HISTORY["pairs"].setdefault(pair, {"history": []})
        old = record.get("current_bias")
        old_spread = record.get("current_spread")
        events_for_pair = []
        if old is None:
            events_for_pair.append("baseline")
        elif bias != old:
            events_for_pair.append("bias_change")
        if spread is not None and old_spread is not None:
            for level in (1.0, 2.0):
                if (abs(float(old_spread)) < level <= abs(spread)) or (abs(float(old_spread)) >= level > abs(spread)):
                    events_for_pair.append("threshold_" + str(int(level)) + ("_crossed" if abs(spread) >= level else "_lost"))
        changed = bool(events_for_pair)
        if changed:
            entry = {
                "timestamp": now.isoformat(),
                "spread": spread,
                "previous_spread": old_spread,
                "bias": bias,
                "previous_bias": old,
                "events": events_for_pair
            }
            record.setdefault("history", []).append(entry)
            record["history"] = record["history"][-120:]
            record["last_changed_at"] = now.isoformat()
            if old is None or bias != old:
                record["first_detected_at"] = now.isoformat()
            pair_change_count += 1
        elif not record.get("first_detected_at"):
            record["first_detected_at"] = now.isoformat()
        record["current_bias"] = bias
        record["current_spread"] = spread
        record["last_observed_at"] = now.isoformat()
PAIR_HISTORY["generated_at"] = now.isoformat()
PAIR_HISTORY["tracking_note"] = "Pair change history starts at first successful tracking run; no earlier dates are inferred."
PAIR_HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
PAIR_HISTORY_PATH.write_text(json.dumps(PAIR_HISTORY, indent=2), encoding="utf-8")
print("Pair divergence history updated; recorded", pair_change_count, "pair change events.")

# Daily FX technical snapshot: Yahoo Finance chart endpoint (unofficial, best-effort).
# Missing/failed symbols remain null; technical readings never alter macro scores.
def fetch_pair_technical(pair):
    symbol = pair.replace("/", "") + "=X"
    url = "https://query1.finance.yahoo.com/v8/finance/chart/" + urllib.parse.quote(symbol) + "?range=1y&interval=1d"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 MacroPulseFXDashboard/1.0", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=18) as response:
            payload = json.loads(response.read().decode("utf-8"))
        result = payload.get("chart", {}).get("result")
        if not result:
            return pair, {"status": "unavailable", "source": "Yahoo Finance chart", "symbol": symbol}
        item = result[0]
        quote = item.get("indicators", {}).get("quote", [{}])[0]
        raw_close, raw_high, raw_low = quote.get("close") or [], quote.get("high") or [], quote.get("low") or []
        closes = [float(x) for x in raw_close if x is not None]
        highs = [float(x) for x in raw_high if x is not None]
        lows = [float(x) for x in raw_low if x is not None]
        stamps = item.get("timestamp") or []
        if len(closes) < 55:
            return pair, {"status": "insufficient_history", "source": "Yahoo Finance chart", "symbol": symbol}
        def sma(values, n): return sum(values[-n:]) / n if len(values) >= n else None
        def pct(n): return round((closes[-1] / closes[-1-n] - 1) * 100, 3) if len(closes) > n and closes[-1-n] else None
        changes = [closes[i] - closes[i-1] for i in range(1, len(closes))]
        gains, losses = [max(x, 0) for x in changes[-14:]], [max(-x, 0) for x in changes[-14:]]
        avg_gain, avg_loss = sum(gains) / 14, sum(losses) / 14
        rsi = 100 if avg_loss == 0 else 100 - 100 / (1 + avg_gain / avg_loss)
        def ema(values, period):
            alpha, out = 2 / (period + 1), values[0]
            for value in values[1:]: out = alpha * value + (1-alpha) * out
            return out
        macd_series = [ema(closes[:end], 12) - ema(closes[:end], 26) for end in range(26, len(closes)+1)]
        signal = ema(macd_series, 9) if len(macd_series) >= 9 else None
        macd = macd_series[-1] if macd_series else None
        date = datetime.datetime.fromtimestamp(stamps[-1], UTC).isoformat() if stamps else None
        return pair, {"status":"ok","source":"Yahoo Finance chart","symbol":symbol,"updated_at":date,
            "price":round(closes[-1],5),"change_1d_pct":pct(1),"change_5d_pct":pct(5),"change_20d_pct":pct(20),
            "sma20":round(sma(closes,20),5),"sma50":round(sma(closes,50),5),"rsi14":round(rsi,1),
            "macd":round(macd,6) if macd is not None else None,"macd_signal":round(signal,6) if signal is not None else None,
            "support_20d":round(min(lows[-20:]),5) if len(lows)>=20 else None,
            "resistance_20d":round(max(highs[-20:]),5) if len(highs)>=20 else None}
    except Exception as exc:
        return pair, {"status":"unavailable","source":"Yahoo Finance chart","symbol":symbol,"error":str(exc)[:160]}

from concurrent.futures import ThreadPoolExecutor
PAIR_CODES = ["EUR","GBP","AUD","NZD","USD","CAD","CHF","JPY"]
PAIR_LIST = [PAIR_CODES[i]+"/"+PAIR_CODES[j] for i in range(len(PAIR_CODES)) for j in range(i+1,len(PAIR_CODES))]
PAIR_TECHNICAL = {}
with ThreadPoolExecutor(max_workers=5) as pool:
    for pair, technical in pool.map(fetch_pair_technical, PAIR_LIST):
        PAIR_TECHNICAL[pair] = technical

output = {
    "schema_version": 4,
    "generated_at": now.isoformat(),
    "timezone": "UTC (displayed in SGT)",
    "model": "v8-event-aware-short-term-score",
    "history_window_days": WINDOW_DAYS,
    "scoring": {
        "scale": "-5 to +5",
        "method": "Cross-sectional robust z-scores across the eight currencies, clipped to -5..+5; same latest overview readings feed the displayed macro table and score.",
        "weights": V4_WEIGHTS,
        "inflation_method": "Closeness to each central bank inflation target; target assumptions are listed in INFLATION_TARGETS in scripts/update_data.py.",
        "directions": {"policy_rate_level": "Higher policy rate is treated as a carry-support proxy, not a forecast of future policy.", "inflation_vs_target": "Closer to target is preferred.", "gdp_growth": "Higher quarterly growth is preferred.", "employment": "Lower unemployment is preferred."},
        "excluded_until_integrated": ["market-implied policy path and 2-year yield differentials", "verified event-to-price reaction attribution"],
        "important": "Structural score remains a slow-moving cross-sectional macro measure. Event score uses numeric released actual-versus-consensus surprises, indicator-aware direction, impact weighting and a 36-hour half-life. Event Momentum also displays the latest completed medium/high-impact release with previous, forecast and actual values; blank refreshes never erase figures already captured. Short-term score is 60% structural + 40% event score when verified event data exists; otherwise it shows a structural baseline. Daily pair price action is a separate technical overlay and never changes the fundamental score.",
    },
    "currencies": currencies,
    "events": events,
    "pair_technical": PAIR_TECHNICAL,
    "sources": news_sources + macro_sources,
    "limitations": [
        "Inflation, GDP and unemployment prefer dated BLS / Eurostat / OECD observations; World Bank annual values remain dated fallbacks when high-frequency coverage is unavailable. Australian unemployment uses the latest ABS release when parsable.",
        "EUR inflation uses the Eurostat harmonised index for the euro area; EUR GDP uses the OECD euro-area aggregate. Annual World Bank values remain as fallbacks when a high-frequency series is unavailable.",
        "Structural scores are cross-sectional relative measures. Interest-rate levels are only a carry proxy; pair technical data is displayed separately and does not alter fundamental scores.",
        "Event momentum is based only on numeric actual-versus-forecast releases available in the Forex Factory feed. Qualitative central-bank statements, market-implied policy paths, 2-year yield differentials and verified event-to-price reaction attribution are not yet included in the numerical overlay. Daily technical indicators are displayed separately for each pair.",
        "News impact is keyword-based editorial triage. Event surprise direction is rule-based by release category; inflation surprises are treated as short-term hawkish/dovish policy repricing, not as a universal long-term currency-strength rule.",
        "Central-bank events are collected from RSS/Atom feeds; scheduled macroeconomic events and actual/forecast/previous values are imported from the Forex Factory weekly XML export. Calendar timestamps are converted from the export timezone to SGT.",
        "Policy-rate figures remain configured snapshots with explicit decision dates and must be reviewed after central-bank meetings.",
        "OECD harmonised monthly unemployment can lag national releases; Australia therefore uses the latest ABS headline release when available. Compare reference periods across countries before ranking.",
        "GitHub scheduled workflows are best-effort; a five-minute schedule is a target, not a guaranteed interval.",
    ],
}
DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
DATA_PATH.write_text(json.dumps(output, indent=2), encoding="utf-8")
print("Wrote FX macro snapshot for", len(currencies), "currencies and", len(events), "news events; Forex Factory status:", ff_status, "events:", ff_count)
print("Macro series available:", sum(1 for c in currencies for k in INDICATORS if c["metrics"][k]["value"] is not None), "of", len(currencies) * len(INDICATORS))
