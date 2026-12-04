import pandas as pd

CATEGORICAL_FEATURES = ["artist", "concert_type", "day_of_week"]

NUMERIC_FEATURES = [
    "official_runtime_min",
    "scheduled_start_min",
    "show_sequence",
    "is_final_show",
    "same_tour_previous_median",
    "artist_previous_tour_median",
    "same_tour_history_exists",
    "artist_history_exists",
    "has_official_runtime",
]

FEATURE_COLUMNS = CATEGORICAL_FEATURES + NUMERIC_FEATURES

TARGET = "target_elapsed_min"

COLD_START_FEATURES = [
    "artist_previous_first_show_median",
    "artist_type_previous_median",
]


def build_basic_features(data):
    X = pd.DataFrame(index=data.index)

    dates = pd.to_datetime(data["concert_date"], errors="raise")

    start = pd.to_datetime(data["scheduled_start"], format="%H:%M", errors="raise")

    runtime = pd.to_numeric(data["official_runtime_min"], errors="raise")

    X["artist"] = data["artist"]
    X["concert_type"] = data["concert_type"]
    X["day_of_week"] = dates.dt.day_name()

    X["scheduled_start_min"] = start.dt.hour * 60 + start.dt.minute

    X["official_runtime_min"] = runtime
    X["has_official_runtime"] = runtime.notna().astype(int)

    X["show_sequence"] = pd.to_numeric(data["show_sequence"], errors="raise")

    X["is_final_show"] = parse_final_flag(data["is_final_show"]).astype(int)

    return X


def build_history_features(data, history):
    rows = data.copy()

    records = history.loc[
        history["confidence_grade"].isin(["A", "B"]),
        ["artist", "tour_name", "concert_date", TARGET],
    ].copy()

    rows["concert_date"] = pd.to_datetime(rows["concert_date"]).dt.normalize()

    records["concert_date"] = pd.to_datetime(records["concert_date"]).dt.normalize()

    records[TARGET] = pd.to_numeric(records[TARGET], errors="raise")

    if rows[["artist", "tour_name", "concert_date"]].isna().any().any():
        raise ValueError("Missing concert metadata")

    if records[["artist", "tour_name", "concert_date"]].isna().any().any():
        raise ValueError("Missing history metadata")

    if not records[TARGET].between(0, float("inf"), inclusive="neither").all():
        raise ValueError("Invalid history target")

    features = []

    for _, row in rows.iterrows():
        past = records[
            (records["concert_date"] < row["concert_date"]) & (records["artist"] == row["artist"])
        ]

        same_tour = past[past["tour_name"] == row["tour_name"]][TARGET]

        previous_tours = past[past["tour_name"] != row["tour_name"]][TARGET]

        features.append(
            {
                "same_tour_previous_median": same_tour.median(),
                "artist_previous_tour_median": previous_tours.median(),
                "same_tour_history_exists": int(not same_tour.empty),
                "artist_history_exists": int(not previous_tours.empty),
            }
        )

    return pd.DataFrame(
        features,
        index=data.index,
        columns=[
            "same_tour_previous_median",
            "artist_previous_tour_median",
            "same_tour_history_exists",
            "artist_history_exists",
        ],
    )


def build_features(data, history):
    basic = build_basic_features(data)
    historical = build_history_features(data, history)

    X = pd.concat([basic, historical], axis=1)

    return X[FEATURE_COLUMNS]


def parse_final_flag(values):
    flag = values.astype("string").str.strip().str.lower().map({"true": True, "false": False})

    if flag.isna().any():
        raise ValueError("is_final_show must be True or False")

    return flag.astype(bool)


def build_cold_start_features(data, history):
    records = history.loc[
        history["confidence_grade"].isin(["A", "B"]),
        ["artist", "concert_type", "tour_name", "show_sequence", "concert_date", TARGET],
    ].copy()

    records["concert_date"] = pd.to_datetime(records["concert_date"]).dt.normalize()
    records[TARGET] = pd.to_numeric(records[TARGET], errors="raise")

    dates = pd.to_datetime(data["concert_date"]).dt.normalize()

    features = []

    for (_, row), date in zip(data.iterrows(), dates):
        past = records[(records["concert_date"] < date) & (records["artist"] == row["artist"])]

        first_shows = past[
            (past["tour_name"] != row["tour_name"])
            & pd.to_numeric(past["show_sequence"], errors="coerce").eq(1)
        ]

        same_type = past[past["concert_type"] == row["concert_type"]]

        features.append(
            {
                "artist_previous_first_show_median": first_shows[TARGET].median(),
                "artist_type_previous_median": same_type[TARGET].median(),
            }
        )

    return pd.DataFrame(features, index=data.index, columns=COLD_START_FEATURES)
