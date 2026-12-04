from sklearn.compose import ColumnTransformer
from sklearn.ensemble import GradientBoostingRegressor, RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from matcha_ai.features.concert import (
    CATEGORICAL_FEATURES,
    COLD_START_FEATURES,
    FEATURE_COLUMNS,
)
from matcha_ai.models.point_in_time import BASELINE_FEATURES

CORE_FEATURES = [
    column
    for column in FEATURE_COLUMNS
    if column
    not in [
        "official_runtime_min",
        "has_official_runtime",
    ]
]

BINARY_FEATURES = [
    "is_final_show",
    "same_tour_history_exists",
    "artist_history_exists",
    "has_official_runtime",
]


def build_preprocessor(feature_columns, scale_numeric):
    categorical = [column for column in feature_columns if column in CATEGORICAL_FEATURES]

    binary = [column for column in feature_columns if column in BINARY_FEATURES]

    numeric = [column for column in feature_columns if column not in categorical + binary]

    numeric_steps = [
        (
            "imputer",
            SimpleImputer(
                strategy="median",
                keep_empty_features=True,
            ),
        )
    ]

    if scale_numeric:
        numeric_steps.append(("scaler", StandardScaler()))

    numeric_pipeline = Pipeline(numeric_steps)

    categorical_pipeline = Pipeline(
        [
            (
                "imputer",
                SimpleImputer(
                    strategy="constant",
                    fill_value="__missing__",
                    keep_empty_features=True,
                ),
            ),
            (
                "encoder",
                OneHotEncoder(
                    handle_unknown="ignore",
                    sparse_output=False,
                ),
            ),
        ]
    )

    return ColumnTransformer(
        transformers=[
            ("numeric", numeric_pipeline, numeric),
            ("categorical", categorical_pipeline, categorical),
            ("binary", "passthrough", binary),
        ],
        remainder="drop",
    )


def build_regression_pipeline(
    model_name,
    feature_columns=None,
):
    columns = list(CORE_FEATURES) if feature_columns is None else list(feature_columns)

    if (
        not columns
        or len(columns) != len(set(columns))
        or not set(columns).issubset(FEATURE_COLUMNS + BASELINE_FEATURES + COLD_START_FEATURES)
    ):
        raise ValueError("Invalid feature columns")

    if model_name == "ridge":
        estimator = Ridge(alpha=10.0)
        scale_numeric = True

    elif model_name == "random_forest":
        estimator = RandomForestRegressor(
            n_estimators=300,
            max_depth=4,
            min_samples_leaf=2,
            random_state=42,
            n_jobs=-1,
        )
        scale_numeric = False

    elif model_name == "gradient_boosting":
        estimator = GradientBoostingRegressor(
            loss="absolute_error",
            n_estimators=150,
            learning_rate=0.05,
            max_depth=2,
            subsample=0.8,
            random_state=42,
        )
        scale_numeric = False

    else:
        raise ValueError(f"Unknown model: {model_name}")

    preprocessor = build_preprocessor(
        columns,
        scale_numeric,
    )

    return Pipeline(
        [
            ("preprocessor", preprocessor),
            ("model", estimator),
        ]
    )
