"""Source capability inventory. Verification refers to documentation or local validation."""

from backend.schemas.analytics import ProviderCapability

UPSTOX = "https://upstox.com/developer/api-documentation"


def capabilities(token_configured: bool) -> list[ProviderCapability]:
    token = (
        "Analytics Token configured; connectivity not tested"
        if token_configured
        else "Analytics Token missing"
    )
    entries = [
        (
            "Income, balance sheet, cash flows",
            "Upstox Fundamentals",
            token,
            "Broker access terms; local research",
            "Varies by ISIN; detailed line items are annual",
            "Annual; income summary also quarterly",
            "Period labels are documented; original filing vintages unverified",
            "INR crore statement values",
            "Documented; authenticated checks NOT RUN",
            f"{UPSTOX}/announcements/company-fundamentals-api/",
        ),
        (
            "Key ratios, company profile, shares and holdings",
            "Upstox Fundamentals",
            token,
            "Broker access terms; local research",
            "Profile and current ratios; historical holding quarters",
            "Current or quarterly; shares outstanding endpoint unverified",
            "Original revisions and reliable vintage coverage unverified",
            "EPS/share-count split basis requires verification",
            "Documented in part; authenticated checks NOT RUN",
            f"{UPSTOX}/analytics-token/",
        ),
        (
            "Dividends, splits and bonus issues",
            "Upstox Corporate Actions",
            token,
            "Broker access terms; local research",
            "Events by ISIN; completeness unverified",
            "Event-driven",
            "Announcement and ex-date fields documented; vintages unverified",
            "Event records alone cannot verify historical candle adjustment",
            "Documented; authenticated checks NOT RUN",
            f"{UPSTOX}/get-corporate-actions/",
        ),
        (
            "OHLCV and equity benchmark candles",
            "Upstox Historical Candle V3",
            token,
            "Broker access terms; local research",
            "Daily from January 2000 where available; minute/hour from January 2022",
            "Minutes, hours, daily, weekly, monthly",
            "Bar timestamps documented; previous snapshots unavailable here",
            "Unknown; dividend or split adjustment unverified",
            "Documented; authenticated checks NOT RUN",
            f"{UPSTOX}/v3/get-historical-candle-data/",
        ),
        (
            "Issuer filings, financials, EPS and sector disclosures",
            "Issuer, NSE and BSE disclosures",
            "Use permitted public filings or authorized exports",
            "Source-specific private-use permissions apply",
            "Varies by issuer, filing archive and permission",
            "Quarterly, annual and event-driven",
            "Preserve original filing times and revisions",
            "Use stated share/EPS and corporate-action basis",
            "Manual local input; no automated external collection",
            "https://www.nseindia.com/market-data/financial-results",
        ),
        (
            "NIFTY 50 benchmark and variants",
            "NSE Indices",
            "Use a permitted download or licensed source",
            "Index data use and redistribution terms apply",
            "Varies by price index or total-return series",
            "Daily for risk calculations",
            "Preserve snapshot and data dates",
            "Classify price index and total-return index separately",
            "Methodology documented; price downloads NOT RUN",
            "https://www.niftyindices.com/indices/equity/broad-based-indices/nifty-50",
        ),
        (
            "91-day T-bill cut-off yield proxy",
            "RBI",
            "Public reports; permissioned local import",
            "Use with attribution and applicable terms",
            "Dated auction outcomes; archive coverage varies",
            "Auction release",
            "Use published time and applicable date",
            "Auction yield proxy; convert annual decimal as documented",
            "Documented; no market rate preloaded",
            "https://rbi.org.in/scripts/PublicationsView.aspx?Id=24094",
        ),
        (
            "Financials, OHLCV, benchmark, risk-free proxy",
            "Validated local JSON",
            "None",
            "User supplies permissioned sources",
            "Selected dataset",
            "Declared per record",
            "Strict filing-time eligibility; source completeness must be attested",
            "Declared basis; raw split/bonus adjustment needs verified action coverage",
            "Offline schema and numerical validation",
            "docs/financial_data_sources.md",
        ),
    ]
    return [
        ProviderCapability(
            dataset=d,
            source=s,
            authentication=a,
            usage=u,
            coverage=c,
            frequency=f,
            point_in_time=p,
            adjustment=j,
            verification=v,
            reference=r,
        )
        for d, s, a, u, c, f, p, j, v, r in entries
    ]
