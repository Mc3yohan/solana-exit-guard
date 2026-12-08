from __future__ import annotations

import unittest
from decimal import Decimal

from app.math_engine import simulate_constant_product_exit


class TestMathEngine(unittest.TestCase):
    def test_exact_decimal_exit_simulation_passes_low_impact(self) -> None:
        # Pool reserve = $200,000 -> side depth R = $100,000; exit $1,000 at 30 bps fee
        sim = simulate_constant_product_exit(
            amount_usd=Decimal("1000.00"),
            pool_reserve_usd=Decimal("200000.00"),
            max_impact_pct=Decimal("2.00"),
            pool_fee_bps=30,
        )
        self.assertEqual(sim.effective_side_depth_usd, "100000.00")
        # X_net = 997.00; impact = 997 / 100997 * 100 = 0.987158... -> 0.99%
        self.assertEqual(sim.estimated_price_impact_pct, "0.99")
        # Output = 100000 * 997 / 100997 = 987.1580... -> floored 987.15
        self.assertEqual(sim.estimated_output_usd, "987.15")
        # Max safe exit at 2%: (0.02 / (0.98 * 0.997)) * 100000 = 2046.957... -> floored 2046.95
        self.assertEqual(sim.max_safe_exit_usd, "2046.95")

    def test_thin_pool_exceeds_two_percent(self) -> None:
        sim = simulate_constant_product_exit(
            amount_usd=Decimal("1000.00"),
            pool_reserve_usd=Decimal("12000.00"),
            max_impact_pct=Decimal("2.00"),
            pool_fee_bps=30,
        )
        self.assertGreater(Decimal(sim.estimated_price_impact_pct), Decimal("14.00"))
        self.assertEqual(sim.max_safe_exit_usd, "122.81")

    def test_max_safe_exit_invariant_never_exceeds_cap(self) -> None:
        # Re-simulating using the reported max_safe_exit_usd must stay <= max_impact_pct
        first = simulate_constant_product_exit(
            amount_usd=Decimal("5000.00"),
            pool_reserve_usd=Decimal("35000.00"),
            max_impact_pct=Decimal("2.00"),
            pool_fee_bps=30,
        )
        recheck = simulate_constant_product_exit(
            amount_usd=Decimal(first.max_safe_exit_usd),
            pool_reserve_usd=Decimal("35000.00"),
            max_impact_pct=Decimal("2.00"),
            pool_fee_bps=30,
        )
        self.assertLessEqual(Decimal(recheck.estimated_price_impact_pct), Decimal("2.00"))

    def test_borderline_impact_above_two_percent_never_rounds_down_to_pass(self) -> None:
        # Choose reserve so raw impact is ~2.0004% (just above 2.00% cap)
        # X_net = 1000 * 0.997 = 997; for 2.0004%, R = 997 * (1 - 0.020004) / 0.020004 = 48843.00 -> reserve = 97686.00
        sim = simulate_constant_product_exit(
            amount_usd=Decimal("1000.00"),
            pool_reserve_usd=Decimal("97686.00"),
            max_impact_pct=Decimal("2.00"),
            pool_fee_bps=30,
        )
        # Conservative ROUND_UP displays 2.01% rather than misleadingly rounding down to 2.00%
        self.assertEqual(sim.estimated_price_impact_pct, "2.01")

    def test_rejects_invalid_inputs(self) -> None:
        with self.assertRaises(ValueError):
            simulate_constant_product_exit(Decimal("0"), Decimal("10000"), Decimal("2"), 30)
        with self.assertRaises(ValueError):
            simulate_constant_product_exit(Decimal("100"), Decimal("0"), Decimal("2"), 30)
        with self.assertRaises(ValueError):
            simulate_constant_product_exit(Decimal("100"), Decimal("10000"), Decimal("100"), 30)
        with self.assertRaises(ValueError):
            simulate_constant_product_exit(Decimal("NaN"), Decimal("10000"), Decimal("2"), 30)


if __name__ == "__main__":
    unittest.main()
