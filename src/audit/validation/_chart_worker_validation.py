"""Child-process chart worker for the validation suite.

Reads JSON from stdin and writes charts/validation.png.
Exits nonzero on any failure.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read())
    except Exception as exc:
        print("parse error: %s" % exc, file=sys.stderr)
        return 1
    out_path = payload.get("out_path")
    if not out_path:
        print("missing out_path", file=sys.stderr)
        return 1

    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError as exc:
        print("matplotlib unavailable: %s" % exc, file=sys.stderr)
        return 1

    detection_curves = payload.get("detection_curves") or {}
    false_alarms = payload.get("false_alarms") or {}

    n_scenarios = max(len(detection_curves), 1)
    fig, axes = plt.subplots(1, 2, figsize=(12, 5))
    ax_detect = axes[0]
    ax_fa = axes[1]

    # Expected-verdict agreement by scenario
    scenario_names = list(detection_curves.keys())
    for idx, (sc_name, curves) in enumerate(detection_curves.items()):
        rates = [pc.get("expected_match_rate") or 0.0 for pc in curves]
        x = list(range(len(rates)))
        yerr_lo = [
            (pc.get("expected_match_rate") or 0.0) - pc.get("wilson_90_lo", 0.0)
            for pc in curves
        ]
        yerr_hi = [
            pc.get("wilson_90_hi", 0.0) - (pc.get("expected_match_rate") or 0.0)
            for pc in curves
        ]
        ax_detect.errorbar(
            x, rates,
            yerr=[yerr_lo, yerr_hi],
            label=sc_name,
            marker="o",
            capsize=4,
        )
    ax_detect.set_title("Expected-Verdict Agreement by Scenario")
    ax_detect.set_ylabel("Expected-Verdict Match Rate")
    ax_detect.set_xlabel("Parameter Index")
    ax_detect.set_ylim(0, 1.05)
    ax_detect.legend(fontsize=7)
    ax_detect.set_xticks([])

    # False alarm rates
    fa_null = false_alarms.get("null", {})
    fa_trans = false_alarms.get("transient_dip", {})
    names = ["null", "transient_dip"]
    rates_fa = [
        fa_null.get("false_alarm_rate") or 0.0,
        fa_trans.get("false_alarm_rate") or 0.0,
    ]
    bars = ax_fa.bar(names, rates_fa, color=["steelblue", "tomato"])
    ax_fa.set_title("False Alarm Rate")
    ax_fa.set_ylabel("False Alarm Rate")
    ax_fa.set_ylim(0, 1.05)
    for bar, rate in zip(bars, rates_fa):
        ax_fa.text(bar.get_x() + bar.get_width() / 2, rate + 0.02,
                   "%.3f" % rate, ha="center", fontsize=9)

    fig.tight_layout()

    out_dir = os.path.dirname(out_path) or "."
    fd, tmp = tempfile.mkstemp(dir=out_dir, prefix=".valchart_", suffix=".tmp.png")
    os.close(fd)
    try:
        fig.savefig(tmp, dpi=100, bbox_inches="tight", format="png")
        plt.close(fig)
        os.replace(tmp, out_path)
    except Exception as exc:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        print("save error: %s" % exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
