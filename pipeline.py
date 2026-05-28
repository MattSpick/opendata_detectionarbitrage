# -*- coding: utf-8 -*-
"""
Mine Europe PMC for manuscripts that cite Dryad data deposits, then enrich
the Dryad DOIs with HTTP resolution status and the article DOIs with
OpenAlex metadata (journal, publisher, article type, and citation count).

Stages 1-4 are independently resumable. Each one writes its own on-disk
checkpoint, so re-running a cell after a crash picks up where it left off.

Output files
------------
europepmc_search_results_2024_26.json   Raw Europe PMC search results
dryad_manuscripts_2024_26.csv           One row per article (all PMC records)
dryad_dois_2024_26.csv                  One row per article–Dryad DOI pair
dryad_dois_2024_26_with_resolution.csv  As above + HTTP resolution results
dryad_dois_2024_26_dedup_openalex.csv   Deduped by Dryad DOI + OpenAlex data

Relationship to the curated Excel dataset
------------------------------------------
dryad_dois_2024_26_dedup_openalex.csv is the automated pipeline output.
The final analysis file (dryad_dois_2024_26.xlsx) was produced from the
pre-dedup Stage 3 output by:
  1. Merging OpenAlex metadata from the Stage 4 CSV back onto all rows
  2. Adding the manual 'Exclusion?' classification column
  3. Removing internal working columns (pmcid, pmid, raw XML fields, etc.)
See the README for the full exclusion criteria.
"""

#%% SETUP

import os
import re
import time
import json
import requests
import pandas as pd

from bs4 import BeautifulSoup
from tqdm import tqdm
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


# --- Query and output filenames -------------------------------------------
QUERY = (
    '(BODY:"10.5061/dryad" OR SUPPL:"10.5061/dryad") '
    'AND (PUB_YEAR:2024 OR PUB_YEAR:2025 OR PUB_YEAR:2026) '
    )

SEARCH_RESULTS_JSON = "europepmc_search_results_2024_26.json"
OUTPUT_MANUSCRIPTS  = "dryad_manuscripts_2024_26.csv"
OUTPUT_DRYAD_DOIS   = "dryad_dois_2024_26.csv"
DOI_OUTPUT          = "dryad_dois_2024_26_with_resolution.csv"
OPENALEX_OUTPUT     = "dryad_dois_2024_26_dedup_openalex.csv"
XML_CACHE_DIR       = "xml_cache"
os.makedirs(XML_CACHE_DIR, exist_ok=True)


# --- Network and pacing ---------------------------------------------------
SEARCH_URL       = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
FULLTEXT_URL_FMT = "https://www.ebi.ac.uk/europepmc/webservices/rest/{pmcid}/fullTextXML"
PAGE_SIZE        = 1000
REQUEST_DELAY    = 0.1
CHECKPOINT_EVERY = 50
DOI_TIMEOUT      = 4
OPENALEX_EMAIL   = "your email here"  # Included in API requests; gives access to
                                      # OpenAlex polite pool (faster, more reliable)


# --- Patterns -------------------------------------------------------------
DRYAD_PATTERN = re.compile(r'10\.5061/dryad\.[A-Za-z0-9._/-]+', re.I)


# --- Shared HTTP session with proper retries on transient failures --------
# Europe PMC returns 503 reasonably often; total=1, backoff=0.5 is too thin.
session = requests.Session()
session.mount("https://", HTTPAdapter(max_retries=Retry(
    total=5, connect=5, read=5,
    backoff_factor=2,
    status_forcelist=[429, 500, 502, 503, 504],
    allowed_methods=["GET"],
    raise_on_status=False,
)))
session.headers.update({
    "User-Agent": "EuropePMC-Dryad-Mining/1.0 (academic research)"
})


# --- DOI helpers (used in every stage) ------------------------------------
def clean_doi(doi):
    if pd.isna(doi) or not str(doi).strip():
        return None
    doi = str(doi).strip()
    doi = doi.replace("https://doi.org/", "").replace("http://doi.org/", "")
    return doi.rstrip(".,;:)]}") or None


def doi_to_url(doi):
    d = clean_doi(doi)
    return f"https://doi.org/{d}" if d else pd.NA


# --- XML fetch with on-disk cache ----------------------------------------
def get_fulltext_xml(pmcid):
    if not pmcid:
        return None
    cache_file = os.path.join(XML_CACHE_DIR, f"{pmcid}.xml")
    if os.path.exists(cache_file):
        try:
            with open(cache_file, "r", encoding="utf-8") as f:
                return f.read()
        except Exception:
            pass
    try:
        r = session.get(FULLTEXT_URL_FMT.format(pmcid=pmcid), timeout=20)
        if r.status_code != 200:
            return None
        with open(cache_file, "w", encoding="utf-8") as f:
            f.write(r.text)
        return r.text
    except Exception:
        return None


