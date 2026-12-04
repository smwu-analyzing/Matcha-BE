import math
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import joblib
import numpy as np
import pandas as pd

from matcha_ai.features.concert import TARGET
from matcha_ai.models.hybrid import WeightedHybridModel

TIMEZONE = ZoneInfo("Asia/Seoul")

CONCERT_FIELDS = [
    "artist",
    "concert_type",
    "tour_name",
    "concert_date",
    "scheduled_start",
    "show_sequence",
    "is_final_show",
]

HISTORY_FIELDS = [*CONCERT_FIELDS, "elapsed_min"]


def load_model(path):
    model = joblib.load(path)

    if not isinstance(model, WeightedHybridModel):
        raise TypeError("Unexpected model type")

    return model


def _parse_record(record, fields):
    missing = [field for field in fields if record.get(field) in (None, "")]

    if missing:
        raise ValueError(f"Missing fields: {', '.join(missing)}")

    concert_date = pd.Timestamp(datetime.strptime(str(record["concert_date"]), "%Y-%m-%d"))
    start = datetime.strptime(str(record["scheduled_start"]), "%H:%M")

    sequence = record["show_sequence"]

    if isinstance(sequence, bool) or int(sequence) != sequence or int(sequence) < 1:
        raise ValueError("show_sequence must be a positive integer")

    if not isinstance(record["is_final_show"], bool):
        raise ValueError("is_final_show must be a boolean")

    runtime = record.get("official_runtime_min")

    if runtime is not None and (
        isinstance(runtime, bool) or not math.isfinite(float(runtime)) or float(runtime) <= 0
    ):
        raise ValueError("official_runtime_min must be a positive number")

    for field in ["artist", "concert_type", "tour_name"]:
        if not isinstance(record[field], str) or not record[field].strip():
            raise ValueError(f"{field} must be a non-empty string")

    parsed = {
        "record_id": str(record.get("concert_id", "")),
        "artist": record["artist"].strip(),
        "concert_type": record["concert_type"].strip(),
        "tour_name": record["tour_name"].strip(),
        "concert_date": concert_date,
        "scheduled_start": start.strftime("%H:%M"),
        "official_runtime_min": np.nan if runtime is None else float(runtime),
        "show_sequence": int(sequence),
        "is_final_show": str(record["is_final_show"]),
        "confidence_grade": "A",
    }

    if "elapsed_min" in fields:
        elapsed = float(record["elapsed_min"])

        if not math.isfinite(elapsed) or elapsed <= 0:
            raise ValueError("elapsed_min must be a positive number")

        parsed[TARGET] = elapsed

    return parsed


def _end_time(concert_date, scheduled_start, minutes, rounding):
    start = datetime.combine(
        concert_date.date(),
        datetime.strptime(scheduled_start, "%H:%M").time(),
        tzinfo=TIMEZONE,
    )

    whole_minutes = math.ceil(minutes) if rounding == "ceil" else round(minutes)

    return (start + timedelta(minutes=whole_minutes)).isoformat()


def predict_end_times(model, concerts, history=None):
    if isinstance(concerts, dict):
        concerts = [concerts]

    if not concerts:
        raise ValueError("At least one concert is required")

    concert_frame = pd.DataFrame([_parse_record(record, CONCERT_FIELDS) for record in concerts])

    stored = model.trusted_
    if history:
        extra = pd.DataFrame([_parse_record(record, HISTORY_FIELDS) for record in history])
        history_frame = pd.concat([stored, extra[stored.columns.intersection(extra.columns)]])
    else:
        history_frame = stored

    history_frame = history_frame.drop_duplicates(
        subset=["artist", "tour_name", "concert_date", "show_sequence"], keep="first"
    ).reset_index(drop=True)

    predictions = model.predict(concert_frame, history_frame)

    columns = ["p50", "p80", "p90"]
    values = predictions[columns].to_numpy(dtype=float)

    if not np.isfinite(values).all() or (values <= 0).any():
        raise RuntimeError("Model produced an invalid prediction")

    if (
        (predictions["p80"] < predictions["p50"]) | (predictions["p90"] < predictions["p80"])
    ).any():
        raise RuntimeError("Quantile order is invalid")

    results = []

    for (_, concert), (_, row) in zip(concert_frame.iterrows(), predictions.iterrows()):
        has_history = bool(row["same_tour_history_exists"])

        results.append(
            {
                "concert_id": concert["record_id"] or None,
                "p50_elapsed_min": round(float(row["p50"]), 1),
                "p80_elapsed_min": round(float(row["p80"]), 1),
                "p90_elapsed_min": round(float(row["p90"]), 1),
                "p50_end_time": _end_time(
                    concert["concert_date"], concert["scheduled_start"], row["p50"], "round"
                ),
                "p80_end_time": _end_time(
                    concert["concert_date"], concert["scheduled_start"], row["p80"], "ceil"
                ),
                "p90_end_time": _end_time(
                    concert["concert_date"], concert["scheduled_start"], row["p90"], "ceil"
                ),
                "model_version": getattr(model, "model_version", "unknown"),
                "prediction_method": (
                    "baseline3_gbr_weighted" if has_history else "ridge_cold_start"
                ),
                "same_tour_history_exists": has_history,
                "ml_weight": float(row["ml_weight"]),
            }
        )

    return results
