# Dryad DOI Resolution: Data and Code (2024–2026)

This repository contains the data and analysis code for the Methods and Results publication:

> Spick, M. (2026). *Non-resolving Dryad DOIs in the 2024–2026 literature*
> [citation to be updated on publication]

The linked pre-registered Hypothesis is available at:
https://doi.org/10.57874/458z-ag60

---

## Summary

A systematic search of Europe PMC was conducted in May 2026 to identify publications
citing Dryad datasets (DOI stem `10.5061/dryad`) published in 2024–2026. After manual
classification to retain only primary analyses, 601 papers were included in the final
analysis. Of these, **69 (11.5%)** cited a Dryad DOI that returned HTTP 404 on
resolution — indicating the dataset was either never deposited or subsequently withdrawn.

---

## Repository Contents

```
/
├── README.md
├── requirements.txt
├── data/
│   └── dryad_dois_2024_26.xlsx
└── code/
    ├── pipeline.py
    ├── figures.py
    └── investigate_broken_dois.py
```

---

## File Descriptions

### `data/dryad_dois_2024_26.xlsx`

The curated analysis dataset. Sheet `dryad_dois_2024_26_Master_26May` contains
one row per article–Dryad DOI pair extracted from Europe PMC full-text XML.

| Column | Description |
|---|---|
| `title` | Article title |
| `Journal Name` | Journal name, from OpenAlex |
| `Publisher` | Publisher name (top-level organisation), from OpenAlex |
| `Country` | Author affiliation countries from JATS XML `<country>` tags, semicolon-separated |
| `Citations` | Citation count at time of data collection (May 2026), from OpenAlex |
| `article_doi` | DOI of the citing article (bare form, no URL prefix) |
| `article_doi_url (full)` | Full URL form of the article DOI |
| `pub_year` | Publication year of the article (2024, 2025, or 2026) |
| `dryad_doi_url (full)` | Full URL form of the Dryad DOI cited in the article |
| `section` | JATS section where the DOI was found (e.g. `Data Availability Statement`, `Methods`, `References`, `FULLTEXT` for matches outside tagged sections) |
| `dryad_doi_status` | `real` = resolved (HTTP status < 400); `fail` = did not resolve |
| `dryad_doi_status_code` | HTTP status code returned on resolution attempt |
| `Exclusion?` | Manual classification — see Exclusion Criteria below |

Resolution checks reflect a snapshot taken in May 2026. DOI resolution status can
change after publication through late deposition or withdrawal.

### `code/pipeline.py`

Four-stage data collection pipeline. Stages are independently resumable — each
writes a checkpoint to disk so re-running after a crash picks up where it left off.

| Stage | What it does |
|---|---|
| 1 | Queries Europe PMC for all 2024–2026 articles citing `10.5061/dryad` |
| 2 | Fetches full-text XML (JATS) for each PMC record; extracts Dryad DOIs, authors, affiliations |
| 3 | Dereferences each unique Dryad DOI via `https://doi.org/` and records the HTTP status |
| 4 | Deduplicates on Dryad DOI; enriches article DOIs with journal, publisher, type, and citation count via OpenAlex |

The final curated Excel was produced from the Stage 3 output by merging OpenAlex
metadata back onto all article–dataset pairs, adding the `Exclusion?` column via
manual classification, and removing internal pipeline columns.

### `code/figures.py`

Generates Figure 1 from `dryad_dois_2024_26.xlsx`. No network access required.
Writes `figure_1.png/pdf` (combined), `figure_1A.png/pdf` (waffle by year),
and `figure_1B.png/pdf` (publisher dot plot).

### `code/investigate_broken_dois.py`

Post-hoc classification of the 69 non-resolving DOIs using the DataCite and
Crossref APIs. Distinguishes between registered-but-broken, draft, never-registered,
and probable typo cases. Writes `broken_dryad_dois_report.csv`.

---

## Exclusion Criteria

| Value | Meaning | Disposition |
|---|---|---|
| `Included` | Primary study depositing new data to Dryad | Included |
| `CORRECTION` | Published correction to an included paper (verified no double-counting) | Included |
| `Secondary` | Reanalysis of a Dryad dataset from a prior study | Excluded |
| `Reference Only` | Dryad DOI appeared only in the reference list, not the analysis | Excluded |
| `RETRACTED` | Paper subsequently retracted | Excluded |

Final analytic population: **532 resolving + 69 non-resolving = 601 papers**.

---

## Reproducing the Analysis

### Requirements

Python 3.8 or later:

```bash
pip install -r requirements.txt
```

### Configuration

Before running, open each script and set the `EMAIL` / `OPENALEX_EMAIL` variable
to your email address. This is passed in API `User-Agent` headers to access the
OpenAlex and DataCite polite pools (higher rate limits, more reliable responses).
It is not stored or shared beyond the request header.

### Running order

```bash
# 1. Collect data from scratch (~2–3 hours; resumable if interrupted)
python code/pipeline.py

# 2. Reproduce Figure 1 (reads from Excel; ~5 seconds)
python code/figures.py

# 3. Investigate the 69 non-resolving DOIs (~1 minute)
python code/investigate_broken_dois.py
```

All scripts read from and write to the directory where they are run. The pipeline
caches full-text XML in `xml_cache/` (created automatically; not included in this
repository). The final curated Excel is already provided in `data/` — steps 2 and 3
can be run without re-running the pipeline.

---

## Limitations

- Coverage is limited to articles indexed in Europe PMC with full-text XML available.
- Resolution checks reflect a single point in time (May 2026).
- Manual classification (`Exclusion?`) was performed by a single researcher.
- The three categories of non-resolving DOI (404, Dryad private page, transient
  network failure) were not automatically distinguished at collection time;
  `investigate_broken_dois.py` provides post-hoc classification.

---

## Citation

If you use this data or code, please cite:

> Spick, M. (2026). *[Full citation — to be updated on publication]*

---

## Contact

Feedback is welcome from any researcher, author, or journal editor whose work
appears in this dataset, particularly where a non-resolving DOI has an
administrative explanation. The dataset will be updated to reflect confirmed
changes in availability. Issues and pull requests are welcome.
