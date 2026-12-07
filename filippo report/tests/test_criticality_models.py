from datetime import datetime, timedelta, timezone
from unittest import TestCase

import numpy as np

from src.criticality_models import (
    SPATIAL_FEATURES, TIME_FEATURES, WEATHER_FEATURES, aligned_pairs, examples, limited_onset_alerts,
)
from src.context_experiment import SEGMENTS, city_segments


class CriticalityModelsTest(TestCase):
    def test_functional_segments_include_mixed_areas_and_do_not_treat_zero_as_high(self):
        counts = np.array([[8, 0, 0], [0, 9, 0], [0, 0, 7], [8, 9, 0], [0, 0, 0]])
        segment, thresholds = city_segments(counts)
        np.testing.assert_array_equal(thresholds, [8, 9, 0])
        self.assertEqual([SEGMENTS[i] for i in segment], list(SEGMENTS))

    def test_alignment_requires_actual_lag_and_target_across_clock_change(self):
        start = datetime(2026, 10, 25, 0, 41, tzinfo=timezone.utc)
        stamps = [start + timedelta(minutes=offset) for offset in (0, 5, 15, 20, 30)]
        self.assertEqual(aligned_pairs(stamps), [(0, 2, 4)])
        stamps[-1] += timedelta(minutes=2)
        self.assertEqual(aligned_pairs(stamps), [])

    def test_examples_use_future_counts_for_the_label_and_current_minus_lag_for_deltas(self):
        counts = np.array([[[4, 7], [5, 5]], [[2, 9], [4, 6]], [[1, 10], [-1, -1]]])
        time_features = np.zeros((3, len(TIME_FEATURES) + len(WEATHER_FEATURES)))
        densities = np.arange(6).reshape((2, len(SPATIAL_FEATURES)))

        x, y, _ = examples([(0, 1, 2)], counts, time_features, densities)

        np.testing.assert_array_equal(x[:, :4], [[2, 9, -2, 2]])
        np.testing.assert_array_equal(x[:, -3:], [[0, 1, 2]])
        np.testing.assert_array_equal(y, [1])

        counts[1, 0, 0] = 1
        x, _, _ = examples([(0, 1, 2)], counts, time_features, densities, add_current_flags=True)
        np.testing.assert_array_equal(x[:, -5:], [[1, 0, 0, 1, 2]])

    def test_alert_budget_is_applied_per_snapshot_and_excludes_current_critical_stations(self):
        labels = np.array([1, 0, 1, 1, 0, 1])
        scores = np.array([0.9, 0.3, 0.4, 0.2, 0.2, 0.8])
        candidates = np.array([False, True, True, True, True, False])

        results = limited_onset_alerts(labels, scores, candidates, [3, 6])

        self.assertEqual(results, {"alerts": 2, "true_positives": 2, "precision": 1.0, "recall": 1.0})
