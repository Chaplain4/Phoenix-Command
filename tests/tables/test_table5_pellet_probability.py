"""Tests for Table 5A pellet/shrapnel hit probability calculations ((N + 1)% inclusive)."""

from unittest.mock import patch

from phoenix_command.tables.core.table5_auto_pellet_shrapnel import Table5AutoPelletShrapnel


class TestPelletHitProbability:
    """Test pellet hit probability calculations."""

    def test_guaranteed_hits_no_modifier(self):
        guaranteed, probability = Table5AutoPelletShrapnel.get_pellet_hit_probability_5a(25, True, 0)
        assert guaranteed == 25
        assert probability == 0

    def test_guaranteed_hits_positive_modifier(self):
        # Base 25 is at index 3, with +2 modifier goes to index 1 (44 hits)
        guaranteed, probability = Table5AutoPelletShrapnel.get_pellet_hit_probability_5a(25, True, 2)
        assert guaranteed == 44
        assert probability == 0

    def test_guaranteed_hits_negative_modifier(self):
        # Base 25 is at index 3, with -2 modifier goes to index 5 (14 hits)
        guaranteed, probability = Table5AutoPelletShrapnel.get_pellet_hit_probability_5a(25, True, -2)
        assert guaranteed == 14
        assert probability == 0

    def test_probabilistic_hits_no_modifier(self):
        # Printed 49 -> rolls 00..49 -> 50%
        guaranteed, probability = Table5AutoPelletShrapnel.get_pellet_hit_probability_5a(49, False, 0)
        assert guaranteed == 0
        assert probability == 50

    def test_probabilistic_hits_positive_modifier(self):
        # Base 49 is at index 17, +1 -> index 16 (printed 65 -> 66%)
        guaranteed, probability = Table5AutoPelletShrapnel.get_pellet_hit_probability_5a(49, False, 1)
        assert guaranteed == 0
        assert probability == 66

    def test_probabilistic_hits_negative_modifier(self):
        # Base 49 is at index 17, -1 -> index 18 (printed 37 -> 38%)
        guaranteed, probability = Table5AutoPelletShrapnel.get_pellet_hit_probability_5a(49, False, -1)
        assert guaranteed == 0
        assert probability == 38

    def test_probabilistic_to_guaranteed_transition(self):
        guaranteed, probability = Table5AutoPelletShrapnel.get_pellet_hit_probability_5a(49, False, 3)
        assert guaranteed == 1
        assert probability == 0

    def test_probabilistic_to_guaranteed_transition_large(self):
        guaranteed, probability = Table5AutoPelletShrapnel.get_pellet_hit_probability_5a(37, False, 10)
        assert guaranteed == 6
        assert probability == 0

    def test_guaranteed_stays_guaranteed_with_negative_modifier(self):
        guaranteed, probability = Table5AutoPelletShrapnel.get_pellet_hit_probability_5a(5, True, -5)
        assert guaranteed == 1
        assert probability == 0

    def test_probabilistic_minimum_with_large_negative_modifier(self):
        # Base 87 at index 15, -10 -> index 25 (printed 4 -> 5%)
        guaranteed, probability = Table5AutoPelletShrapnel.get_pellet_hit_probability_5a(87, False, -10)
        assert guaranteed == 0
        assert probability == 5

    def test_probabilistic_zero_cell_is_one_percent(self):
        # Base 87 at index 15, -15 -> index 30 (printed '00' == 0 -> 1% on roll 00)
        guaranteed, probability = Table5AutoPelletShrapnel.get_pellet_hit_probability_5a(87, False, -15)
        assert guaranteed == 0
        assert probability == 1

    def test_guaranteed_maximum_with_large_positive_modifier(self):
        guaranteed, probability = Table5AutoPelletShrapnel.get_pellet_hit_probability_5a(14, True, 5)
        assert guaranteed == 58
        assert probability == 0

    def test_bphc_42_with_size_mod_2(self):
        # Base 42 -> index 17 (49), +2 -> index 15 (printed 87 -> 88%)
        guaranteed, probability = Table5AutoPelletShrapnel.get_pellet_hit_probability_5a(42, False, 2)
        assert guaranteed == 0
        assert probability == 88

    def test_bphc_42_with_size_mod_3(self):
        guaranteed, probability = Table5AutoPelletShrapnel.get_pellet_hit_probability_5a(42, False, 3)
        assert guaranteed == 1
        assert probability == 0

    def test_bphc_42_with_size_mod_4(self):
        guaranteed, probability = Table5AutoPelletShrapnel.get_pellet_hit_probability_5a(42, False, 4)
        assert guaranteed == 2
        assert probability == 0


class TestShrapnelPelletHitsConsistency:
    """Verify exact identity between preview probability and 0..99 rolls."""

    def test_guaranteed_hits_returns_value(self):
        assert Table5AutoPelletShrapnel.get_shrapnel_pellet_hits_5a(25, True, 0) == 25

    def test_probabilistic_to_guaranteed_returns_guaranteed(self):
        assert Table5AutoPelletShrapnel.get_shrapnel_pellet_hits_5a(42, False, 4) == 2

    def test_large_guaranteed_with_positive_modifier(self):
        assert Table5AutoPelletShrapnel.get_shrapnel_pellet_hits_5a(14, True, 5) == 58

    def test_roll_and_preview_match_across_0_to_99(self):
        for base, mod, expected_pct in ((0, 0, 1), (28, 0, 29), (49, 0, 50), (87, 0, 88)):
            guar, prob = Table5AutoPelletShrapnel.get_pellet_hit_probability_5a(base, False, mod)
            assert guar == 0 and prob == expected_pct
            hits_sum = 0
            for r in range(100):
                with patch(
                    "phoenix_command.tables.core.table5_auto_pellet_shrapnel.random.randint",
                    return_value=r,
                ):
                    hits_sum += Table5AutoPelletShrapnel.get_shrapnel_pellet_hits_5a(base, False, mod)
            assert hits_sum == prob


def test_bshc_non_printed_value_rounds_up_to_next_printed_row() -> None:
    """House rule: a BSHC missing from the printed column uses the next printed row
    >= BSHC (29 -> 37 -> 38%, 94 -> 87 cap -> 88%), like Table 4G's generous rows."""
    from phoenix_command.tables.core.table5_auto_pellet_shrapnel import Table5AutoPelletShrapnel

    assert Table5AutoPelletShrapnel.get_pellet_hit_probability_5a(29, False, 0) == (0, 38)
    assert Table5AutoPelletShrapnel.get_pellet_hit_probability_5a(94, False, 0) == (0, 88)
    # Exact printed value is unchanged: 28 -> 29%.
    assert Table5AutoPelletShrapnel.get_pellet_hit_probability_5a(28, False, 0) == (0, 29)
