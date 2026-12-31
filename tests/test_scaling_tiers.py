"""Unit tests for the sequential lexicographic priority hierarchy.

Ensures that logical constraints (Separators and Groupers) always take strict
precedence over score balancing (Fairness and L2 Balance), regardless of
dataset size or score magnitude, and that Separators disperse evenly across
all groups without leaving groups unnecessarily empty.
"""

from unittest.mock import patch

from ortools.sat.python import cp_model

from src.core import config, solver
from src.core.models import ConflictPriority, Participant, SolverConfig
from src.core.solver import AdvancedScoring

# Expected Constants for Verification
EXPECTED_RESOLUTION_BASE = 1000
EXPECTED_SCALE_FACTOR = 10**5
EXPECTED_PRECISION_LIMIT = 0.001
EXPECTED_GROUP_COUNT_4 = 4
EXPECTED_GROUP_COUNT_5 = 5


def test_scaling_constants_lock() -> None:
    """Explicitly enforce mathematical priority hierarchy constants.

    Serves as a sentinel to prevent drift in score-balancing multipliers,
    precision resolution, or logical phase budget bounds.
    """
    assert config.TIER_FAIRNESS_MULTIPLIER == 10**7
    assert config.TIER_BALANCE_MULTIPLIER == 10**0
    assert config.RESOLUTION_BASE == EXPECTED_RESOLUTION_BASE
    assert config.SCALE_FACTOR == EXPECTED_SCALE_FACTOR
    assert config.LOGICAL_PHASE_MAX_TIMEOUT > 0
    assert 0 < config.LOGICAL_PHASE_BUDGET_FRACTION < 1


def test_priority_separators_wins() -> None:
    """Verify HI Tier (Separators) strictly outweighs LO Tier (Groupers).

    Conflict scenario:
    - P0 and P1 share a Separator tag 'S' (Want them apart).
    - P2 and P3 share a Grouper tag 'G' (Want them together).
    If Separators win, the solver must prioritize splitting P0/P1 even
    if it compromises the Grouper tag.
    """
    participants = [
        {config.COL_NAME: "P0", "Score1": 10, config.COL_SEPARATOR: "S"},
        {config.COL_NAME: "P1", "Score1": 10, config.COL_SEPARATOR: "S"},
        {config.COL_NAME: "P2", "Score1": 10, config.COL_GROUPER: "G"},
        {config.COL_NAME: "P3", "Score1": 10, config.COL_GROUPER: "G"},
    ]

    cfg = SolverConfig(
        num_groups=2,
        group_capacities=[2, 2],
        score_weights={"Score1": 1.0},
        conflict_priority=ConflictPriority.SEPARATORS,
        interleave_search=True,
        timeout_seconds=5,
    )

    results, status, _ = solver.solve_with_ortools(participants, cfg)
    assert status in (cp_model.OPTIMAL, cp_model.FEASIBLE)

    p0_group = next(r[config.COL_GROUP] for r in results if r[config.COL_NAME] == "P0")
    p1_group = next(r[config.COL_GROUP] for r in results if r[config.COL_NAME] == "P1")

    # Separators priority wins -> P0 and P1 are split
    assert p0_group != p1_group


def test_priority_groupers_wins() -> None:
    """Verify HI Tier (Groupers) strictly outweighs LO Tier (Separators).

    Conflict scenario:
    - P0 and P1 share a Separator tag 'S' (Want them apart).
    - P2 and P3 share a Grouper tag 'G' (Want them together).
    If Groupers win, keeping P2/P3 together takes precedence.
    """
    participants = [
        {config.COL_NAME: "P0", "Score1": 10, config.COL_SEPARATOR: "S"},
        {config.COL_NAME: "P1", "Score1": 10, config.COL_SEPARATOR: "S"},
        {config.COL_NAME: "P2", "Score1": 10, config.COL_GROUPER: "G"},
        {config.COL_NAME: "P3", "Score1": 10, config.COL_GROUPER: "G"},
    ]

    cfg = SolverConfig(
        num_groups=2,
        group_capacities=[2, 2],
        score_weights={"Score1": 1.0},
        conflict_priority=ConflictPriority.GROUPERS,
        interleave_search=True,
        timeout_seconds=10,
    )

    results, status, _ = solver.solve_with_ortools(participants, cfg)
    assert status in (cp_model.OPTIMAL, cp_model.FEASIBLE)

    p0_group = next(r[config.COL_GROUP] for r in results if r[config.COL_NAME] == "P0")
    p1_group = next(r[config.COL_GROUP] for r in results if r[config.COL_NAME] == "P1")

    # Groupers priority wins -> P2/P3 fill one group, so P0 and P1 share the other
    assert p0_group == p1_group


