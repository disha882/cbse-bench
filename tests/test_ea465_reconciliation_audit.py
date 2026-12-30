import ea465_reconciliation_audit as ra


def test_build_reconciliation_sums_to_exactly_20000():
    rep = ra.build_reconciliation()
    assert rep["total_pairs_checked"] == 20000
    assert sum(rep["main_2022_2025"]["buckets"].values()) == 16700
    assert sum(rep["heldout_2026"]["buckets"].values()) == 3300
    assert sum(rep["overall_20000"]["buckets"].values()) == 20000
    # Every model has exactly 2,000 mutually exclusive pairs
    assert len(rep["per_model"]) == 10
    for m, counts in rep["per_model"].items():
        assert sum(counts.values()) == 2000, f"{m} summed to {sum(counts.values())}"
    assert rep["teacher_human50"]["target"] == 50
