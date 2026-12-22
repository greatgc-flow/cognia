from cognia.application.benchmark import Cell, plan_matrix
from cognia.application.benchmark_workload import plan_queries


UNIFORM_CELL: Cell = (10_000, 2, 1, 1, "uniform", "cold", "query")
SKEWED_CELL: Cell = (10_000, 2, 1, 1, "80:20", "cold", "query")
REFUSED_CELL: Cell = (10_000, 2, 8, 1, "uniform", "cold", "query")


def _admit(cell: Cell) -> str | None:
    if cell == REFUSED_CELL:
        return "fixture refuses N=8"
    return None


def test_at35_seed():
    disposition = next(item for item in plan_matrix(_admit) if item.cell == SKEWED_CELL)

    queries = plan_queries(disposition, seed=17)

    assert isinstance(queries, tuple)
    assert len(queries) == 1_000
    assert all(type(unit_id) is int and 0 <= unit_id < 10_000 for unit_id in queries)
    assert sum(unit_id < 2_000 for unit_id in queries) == 800
    assert disposition.retrieval_methods == ("exact/FTS", "exact dense", "hybrid")
    assert plan_queries(disposition, seed=17) == queries
    assert plan_queries(disposition, seed=18) != queries

    queries_by_method = {
        method: plan_queries(disposition, seed=17)
        for method in disposition.retrieval_methods
    }
    assert queries_by_method == {
        "exact/FTS": queries,
        "exact dense": queries,
        "hybrid": queries,
    }


def test_mfx35_seed():
    dispositions = {item.cell: item for item in plan_matrix(_admit)}

    queries = plan_queries(dispositions[UNIFORM_CELL], seed=17)

    assert isinstance(queries, tuple)
    assert len(queries) == 1_000
    assert all(type(unit_id) is int and 0 <= unit_id < 10_000 for unit_id in queries)
    assert 150 <= sum(unit_id < 2_000 for unit_id in queries) <= 250
    assert dispositions[REFUSED_CELL].refusal_reason == "fixture refuses N=8"
    assert plan_queries(dispositions[REFUSED_CELL], seed=17) == ()
