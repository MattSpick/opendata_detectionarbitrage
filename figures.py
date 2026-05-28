# -*- coding: utf-8 -*-
"""
Generate Figure 1 from the curated analysis dataset.

Reads:  dryad_dois_2024_26.xlsx  (must be in the working directory)

Writes (all in the working directory):
    figure_1.png / figure_1.pdf         Combined two-panel figure
    figure_1A.png / figure_1A.pdf       Panel A only (waffle by year)
    figure_1B.png / figure_1B.pdf       Panel B only (publisher dot plot)

Panel A — unit/waffle chart showing DOI resolution status for each paper,
           grouped by publication year with failure rate annotations.
Panel B — publisher-stratified failure rates with 95% Wilson confidence
           intervals; vertical reference line at the corpus mean.
"""

#%% SETUP

import math
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
from matplotlib.lines import Line2D

xlsx_path  = "dryad_dois_2024_26.xlsx"
sheet_name = 0

RED    = "#e84a4a"
GREY   = "#b7b7af"
CI_RED = "#f3a4a4"

plt.rcParams.update({
    "font.size":      10,
    "axes.labelsize": 11,
    "xtick.labelsize": 10,
    "ytick.labelsize": 10,
    "font.family":    "DejaVu Sans",
    "pdf.fonttype":   42,
    "ps.fonttype":    42,
})

df = pd.read_excel(xlsx_path, sheet_name=sheet_name)

include_status = df["Exclusion?"].astype(str).str.strip().str.lower()
dat = df[include_status.isin(["included", "correction"])].copy()

dat["failed"] = dat["dryad_doi_status"].astype(str).str.lower().isin(
    ["fail", "failed", "non-resolving", "non resolving", "404"]
)

# ---- Sanity checks -------------------------------------------------------
print("Included analytic rows:", len(dat))
print("Failed:   ", int(dat["failed"].sum()))
print("Resolving:", int((~dat["failed"]).sum()))
print(f"Overall failure rate: {dat['failed'].mean():.3f}")
print("\nBy year:")
print(pd.crosstab(dat["pub_year"], dat["failed"], margins=True))


# ---- Helpers -------------------------------------------------------------
def wilson_ci(k, n, z=1.96):
    """95% Wilson score confidence interval for a proportion k/n."""
    if n == 0:
        return np.nan, np.nan
    p = k / n
    denom = 1 + z**2 / n
    centre = (p + z**2 / (2 * n)) / denom
    half = z * math.sqrt((p * (1 - p) / n) + (z**2 / (4 * n**2))) / denom
    return centre - half, centre + half


# ---- Data: Panel A -------------------------------------------------------
year_counts = dat.groupby(["pub_year", "failed"]).size().unstack(fill_value=0)
year_counts = year_counts.rename(columns={False: "resolving", True: "non_resolving"})
for col in ["resolving", "non_resolving"]:
    if col not in year_counts.columns:
        year_counts[col] = 0
year_counts = year_counts.sort_index()

# ---- Data: Panel B -------------------------------------------------------
pub = dat.groupby("Publisher")["failed"].agg(["sum", "count"]).rename(
    columns={"sum": "failures", "count": "n"}
)
pub = pub[pub["n"] >= 15].copy()
pub["fail_rate"] = pub["failures"] / pub["n"]
cis = pub.apply(lambda r: wilson_ci(int(r["failures"]), int(r["n"])), axis=1)
pub["ci_low"]  = [x[0] for x in cis]
pub["ci_high"] = [x[1] for x in cis]
pub = pub.sort_values("fail_rate", ascending=False)

print("\nPublisher n >= 15:")
print(pub[["failures", "n", "fail_rate"]].to_string())

corpus_rate = dat["failed"].mean()

# ---- Shared layout parameters for the waffle panels ---------------------
tile           = 0.80
gap            = 0.08
cols_per_year  = 26
row_gap        = 3.0
label_space    = 9.0          # x-coordinate where waffle blocks start
label_anchor   = label_space - 0.9   # right edge for right-aligned year labels

blocks = []
for year, row in year_counts.iterrows():
    resolving     = int(row["resolving"])
    non_resolving = int(row["non_resolving"])
    total         = resolving + non_resolving
    rows          = math.ceil(total / cols_per_year)
    blocks.append({
        "year":      int(year),
        "resolving": resolving,
        "failed":    non_resolving,
        "total":     total,
        "rows":      rows,
    })

total_tile_height = (
    sum(b["rows"] for b in blocks) * (tile + gap)
    + (len(blocks) - 1) * row_gap
)
max_width = cols_per_year * (tile + gap)

n_fail      = int(dat["failed"].sum())
n_resolving = int((~dat["failed"]).sum())

legend_handles = [
    Line2D([0], [0], marker="s", linestyle="None", markerfacecolor=RED,
           markeredgecolor="none", markersize=8, label=f"Non-resolving ({n_fail})"),
    Line2D([0], [0], marker="s", linestyle="None", markerfacecolor=GREY,
           markeredgecolor="none", markersize=8, label=f"Resolving ({n_resolving})"),
]


