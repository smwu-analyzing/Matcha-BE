import pandas as pd

from matcha_ai.data.grades import TRUSTED_GRADES
from matcha_ai.models.baseline import (
    fit_final_show_correction,
    predict_baseline_1,
    predict_baseline_2,
    predict_baseline_3,
)

BASELINE_FEATURES = ["baseline_1", "baseline_2", "baseline_3"]


def point_in_time_baselines(data, trusted):
    trusted = trusted[trusted["confidence_grade"].isin(TRUSTED_GRADES)]

    dates = pd.to_datetime(data["concert_date"], errors="raise").dt.normalize()
    trusted_dates = pd.to_datetime(trusted["concert_date"], errors="raise").dt.normalize()

    result = pd.DataFrame(index=data.index, columns=BASELINE_FEATURES, dtype=float)

    for date in dates.unique():
        rows = data[dates == date]
        prior = trusted[trusted_dates < date]
        correction, _ = fit_final_show_correction(prior)

        result.loc[rows.index, "baseline_1"] = predict_baseline_1(rows, prior)
        result.loc[rows.index, "baseline_2"] = predict_baseline_2(rows, prior, prior)
        result.loc[rows.index, "baseline_3"] = predict_baseline_3(rows, prior, prior, correction)

    return result


def fold_baselines(data, train, history):
    correction, _ = fit_final_show_correction(train)

    return pd.DataFrame(
        {
            "baseline_1": predict_baseline_1(data, train),
            "baseline_2": predict_baseline_2(data, train, history),
            "baseline_3": predict_baseline_3(data, train, history, correction),
        },
        index=data.index,
    )
