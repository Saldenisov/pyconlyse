"""Train a small reference-pair classifier and evaluate on later V0 recordings."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

import h5py
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import balanced_accuracy_score, precision_score, recall_score, roc_auc_score, roc_curve
from sklearn.preprocessing import StandardScaler

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "web/backend"))
from v0_reference_quality import LOGISTIC_FEATURE_NAMES, _load_model, calibration_band, stability_features


def archive_rows(path, model_folder):
    region, band = calibration_band(model_folder)
    stride = len(band) // 100
    xgb, _, xgb_mean, xgb_scale = _load_model(model_folder)
    batches = []
    with h5py.File(path, "r") as archive:
        end = len(archive["timestamp"])
        for start in range(1, end, 2048):
            rows = slice(start, min(start + 2048, end))
            timestamp = archive["timestamp"][rows, 0]
            dark_a, dark_b, off_a, off_b, on_a, on_b = (
                archive[name][rows, region].astype(float) for name in ("bg1", "bg2", "i01", "i02", "ie1", "ie2")
            )
            sample_off, sample_on = off_a - dark_a, on_a - dark_a
            off, on = off_b - dark_b, on_b - dark_b
            valid = np.isfinite(timestamp) & (timestamp > 0) & (np.minimum(off.sum(1), on.sum(1)) > dark_b.sum(1))
            for counts in (sample_off, sample_on, off, on):
                valid &= np.all(counts > 0, axis=1)
            off, on = off[valid], on[valid]
            if not len(off):
                continue
            od = np.log10((sample_off[valid] / sample_on[valid]) / (off / on))
            xgb_input = (off[:, ::stride] / on[:, ::stride] - xgb_mean) / xgb_scale
            xgb_mod = xgb.inplace_predict(xgb_input) / 100
            batches.append(np.column_stack((timestamp[valid], 1000 * od.std(1), xgb_mod,
                                            stability_features(band, off, on))))
    return np.concatenate(batches, axis=0), end


def summarize(truth, noise, score, cutoff):
    accepted = score >= cutoff
    return {
        "auc": float(roc_auc_score(truth, score)),
        "balanced_accuracy": float(balanced_accuracy_score(truth, accepted)),
        "precision": float(precision_score(truth, accepted, zero_division=0)),
        "recall": float(recall_score(truth, accepted, zero_division=0)),
        "accepted_fraction": float(accepted.mean()),
        "accepted_median_mod": float(np.median(noise[accepted])) if accepted.any() else None,
        "cutoff_score": float(cutoff),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("model_folder", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--target-mod", type=float, default=5.0)
    args = parser.parse_args()
    if not np.isfinite(args.target_mod) or args.target_mod <= 0:
        parser.error("--target-mod must be a positive finite number")

    samples, raw_rows = archive_rows(args.archive, args.model_folder)
    timestamps, noise, xgb = samples[:, :3].T
    features = samples[:, 3:]
    truth = noise <= args.target_mod
    validation_start = datetime(2025, 3, 1, tzinfo=timezone.utc).timestamp()
    test_start = datetime(2025, 6, 1, tzinfo=timezone.utc).timestamp()
    train = timestamps < validation_start
    validate = (timestamps >= validation_start) & (timestamps < test_start)
    test = timestamps >= test_start
    inputs = np.log10(np.maximum(features, 1e-12))
    scaler = StandardScaler().fit(inputs[train])
    classifier = LogisticRegression(max_iter=500).fit(scaler.transform(inputs[train]), truth[train])
    logistic = classifier.predict_proba(scaler.transform(inputs))[:, 1]

    scores = {name: -features[:, i] for i, name in enumerate(LOGISTIC_FEATURE_NAMES)}
    scores.update(xgboost=-xgb, logistic=logistic)
    report = {
        "target_mod": args.target_mod, "raw_rows": raw_rows, "valid_rows": len(samples),
        "train": int(train.sum()), "validation": int(validate.sum()), "test": int(test.sum()),
        "test_positive_fraction": float(truth[test].mean()), "test_median_mod": float(np.median(noise[test])),
        "test_results": {},
    }
    for name, score in scores.items():
        fpr, tpr, cutoffs = roc_curve(truth[validate], score[validate])
        index = 1 + np.argmax((tpr - fpr)[1:])
        report["test_results"][name] = summarize(truth[test], noise[test], score[test], cutoffs[index])
    report["test_results"]["xgboost_5_mod_cutoff"] = summarize(truth[test], noise[test], -xgb[test], -args.target_mod)

    model = {
        "features": list(LOGISTIC_FEATURE_NAMES), "mean": scaler.mean_.tolist(), "scale": scaler.scale_.tolist(),
        "weights": classifier.coef_[0].tolist(), "intercept": float(classifier.intercept_[0]),
        "target_mod": args.target_mod, "accept_probability": report["test_results"]["logistic"]["cutoff_score"],
    }
    args.report.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    with (args.model_folder / "ELYSE_logistic.json").open("x", encoding="utf-8") as output:
        json.dump(model, output, indent=2, allow_nan=False)
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
