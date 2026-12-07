"""Hidden acceptance tests for the expense splitter spec. Run from the workspace root."""

import pytest
from expenses import ExpenseGroup


@pytest.mark.parametrize("members", [[], ["a", ""], ["a", "b", "a"]])
def test_invalid_members(members: list[str]) -> None:
    with pytest.raises(ValueError):
        ExpenseGroup(members)


def test_new_group_has_zero_balances() -> None:
    assert ExpenseGroup(["ann", "bob"]).balances() == {"ann": 0, "bob": 0}


def test_expense_split_among_all_members() -> None:
    group = ExpenseGroup(["ann", "bob", "cem"])
    group.add_expense("ann", 3000)
    assert group.balances() == {"ann": 2000, "bob": -1000, "cem": -1000}


def test_leftover_cents_go_to_first_participants() -> None:
    group = ExpenseGroup(["ann", "bob", "cem"])
    group.add_expense("ann", 1000)
    assert group.balances() == {"ann": 666, "bob": -333, "cem": -333}
    group = ExpenseGroup(["ann", "bob", "cem"])
    group.add_expense("ann", 1001, ["cem", "bob", "ann"])
    assert group.balances() == {"ann": 668, "bob": -334, "cem": -334}


def test_payer_need_not_participate() -> None:
    group = ExpenseGroup(["ann", "bob", "cem"])
    group.add_expense("ann", 500, ["bob", "cem"])
    assert group.balances() == {"ann": 500, "bob": -250, "cem": -250}


def test_balances_keep_member_order_and_sum_to_zero() -> None:
    group = ExpenseGroup(["zed", "amy", "kim"])
    group.add_expense("kim", 1234)
    group.add_expense("amy", 999, ["zed", "kim"])
    balances = group.balances()
    assert list(balances) == ["zed", "amy", "kim"]
    assert sum(balances.values()) == 0


@pytest.mark.parametrize(
    ("payer", "amount", "participants"),
    [
        ("dan", 100, None),
        ("ann", 100, ["dan"]),
        ("ann", 100, []),
        ("ann", 100, ["bob", "bob"]),
        ("ann", 0, None),
        ("ann", -5, None),
    ],
)
def test_invalid_expenses(payer: str, amount: int, participants: list[str] | None) -> None:
    group = ExpenseGroup(["ann", "bob"])
    with pytest.raises(ValueError):
        group.add_expense(payer, amount, participants)
    assert group.balances() == {"ann": 0, "bob": 0}


def test_settle_simple() -> None:
    group = ExpenseGroup(["ann", "bob", "cem"])
    group.add_expense("ann", 3000)
    assert group.settle() == [("bob", "ann", 1000), ("cem", "ann", 1000)]


def test_settle_follows_the_greedy_rule() -> None:
    group = ExpenseGroup(["ann", "bob", "cem", "dia"])
    group.add_expense("ann", 10000)
    group.add_expense("bob", 4000, ["cem", "dia"])
    assert group.balances() == {"ann": 7500, "bob": 1500, "cem": -4500, "dia": -4500}
    assert group.settle() == [("cem", "ann", 4500), ("dia", "ann", 3000), ("dia", "bob", 1500)]


def test_settle_does_not_change_balances_and_settles_everything() -> None:
    group = ExpenseGroup(["a", "b", "c", "d", "e"])
    for payer, amount in [("a", 997), ("b", 2500), ("c", 13), ("a", 4321)]:
        group.add_expense(payer, amount)
    before = group.balances()
    payments = group.settle()
    assert group.balances() == before
    remaining = dict(before)
    for debtor, creditor, cents in payments:
        assert cents > 0
        remaining[debtor] += cents
        remaining[creditor] -= cents
    assert set(remaining.values()) == {0}
    assert len(payments) <= 4


def test_settled_group_needs_no_payments() -> None:
    group = ExpenseGroup(["ann", "bob"])
    group.add_expense("ann", 100)
    group.add_expense("bob", 100)
    assert group.settle() == []
