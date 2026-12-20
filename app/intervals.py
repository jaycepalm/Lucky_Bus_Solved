"""
Prediction intervals with XGBoost quantile regression + conformal calibration.

Quantile regression alone doesn't guarantee coverage, so the interval is widened
(or narrowed) by a margin learned on days the model didn't train on (conformalized
quantile regression). With only a couple of weeks of data, every day is used: the
days are split into folds and each fold takes a turn being held out. The coverage
stored in the metadata is measured on held-out days, so the UI only claims what
was actually observed.
"""

import json
import math

import numpy as np
import xgboost as xgb


def fit_quantiles(X, y, feature_names, alpha_lo, alpha_hi, rounds=600, params=None):
    p = {
        "objective": "reg:quantileerror",
        "quantile_alpha": np.array([alpha_lo, 0.5, alpha_hi]),
        "tree_method": "hist",
        "learning_rate": 0.04,
        "max_depth": 5,
        "min_child_weight": 5,
        "subsample": 0.8,
        "colsample_bytree": 0.8,
    }
    p.update(params or {})
    d = xgb.QuantileDMatrix(X, y, feature_names=feature_names)
    return xgb.train(p, d, num_boost_round=rounds)


def predict_raw(booster, X, feature_names):
    q = booster.predict(xgb.DMatrix(X, feature_names=feature_names))
    q = np.sort(q, axis=1)          # guard against quantile crossing
    return q[:, 0], q[:, 1], q[:, 2]


def train_with_coverage(X, y, days, feature_names, coverage=0.90, rounds=600, folds=5):
    """Cross-conformal by day (good for small datasets like 14 operating days).

    Days are split into `folds` groups. For each group: train on the other days,
    score the held-out days. The final margin comes from all held-out scores. The
    reported coverage is honest: each fold is checked with a margin computed
    *without* that fold. The final model is trained on every day.
    """
    days = np.asarray(days)
    u = np.array(sorted(set(days)))
    if len(u) < 4:
        raise SystemExit(f"Need at least 4 operating days, have {len(u)}.")
    rng = np.random.default_rng(7)
    rng.shuffle(u)
    groups = np.array_split(u, min(folds, len(u)))
    a = (1 - coverage) / 2

    fold_scores, fold_rows = [], []
    for g in groups:
        te = np.isin(days, g)
        bst = fit_quantiles(X[~te], y[~te], feature_names, a, 1 - a, rounds)
        lo, med, hi = predict_raw(bst, X[te], feature_names)
        fold_scores.append(np.maximum(lo - y[te], y[te] - hi))
        fold_rows.append((lo, med, hi, y[te]))

    # honest coverage: fold k judged with a margin from the other folds only
    inside, widths, errs = [], [], []
    for k, (lo, med, hi, yt) in enumerate(fold_rows):
        others = np.concatenate([s for j, s in enumerate(fold_scores) if j != k])
        m = _quantile_margin(others, coverage)
        inside.append((yt >= lo - m) & (yt <= hi + m))
        widths.append(hi - lo + 2 * m)
        errs.append(np.abs(yt - med))
    inside, widths, errs = map(np.concatenate, (inside, widths, errs))
    fold_cov = [float(x.mean()) for x in np.split(inside, np.cumsum([len(r[3]) for r in fold_rows])[:-1])]

    margin = _quantile_margin(np.concatenate(fold_scores), coverage)
    booster = fit_quantiles(X, y, feature_names, a, 1 - a, rounds)
    meta = {
        "target_coverage": coverage,
        "test_coverage": float(inside.mean()),
        "fold_coverage": fold_cov,
        "test_mean_width_min": float(widths.mean()),
        "test_median_abs_error_min": float(np.median(errs)),
        "conformal_margin_min": margin,
        "n_rows": int(len(y)), "days_test": int(len(u)), "folds": len(groups),
        "method": "cross-conformal quantile regression, folds split by operating day",
        "feature_names": list(feature_names),
    }
    return booster, meta


def _quantile_margin(scores, coverage):
    n = len(scores)
    k = min(n, math.ceil((n + 1) * coverage))
    return float(np.sort(scores)[k - 1])


class IntervalModel:
    """Loads a saved quantile model + metadata and predicts (lo, median, hi)."""

    def __init__(self, model_path, meta_path):
        self.booster = xgb.Booster()
        self.booster.load_model(model_path)
        self.meta = json.load(open(meta_path))
        self.features = self.meta["feature_names"]
        self.margin = self.meta["conformal_margin_min"]

    def predict(self, rows):
        X = np.array([[r.get(f, 0.0) for f in self.features] for r in rows], dtype=float)
        lo, med, hi = predict_raw(self.booster, X, self.features)
        return lo - self.margin, med, hi + self.margin

    def summary(self):
        m = self.meta
        return {"coverage": m["target_coverage"], "test_coverage": m["test_coverage"],
                "days_test": m["days_test"]}
