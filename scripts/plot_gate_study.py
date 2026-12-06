"""Plot the C1 request-point comparison from the generated timing CSV."""

import argparse
import csv
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
from matplotlib import font_manager
from matplotlib import pyplot as plt

CASES = ("n03-mid", "n12-mid", "n20-mid", "n20-stress")
POINTS = ("bay", "gate")
COLORS = ("#778ca3", "#087f79")
DEFAULT_DIR = Path("outputs/gate-study/timing")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stages", type=Path, default=DEFAULT_DIR / "stages.csv")
    parser.add_argument("--out", type=Path, default=DEFAULT_DIR / "summary.png")
    parser.add_argument("--font", type=Path, default=Path("C:/Windows/Fonts/msyh.ttc"),
                        help="Chinese-capable font file; use English labels when unavailable")
    args = parser.parse_args()
    with args.stages.open(encoding="utf-8", newline="") as file:
        data = {(row["case_id"], row["request_point"]): row for row in csv.DictReader(file)}

    chinese = args.font.is_file()
    if chinese:
        font_manager.fontManager.addfont(str(args.font))
        plt.rcParams["font.family"] = font_manager.FontProperties(fname=str(args.font)).get_name()
    plt.rcParams.update({"axes.unicode_minus": False, "text.color": "#152536", "font.size": 12,
                         "axes.labelcolor": "#152536", "xtick.color": "#34495d", "ytick.color": "#34495d"})
    variants = ("泊位申请", "入口申请") if chinese else ("Bay request", "Gate request")
    fig, (left, right) = plt.subplots(1, 2, figsize=(13, 6.5), gridspec_kw={"width_ratios": [1.1, 1]})
    fig.subplots_adjust(left=.065, right=.965, bottom=.205, top=.70, wspace=.34)
    fig.text(.065, .93, "在入口申请，缩短了 C1 的保留时间" if chinese else "Requesting at the gate shortens C1 reservations",
             fontsize=24, weight="bold")
    occupancy = [float(data["n20-mid", point]["mean_occupancy_s"]) for point in POINTS]
    comparison = f"{occupancy[0]:.2f}" if occupancy[0] == occupancy[1] else f"{occupancy[0]:.2f} / {occupancy[1]:.2f}"
    caption = (f"同一条通道、同一事件广播策略、同一批订单  |  车体实际占道平均为 {comparison} 秒" if chinese
               else f"Same corridor, event broadcast policy and orders  |  {comparison} s of physical occupancy")
    fig.text(.065, .855, caption, fontsize=13, color="#40586a")

    for point, offset, color, label in zip(POINTS, (-.18, .18), COLORS, variants, strict=True):
        counts = [float(data[case, point]["mean_completed"]) for case in CASES]
        bars = left.bar([i + offset for i in range(len(CASES))], counts, .33, color=color, label=label, zorder=3)
        left.bar_label(bars, labels=[f"{n:.2f}".rstrip("0").rstrip(".") for n in counts], padding=4, fontsize=11)
    left.set_xticks(range(len(CASES)), ("3 台\n中负载", "12 台\n中负载", "20 台\n中负载", "20 台\n组合压力")
                    if chinese else ("3 vehicles\nMedium", "12 vehicles\nMedium", "20 vehicles\nMedium",
                                     "20 vehicles\nCombined stress"))
    left.set_ylim(0, 21)
    left.set_yticks([0, 5, 10, 15, 20])
    left.set_title("150 秒内完成单数" if chinese else "Orders completed in 150 seconds", loc="left", weight="bold")
    left.legend(frameon=False, loc="upper right", ncol=2, fontsize=10)

    labels = ("授权到入道", "实际占道", "授权与释放投递") if chinese else (
        "Grant to entry", "Physical occupancy", "Grant and release delivery",
    )
    for y, point in enumerate(POINTS):
        row = data["n20-mid", point]
        stages = (float(row["mean_granted_to_entry_s"]), float(row["mean_occupancy_s"]),
                  float(row["mean_grant_transport_s"]) + float(row["mean_exit_to_release_s"]))
        start = 0
        for index, (duration, label, color) in enumerate(zip(stages, labels, ("#e3a255", "#087f79", "#b8c7d6"),
                                                             strict=True)):
            right.barh(y, duration, left=start, height=.46, color=color, label=label if y == 0 else None, zorder=3)
            if duration > 1:
                right.text(start + duration / 2, y, f"{duration:.2f}", ha="center", va="center",
                           color="white" if index == 1 else "#182737", fontsize=11, weight="bold")
            start += duration
        right.text(start + .2, y, f"{start:.2f} {'秒' if chinese else 's'}", va="center", fontsize=11)
    right.set_xlim(0, 16.7)
    right.set_yticks((0, 1), variants)
    right.invert_yaxis()
    right.set_xticks((0, 4, 8, 12, 16))
    right.set_xlabel("秒" if chinese else "Seconds")
    right.set_title("20 台中负载的平均保留时长" if chinese else "Mean reservation time, 20 vehicles at medium load",
                    loc="left", weight="bold")
    right.legend(frameon=False, loc="upper center", bbox_to_anchor=(.5, -.16), fontsize=9,
                 ncol=3, handlelength=1, columnspacing=.9)
    for ax, grid in ((left, "y"), (right, "x")):
        ax.grid(axis=grid, color="#e2ebf0", linewidth=.75, zorder=0)
        ax.tick_params(length=0)
        for spine in ax.spines.values():
            spine.set_visible(False)
    fig.text(.065, .04, "每工况 3 个随机种子。完成数为各次运行均值，保留时长基于已完整观测到释放的交接。"
             if chinese else "Three seeds per condition. Order counts average runs; reservation times use fully observed handoffs.",
             fontsize=10, color="#526676")
    args.out.parent.mkdir(exist_ok=True, parents=True)
    fig.savefig(args.out, dpi=150, facecolor="white")


if __name__ == "__main__":
    main()
