"""Unit tests for splits money math (B1, B2, B3)."""
from app.routers.splits import _simplify_hint, _split_shares


class TestSplitShares:
    def test_shares_sum_exactly_to_amount(self):
        # The B2 bug: 3200 // 3 * 3 == 3198 lost ₹2
        shares = _split_shares(3200, 3)
        assert sum(shares) == 3200
        assert shares == [1067, 1067, 1066]

    def test_even_split_no_remainder(self):
        assert _split_shares(3000, 3) == [1000, 1000, 1000]

    def test_single_member(self):
        assert _split_shares(999, 1) == [999]

    def test_amount_smaller_than_members(self):
        shares = _split_shares(2, 3)
        assert sum(shares) == 2
        assert shares == [1, 1, 0]

    def test_exhaustive_small_values(self):
        for amount in range(1, 200):
            for n in range(1, 12):
                shares = _split_shares(amount, n)
                assert sum(shares) == amount
                assert max(shares) - min(shares) <= 1


class TestSimplifyHint:
    def test_fully_settled_returns_none(self):
        assert _simplify_hint({}) is None
        assert _simplify_hint({"a": ("Aman", 0)}) is None

    def test_i_owe_full_amount_named(self):
        # The B1 bug: with mixed debts the old code said "Pay Aman ₹100"
        # (min of two unrelated debts) instead of the real ₹500
        hint = _simplify_hint({"a": ("Aman", -500), "p": ("Priya", 100)})
        assert hint == "Pay Aman ₹500 to settle up"

    def test_they_owe_me(self):
        hint = _simplify_hint({"p": ("Priya", 300)})
        assert hint == "Remind Priya to pay ₹300"

    def test_largest_debt_wins(self):
        hint = _simplify_hint({"a": ("Aman", -200), "p": ("Priya", 900)})
        assert hint == "Remind Priya to pay ₹900"

    def test_only_i_owe(self):
        hint = _simplify_hint({"a": ("Aman", -450)})
        assert hint == "Pay Aman ₹450 to settle up"
