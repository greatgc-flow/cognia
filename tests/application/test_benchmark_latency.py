from cognia.application.benchmark_latency import summarize_latency


def test_at35_tail():
    samples = list(range(1, 1001))
    batches = (samples[:334], samples[334:667], samples[667:])

    summary = summarize_latency(batches, [9000] * 100)

    assert summary == {"count": 1000, "p50_ms": 500, "p95_ms": 950, "p99_ms": 990}


def test_at35_tail_is_batch_order_independent_and_excludes_warmups():
    samples = list(range(1, 1001))
    batches = (samples[:334], samples[334:667], samples[667:])

    baseline = summarize_latency(batches, [9000] * 100)
    reordered = summarize_latency(tuple(reversed(batches)), [])

    assert reordered == baseline


def test_at35_tail_reports_empty_measurements():
    summary = summarize_latency((), [9000] * 100)

    assert summary == {"count": 0, "p50_ms": None, "p95_ms": None, "p99_ms": None}
