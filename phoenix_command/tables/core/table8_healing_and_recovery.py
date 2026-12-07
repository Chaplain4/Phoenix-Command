import random

from typing import Optional
from phoenix_command.models.enums import MedicalAid, IncapacitationEffect
from phoenix_command.models.recovery import Recovery


class Table8HealingAndRecovery:

    @classmethod
    def get_incapacitation_time_8b(cls, physical_damage_total: int, modifier: int = 0) -> int:
        """Return incapacitation time in phases with optional modifier to roll.

        1 phase = 2 seconds.  Conversions: 1 min = 30 phases, 1 h = 1800 phases,
        1 day = 43200 phases.
        """

        INC_TABLE = {
            0: [1, 1, 2, 4, 6, 11],
            50: [4, 15, 29, 47, 73, 120],
            100: [25, 90, 150, 270, 420, 750],
            200: [90, 330, 630, 690, 1590, 2880],
            300: [300, 990, 1890, 3600, 5400, 9000],
            450: [750, 2550, 5400, 7200, 12600, 21600],
            600: [1500, 5400, 9000, 16200, 25200, 45000],
            750: [3600, 10800, 19800, 34200, 52200, 95400],
            1000: [9000, 30600, 57600, 95400, 147600, 259200],
        }

        row_key = max(k for k in INC_TABLE.keys() if k <= physical_damage_total)

        r = max(0, random.randint(0, 9) + modifier)
        if r == 0:
            col = 0
        elif 1 <= r <= 2:
            col = 1
        elif 3 <= r <= 5:
            col = 2
        elif 6 <= r <= 7:
            col = 3
        elif r == 8:
            col = 4
        else:  # r == 9
            col = 5

        return INC_TABLE[row_key][col]

    @classmethod
    def get_critical_time_period_and_recovery_chance_8a(
        cls, physical_damage: float, target_health: float
    ) -> Optional[Recovery]:
        """Table 8A. Returns None when DT < 5 (below table — no CTP/RR)."""
        # Конвертеры
        H = 1800  # 1 hour in pulses
        D = 43200  # 1 day in pulses
        M = 30  # 1 minute in pulses
        P = 1  # pulse stays pulse

        # Таблица уже в pulses
        TABLE = [
            (5, 17, 79 * H, 94, 25 * D, 96, 99 * D, 99, 99 * D, 99, 25 * D, 99),
            (10, 25, 75 * H, 89, 25 * D, 92, 99 * D, 99, 99 * D, 99, 25 * D, 99),
            (15, 30, 72 * H, 85, 25 * D, 89, 99 * D, 99, 99 * D, 99, 25 * D, 99),
            (20, 35, 68 * H, 81, 25 * D, 86, 25 * D, 96, 99 * D, 99, 25 * D, 99),
            (25, 38, 65 * H, 77, 25 * D, 82, 25 * D, 95, 99 * D, 99, 25 * D, 99),
            (30, 41, 62 * H, 73, 25 * D, 79, 25 * D, 94, 99 * D, 99, 25 * D, 99),
            (35, 43, 59 * H, 69, 25 * D, 76, 25 * D, 93, 25 * D, 97, 25 * D, 99),
            (40, 44, 56 * H, 66, 25 * D, 73, 25 * D, 92, 25 * D, 96, 25 * D, 99),
            (45, 46, 53 * H, 63, 25 * D, 70, 25 * D, 91, 25 * D, 96, 25 * D, 99),
            (50, 47, 51 * H, 60, 25 * D, 68, 25 * D, 90, 25 * D, 95, 25 * D, 99),
            (60, 48, 46 * H, 54, 25 * D, 63, 25 * D, 89, 25 * D, 94, 25 * D, 99),
            (70, 50, 41 * H, 49, 25 * D, 58, 25 * D, 87, 25 * D, 94, 25 * D, 99),
            (80, 51, 37 * H, 44, 25 * D, 54, 25 * D, 85, 25 * D, 92, 25 * D, 97),
            (90, 52, 34 * H, 40, 25 * D, 50, 25 * D, 83, 25 * D, 91, 25 * D, 96),
            (100, 53, 31 * H, 36, 25 * D, 46, 25 * D, 82, 25 * D, 90, 25 * D, 96),
            (200, 61, 11 * H, 12, 23 * D, 21, 25 * D, 67, 25 * D, 82, 25 * D, 92),
            (300, 65, 4 * H, 4, 19 * D, 10, 25 * D, 55, 25 * D, 74, 25 * D, 89),
            (400, 68, 93 * M, 1, 16 * D, 4, 25 * D, 45, 25 * D, 67, 25 * D, 85),
            (500, 70, 35 * M, 0, 13 * D, 2, 25 * D, 37, 25 * D, 61, 25 * D, 82),
            (600, 72, 13 * M, 0, 10 * D, 1, 25 * D, 30, 25 * D, 55, 25 * D, 79),
            (700, 73, 6 * M, 0, 8 * D, 0, 25 * D, 25, 25 * D, 50, 25 * D, 76),
            (800, 75, 5 * M, 0, 7 * D, 0, 25 * D, 20, 25 * D, 45, 25 * D, 73),
            (900, 76, 4 * M, None, 6 * D, 0, 25 * D, 16, 25 * D, 41, 25 * D, 70),
            (1000, 77, 90 * P, None, 5 * D, None, 25 * D, 13, 25 * D, 37, 25 * D, 67),
            (2000, 84, 85 * P, None, 15 * H, None, 6 * D, 2, 25 * D, 13, 25 * D, 45),
            (3000, 88, 81 * P, None, 2 * H, None, 21 * H, 0, 5 * D, 5, 18 * D, 30),
            (4000, 91, 76 * P, None, 22 * M, None, 4 * H, 0, 18 * H, 2, 72 * H, 20),
            (5000, 93, 71 * P, None, 6 * M, None, 63 * M, 0, 5 * H, 1, 21 * H, 13),
            (6000, 95, 67 * P, None, 4 * M, None, 36 * M, 0, 3 * H, 0, 12 * H, 9),
            (7000, 96, 62 * P, None, 87 * P, None, 29 * M, None, 2 * H, 0, 10 * H, 6),
            (8000, 98, 57 * P, None, 75 * P, None, 25 * M, None, 2 * H, 0, 8 * H, 4),
            (9000, 99, 52 * P, None, 67 * P, None, 22 * M, None, 2 * H, None, 7 * H, 3),
            (12000, 102, 38 * P, None, 57 * P, None, 19 * M, None, 95 * M, None, 6 * H, 1),
            (16000, 105, 25 * P, None, 44 * P, None, 15 * M, None, 75 * M, None, 5 * H, 0),
            (20000, 107, 1 * P, None, 30 * P, None, 10 * M, None, 50 * M, None, 3 * H, None),
            (40000, 114, 1 * P, None, 15 * P, None, 5 * M, None, 25 * M, None, 2 * H, None),
            (60000, 118, 1 * P, None, 10 * P, None, 3 * M, None, 17 * M, None, 68 * M, None),
            (80000, 121, 1 * P, None, 8 * P, None, 75 * P, None, 13 * M, None, 52 * M, None),
            (100000, 123, 1 * P, None, 6 * P, None, 60 * P, None, 10 * M, None, 40 * M, None),
        ]

        if target_health <= 0:
            return None
        lookup = physical_damage * 10.0 / target_health
        # Below table (DT < 5): no CTP / Recovery Roll (§2.9 / Table 8A).
        if lookup < 5:
            return None

        # Book rule: use next lower entry (floor lookup)
        closest_row = TABLE[0]
        for row in TABLE:
            if row[0] <= lookup:
                closest_row = row
            else:
                break

        (
            dmg, healing_days,
            no_ctp, no_rr,
            fa_ctp, fa_rr,
            as_ctp, as_rr,
            fh_ctp, fh_rr,
            tc_ctp, tc_rr
        ) = closest_row

        aid_map = {
            MedicalAid.NO_AID: (no_ctp, no_rr),
            MedicalAid.FIRST_AID: (fa_ctp, fa_rr),
            MedicalAid.AID_STATION: (as_ctp, as_rr),
            MedicalAid.FIELD_HOSPITAL: (fh_ctp, fh_rr),
            MedicalAid.TRAUMA_CENTER: (tc_ctp, tc_rr),
        }

        return Recovery(float(healing_days), aid_map)

    @classmethod
    def get_incapacitation_chance(cls, pd_with_shock: int, knockout_value: int) -> int:
        """Return incapacitation chance percentage (§2.7 + §5.13 200+ PD row reconciliation)."""
        if pd_with_shock <= knockout_value / 10:
            return 0
        # Reconciles with §5.13 optional Incapacitation Effects 200+ row (00-97 -> 98%) for KV >= 67.
        if pd_with_shock >= 200:
            return 98
        if pd_with_shock <= knockout_value:
            return 10
        elif pd_with_shock <= knockout_value * 2:
            return 25
        elif pd_with_shock <= knockout_value * 3:
            return 75
        else:
            return 98

    @classmethod
    def get_incapacitation_effect(
        cls, pd_with_shock: int, knockout_value: int, effect_roll: int
    ) -> Optional[IncapacitationEffect]:
        """§5.13: cross-index the Knockout Roll with PD Total (book table)."""
        # Prefer absolute 200+ row when it applies.
        if pd_with_shock >= 200:
            if effect_roll <= 60:
                return IncapacitationEffect.KNOCKED_OUT
            elif effect_roll <= 94:
                return IncapacitationEffect.STUNNED
            elif effect_roll <= 96:
                return IncapacitationEffect.DAZED
            else:
                return IncapacitationEffect.DISORIENTED  # 97
        # Strict "over N×KV" bands (PD == N×KV stays on the lower row).
        if pd_with_shock > knockout_value * 3:
            if effect_roll <= 26:
                return IncapacitationEffect.KNOCKED_OUT
            elif effect_roll <= 53:
                return IncapacitationEffect.STUNNED
            elif effect_roll <= 82:
                return IncapacitationEffect.DAZED
            else:
                return IncapacitationEffect.DISORIENTED
        if pd_with_shock > knockout_value * 2:
            if effect_roll <= 13:
                return IncapacitationEffect.KNOCKED_OUT
            elif effect_roll <= 31:
                return IncapacitationEffect.STUNNED
            elif effect_roll <= 52:
                return IncapacitationEffect.DAZED
            else:
                return IncapacitationEffect.DISORIENTED
        if pd_with_shock > knockout_value:
            if effect_roll <= 2:
                return IncapacitationEffect.KNOCKED_OUT
            elif effect_roll <= 8:
                return IncapacitationEffect.STUNNED
            elif effect_roll <= 16:
                return IncapacitationEffect.DAZED
            else:
                return IncapacitationEffect.DISORIENTED
        # over 1/10 KV (through KV inclusive)
        if effect_roll <= 0:
            return IncapacitationEffect.KNOCKED_OUT
        elif effect_roll <= 2:
            return IncapacitationEffect.STUNNED
        elif effect_roll <= 5:
            return IncapacitationEffect.DAZED
        else:
            return IncapacitationEffect.DISORIENTED
