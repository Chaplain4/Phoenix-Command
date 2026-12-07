"""Regression tests for Table 5A arc-row mapping and (N + 1)% inclusive odds."""

from unittest.mock import patch

from phoenix_command.tables.core.table5_auto_pellet_shrapnel import (
    Table5AutoPelletShrapnel as T5,
)


def test_book_example_arc3_rof7_size3():
    """Book p.31: Arc=3, ROF=7, Auto WTH +3 -> printed '44' (45% on 00..44)."""
    assert T5._resolve_fire_table_5a(3, 7, 3) == (0, 44)
    g, p = T5.get_fire_table_probability_5a(3, 7, 3)
    assert g == 0 and p == 45


def test_arc3_rof7_size0():
    """Arc 3 base row (Index 8), ROF 7 -> printed '29' (30% on 00..29)."""
    assert T5._resolve_fire_table_5a(3, 7, 0) == (0, 29)
    g, p = T5.get_fire_table_probability_5a(3, 7, 0)
    assert g == 0 and p == 30


def test_arc1_rof3_size0():
    """Arc 1 base (Index 13), ROF 3 -> printed '25' (26%)."""
    assert T5._resolve_fire_table_5a(1, 3, 0) == (0, 25)
    g, p = T5.get_fire_table_probability_5a(1, 3, 0)
    assert g == 0 and p == 26


def test_arc2_rof7_size0():
    """Arc 2 base (Index 10), ROF 7 -> printed '38' (39%)."""
    assert T5._resolve_fire_table_5a(2, 7, 0) == (0, 38)
    g, p = T5.get_fire_table_probability_5a(2, 7, 0)
    assert g == 0 and p == 39


def test_arc6_rof3_size0():
    """Arc 6 single key, ROF 3 -> printed '5' (6%)."""
    assert T5._resolve_fire_table_5a(6, 3, 0) == (0, 5)
    g, p = T5.get_fire_table_probability_5a(6, 3, 0)
    assert g == 0 and p == 6


def test_arc5_rof10_size0():
    """Arc 5 base (Index 4), ROF 10 -> printed '23' (24%)."""
    assert T5._resolve_fire_table_5a(5, 10, 0) == (0, 23)
    g, p = T5.get_fire_table_probability_5a(5, 10, 0)
    assert g == 0 and p == 24


def test_point_blank_guaranteed():
    """Point blank (arc ~0), ROF 3 -> guaranteed *2 hits."""
    g, p = T5.get_fire_table_probability_5a(0.000001, 3, 0)
    assert g == 2 and p == 0


def test_zero_cell_and_roll_preview_exact_identity():
    """Printed '0' cell (Arc 30, ROF 3 -> '00') is 1% (hits on roll 0), and
    every probabilistic cell's preview % equals exact hit count over rolls 0..99."""
    for arc, rof, mod, expected_pct in (
        (30, 3, 0, 1),   # cell '0' -> 1%
        (3, 7, 0, 30),   # cell '29' -> 30%
        (3, 7, 3, 45),   # cell '44' -> 45%
    ):
        guar, prob = T5.get_fire_table_probability_5a(arc, rof, mod)
        assert guar == 0
        assert prob == expected_pct
        hits_total = 0
        for r in range(100):
            with patch(
                "phoenix_command.tables.core.table5_auto_pellet_shrapnel.random.randint",
                return_value=r,
            ):
                hits_total += T5.get_fire_table_value5a(arc, rof, mod)
        assert hits_total == prob
