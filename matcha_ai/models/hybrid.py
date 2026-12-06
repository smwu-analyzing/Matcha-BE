import numpy as np
import pandas as pd

from matcha_ai.data.grades import TRUSTED_GRADES, WEAK_GRADE
from matcha_ai.evaluation.quantiles import apply_quantile_offsets, fit_residual_offsets
from matcha_ai.features.concert import TARGET, build_features
from matcha_ai.models.baseline import fit_final_show_correction, predict_baseline_3
from matcha_ai.models.regression import CORE_FEATURES, build_regression_pipeline

HISTORY_COLUMNS = [
    "record_id",
    "artist",
    "concert_type",
    "tour_name",
    "concert_date",
    "scheduled_start",
    "official_runtime_min",
    "show_sequence",
    "is_final_show",
    "confidence_grade",
    TARGET,
]


class WeightedHybridModel:
    def __init__(
        self,
        history_model="gradient_boosting",
        history_ml_weight=0.25,
        cold_start_model="ridge",
        c_weight=1.0,
        feature_columns=None,
    ):
        if not 0 <= history_ml_weight <= 1:
            raise ValueError("history_ml_weight must be between 0 and 1")

        if not 0 <= c_weight <= 1:
            raise ValueError("c_weight must be between 0 and 1")

        self.history_model = history_model
        self.history_ml_weight = history_ml_weight
        self.cold_start_model = cold_start_model
        self.c_weight = c_weight
        self.feature_columns = list(CORE_FEATURES if feature_columns is None else feature_columns)

    def fit(self, trusted, grade_c=None, quantile_residuals=None):
        if not trusted["confidence_grade"].isin(TRUSTED_GRADES).all():
            raise ValueError("trusted must contain only A and B records")

        training = trusted.assign(sample_weight=1.0)

        if grade_c is not None and self.c_weight > 0:
            if not grade_c["confidence_grade"].eq(WEAK_GRADE).all():
                raise ValueError("grade_c must contain only grade C records")

            training = pd.concat(
                [training, grade_c.assign(sample_weight=float(self.c_weight))],
                ignore_index=True,
            )

        self.trusted_ = trusted[HISTORY_COLUMNS].reset_index(drop=True)
        self.correction_, _ = fit_final_show_correction(trusted)

        X = build_features(training, training)[self.feature_columns]
        y = training[TARGET]
        weights = training["sample_weight"].to_numpy()

        self.pipelines_ = {}

        for name in {self.history_model, self.cold_start_model}:
            pipeline = build_regression_pipeline(name, self.feature_columns)
            pipeline.fit(X, y, model__sample_weight=weights)
            self.pipelines_[name] = pipeline

        self.n_train_ = {
            "trusted": len(trusted),
            "grade_c": int(training["confidence_grade"].eq(WEAK_GRADE).sum()),
        }

        self.quantile_offsets_ = (
            None if quantile_residuals is None else fit_residual_offsets(quantile_residuals)
        )

        return self

    def predict(self, concerts, history=None):
        history = self.trusted_ if history is None else history

        X = build_features(concerts, history)
        has_history = X["same_tour_history_exists"].eq(1).to_numpy()

        baseline = predict_baseline_3(concerts, self.trusted_, history, self.correction_)

        features = X[self.feature_columns]
        history_ml = self.pipelines_[self.history_model].predict(features)
        cold_start_ml = self.pipelines_[self.cold_start_model].predict(features)

        ml_weight = np.where(has_history, self.history_ml_weight, 1.0)
        ml_prediction = np.where(has_history, history_ml, cold_start_ml)

        p50 = np.where(
            has_history,
            (1 - ml_weight) * baseline.to_numpy() + ml_weight * ml_prediction,
            ml_prediction,
        )

        result = pd.DataFrame(
            {
                "p50": p50,
                "baseline_3": baseline.to_numpy(),
                "ml_prediction": ml_prediction,
                "ml_weight": ml_weight,
                "same_tour_history_exists": has_history.astype(int),
            },
            index=concerts.index,
        )

        if self.quantile_offsets_ is not None:
            intervals = apply_quantile_offsets(result["p50"], self.quantile_offsets_)
            result["p80"] = intervals["p80"]
            result["p90"] = intervals["p90"]

        return result
