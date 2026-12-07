"""Reference solution for the expense splitter spec."""


class ExpenseGroup:
    def __init__(self, members: list[str]) -> None:
        if not members or any(not name for name in members) or len(set(members)) != len(members):
            raise ValueError("members must be a non-empty list of unique, non-empty names")
        self.members = list(members)
        self._balances = dict.fromkeys(members, 0)

    def add_expense(self, payer: str, amount: int, participants: list[str] | None = None) -> None:
        sharers = list(self.members) if participants is None else list(participants)
        if payer not in self._balances or any(name not in self._balances for name in sharers):
            raise ValueError("unknown member")
        if not sharers or len(set(sharers)) != len(sharers):
            raise ValueError("participants must be a non-empty list of unique members")
        if amount < 1:
            raise ValueError("amount must be at least 1 cent")
        share, leftover = divmod(amount, len(sharers))
        self._balances[payer] += amount
        for index, name in enumerate(sharers):
            self._balances[name] -= share + (1 if index < leftover else 0)

    def balances(self) -> dict[str, int]:
        return dict(self._balances)

    def settle(self) -> list[tuple[str, str, int]]:
        remaining = dict(self._balances)
        order = {name: index for index, name in enumerate(self.members)}
        payments: list[tuple[str, str, int]] = []
        while any(remaining.values()):
            debtor = min(self.members, key=lambda name: (remaining[name], order[name]))
            creditor = min(self.members, key=lambda name: (-remaining[name], order[name]))
            cents = min(-remaining[debtor], remaining[creditor])
            payments.append((debtor, creditor, cents))
            remaining[debtor] += cents
            remaining[creditor] -= cents
        return payments
