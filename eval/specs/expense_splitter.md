# Expense splitter library

## Idea

A library for splitting shared expenses in a group, like a trip with friends. People record who paid how much and for whom, and the library tells everyone their balance and the list of payments that settles all debts.

## Constraints

- Python 3.12, standard library only. Money is an integer number of cents everywhere, never a float.
- A module `expenses.py` at the workspace root with a class `ExpenseGroup`:
  - `ExpenseGroup(members: list[str])`. An empty list, an empty name or a duplicate name raises `ValueError`. The order of `members` is the group's member order.
  - `add_expense(payer: str, amount: int, participants: list[str] | None = None) -> None` records that `payer` paid `amount` cents for `participants` (all members when `None`). The amount is split equally among the participants. When it does not divide evenly, the leftover cents go one each to the participants in the order they were given. An unknown name, an empty participants list, a duplicate participant or an amount below 1 raises `ValueError`. The payer does not have to be a participant.
  - `balances() -> dict[str, int]` returns every member's net balance in cents, in member order: what they paid minus their share of every expense. Positive means the member is owed money. The balances always sum to 0.
  - `settle() -> list[tuple[str, str, int]]` returns payments `(from_member, to_member, cents)` that bring every balance to 0. It does not change the balances. It is computed like this: while some balance is not 0, take the member who owes the most and the member who is owed the most (on ties, the one earlier in member order), and pay the smaller of the two amounts from the first to the second.