def draw_waffle(ax):
    """Draw the year-by-year waffle chart on *ax*."""
    current_top = total_tile_height
    for b in blocks:
        block_height = b["rows"] * (tile + gap)
        block_top    = current_top
        block_bottom = block_top - block_height
        x0           = label_space

        statuses = [True] * b["failed"] + [False] * b["resolving"]
        for i, status_failed in enumerate(statuses):
            col          = i % cols_per_year
            row_from_top = i // cols_per_year
            x      = x0 + col * (tile + gap)
            y_tile = block_top - (row_from_top + 1) * (tile + gap)
            ax.add_patch(Rectangle(
                (x, y_tile), tile, tile,
                facecolor=RED if status_failed else GREY,
                edgecolor="white", linewidth=0.40,
            ))

        label_y = (block_top + block_bottom) / 2
        ax.text(label_anchor, label_y + 0.95,
                f"{b['year']}", ha="right", va="center", fontsize=14)
        ax.text(label_anchor, label_y,
                f"{b['total']} papers", ha="right", va="center", fontsize=10)
        ax.text(label_anchor, label_y - 0.75,
                f"{b['failed']}/{b['total']} failed "
                f"({100 * b['failed'] / b['total']:.1f}%)",
                ha="right", va="center", fontsize=10)

        current_top = block_bottom - row_gap

    ax.text(
        label_space, total_tile_height + 0.8,
        f"{100 * corpus_rate:.1f}% non-resolving; "
        f"each square = one paper (n={len(dat)})",
        ha="left", va="bottom", fontsize=11, color="dimgray",
    )
    ax.legend(
        handles=legend_handles,
        loc="lower center",
        bbox_to_anchor=(0.57, -0.055),
        ncol=2, frameon=False, fontsize=10,
        handlelength=0.8, handletextpad=0.4, columnspacing=1.4,
    )
    ax.set_xlim(-1.5, label_space + max_width + 0.5)
    ax.set_ylim(-1.0, total_tile_height + 1.6)
    ax.set_aspect("equal", adjustable="box")
    ax.axis("off")


def draw_publisher_dotplot(ax):
    """Draw the publisher Wilson-CI dot plot on *ax*."""
    y = np.arange(len(pub))[::-1]

    ax.hlines(y=y,
              xmin=pub["ci_low"] * 100, xmax=pub["ci_high"] * 100,
              color=CI_RED, linewidth=3)
    ax.scatter(pub["fail_rate"] * 100, y, color=RED, s=65, zorder=3)

    ax.axvline(corpus_rate * 100, color="gray", linestyle="--", linewidth=1)
    ax.text(corpus_rate * 100 + 0.7, max(y) + 0.42,
            f"Corpus mean ({corpus_rate * 100:.1f}%)",
            color="dimgray", fontsize=9, ha="left", va="bottom")

    for yi, (_, r) in zip(y, pub.iterrows()):
        label_x = min(r["ci_high"] * 100 + 1.0, 60.8)
        ax.text(label_x, yi, f"{int(r['failures'])}/{int(r['n'])}",
                va="center", ha="left", fontsize=10, color="dimgray")

    ax.set_yticks(y)
    ax.set_yticklabels(pub.index, fontsize=10)
    ax.set_xlabel("Dryad DOI resolution failure rate (%)", fontsize=11)
    ax.set_xlim(0, 62)
    ax.set_ylim(min(y) - 0.6, max(y) + 0.6)
    ax.grid(axis="x", alpha=0.25)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)


# ======================================================
# Combined figure (Figure 1)
# ======================================================
fig, (axA, axB) = plt.subplots(
    1, 2, figsize=(15.5, 7.0),
    gridspec_kw={"width_ratios": [1.05, 1.35], "wspace": 0.34},
)
draw_waffle(axA)
draw_publisher_dotplot(axB)
plt.subplots_adjust(left=0.04, right=0.985, bottom=0.12, top=0.94, wspace=0.34)
fig.savefig("figure_1.png", dpi=300, bbox_inches="tight")
fig.savefig("figure_1.pdf",           bbox_inches="tight")
plt.close(fig)
print("Saved figure_1.png / figure_1.pdf")

# ======================================================
# Panel A only
# ======================================================
figA, axA2 = plt.subplots(figsize=(8.4, 6.8))
draw_waffle(axA2)
figA.subplots_adjust(left=0.04, right=0.98, bottom=0.12, top=0.94)
figA.savefig("figure_1A.png", dpi=300, bbox_inches="tight")
figA.savefig("figure_1A.pdf",           bbox_inches="tight")
plt.close(figA)
print("Saved figure_1A.png / figure_1A.pdf")

# ======================================================
# Panel B only
# ======================================================
figB, axB2 = plt.subplots(figsize=(8.8, 6.2))
draw_publisher_dotplot(axB2)
figB.subplots_adjust(left=0.31, right=0.98, bottom=0.14, top=0.94)
figB.savefig("figure_1B.png", dpi=300, bbox_inches="tight")
figB.savefig("figure_1B.pdf",           bbox_inches="tight")
plt.close(figB)
print("Saved figure_1B.png / figure_1B.pdf")
