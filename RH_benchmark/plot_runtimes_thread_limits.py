import json
import re
from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.colors import to_rgb
from matplotlib.lines import Line2D


benchmark_dir = Path(__file__).resolve().parent
df = pd.read_csv(benchmark_dir / "manifest_with_runtimes.csv")
run_numbers = df["run_id"].str[1:].astype(int)
df = df[run_numbers.between(1, 80)].copy()


def has_completed_results(row):
	run_dir = benchmark_dir / "runs" / row["run_id"]
	if row["rh_window_mode"] == "remaining_horizon":
		run_dir /= "remaining_horizon"
	results_file = run_dir / "results.json"
	if not results_file.exists():
		return False
	try:
		return json.loads(results_file.read_text()).get("status") == "completed"
	except (OSError, json.JSONDecodeError):
		return False


def get_thread_limit(run_id):
	log_files = (benchmark_dir / "runs" / run_id).glob("slurm-*.out")
	thread_limits = set()
	for log_file in log_files:
		thread_limits.update(
			int(match)
			for match in re.findall(r"using up to (\d+) threads", log_file.read_text(errors="ignore"))
		)
	return next(iter(thread_limits)) if len(thread_limits) == 1 else None


df = df[df.apply(has_completed_results, axis=1) & (df["runtime"] > 0) & (df["OFV"] > 0)].copy()
df["threads"] = df["run_id"].map(get_thread_limit)
df = df.dropna(subset=["threads"])
df["threads"] = df["threads"].astype(int)
print(f"Plotting {len(df)} completed runs with positive runtimes from R001-R080.")
print(f"Thread limits found: {sorted(df['threads'].unique())}")

config_columns = [
	"solve_method", "system", "start_date", "horizon_length", "F", "L",
	"relax_l", "mipgap", "rh_window_mode", "threads",
]
summary = df.groupby(config_columns, dropna=False, sort=False).agg(
	runtime_mean=("runtime", "mean"),
	runtime_p25=("runtime", lambda values: values.quantile(0.25)),
	runtime_p75=("runtime", lambda values: values.quantile(0.75)),
	runtime_n=("runtime", "count"),
	OFV_mean=("OFV", "mean"),
	OFV_p25=("OFV", lambda values: values.quantile(0.25)),
	OFV_p75=("OFV", lambda values: values.quantile(0.75)),
).reset_index()


def config_label(row):
	if row["solve_method"] == "LAZY":
		return "LAZY"
	if row["rh_window_mode"] == "remaining_horizon":
		label = f"RH F{int(row['F'])} remaining"
	else:
		label = f"RH F{int(row['F'])} L{int(row['L'])} relax={row['relax_l']}"
	return label


def thread_color(base_color, threads):
	rgb = to_rgb(base_color)
	lighten = 0.4 if threads == 2 else 0
	return tuple(channel + (1 - channel) * lighten for channel in rgb)


for start_date, date_summary in summary.groupby("start_date", sort=False):
	date_summary = date_summary.copy()
	date_summary["config_label"] = date_summary.apply(config_label, axis=1)
	configs = list(date_summary["config_label"].drop_duplicates())
	config_positions = {config: i for i, config in enumerate(configs)}
	base_colors = plt.get_cmap("tab10").colors
	fig, (runtime_ax, ofv_ax) = plt.subplots(2, 1, figsize=(14, 10), sharex=True)

	for config in configs:
		config_rows = date_summary[date_summary["config_label"] == config].sort_values("threads")
		position = config_positions[config]
		base_color = base_colors[position % len(base_colors)]
		thread_count = len(config_rows)
		for i, (_, row) in enumerate(config_rows.iterrows()):
			x = position + (i - (thread_count - 1) / 2) * 0.18
			color = thread_color(base_color, row["threads"])
			for ax, mean_key, p25_key, p75_key in (
				(runtime_ax, "runtime_mean", "runtime_p25", "runtime_p75"),
				(ofv_ax, "OFV_mean", "OFV_p25", "OFV_p75"),
			):
				ax.vlines(x, row[p25_key], row[p75_key], color=color, linewidth=1.5)
				ax.hlines([row[p25_key], row[p75_key]], x - 0.035, x + 0.035, color=color, linewidth=1.5)
				ax.scatter(x, row[mean_key], color=color, s=40, zorder=3)
			runtime_ax.annotate(
				f"Th={row['threads']} (n={int(row['runtime_n'])})",
				(x, row["runtime_mean"]), xytext=(4, 4), textcoords="offset points",
				fontsize=8, color=color,
			)

	runtime_ax.set_ylabel("Runtime (seconds)")
	runtime_ax.set_title(f"Runtime by configuration and thread limit ({start_date})")
	runtime_ax.grid(axis="y", alpha=0.3)
	ofv_ax.set_ylabel("Objective value (OFV)")
	ofv_ax.set_xticks(range(len(configs)))
	ofv_ax.set_xticklabels(configs, rotation=35, ha="right")
	ofv_ax.grid(axis="y", alpha=0.3)
	thread_handles = [
		Line2D([0], [0], marker="o", color="#999999", linestyle="none", label="Th=2 (lighter)"),
		Line2D([0], [0], marker="o", color="#555555", linestyle="none", label="Th=8 (darker)"),
	]
	fig.legend(handles=thread_handles, loc="upper right")
	fig.suptitle("Points are means; vertical ranges show the 25th-75th percentile across completed runs")
	fig.tight_layout()
	date_label = pd.to_datetime(start_date).strftime("%Y-%m-%d")
	plot_path = benchmark_dir / f"thread_comparison_R001_R080_{date_label}.png"
	fig.savefig(plot_path, dpi=200, bbox_inches="tight")
	print(f"Saved plot to {plot_path}")

plt.show()