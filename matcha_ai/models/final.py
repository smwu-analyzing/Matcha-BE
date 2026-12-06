import pandas as pd

from matcha_ai.data.grades import select_grade_c_before
from matcha_ai.evaluation.splits import make_time_folds
from matcha_ai.features.concert import TARGET
from matcha_ai.models.hybrid import WeightedHybridModel

MODEL_VERSION = "matcha-weighted-hybrid-1.0.0"

FINAL_CONFIG = {
    "history_model": "gradient_boosting",
    "history_ml_weight": 0.25,
    "cold_start_model": "ridge",
    "c_weight": 1.0,
}


def predict_hybrid_oof(train_ab, grade_c, n_splits=3, **config):
    settings = {**FINAL_CONFIG, **config}
    frames = []

    for fold, (fold_train, fold_val) in enumerate(make_time_folds(train_ab, n_splits), start=1):
        available_c = None

        if grade_c is not None and settings["c_weight"] > 0:
            available_c = select_grade_c_before(grade_c, fold_val["concert_date"].min())

        model = WeightedHybridModel(**settings).fit(fold_train, available_c)
        prediction = model.predict(fold_val, pd.concat([fold_train, fold_val], ignore_index=True))

        frames.append(
            prediction.assign(
                fold=fold,
                record_id=fold_val["record_id"],
                actual=fold_val[TARGET],
            )
        )

    return pd.concat(frames)


def train_final_model(train_ab, grade_c, oof, version=MODEL_VERSION, **config):
    settings = {**FINAL_CONFIG, **config}
    residuals = oof["actual"] - oof["p50"]

    model = WeightedHybridModel(**settings).fit(train_ab, grade_c, quantile_residuals=residuals)
    model.model_version = version
    model.calibration_ = {
        "source": "time_series_oof_residuals",
        "n_residuals": int(residuals.notna().sum()),
        "folds": sorted(int(fold) for fold in oof["fold"].unique()),
    }

    return model