def test_tier_hi_over_tier3_fairness() -> None:
    """Verify that logical constraints strictly outweigh score balancing.

    Conflict scenario:
    - P0 and P1 share a Grouper tag 'G' (Want them together).
    - Scores: P0=100, P1=100, P2=10, P3=10.
    - Fairness wants [P0, P2] and [P1, P3] (Sums 110 vs 110).
    - Grouper wants [P0, P1] and [P2, P3] (Sums 200 vs 20).
    Groupers must win unless explicitly disabled (grouper_weight=0).
    """
    participants = [
        {config.COL_NAME: "P0", "Score1": 100, config.COL_GROUPER: "G"},
        {config.COL_NAME: "P1", "Score1": 100, config.COL_GROUPER: "G"},
        {config.COL_NAME: "P2", "Score1": 10, config.COL_GROUPER: ""},
        {config.COL_NAME: "P3", "Score1": 10, config.COL_GROUPER: ""},
    ]

    cfg = SolverConfig(
        num_groups=2,
        group_capacities=[2, 2],
        score_weights={"Score1": 1.0},
        conflict_priority=ConflictPriority.GROUPERS,
        interleave_search=True,
        timeout_seconds=10,
    )

    results, status, _ = solver.solve_with_ortools(participants, cfg)
    assert status in (cp_model.OPTIMAL, cp_model.FEASIBLE)

    p0_group = next(r[config.COL_GROUP] for r in results if r[config.COL_NAME] == "P0")
    p1_group = next(r[config.COL_GROUP] for r in results if r[config.COL_NAME] == "P1")

    # Grouper wins -> P0 and P1 are kept together despite fairness cost
    assert p0_group == p1_group

    # Case 2: Disable groupers via grouper_weight=0 so Fairness wins
    cfg_disabled = SolverConfig(
        num_groups=2,
        group_capacities=[2, 2],
        score_weights={"Score1": 1.0},
        conflict_priority=ConflictPriority.GROUPERS,
        grouper_weight=0,
        interleave_search=True,
        timeout_seconds=10,
    )
    results2, status2, _ = solver.solve_with_ortools(participants, cfg_disabled)
    assert status2 in (cp_model.OPTIMAL, cp_model.FEASIBLE)
    p0_g2 = next(r[config.COL_GROUP] for r in results2 if r[config.COL_NAME] == "P0")
    p1_g2 = next(r[config.COL_GROUP] for r in results2 if r[config.COL_NAME] == "P1")
    assert p0_g2 != p1_g2


