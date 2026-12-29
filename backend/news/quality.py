"""Human news-quality labeling workflow and independent-label evaluation.

The labeling queue intentionally omits every algorithm prediction field
(sentiment, category, materiality, symbols, scores and explanations). Metrics
are computed only from labels explicitly confirmed as independent; without
genuine independent labels the evaluation reports ``metrics_available: false``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Callable, Iterable, Mapping

from backend.core.market_time import UTC
from backend.news import NewsRecordNotFound, SCORE_METHOD
from backend.news.classification import CATEGORIES, SENTIMENTS
from backend.news.text import clean_label, clean_summary, iso_utc

HIDDEN_PREDICTION_FIELDS = (
    "category",
    "sentiment",
    "sentiment_score",
    "materiality",
    "relevance",
    "heuristic_confidence",
    "scope",
    "primary_symbol",
    "symbols",
    "matches",
    "scores",
    "classification",
    "explanations",
    "review_required",
)
RECOMMENDED_INDEPENDENT_LABELS = 30


def _classification_metrics(
    labels: Iterable[Mapping[str, Any]],
    *,
    truth_key: str,
    prediction_key: str,
    classes: tuple[str, ...],
) -> dict[str, Any]:
    rows = list(labels)
    confusion = {truth: {prediction: 0 for prediction in classes} for truth in classes}
    correct = 0
    for row in rows:
        truth = str(row.get(truth_key) or "")
        prediction = str(row.get(prediction_key) or "")
        if truth in confusion and prediction in confusion[truth]:
            confusion[truth][prediction] += 1
        if truth == prediction:
            correct += 1
    per_class: dict[str, dict[str, Any]] = {}
    supported_f1: list[float] = []
    for name in classes:
        tp = confusion[name][name] if name in confusion else 0
        fp = sum(confusion[truth][name] for truth in classes if truth != name) if name in classes else 0
        fn = sum(confusion[name][pred] for pred in classes if pred != name) if name in classes else 0
        support = tp + fn
        precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
        per_class[name] = {
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
            "support": support,
            "true_positive": tp,
            "false_positive": fp,
            "false_negative": fn,
        }
        if support > 0:
            supported_f1.append(f1)
    total = len(rows)
    return {
        "label_count": total,
        "accuracy": round(correct / total, 4) if total else 0.0,
        "correct": correct,
        "macro_f1": round(sum(supported_f1) / len(supported_f1), 4) if supported_f1 else 0.0,
        "macro_basis": "classes with human support > 0",
        "per_class": per_class,
        "confusion_matrix": confusion,
    }


def evaluate_independent_labels(labels: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    rows = [dict(label) for label in labels if bool(label.get("independent_confirmed"))]
    if not rows:
        return {
            "metrics_available": False,
            "eligible_label_count": 0,
            "label_count": 0,
            "metrics": None,
            "note": (
                "No independently confirmed human labels exist yet. Accuracy, precision, "
                "recall, F1 and confusion matrices are withheld until genuine labels are submitted."
            ),
        }
    sentiment = _classification_metrics(
        rows, truth_key="human_sentiment", prediction_key="algorithm_sentiment", classes=SENTIMENTS
    )
    category = _classification_metrics(
        rows, truth_key="human_category", prediction_key="algorithm_category", classes=CATEGORIES
    )
    materiality_errors = [
        abs(float(row.get("human_materiality") or 0.0) - float(row.get("algorithm_materiality") or 0.0))
        for row in rows
    ]
    within = sum(1 for error in materiality_errors if error <= 0.2)
    materiality = {
        "mae": round(sum(materiality_errors) / len(materiality_errors), 4) if materiality_errors else 0.0,
        "max_absolute_error": round(max(materiality_errors), 4) if materiality_errors else 0.0,
        "within_0_2_count": within,
        "within_0_2_rate": round(within / len(materiality_errors), 4) if materiality_errors else 0.0,
    }
    eligible = len(rows)
    return {
        "metrics_available": True,
        "eligible_label_count": eligible,
        "label_count": eligible,
        "small_sample_warning": eligible < RECOMMENDED_INDEPENDENT_LABELS,
        "recommended_independent_labels": RECOMMENDED_INDEPENDENT_LABELS,
        "metrics": {
            "sentiment": sentiment,
            "category": category,
            "materiality": materiality,
        },
        "note": (
            "Metrics use only independently confirmed human labels stored with their algorithm "
            "snapshot at labeling time. Heuristic labels are not ground truth; small samples are unreliable."
        ),
    }


class QualityService:
    """Manage hidden-prediction labeling queue and independent label evaluation."""

    def __init__(self, journal, *, now_fn: Callable[[], datetime] | None = None) -> None:
        self.journal = journal
        self._now = now_fn or (lambda: datetime.now(UTC))

    def _reference_now(self) -> datetime:
        value = self._now()
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)

    @staticmethod
    def _labeler(value: Any) -> str:
        labeler = clean_label(value, max_length=80)
        if not labeler:
            raise ValueError("labeler is required (for example 'operator').")
        return labeler

    def queue(
        self,
        *,
        labeler: str,
        limit: int = 20,
        include_duplicates: bool = False,
    ) -> dict[str, Any]:
        cleaned_labeler = self._labeler(labeler)
        bounded = max(1, min(int(limit), 100))
        events = self.journal.quality_label_queue(
            labeler=cleaned_labeler,
            limit=bounded,
            include_duplicates=bool(include_duplicates),
        )
        pending = self.journal.quality_label_pending_count(labeler=cleaned_labeler)
        return {
            "generated_at": iso_utc(self._reference_now()),
            "read_only": True,
            "labeler": cleaned_labeler,
            "algorithm_predictions_hidden": True,
            "hidden_prediction_fields": list(HIDDEN_PREDICTION_FIELDS),
            "labeling_instructions": (
                "Label the event from its headline/excerpt and source only. Algorithm sentiment, "
                "category, materiality, matches and scores are intentionally omitted until after "
                "you confirm and submit an independent human label."
            ),
            "pending_count": pending,
            "count": len(events),
            "limit": bounded,
            "events": events,
        }

    def submit_label(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, Mapping):
            raise ValueError("Label payload must be a JSON object.")
        event_id = clean_label(payload.get("event_id"), max_length=80)
        if not event_id:
            raise ValueError("event_id is required.")
        labeler = self._labeler(payload.get("labeler"))
        sentiment = str(payload.get("human_sentiment") or "").strip().lower()
        if sentiment not in SENTIMENTS:
            raise ValueError(f"human_sentiment must be one of: {', '.join(SENTIMENTS)}.")
        category = str(payload.get("human_category") or "").strip().lower()
        if category not in CATEGORIES:
            raise ValueError(f"human_category must be one of: {', '.join(CATEGORIES)}.")
        raw_materiality = payload.get("human_materiality")
        if isinstance(raw_materiality, bool) or not isinstance(raw_materiality, (int, float)):
            raise ValueError("human_materiality must be a number between 0 and 1.")
        materiality = float(raw_materiality)
        if not (0.0 <= materiality <= 1.0):
            raise ValueError("human_materiality must be between 0 and 1.")
        if payload.get("independent_confirmed") is not True:
            raise ValueError(
                "independent_confirmed must be true: confirm the label was made without viewing algorithm predictions."
            )
        notes = clean_summary(payload.get("notes") or "")
        event = self.journal.get_event(event_id, include_duplicates=True, include_corrections=False)
        if event is None:
            raise NewsRecordNotFound("News event was not found.")
        now_iso = iso_utc(self._reference_now())
        record = {
            "label_id": None,
            "event_id": event_id,
            "labeler": labeler,
            "labeled_at": now_iso,
            "human_sentiment": sentiment,
            "human_category": category,
            "human_materiality": round(materiality, 4),
            "notes": notes,
            "independent_confirmed": True,
            "ruleset": str((event.get("classification") or {}).get("ruleset") or ""),
            "score_method": SCORE_METHOD,
            "algorithm_sentiment": str(event.get("sentiment") or ""),
            "algorithm_category": str(event.get("category") or ""),
            "algorithm_materiality": round(float(event.get("materiality") or 0.0), 4),
            "algorithm_relevance": round(float(event.get("relevance") or 0.0), 4),
            "algorithm_confidence": round(float(event.get("heuristic_confidence") or 0.0), 4),
            "algorithm_created_at": str(event.get("created_at") or ""),
        }
        saved = self.journal.save_quality_label(record)
        return {
            "generated_at": now_iso,
            "label": saved,
            "pending_count": self.journal.quality_label_pending_count(labeler=labeler),
            "algorithm_predictions_revealed": True,
            "agreement": {
                "sentiment_match": saved["human_sentiment"] == saved["algorithm_sentiment"],
                "category_match": saved["human_category"] == saved["algorithm_category"],
                "materiality_absolute_error": round(
                    abs(saved["human_materiality"] - saved["algorithm_materiality"]), 4
                ),
            },
            "trading_disclosure": "News quality labels are offline evaluation evidence only, never trading inputs.",
        }

    def evaluation(self) -> dict[str, Any]:
        all_labels = self.journal.list_quality_labels(independent_only=False, limit=5000)
        independent = [label for label in all_labels if label.get("independent_confirmed")]
        evaluation = evaluate_independent_labels(independent)
        evaluation.update({
            "generated_at": iso_utc(self._reference_now()),
            "stored_label_count": len(all_labels),
            "excluded_non_independent_count": len(all_labels) - len(independent),
            "distinct_labelers": sorted({str(label.get("labeler")) for label in independent}),
            "disclosures": [
                "Only independently confirmed human labels are scored.",
                "Algorithm predictions are hidden in the labeling queue and snapshotted only when a label is submitted.",
                "Quality metrics do not alter strategies, PAPER signals, risk limits or orders.",
            ],
        })
        return evaluation

    def list_labels(self, *, limit: int = 100) -> dict[str, Any]:
        bounded = max(1, min(int(limit), 500))
        labels = self.journal.list_quality_labels(independent_only=False, limit=bounded)
        return {
            "generated_at": iso_utc(self._reference_now()),
            "read_only": True,
            "count": len(labels),
            "labels": labels,
        }