# --- JATS XML extraction --------------------------------------------------
def extract_authors(soup):
    """Pull author names from JATS <contrib contrib-type="author">.

    Iterates and filters manually rather than relying on
    attrs={"contrib-type": ...}, so contribs with missing or unusual
    contrib-type attributes don't silently slip through.
    """
    authors = []
    for contrib in soup.find_all("contrib"):
        if contrib.get("contrib-type") != "author":
            continue
        surname = contrib.find("surname")
        given   = contrib.find("given-names")
        if surname and given:
            authors.append(
                f"{given.get_text(strip=True)} {surname.get_text(strip=True)}"
            )
    return authors


def extract_affiliations_and_countries(soup):
    affiliations, countries = [], set()
    for aff in soup.find_all("aff"):
        txt = aff.get_text(" ", strip=True)
        if txt:
            affiliations.append(txt)
        c = aff.find("country")
        if c and c.get_text(strip=True):
            countries.add(c.get_text(strip=True))
    return affiliations, sorted(countries)


def extract_dryad_mentions(soup):
    findings, seen = [], set()
    for sec in soup.find_all("sec"):
        title_tag = sec.find("title")
        section_title = (
            title_tag.get_text(" ", strip=True) if title_tag else "UNKNOWN"
        )
        for raw in DRYAD_PATTERN.findall(sec.get_text(" ", strip=True)):
            doi = clean_doi(raw)
            if not doi:
                continue
            key = (doi.lower(), section_title.lower())
            if key not in seen:
                findings.append({"dryad_doi": doi, "section": section_title})
                seen.add(key)

    seen_dois = {f["dryad_doi"].lower() for f in findings}
    for raw in DRYAD_PATTERN.findall(soup.get_text(" ", strip=True)):
        doi = clean_doi(raw)
        if doi and doi.lower() not in seen_dois:
            findings.append({"dryad_doi": doi, "section": "FULLTEXT"})
            seen_dois.add(doi.lower())
    return findings


# --- Per-DOI API helpers --------------------------------------------------
def doi_resolves(doi):
    d = clean_doi(doi)
    if not d:
        return "fail", False, None, None, "missing DOI"
    try:
        r = session.get(
            f"https://doi.org/{d}",
            allow_redirects=True,
            timeout=DOI_TIMEOUT,
            headers={"Accept": "text/html"},
        )
        ok = r.status_code < 400
        return ("real" if ok else "fail"), ok, r.status_code, r.url, None
    except Exception as e:
        return "fail", False, None, None, str(e)


def get_openalex_metadata(article_doi):
    """Fetch journal name, publisher, article type, and citation count
    for an article DOI from the OpenAlex API.

    Returns a dict with keys:
        openalex_status, openalex_error, openalex_id,
        journal_name, publisher, article_type, citations
    """
    doi = clean_doi(article_doi)
    blank = {
        "openalex_status": "fail",
        "openalex_error":  None,
        "openalex_id":     pd.NA,
        "journal_name":    pd.NA,
        "publisher":       pd.NA,
        "article_type":    pd.NA,
        "citations":       pd.NA,   # cited_by_count from OpenAlex
    }
    if not doi:
        blank["openalex_error"] = "missing article DOI"
        return blank
    try:
        r = session.get(
            f"https://api.openalex.org/works/doi:{doi}",
            params={"mailto": OPENALEX_EMAIL},
            timeout=10,
        )
        if r.status_code != 200:
            blank["openalex_error"] = f"HTTP {r.status_code}"
            return blank
        data = r.json()
        source = (data.get("primary_location") or {}).get("source") or {}
        return {
            "openalex_status": "success",
            "openalex_error":  pd.NA,
            "openalex_id":     data.get("id"),
            "journal_name":    source.get("display_name"),
            "publisher":       source.get("host_organization_name"),
            "article_type":    data.get("type"),
            "citations":       data.get("cited_by_count"),
        }
    except Exception as e:
        blank["openalex_error"] = str(e)
        return blank


#%% STAGE 1: Search Europe PMC (cached to disk; refuses to cache empty results)

if os.path.exists(SEARCH_RESULTS_JSON):
    with open(SEARCH_RESULTS_JSON, "r", encoding="utf-8") as f:
        search_results = json.load(f)
    print(f"Loaded {len(search_results)} cached search results.")
