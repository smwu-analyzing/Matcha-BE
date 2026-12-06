import pandas as pd

from matcha_ai.data.grades import (
    build_training_set,
    select_grade_c_before,
    transform_grade_c_target,
)
from matcha_ai.features.concert import (
    COLD_START_FEATURES,
    TARGET,
    build_cold_start_features,
    build_features,
)
from matcha_ai.models.point_in_time import (
    BASELINE_FEATURES,
    fold_baselines,
    point_in_time_baselines,
)
from matcha_ai.models.regression import CORE_FEATURES, build_regression_pipeline

BASELINE_ML_MODES = ["stacking", "residual"]


def build_model_features(data, history, columns):
    features = build_features(data, history)

    if set(columns) & set(COLD_START_FEATURES):
        features = features.join(build_cold_start_features(data, history))

    return features


def fit_regression_fold(
    fold_train,
    fold_val,
    grade_c,
    model_name,
    c_weight,
    feature_columns=None,
    c_target="real",
    seed=None,
    shift_min=40.0,
    model_params=None,
):
    columns = list(CORE_FEATURES) if feature_columns is None else list(feature_columns)

    cutoff = pd.to_datetime(fold_val["concert_date"]).min()

    available_c = transform_grade_c_target(
        select_grade_c_before(grade_c, cutoff),
        c_target,
        reference=fold_train[TARGET].median(),
        seed=seed,
        shift_min=shift_min,
    )

    training = build_training_set(fold_train, available_c, cutoff, c_weight)

    val_history = pd.concat([fold_train, fold_val], ignore_index=True)

    X_train = build_model_features(training, training, columns)[columns]
    X_val = build_model_features(fold_val, val_history, columns)[columns]

    pipeline = build_regression_pipeline(model_name, columns)

    if model_params:
        pipeline.set_params(**model_params)

    pipeline.fit(
        X_train,
        training[TARGET],
        model__sample_weight=training["sample_weight"].to_numpy(),
    )

    return pipeline, training, X_val


def predict_regression_oof(folds, grade_c, model_name, c_weight, **options):
    predictions = []
    fold_info = []

    for fold, (fold_train, fold_val) in enumerate(folds, start=1):
        pipeline, training, X_val = fit_regression_fold(
            fold_train,
            fold_val,
            grade_c,
            model_name,
            c_weight,
            **options,
        )

        predictions.append(pd.Series(pipeline.predict(X_val), index=fold_val.index))

        fold_info.append(
            {
                "fold": fold,
                "cutoff_date": fold_val["concert_date"].min().date().isoformat(),
                "n_train_ab": len(fold_train),
                "n_train_c": int(training["confidence_grade"].eq("C").sum()),
                "n_train_total": len(training),
                "n_val": len(fold_val),
            }
        )

    return pd.concat(predictions).rename(model_name), pd.DataFrame(fold_info)


def fit_baseline_ml_fold(
    fold_train,
    fold_val,
    grade_c,
    model_name,
    c_weight,
    mode,
    feature_columns=None,
    model_params=None,
):
    if mode not in BASELINE_ML_MODES:
        raise ValueError(f"Unknown mode: {mode}")

    base_columns = list(CORE_FEATURES) if feature_columns is None else list(feature_columns)
    columns = base_columns + BASELINE_FEATURES if mode == "stacking" else base_columns

    cutoff = pd.to_datetime(fold_val["concert_date"]).min()

    training = build_training_set(
        fold_train,
        select_grade_c_before(grade_c, cutoff),
        cutoff,
        c_weight,
    )

    val_history = pd.concat([fold_train, fold_val], ignore_index=True)

    train_baselines = point_in_time_baselines(training, fold_train)
    val_baselines = fold_baselines(fold_val, fold_train, val_history)

    X_train = build_model_features(training, training, base_columns).join(train_baselines)
    X_val = build_model_features(fold_val, val_history, base_columns).join(val_baselines)

    valid = train_baselines["baseline_3"].notna()

    if mode == "stacking":
        y_train = training[TARGET]
    else:
        y_train = training[TARGET] - train_baselines["baseline_3"]

    pipeline = build_regression_pipeline(model_name, columns)

    if model_params:
        pipeline.set_params(**model_params)

    pipeline.fit(
        X_train.loc[valid, columns],
        y_train[valid],
        model__sample_weight=training.loc[valid, "sample_weight"].to_numpy(),
    )

    predictions = pipeline.predict(X_val[columns])

    if mode == "residual":
        predictions = val_baselines["baseline_3"].to_numpy() + predictions

    info = {
        "n_train_ab": len(fold_train),
        "n_train_c": int(training["confidence_grade"].eq("C").sum()),
        "n_excluded": int((~valid).sum()),
        "n_used": int(valid.sum()),
    }

    return pd.Series(predictions, index=fold_val.index), info, pipeline


def predict_baseline_ml_oof(folds, grade_c, model_name, c_weight, mode, **options):
    predictions = []
    fold_info = []

    for fold, (fold_train, fold_val) in enumerate(folds, start=1):
        prediction, info, _ = fit_baseline_ml_fold(
            fold_train, fold_val, grade_c, model_name, c_weight, mode, **options
        )

        predictions.append(prediction)
        fold_info.append({"fold": fold, **info})

    return pd.concat(predictions).rename(f"{model_name}_{mode}"), pd.DataFrame(fold_info)
