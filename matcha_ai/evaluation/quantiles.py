import numpy as np
import pandas as pd

QUANTILES = [0.8, 0.9]


def fit_residual_offsets(residuals, quantiles=QUANTILES):
    values = pd.Series(residuals, dtype=float).dropna()

    if values.empty:
        raise ValueError("Residuals are required")

    return {q: float(np.quantile(values, q)) for q in quantiles}


def apply_quantile_offsets(p50, offsets):
    p50 = pd.Series(p50, dtype=float)

    p80 = p50 + max(offsets[0.8], 0.0)
    p90 = np.maximum(p80, p50 + offsets[0.9])

    return pd.DataFrame({"p50": p50, "p80": p80, "p90": p90}, index=p50.index)


def expanding_fold_quantiles(oof, prediction, target, fold_column="fold"):
    frames = []

    for fold in sorted(oof[fold_column].unique()):
        previous = oof[oof[fold_column] < fold]

        if previous.empty:
            continue

        offsets = fit_residual_offsets(previous[target] - previous[prediction])
        current = oof[oof[fold_column] == fold]

        frames.append(apply_quantile_offsets(current[prediction], offsets))

    return pd.concat(frames)


def pinball_loss(actual, predicted, quantile):
    diff = pd.Series(actual, dtype=float) - pd.Series(predicted, dtype=float)

    return float(np.mean(np.maximum(quantile * diff, (quantile - 1) * diff)))


def evaluate_quantiles(actual, intervals):
    actual = pd.Series(actual, dtype=float).loc[intervals.index]
    width = intervals["p90"] - intervals["p50"]
    excess = actual - intervals["p90"]

    return {
        "n": len(actual),
        "p50_mae": float((actual - intervals["p50"]).abs().mean()),
        "p50_underprediction_pct": float((actual > intervals["p50"]).mean() * 100),
        "p80_coverage_pct": float((actual <= intervals["p80"]).mean() * 100),
        "p90_coverage_pct": float((actual <= intervals["p90"]).mean() * 100),
        "p90_width_mean": float(width.mean()),
        "p90_width_median": float(width.median()),
        "p90_width_max": float(width.max()),
        "pinball_p50": pinball_loss(actual, intervals["p50"], 0.5),
        "pinball_p80": pinball_loss(actual, intervals["p80"], 0.8),
        "pinball_p90": pinball_loss(actual, intervals["p90"], 0.9),
        "p90_excess_mean": float(excess[excess > 0].mean()) if (excess > 0).any() else 0.0,
        "order_violations": int(
            ((intervals["p80"] < intervals["p50"]) | (intervals["p90"] < intervals["p80"])).sum()
        ),
    }