def test_both_logical_tiers_beat_score_balance_at_scale() -> None:
    """Verify both HI and LO logical tiers beat score balancing on N=30/N=40.

    Regression test: Under legacy single-pass big-M bit-slicing, Fairness and
    L2 Balance overpowered LO (10^9) at N=17-30 and even HI (10^12) at N=40.
    """
    # N=30 with non-conflicting Grouper 'A' (5 high-score) and Separator 'S' (3 high)
    participants_30 = [
        {
            config.COL_NAME: f"P{i}",
            "Score1": 100.0 if i < 10 else 10.0,
            config.COL_GROUPER: "A" if i < 5 else "",
            config.COL_SEPARATOR: "S" if i in (5, 6, 7) else "",
        }
        for i in range(30)
    ]

    for prio in (ConflictPriority.GROUPERS, ConflictPriority.SEPARATORS):
        cfg = SolverConfig(
            num_groups=3,
            group_capacities=[10, 10, 10],
            score_weights={"Score1": 1.0},
            conflict_priority=prio,
            interleave_search=True,
            timeout_seconds=10,
        )
        results, status, _ = solver.solve_with_ortools(participants_30, cfg)
        assert status in (cp_model.OPTIMAL, cp_model.FEASIBLE)

        a_groups = {
            r[config.COL_GROUP] for r in results if "A" in r[config.COL_GROUPER]
        }
        s_groups = {
            r[config.COL_GROUP] for r in results if "S" in r[config.COL_SEPARATOR]
        }
        assert len(a_groups) == 1
        assert len(s_groups) == 3

    # N=40 where 8 high-score participants share Grouper 'A' (fits in 1 group of 10)
    participants_40 = [
        {
            config.COL_NAME: f"P{i}",
            "Score1": 100.0 if i < 8 else 10.0,
            config.COL_GROUPER: "A" if i < 8 else "",
            config.COL_SEPARATOR: "",
        }
        for i in range(40)
    ]
    cfg_40 = SolverConfig(
        num_groups=4,
        group_capacities=[10, 10, 10, 10],
        score_weights={"Score1": 1.0},
        conflict_priority=ConflictPriority.GROUPERS,
        interleave_search=True,
        timeout_seconds=10,
    )
    res_40, status_40, _ = solver.solve_with_ortools(participants_40, cfg_40)
    assert status_40 in (cp_model.OPTIMAL, cp_model.FEASIBLE)
    a_groups_40 = {r[config.COL_GROUP] for r in res_40 if "A" in r[config.COL_GROUPER]}
    assert len(a_groups_40) == 1


def test_separator_even_dispersion_unequal_capacities() -> None:
    """Verify separators spread across all groups even with unequal capacities.

    Regression test: With 17 participants and 5 'Y' separators across 4 groups
    [5, 4, 4, 4] or 5 groups [4, 4, 3, 3, 3], ceil(5 * cap / 17) previously
    allowed [2, 2, 1, 0] and [1, 2, 1, 0, 1] with zero penalty.
    """
    scores = [
        29.33,
        84.67,
        62.15,
        66.98,
        18.63,
        85.16,
        90.84,
        66.74,
        20.78,
        67.81,
        75.47,
        67.53,
        49.36,
        6.02,
        47.94,
        55.97,
        3.23,
    ]
    sep_indices = {1, 3, 8, 9, 12}
    participants = [
        {
            config.COL_NAME: f"P{i}",
            "Score1": scores[i],
            config.COL_GROUPER: "",
            config.COL_SEPARATOR: "Y" if i in sep_indices else "",
        }
        for i in range(len(scores))
    ]

    # 5 groups [4, 4, 3, 3, 3] -> MUST put exactly 1 'Y' in every group
    cfg_5 = SolverConfig(
        num_groups=EXPECTED_GROUP_COUNT_5,
        group_capacities=[4, 4, 3, 3, 3],
        score_weights={"Score1": 1.0},
        conflict_priority=ConflictPriority.GROUPERS,
        interleave_search=True,
        timeout_seconds=10,
    )
    res_5, status_5, _ = solver.solve_with_ortools(participants, cfg_5)
    assert status_5 in (cp_model.OPTIMAL, cp_model.FEASIBLE)
    counts_5 = [
        sum(
            1
            for r in res_5
            if r[config.COL_GROUP] == g and "Y" in r[config.COL_SEPARATOR]
        )
        for g in range(1, EXPECTED_GROUP_COUNT_5 + 1)
    ]
    assert counts_5 == [1, 1, 1, 1, 1]

    # 4 groups [5, 4, 4, 4] -> MUST spread across all 4 groups ([1, 1, 1, 2])
    cfg_4 = SolverConfig(
        num_groups=EXPECTED_GROUP_COUNT_4,
        group_capacities=[5, 4, 4, 4],
        score_weights={"Score1": 1.0},
        conflict_priority=ConflictPriority.GROUPERS,
        interleave_search=True,
        timeout_seconds=10,
    )
    res_4, status_4, _ = solver.solve_with_ortools(participants, cfg_4)
    assert status_4 in (cp_model.OPTIMAL, cp_model.FEASIBLE)
    counts_4 = sorted(
        sum(
            1
            for r in res_4
            if r[config.COL_GROUP] == g and "Y" in r[config.COL_SEPARATOR]
        )
        for g in range(1, EXPECTED_GROUP_COUNT_4 + 1)
    )
    assert counts_4 == [1, 1, 1, 2]


