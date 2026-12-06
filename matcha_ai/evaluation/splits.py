import pandas as pd
from sklearn.model_selection import TimeSeriesSplit


def make_time_folds(data, n_splits=3):
    data = data.copy()

    data["concert_date"] = pd.to_datetime(data["concert_date"], errors="raise").dt.normalize()

    if data["concert_date"].isna().any():
        raise ValueError("Missing concert date")

    dates = pd.DatetimeIndex(data["concert_date"].unique()).sort_values()

    tscv = TimeSeriesSplit(n_splits=n_splits)

    folds = []

    for train_idx, val_idx in tscv.split(dates):
        fold_train = data[data["concert_date"].isin(dates[train_idx])].copy()
        fold_val = data[data["concert_date"].isin(dates[val_idx])].copy()

        if fold_train["concert_date"].max() >= fold_val["concert_date"].min():
            raise ValueError("Train and validation dates overlap")

        folds.append((fold_train, fold_val))

    return folds
