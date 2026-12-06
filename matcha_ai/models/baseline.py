import pandas as pd

from matcha_ai.features.concert import (
    TARGET,
    build_history_features,
    parse_final_flag,
)


def predict_baseline_0(data):
    runtime = pd.to_numeric(
        data["official_runtime_min"],
        errors="raise",
    ).astype(float)

    invalid = runtime.notna() & ~runtime.between(0, float("inf"), inclusive="neither")

    if invalid.any():
        raise ValueError("Invalid official runtime")

    return runtime.rename("baseline_0")


def predict_baseline_1(data, train):
    targets = pd.to_numeric(
        train[TARGET],
        errors="raise",
    )

    if not targets.between(0, float("inf"), inclusive="neither").all():
        raise ValueError("Invalid training target")

    records = train.assign(**{TARGET: targets})

    group_medians = records.groupby(["artist", "concert_type"])[TARGET].median().to_dict()

    overall_median = targets.median()

    values = [
        group_medians.get(
            (artist, concert_type),
            overall_median,
        )
        for artist, concert_type in zip(
            data["artist"],
            data["concert_type"],
        )
    ]

    predictions = pd.Series(
        values,
        index=data.index,
        dtype=float,
        name="baseline_1",
    )

    if predictions.isna().any():
        predictions = predictions.fillna(predict_baseline_0(data))

    return predictions


def _predict_from_history(data, train, history_features):
    same_tour = history_features["same_tour_previous_median"]

    fallback = predict_baseline_1(data, train)

    return same_tour.fillna(fallback)


def predict_baseline_2(data, train, history):
    history_features = build_history_features(
        data,
        history,
    )

    return _predict_from_history(
        data,
        train,
        history_features,
    ).rename("baseline_2")


MIN_FINAL_CORRECTION_SAMPLES = 3


def fit_final_show_correction(train):
    records = train[train["confidence_grade"].isin(["A", "B"])].copy().reset_index(drop=True)

    if records.empty:
        return 0.0, 0

    history_features = build_history_features(
        records,
        records,
    )

    eligible = parse_final_flag(records["is_final_show"]) & history_features[
        "same_tour_history_exists"
    ].eq(1)

    actual = pd.to_numeric(
        records.loc[eligible, TARGET],
        errors="raise",
    )

    predicted = history_features.loc[
        eligible,
        "same_tour_previous_median",
    ]

    residuals = actual - predicted

    n_samples = len(residuals)

    if n_samples < MIN_FINAL_CORRECTION_SAMPLES:
        return 0.0, n_samples

    return float(residuals.median()), n_samples


def predict_baseline_3(data, train, history, correction):
    history_features = build_history_features(
        data,
        history,
    )

    base = _predict_from_history(
        data,
        train,
        history_features,
    )

    eligible = parse_final_flag(data["is_final_show"]) & history_features[
        "same_tour_history_exists"
    ].eq(1)

    predictions = base.copy()
    predictions.loc[eligible] += correction

    return predictions.rename("baseline_3")
