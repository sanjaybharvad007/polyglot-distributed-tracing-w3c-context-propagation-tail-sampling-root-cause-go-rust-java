"""Draw the figures in results/figures from the JSON files the experiments wrote."""
import json
import pathlib

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = pathlib.Path(__file__).resolve().parents[1]
RES, FIG = ROOT / "results", ROOT / "results" / "figures"
BLUE, ORANGE, AQUA, YELLOW = "#257de0", "#f47230", "#00b894", "#f2a600"
INK, MUTED, GRID, REF = "#191919", "#666666", "#e6e6e6", "#9a9a9a"
LANGS = ["go", "python", "java", "typescript", "rust", "ruby"]

plt.rcParams.update({"font.size": 10, "axes.edgecolor": GRID, "axes.labelcolor": MUTED, "xtick.color": MUTED, "ytick.color": MUTED,
                     "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True, "grid.color": GRID, "axes.axisbelow": True,
                     "axes.titlesize": 11, "axes.titleweight": "bold", "axes.titlecolor": INK, "axes.titlelocation": "left", "legend.frameon": False})


def load(name):
    return json.loads((RES / f"{name}.json").read_text())


def save(fig, name):
    FIG.mkdir(parents=True, exist_ok=True)
    fig.savefig(FIG / name, dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print(f"wrote results/figures/{name}")


def grouped(ax, groups, series, fmt="{:.0f}", width=0.36, pad=0.0):
    """series: list of (label, colour, values). Bars side by side with the value written above each."""
    n = len(series)
    for k, (label, colour, values) in enumerate(series):
        xs = [i + (k - (n - 1) / 2) * width for i in range(len(groups))]
        ax.bar(xs, values, width=width * 0.94, color=colour, label=label)
        for x, v in zip(xs, values):
            ax.text(x, v + pad, fmt.format(v), ha="center", va="bottom", fontsize=8.5, color=INK)
    ax.set_xticks(range(len(groups)), groups)
    ax.grid(axis="x", visible=False)


def conformance():
    first = load("conformance_first_versions")
    fig, ax = plt.subplots(figsize=(7.2, 3.4))
    values = [first["accepted"][l] for l in LANGS]
    grouped(ax, LANGS, [("first version", BLUE, values)], width=0.6, pad=40)
    correct = 4054
    ax.axhline(correct, color=REF, lw=1)
    ax.text(5.5, correct + 60, f"{correct:,} are valid", va="bottom", ha="right", fontsize=8.5, color=MUTED)
    ax.set_xlim(-0.6, 5.6)
    ax.set_ylim(0, 5400)
    ax.set_ylabel(f"headers accepted, of {first['headers']:,}")
    ax.set_title("First versions of six parsers: all accepted invalid headers, in five different ways")
    save(fig, "conformance_first_versions.png")


def hop_cost():
    hop = load("propagation")["hop_cost"]
    fig, ax = plt.subplots(figsize=(7.2, 3.4))
    grouped(ax, LANGS, [("tracing off", BLUE, [hop[l]["tracing_off"]["p50_ms"] for l in LANGS]), ("tracing on", ORANGE, [hop[l]["tracing_on"]["p50_ms"] for l in LANGS])], fmt="{:.2f}", pad=0.04)
    ax.set_ylim(0, 4.1)
    ax.set_ylabel("median request time (ms)")
    ax.set_title("Two nodes of one language, no work: what a hop costs, with and without tracing")
    ax.legend(loc="upper left", fontsize=8.5)
    save(fig, "hop_cost.png")


def sampling():
    rows = load("sampling")["strategies"]
    names = ["keep\neverything", "head 10%,\npropagated", "10% per service,\nindependently", "tail: errors, slow,\n3% of the rest"]
    fig, ax = plt.subplots(figsize=(8.6, 3.6))
    grouped(ax, names, [("spans stored", BLUE, [100 * r["share_of_spans_stored"] for r in rows]),
                        ("failed traces kept whole", ORANGE, [100 * r["error_traces_kept_share"] for r in rows]),
                        ("slow traces kept whole", AQUA, [100 * r["slow_traces_kept_share"] for r in rows])], width=0.27, pad=1)
    ax.set_ylim(0, 118)
    ax.set_ylabel("percent")
    ax.set_title("Same traffic, four sampling strategies")
    ax.legend(loc="upper center", ncol=3, fontsize=8.5, bbox_to_anchor=(0.5, -0.2))
    save(fig, "sampling.png")


def rootcause():
    rc = load("rootcause")
    services = [r["fault_in"] for r in rc["latency"]]
    fig, axes = plt.subplots(1, 2, figsize=(10.4, 3.5), sharey=True)
    grouped(axes[0], services, [("ranked by request time", BLUE, [r["rank_by_request_time"] for r in rc["latency"]]),
                                ("ranked by own time", ORANGE, [r["rank_by_own_time"] for r in rc["latency"]])], pad=0.05)
    axes[0].set_title("Slow service: where the faulty one lands in the ranking")
    grouped(axes[1], services, [("ranked by error spans", BLUE, [r["rank_by_error_spans"] for r in rc["errors"]]),
                                ("ranked by where errors start", ORANGE, [r["rank_by_origin"] for r in rc["errors"]])], pad=0.05)
    axes[1].set_title("Failing service")
    for ax in axes:
        ax.set_ylim(0, 5.2)
        ax.set_yticks([1, 2, 3, 4])
        ax.set_xlabel("service the fault was put into")
        ax.legend(loc="upper left", fontsize=8.5)
    axes[0].set_ylabel("rank of the faulty service (1 = found)")
    save(fig, "rootcause.png")


if __name__ == "__main__":
    conformance()
    hop_cost()
    sampling()
    rootcause()
