#plot_runtimes.py

# Will plot the runtimes of the experiments that have been run. It will read the manifest_with_runtimes.csv file and plot the runtimes of the experiments that have been run.
# The plot will be saved in the same directory as the manifest_with_runtimes.csv file

import pandas as pd
import matplotlib.pyplot as plt
from pathlib import Path

benchmark_dir = Path(__file__).resolve().parent
df = pd.read_csv(benchmark_dir / "manifest_with_runtimes.csv")
df = df[(df["run_id"].str[1:].astype(int) <= 48) & (df["runtime"] > 0)]

baseline_columns = ["system", "start_date", "horizon_length", "seed", "mipgap"]
lazy_baseline = (
	df[df["solve_method"] == "LAZY"]
	[baseline_columns + ["OFV"]]
	.rename(columns={"OFV": "lazy_OFV"})
)
df = df.merge(lazy_baseline, on=baseline_columns, how="inner")
df["OFV_pct_diff"] = (df["OFV"] - df["lazy_OFV"]) / df["lazy_OFV"] * 100

config_columns = [
	"solve_method", "system", "start_date", "horizon_length", "F", "L",
	"relax_l", "mipgap", "rh_window_mode",
]
summary = df.groupby(config_columns, dropna=False, sort=False).agg(
	runtime_mean=("runtime", "mean"),
	runtime_p25=("runtime", lambda values: values.quantile(0.25)),
	runtime_p75=("runtime", lambda values: values.quantile(0.75)),
	OFV_pct_diff_mean=("OFV_pct_diff", "mean"),
	OFV_pct_diff_p25=("OFV_pct_diff", lambda values: values.quantile(0.25)),
	OFV_pct_diff_p75=("OFV_pct_diff", lambda values: values.quantile(0.75)),
).reset_index()

def config_label(row):
	if row["solve_method"] == "LAZY":
		return "LAZY"
	if row["rh_window_mode"] == "remaining_horizon":
		return f"RH F{int(row['F'])} remaining"
	return f"RH F{int(row['F'])} L{int(row['L'])} relax={row['relax_l']}"

for start_date, date_summary in summary.groupby("start_date", sort=False):
	labels = date_summary.apply(config_label, axis=1)
	fig, ax = plt.subplots(figsize=(12, 8))
	colors = plt.get_cmap("tab10").colors
	for i, (_, row) in enumerate(date_summary.iterrows()):
		color = colors[i % len(colors)]
		ax.errorbar(
			[row["OFV_pct_diff_mean"]], [row["runtime_mean"]],
			xerr=[[
				row["OFV_pct_diff_mean"] - row["OFV_pct_diff_p25"]
			], [
				row["OFV_pct_diff_p75"] - row["OFV_pct_diff_mean"]
			]],
			yerr=[[
				row["runtime_mean"] - row["runtime_p25"]
			], [
				row["runtime_p75"] - row["runtime_mean"]
			]],
			fmt="o", capsize=4, color=color,
		)
		ax.annotate(
			labels.iloc[i], (row["OFV_pct_diff_mean"], row["runtime_mean"]),
			xytext=(5, 5), textcoords="offset points", fontsize=8, color=color,
		)
	ax.set_xlabel("OFV difference from LAZY (%) (25th-75th percentile range)")
	ax.set_ylabel("Mean runtime in seconds (25th-75th percentile range)")
	ax.set_title(
		f"Mean runtime vs. mean OFV ({start_date})\n"
		"Bars show the 25th-75th percentile range across seeds"
	)
	ax.grid(alpha=0.3)
	fig.tight_layout()
	date_label = pd.to_datetime(start_date).strftime("%Y-%m-%d")
	plot_path = benchmark_dir / "runs" / f"runtimes_until_R048_{date_label}.png"
	fig.savefig(plot_path, dpi=200, bbox_inches="tight")
	print(f"Saved plot to {plot_path}")

plt.show()