else:
    print("Running Europe PMC search...")
    search_results = []
    cursor_mark = "*"
    while True:
        r = session.get(SEARCH_URL, timeout=30, params={
            "query": QUERY,
            "format": "json",
            "pageSize": PAGE_SIZE,
            "cursorMark": cursor_mark,
            "resultType": "core",
        })
        r.raise_for_status()  # fail loudly rather than caching []
        data = r.json()
        batch = data.get("resultList", {}).get("result", [])
        if not batch:
            break
        search_results.extend(batch)
        print(f"  retrieved {len(search_results)} records")
        next_cursor = data.get("nextCursorMark")
        if not next_cursor or next_cursor == cursor_mark:
            break
        cursor_mark = next_cursor
        time.sleep(0.3)

    if not search_results:
        raise RuntimeError(
            "Search returned 0 records; refusing to cache an empty result."
        )

    with open(SEARCH_RESULTS_JSON, "w", encoding="utf-8") as f:
        json.dump(search_results, f, ensure_ascii=False, indent=2)
    print(f"Saved {len(search_results)} search results.")


#%% STAGE 2: Fetch full-text XML and extract Dryad DOIs

# Resume from existing outputs if present.
if os.path.exists(OUTPUT_MANUSCRIPTS):
    _df = pd.read_csv(OUTPUT_MANUSCRIPTS)
    manuscript_rows  = _df.to_dict("records")
    processed_pmcids = set(_df["pmcid"].dropna().astype(str))
else:
    manuscript_rows, processed_pmcids = [], set()

dryad_rows = (
    pd.read_csv(OUTPUT_DRYAD_DOIS).to_dict("records")
    if os.path.exists(OUTPUT_DRYAD_DOIS) else []
)

records_to_process = [
    item for item in search_results
    if str(item.get("pmcid")) not in processed_pmcids
]
print(f"{len(processed_pmcids)} already processed; "
      f"{len(records_to_process)} to go.")

for i, item in enumerate(tqdm(records_to_process, desc="Processing"), start=1):
    title       = item.get("title")
    article_doi = clean_doi(item.get("doi"))
    pmcid       = item.get("pmcid")
    pmid        = item.get("pmid")
    pub_year    = item.get("pubYear")

    authors, affiliations, countries, dryad_mentions = [], [], [], []
    xml_parse_error = None

    t0 = time.time()
    xml_text = get_fulltext_xml(pmcid)
    xml_elapsed = round(time.time() - t0, 2)
    xml_available = bool(xml_text)

    if xml_text:
        try:
            soup = BeautifulSoup(xml_text, "lxml-xml")
            authors = extract_authors(soup)
            affiliations, countries = extract_affiliations_and_countries(soup)
            dryad_mentions = extract_dryad_mentions(soup)
        except Exception as e:
            xml_parse_error = str(e)

    manuscript_rows.append({
        "title": title,
        "pub_year": pub_year,
        "article_doi": article_doi,
        "article_doi_url_clickable": doi_to_url(article_doi),
        "pmcid": pmcid,
        "pmid": pmid,
        "xml_available": xml_available,
        "xml_fetch_seconds": xml_elapsed,
        "xml_parse_error": xml_parse_error,
        "authors": "; ".join(authors),
        "countries": "; ".join(countries),
        "n_affiliations": len(affiliations),
        "n_dryad_dois": len(dryad_mentions),
        "dryad_dois": "; ".join(
            sorted({d["dryad_doi"] for d in dryad_mentions})
        ),
    })

    for d in dryad_mentions:
        dryad_rows.append({
            "title": title,
            "article_doi": article_doi,
            "article_doi_url_clickable": doi_to_url(article_doi),
            "pmcid": pmcid,
            "pmid": pmid,
            "pub_year": pub_year,
            "dryad_doi": d["dryad_doi"],
            "dryad_doi_url_clickable": doi_to_url(d["dryad_doi"]),
            "section": d["section"],
            "countries": "; ".join(countries),
        })

    if i % CHECKPOINT_EVERY == 0:
        pd.DataFrame(manuscript_rows).to_csv(OUTPUT_MANUSCRIPTS, index=False)
        pd.DataFrame(dryad_rows).to_csv(OUTPUT_DRYAD_DOIS, index=False)

    time.sleep(REQUEST_DELAY)

pd.DataFrame(manuscript_rows).to_csv(OUTPUT_MANUSCRIPTS, index=False)
pd.DataFrame(dryad_rows).to_csv(OUTPUT_DRYAD_DOIS, index=False)
print(f"Wrote {OUTPUT_MANUSCRIPTS} and {OUTPUT_DRYAD_DOIS}.")


