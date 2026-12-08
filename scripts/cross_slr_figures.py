"""Publication figures for the aggregate cross-SLR comparison."""

import io

from scripts.trustse_comparative_summary import STYLES

LEGEND = ("Jev-Binary", "Jev-FourWay", "GPT COT", "GPT SELECTION")


def figures(tables, datasets):
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    from matplotlib.lines import Line2D
    from matplotlib.ticker import PercentFormatter

    frozen = tables["frozen-policy-effectiveness"]
    order = tuple(STYLES)
    outputs = {}
    extended = len(datasets) > 2
    conditional_name = "the curation denominator" if extended else "the BEHAVE curation denominator"
    conditional_footer = f"Open GPT marks use {conditional_name}. Whiskers show the rates allowed by the historical UK count."

    def finish(figure, filename, title, caption, handles=None, *, left=.095, stacked=False):
        figure.suptitle(title, x=left, y=.96, ha="left", fontsize=17, fontweight="bold")
        if handles:
            figure.legend(handles, LEGEND, loc="upper center", bbox_to_anchor=(.53, .89), ncol=4, frameon=False)
        figure.subplots_adjust(left=left, right=.975, top=.825 if stacked else .76 if handles else .84,
                               bottom=.13 if stacked else .19, wspace=.33 if stacked else .27,
                               **({"hspace": .45} if stacked else {}))
        figure.text(left, .039, caption, fontsize=9)
        for extension, options in (("png", {"dpi": 200}), ("svg", {"metadata": {"Date": None}})):
            with io.BytesIO() as stream:
                figure.savefig(stream, format=extension, facecolor="white", **options)
                outputs[f"{filename}.{extension}"] = stream.getvalue()
        plt.close(figure)

    def decorate(axis):
        axis.set_axisbelow(True)
        axis.grid(color="#dde4eb", linewidth=.7)
        axis.spines[["right", "top"]].set_visible(False)

    def panels(figsize):
        if extended:
            figure, axes = plt.subplots(2, 3, figsize=(14.4, 8.8), sharey=True)
            axes.flat[-1].set_visible(False)
            return figure, list(axes.flat[:len(datasets)])
        return plt.subplots(1, 2, figsize=figsize, sharey=True)

    with plt.rc_context({"font.size": 10, "axes.titleweight": "bold", "svg.hashsalt": "jev-cross-slr",
                         "svg.fonttype": "none", "axes.labelcolor": "#263745", "text.color": "#182c3b"}):
        handles = [Line2D([], [], marker=marker, color=color, linestyle="none", markersize=7)
                   for color, marker in STYLES.values()]
        lookup = {(r["dataset"], r["family"], r["configuration"]): r for r in frozen}
        cond = {(r["dataset"], r["configuration"]): r for r in tables["historical-gpt4-metrics"]
                if r["basis"] == "conditional_on_curation_class_totals"}
        for filename, title, metrics, caption in (
            ("frozen-classification", "Classification at the reported operating points",
             (("MCC", "Matthews correlation coefficient"), ("balanced_accuracy", "Balanced accuracy")),
             "Conventional metrics use definite classifications. Classification coverage is reported in the metric tables."),
            ("frozen-prefiltering", "Prefiltering at the reported operating points",
             (("work_saved", "Work Saved"), ("prefiltering_loss", "Prefiltering evidence loss")),
             f"Open GPT marks use {conditional_name}. Whiskers show all rates allowed by the historical UK count."),
        ):
            figure, axes = plt.subplots(1, 2, figsize=(14.4 if extended else 10.8, 4.75))
            for axis, (metric, title_axis) in zip(axes, metrics):
                for index, dataset in enumerate(datasets):
                    for offset, (family, name) in enumerate(order):
                        row = lookup[dataset, family, name]
                        value = row[metric]
                        color, marker = STYLES[family, name]
                        x = index + (offset - 1.5) * .15
                        if value is None:
                            value = cond[dataset, name][metric]
                            interval = [[value - row["evidence_loss_min"]], [row["evidence_loss_max"] - value]]
                            axis.errorbar(x, value, yerr=interval, marker=marker, color=color, capsize=4,
                                          markerfacecolor="white", linestyle="none", markersize=8, zorder=4)
                        else:
                            axis.scatter(x, value, color=color, marker=marker, s=57, zorder=4)
                axis.set_title(title_axis, loc="left")
                axis.set(xticks=range(len(datasets)), xticklabels=datasets, xlim=(-.44, len(datasets) - .56))
                if metric != "MCC":
                    axis.yaxis.set_major_formatter(PercentFormatter(1, decimals=0))
                if metric == "balanced_accuracy":
                    axis.set_ylim(.48, 1.01)
                if metric in ("work_saved", "prefiltering_loss"):
                    axis.set_ylim(bottom=-.015)
                decorate(axis)
            finish(figure, filename, title, caption, handles)

        figure, axes = panels((11.4, 5.2))
        for axis, dataset in zip(axes, datasets):
            for name in ("Jev-Binary", "Jev-FourWay"):
                color, marker = STYLES["Jev", name]
                rows = [row for row in tables["retrospective-operating-points"]
                        if row["dataset"] == dataset and row["configuration"] == name]
                front = sorted((row["prefiltering_loss"], row["work_saved"]) for row in rows if row["pareto"])
                axis.scatter([row["prefiltering_loss"] for row in rows], [row["work_saved"] for row in rows],
                             color=color, marker=marker, s=17, alpha=.25)
                axis.plot(*zip(*front), color=color, marker=marker, markersize=3.3, linewidth=1.45)
            for name in ("COT", "SELECTION"):
                row = lookup[dataset, "GPT-4-Turbo", name]
                loss = row["prefiltering_loss"]
                color, marker = STYLES["GPT-4-Turbo", name]
                if loss is None:
                    loss = cond[dataset, name]["prefiltering_loss"]
                    xerr = [[loss - row["evidence_loss_min"]], [row["evidence_loss_max"] - loss]]
                    axis.errorbar(loss, row["work_saved"], xerr=xerr, marker=marker, color=color, capsize=4,
                                  markerfacecolor="white", linestyle="none", markersize=8, zorder=5)
                else:
                    axis.scatter(loss, row["work_saved"], color=color, marker=marker, s=65, zorder=5)
            axis.set(title=dataset, xlabel="Prefiltering evidence loss", xlim=(-.006, None),
                     ylim=(-.015, 1.0 if extended else .8))
            axis.xaxis.set_major_formatter(PercentFormatter(1, decimals=0))
            axis.yaxis.set_major_formatter(PercentFormatter(1, decimals=0))
            decorate(axis)
        axes[0].set_ylabel("Work Saved")
        if extended:
            axes[3].set_ylabel("Work Saved")
        finish(figure, "retrospective-curves", "Retrospective Work Saved versus evidence loss",
               "Marks show observed gates. Lines connect Pareto points. Evidence-loss scales differ by review.\n"
               + conditional_footer, handles, stacked=extended)

        figure, axes = panels((11.3, 5.0))
        for axis, dataset in zip(axes, datasets):
            matches = [row for row in tables["matched-fn-budgets"] if row["dataset"] == dataset]
            historical = {name: lookup[dataset, "GPT-4-Turbo", name] for name in ("COT", "SELECTION")}
            targets = ("SELECTION", "COT")
            if extended:
                targets = sorted(targets, key=lambda name: historical[name]["FN"])
            series = {}
            for name in ("Jev-Binary", "Jev-FourWay"):
                relevant = {r["historical_prompt"]: r for r in matches if r["configuration"] == name}
                series[name] = ([relevant["COT"]["zero_FN_work_saved"]]
                                + [relevant[key]["jev_work_saved"] for key in targets])
            for i, name in enumerate(("Jev-Binary", "Jev-FourWay")):
                axis.bar([x + (i - .5) * .23 for x in range(3)], series[name], width=.21, color=STYLES["Jev", name][0])
            for index, name in enumerate(targets, 1):
                color, marker = STYLES["GPT-4-Turbo", name]
                axis.scatter(index + .26, historical[name]["work_saved"], s=75, color=color, marker=marker, zorder=5)
            axis.set(title=dataset, xticks=range(3), xlabel="False-negative budget", ylim=(0, 1.0 if extended else .8),
                     xticklabels=["0", *[f"{historical[key]['FN']} · {key}" for key in targets]])
            axis.yaxis.set_major_formatter(PercentFormatter(1, decimals=0))
            decorate(axis)
        axes[0].set_ylabel("Maximum Work Saved")
        if extended:
            axes[3].set_ylabel("Maximum Work Saved")
        finish(figure, "matched-fn-budgets", "Work Saved at matched false-negative budgets",
               "Jev bars use exact retrospective gates. GPT markers show the corresponding archived operating points.",
               handles, stacked=extended)

        execution = [row for row in tables["execution-summary"] if row["family"] == "Jev"]
        figure, axes = plt.subplots(1, 2, figsize=(11.2, 6.8 if extended else 4.7))
        labels = [f"{row['dataset']} {row['configuration']}" for row in execution]
        for axis, (values, label) in zip(axes, (
            ([row["accepted_articles_per_second"] for row in execution], "Accepted predictions per second"),
            ([float(1000 * row["cost_usd"] / row["accepted"]) if row["cost_usd"] is not None else float("nan")
              for row in execution], "Reported USD per 1,000 accepted"),
        )):
            axis.barh(labels, values, color=[STYLES["Jev", row["configuration"]][0] for row in execution], height=.55)
            axis.set_xlabel(label)
            axis.invert_yaxis()
            decorate(axis)
        figure.align_ylabels()
        finish(figure, "execution-performance", "OpenRouter throughput and API cost",
               "Session times include local persistence. Comparable historical runtime and cost were unavailable.", left=.15)
    return outputs