def test_lexicographic_phase_edge_branches() -> None:
    """Cover separator_weight=0, zero-cap group, and non-optimal logical phase."""
    participants = [
        Participant(name="P0", scores={"Score1": 100.0}, separators="S"),
        Participant(name="P1", scores={"Score1": 10.0}, separators="S"),
    ]

    # separator_weight=0 skips separator terms
    cfg_zero_sep = SolverConfig(
        num_groups=2,
        group_capacities=[1, 1],
        score_weights={"Score1": 1.0},
        separator_weight=0,
        interleave_search=True,
    )
    builder = solver.ConstraintBuilder(participants, cfg_zero_sep)
    builder.build_variables()
    builder.add_separator_penalties({"S": {0, 1}})
    assert builder.separator_terms == []

    # Zero-capacity group is skipped cleanly when adding separator terms
    cfg_zero_cap = SolverConfig(
        num_groups=2,
        group_capacities=[2, 0],
        score_weights={"Score1": 1.0},
        interleave_search=True,
    )
    builder_zc = solver.ConstraintBuilder(participants, cfg_zero_cap)
    builder_zc.build_variables()
    builder_zc.add_separator_penalties({"S": {0, 1}})
    assert len(builder_zc.separator_terms) == 1

    # Logical phase returning FEASIBLE downgrades final OPTIMAL to FEASIBLE
    cfg_norm = SolverConfig(
        num_groups=2,
        group_capacities=[1, 1],
        score_weights={"Score1": 1.0},
        interleave_search=True,
    )
    with (
        patch.object(
            cp_model.CpSolver,
            "Solve",
            side_effect=[cp_model.FEASIBLE, cp_model.OPTIMAL],
        ),
        patch.object(cp_model.CpSolver, "Value", return_value=1),
    ):
        _, _, status, _ = solver.execute_lexicographic_solve(participants, cfg_norm)
        assert status == cp_model.FEASIBLE

    # Logical phase returning INFEASIBLE exits early
    with patch.object(cp_model.CpSolver, "Solve", return_value=cp_model.INFEASIBLE):
        _, _, status_inf, _ = solver.execute_lexicographic_solve(participants, cfg_norm)
        assert status_inf == cp_model.INFEASIBLE


def test_norm_multiplier_precision() -> None:
    """Verify that high-precision normalization is active and functional."""
    participants_raw = []
    for i in range(10):
        s = 1.002 if i == 0 else 1.000
        participants_raw.append({config.COL_NAME: f"P{i}", "Score1": s})

    cfg = SolverConfig(
        num_groups=2,
        group_capacities=[5, 5],
        score_weights={"Score1": 1.0},
        interleave_search=True,
    )

    participants = [
        solver.Participant(
            name=p[config.COL_NAME], scores={"Score1": p["Score1"]}, original_index=i
        )
        for i, p in enumerate(participants_raw)
    ]

    strategy = AdvancedScoring()
    vectors = strategy.get_score_vectors(participants, cfg)

    scores = vectors[0][1]
    assert abs(scores[0] - scores[1]) >= 1
    assert abs(scores[0] - scores[1]) / max(scores) >= EXPECTED_PRECISION_LIMIT