#%% STAGE 3: Check whether each unique Dryad DOI actually resolves

df = (
    pd.read_csv(DOI_OUTPUT)
    if os.path.exists(DOI_OUTPUT)
    else pd.read_csv(OUTPUT_DRYAD_DOIS)
)

df["dryad_doi"]                 = df["dryad_doi"].apply(clean_doi)
df["article_doi"]               = df["article_doi"].apply(clean_doi)
df["dryad_doi_url_clickable"]   = df["dryad_doi"].apply(doi_to_url)
df["article_doi_url_clickable"] = df["article_doi"].apply(doi_to_url)

resolution_cols = [
    "dryad_doi_status", "dryad_doi_resolves", "dryad_doi_status_code",
    "dryad_doi_url", "dryad_doi_error", "dryad_doi_check_seconds",
]
for col in resolution_cols:
    if col not in df.columns:
        df[col] = pd.NA

unique_dois = (
    df.loc[df["dryad_doi_status"].isna(), "dryad_doi"]
      .dropna().astype(str).str.strip().drop_duplicates().tolist()
)
print(f"Unique unchecked DOIs: {len(unique_dois)}")

# Buffer results in a dict and merge in bulk -- much faster than running
# df.loc[mask, ...] = value once per DOI.
results = {}
for i, doi in enumerate(
    tqdm(unique_dois, desc="Resolving Dryad DOIs"), start=1
):
    t0 = time.time()
    status, resolves, code, url, err = doi_resolves(doi)
    results[doi] = (
        status, resolves, code, url, err, round(time.time() - t0, 2)
    )

    if i % CHECKPOINT_EVERY == 0:
        for d, vals in results.items():
            mask = df["dryad_doi"].astype(str).str.strip() == d
            df.loc[mask, resolution_cols] = vals
        df.to_csv(DOI_OUTPUT, index=False)

    time.sleep(REQUEST_DELAY)

for d, vals in results.items():
    mask = df["dryad_doi"].astype(str).str.strip() == d
    df.loc[mask, resolution_cols] = vals
df.to_csv(DOI_OUTPUT, index=False)

print(df["dryad_doi_status"].value_counts(dropna=False))


#%% STAGE 4: Deduplicate Dryad DOIs and enrich article DOIs via OpenAlex

df = (
    pd.read_csv(OPENALEX_OUTPUT)
    if os.path.exists(OPENALEX_OUTPUT)
    else pd.read_csv(DOI_OUTPUT)
)
print(f"Loaded {len(df)} rows")

df["dryad_doi"]                 = df["dryad_doi"].apply(clean_doi)
df["article_doi"]               = df["article_doi"].apply(clean_doi)
df["dryad_doi_url_clickable"]   = df["dryad_doi"].apply(doi_to_url)
df["article_doi_url_clickable"] = df["article_doi"].apply(doi_to_url)

openalex_cols = [
    "openalex_status", "openalex_error", "openalex_id",
    "journal_name", "publisher", "article_type", "citations",
]

# Dedup on dryad_doi so that each unique Dryad dataset is the unit of
# analysis for the OpenAlex enrichment pass. Where the same dataset is
# cited by multiple articles, only the first-encountered article row is
# kept in this output file. The full set of article–dataset pairs
# (including duplicates) is preserved in DOI_OUTPUT (Stage 3) and in
# the final curated Excel (dryad_dois_2024_26.xlsx).
if "openalex_status" not in df.columns:
    df["_clean"] = df["dryad_doi"].astype(str).str.lower()
    df = (
        df.drop_duplicates(subset=["_clean"], keep="first")
          .drop(columns=["_clean"])
          .copy()
    )
    print(f"After dedup on Dryad DOI: {len(df)} rows")

for col in openalex_cols:
    if col not in df.columns:
        df[col] = pd.NA

rows_to_check = df.index[df["openalex_status"].isna()].tolist()
print(f"Rows needing OpenAlex lookup: {len(rows_to_check)}")

for i, idx in enumerate(
    tqdm(rows_to_check, desc="Querying OpenAlex"), start=1
):
    res = get_openalex_metadata(df.at[idx, "article_doi"])
    for k, v in res.items():
        df.at[idx, k] = v
    if i % CHECKPOINT_EVERY == 0:
        df.to_csv(OPENALEX_OUTPUT, index=False)
    time.sleep(REQUEST_DELAY)

df.to_csv(OPENALEX_OUTPUT, index=False)
print(f"Saved {OPENALEX_OUTPUT}")
print(f"  success: {(df['openalex_status'] == 'success').sum()}")
print(f"  failed:  {(df['openalex_status'] == 'fail').sum()}")
