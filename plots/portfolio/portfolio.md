# GeoSpectra portfolio overview

Synthetic injected entries may be included.  These are demonstrations,
not real-world evidence.

- Plots: 4 (ok 0, errors 4)
- Synthetic entries: 2
- Reused report packages: 0
- Overview figure: ok

[Portfolio overview figure](portfolio_overview.png)

| Plot | Name | Synthetic | Verdict | Confidence | Source | Report |
|---|---|---|---|---|---|---|
| example | Synthetic pipeline smoke-test plot | yes | n/a | n/a | ERROR | - |
| example_long | Long-window null plot (pipeline test, never planted) | yes | n/a | n/a | ERROR | - |
| real_loss_2023 | Real satellite-observed land-cover loss, 2023 (detection backtest) | no | n/a | n/a | ERROR | - |
| real_loss_2024 | Real satellite-observed land-cover loss, 2024 (detection backtest) | no | n/a | n/a | ERROR | - |

## Notes

- Valid report packages were reused when `--reuse` was set; missing
  or invalid packages were rebuilt with `run_audit` and `make_report`.
- The overview figure is a standalone PNG; each row links to its
  per-plot PDF report in the table above.
- Synthetic entries are injected demonstrations; real-world
  detection performance will be lower.
