# -*- coding: utf-8 -*-
"""
Investigate the 69 non-resolving Dryad DOIs in the curated dataset.

For each row where dryad_doi_status == 'fail' and Exclusion? is
Included or CORRECTION, two API lookups are performed:

  Step A — DataCite metadata lookup on the broken DOI.
           200 / state=findable  -> DOI is registered; landing page broken
                                    (withdrawn, embargoed, or infra issue)
           200 / state=draft     -> deposited but never published
           404                   -> never registered (typo or promissory)

  Step B — Crossref relation lookup on the article DOI.
           If the article's metadata declares a Dryad DOI via
           relation.is-supplemented-by (or similar), and that DOI differs
           from the broken one, the difference is a probable typo.

Output: broken_dryad_dois_report.csv  (one row per non-resolving DOI)

No authentication required. Set EMAIL below for polite-pool access.

Requirements: pip install requests openpyxl pandas
"""

import time
import requests
import pandas as pd

# ----------------------------- CONFIG -----------------------------
INPUT_PATH           = "dryad_dois_2024_26.xlsx"
SHEET_NAME           = "dryad_dois_2024_26_Master_26May"
OUTPUT_PATH          = "broken_dryad_dois_report.csv"
EMAIL                = "your email here"   # used in User-Agent header
PAUSE_SEC            = 0.2                 # ~5 req/sec; safe for both APIs
# ------------------------------------------------------------------

UA = f"dryad-404-investigation (mailto:{EMAIL})"


def normalize_doi(raw):
    """Strip URL prefix and lowercase."""
    if raw is None or (isinstance(raw, float)):
        return None
    s = str(raw).strip().lower()
    for p in ("https://doi.org/", "http://doi.org/", "doi:"):
        if s.startswith(p):
            s = s[len(p):]
    return s or None


# ---- DataCite --------------------------------------------------------
def datacite_lookup(doi):
    """Return (http_status, dc_state, dc_title) for a DOI from DataCite."""
    url = f"https://api.datacite.org/dois/{doi}"
    try:
        r = requests.get(
            url,
            headers={"Accept": "application/vnd.api+json", "User-Agent": UA},
            timeout=30,
        )
    except Exception as e:
        return ("ERR", str(e)[:60], None)

    if r.status_code == 404:
        return (404, "not_registered", None)
    if r.status_code != 200:
        return (r.status_code, None, None)

    attrs  = r.json().get("data", {}).get("attributes", {}) or {}
    titles = attrs.get("titles") or []
    title  = titles[0].get("title") if titles else None
    return (200, attrs.get("state"), title)


# ---- Crossref --------------------------------------------------------
def crossref_lookup(article_doi):
    """Return list of (relation_type, doi) pairs declared by the article."""
    if not article_doi:
        return None
    url = f"https://api.crossref.org/works/{article_doi}"
    try:
        r = requests.get(url, headers={"User-Agent": UA}, timeout=30)
    except Exception:
        return None
    if r.status_code != 200:
        return None
    msg = r.json().get("message", {}) or {}
    out = []
    for rel_type, entries in (msg.get("relation") or {}).items():
        for e in (entries or []):
            if (e.get("id-type") or "").lower() == "doi":
                out.append((rel_type, e.get("id", "").lower()))
    return out


# ---- Main ------------------------------------------------------------
def main():
    from openpyxl import load_workbook

    wb = load_workbook(INPUT_PATH, data_only=True)
    ws = wb[SHEET_NAME]
    headers = {c.value: c.column for c in ws[1] if c.value}

    needed = [
        "dryad_doi_url (full)", "article_doi", "title",
        "Journal Name", "dryad_doi_status", "Exclusion?",
    ]
    missing = [h for h in needed if h not in headers]
    if missing:
        raise RuntimeError(f"Missing column(s) in sheet: {missing}")

    dryad_col   = headers["dryad_doi_url (full)"]
    article_col = headers["article_doi"]
    title_col   = headers["title"]
    journal_col = headers["Journal Name"]
    status_col  = headers["dryad_doi_status"]
    excl_col    = headers["Exclusion?"]

    rows = []
    for r in range(2, ws.max_row + 1):
        excl   = ws.cell(row=r, column=excl_col).value
        status = ws.cell(row=r, column=status_col).value
        if str(excl).strip().lower() in ("included", "correction") \
                and str(status).strip().lower() == "fail":
            rows.append({
                "row":         r,
                "dryad_doi":   normalize_doi(ws.cell(row=r, column=dryad_col).value),
                "article_doi": normalize_doi(ws.cell(row=r, column=article_col).value),
                "title":       ws.cell(row=r, column=title_col).value,
                "journal":     ws.cell(row=r, column=journal_col).value,
            })

    print(f"Investigating {len(rows)} non-resolving Dryad DOIs...\n")

    results = []
    for i, rec in enumerate(rows, 1):
        # A. DataCite
        dc_code, dc_state, dc_title = datacite_lookup(rec["dryad_doi"])
        time.sleep(PAUSE_SEC)

        # B. Crossref
        cr_relations = crossref_lookup(rec["article_doi"])
        time.sleep(PAUSE_SEC)

        rel_dois      = [d for _, d in (cr_relations or [])]
        rel_dryads    = [d for d in rel_dois if d.startswith("10.5061/dryad.")]
        crossref_dryad = rel_dryads[0] if rel_dryads else None

        # Classify
        if dc_code == 200 and dc_state == "findable":
            verdict = "REGISTERED — landing page broken (withdrawn/embargo/infra)"
        elif dc_code == 200 and dc_state == "draft":
            verdict = "DRAFT — deposited but never published"
        elif dc_code == 200:
            verdict = f"REGISTERED — state={dc_state}"
        elif dc_code == 404:
            if crossref_dryad and crossref_dryad != rec["dryad_doi"]:
                verdict = f"TYPO — article links to {crossref_dryad}"
            elif crossref_dryad:
                verdict = "NOT REGISTERED (Crossref confirms broken DOI)"
            else:
                verdict = "NOT REGISTERED — no alternative found (probable promissory)"
        else:
            verdict = f"DataCite error ({dc_code})"

        results.append({
            "dryad_doi":          rec["dryad_doi"],
            "article_doi":        rec["article_doi"],
            "title":              (rec["title"] or "")[:120],
            "journal":            rec["journal"],
            "datacite_status":    dc_code,
            "datacite_state":     dc_state,
            "datacite_title":     (dc_title or "")[:120],
            "crossref_relations": "; ".join(
                f"{t}:{d}" for t, d in (cr_relations or [])
            ) or None,
            "crossref_dryad_doi": crossref_dryad,
            "verdict":            verdict,
        })

        if i % 10 == 0 or i == len(rows):
            print(f"  {i}/{len(rows)}: {rec['dryad_doi']}  ->  {verdict}")

    out = pd.DataFrame(results)
    out.to_csv(OUTPUT_PATH, index=False)
    print(f"\nSaved -> {OUTPUT_PATH}")
    print("\nVerdict summary:")
    print(out["verdict"].str.split(" —").str[0].value_counts())


if __name__ == "__main__":
    main()
