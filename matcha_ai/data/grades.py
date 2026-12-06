import numpy as np
import pandas as pd

from matcha_ai.features.concert import TARGET

TRUSTED_GRADES = ["A", "B"]
WEAK_GRADE = "C"
C_TARGET_MODES = ["real", "shuffle", "constant", "shift"]


def split_by_grade(data):
    grades = data["confidence_grade"]

    if not grades.isin([*TRUSTED_GRADES, WEAK_GRADE]).all():
        raise ValueError("Unknown confidence grade")

    return (
        data[grades.isin(TRUSTED_GRADES)].copy(),
        data[grades.eq(WEAK_GRADE)].copy(),
    )


def select_grade_c_before(grade_c, cutoff_date):
    if not grade_c["confidence_grade"].eq(WEAK_GRADE).all():
        raise ValueError("Only grade C records are allowed")

    dates = pd.to_datetime(grade_c["concert_date"], errors="raise").dt.normalize()

    return grade_c[dates < pd.Timestamp(cutoff_date).normalize()].copy()


def transform_grade_c_target(grade_c, mode, reference=None, seed=None, shift_min=40.0):
    data = grade_c.copy()
    target = pd.to_numeric(data[TARGET], errors="raise").astype(float)

    if mode == "real":
        data[TARGET] = target

    elif mode == "shuffle":
        if seed is None:
            raise ValueError("Shuffle requires a seed")

        rng = np.random.default_rng(seed)
        data[TARGET] = rng.permutation(target.to_numpy())

    elif mode == "constant":
        if reference is None or not np.isfinite(reference):
            raise ValueError("Constant target requires a finite reference")

        data[TARGET] = float(reference)

    elif mode == "shift":
        data[TARGET] = target + shift_min

    else:
        raise ValueError(f"Unknown C target mode: {mode}")

    return data


def build_training_set(fold_train, grade_c, cutoff_date, c_weight):
    if not 0 <= c_weight <= 1:
        raise ValueError("c_weight must be between 0 and 1")

    if not fold_train["confidence_grade"].isin(TRUSTED_GRADES).all():
        raise ValueError("Fold train must contain only A and B records")

    train_dates = pd.to_datetime(fold_train["concert_date"], errors="raise")

    if train_dates.max().normalize() >= pd.Timestamp(cutoff_date).normalize():
        raise ValueError("Fold train must end before the cutoff date")

    trusted = fold_train.assign(sample_weight=1.0)

    if c_weight == 0:
        return trusted.reset_index(drop=True)

    extra = select_grade_c_before(grade_c, cutoff_date).assign(sample_weight=float(c_weight))

    training = pd.concat([trusted, extra], ignore_index=True)

    if not training["record_id"].is_unique:
        raise ValueError("Duplicate record IDs between grades")

    return training
