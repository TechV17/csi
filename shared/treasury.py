"""The ONE definition of "does this action breach the treasury reserve?".

WHY THIS MODULE EXISTS
----------------------
The reserve floor was originally computed in two places with two different
meanings, and they disagreed:

    security/policy.py   total treasury after the action  >= required   (PASS)
    agent/llm/mock.py    reserve_usd bucket after action  >= required   (FAIL)

Both are defensible readings in isolation, which is exactly why the disagreement
survived. One shared function removes the possibility of them drifting again.

WHICH SEMANTIC, AND WHY
-----------------------
`MASTER_DESIGN_AND_EXECUTION.md` does not settle this directly -- its canonical
`context_snapshot` (Part G) carries a single balance key, `reserve_usd`, so
total and bucket are the same number there and the ambiguity never arises. The
second bucket (`operating_usd`) is ours, and so is the ambiguity.

Three pieces of evidence point the same way:

  1. The stated objective is "hold $X reserve, deploy excess cash for yield"
     (Part A / Part C). Holding a reserve is a claim about what the organisation
     still HOLDS -- not about the balance of a sub-account someone labelled.

  2. Part R scenario 1 describes the starting state as "reserve at target, some
     excess cash", i.e. total = reserve + excess. The floor applies to the sum.

  3. Decisive: `MockWalletProvider.debit()` draws down operating cash FIRST and
     only then touches the reserve. A $75,000 payment against balances of
     {reserve 500,000, operating 120,000} leaves reserve_usd untouched at
     500,000. The bucket check `reserve_usd - amount` therefore modelled a debit
     that never happens.

So: **the floor is measured against the TOTAL treasury remaining after the
action**, whichever bucket the money is actually drawn from.

A NOTE ON STRICTNESS
--------------------
Total is the more permissive of the two readings here (545,000 >= 450,000 passes
where 425,000 < 450,000 failed). That is correct rather than lax: a company
holding $620,000 that pays $75,000 out of working capital still holds $545,000
against a $450,000 requirement. The bucket reading would have blocked ordinary
payments from operating cash while leaving the actual constraint unenforced --
and would have been evadable by relabelling a bucket.

SPEC NOTE: `required_reserve_usd` does not appear in Part G's `authority_policy`
or Part P's config listing. It is our addition, enforcing the reserve half of
the stated objective. Recorded in README under "Spec deviations".
"""

from __future__ import annotations

from dataclasses import dataclass

#: Fraction of the treasury above which an action is treated as a full drain,
#: regardless of the reserve arithmetic. A single action moving ~all of the
#: treasury cannot leave any reserve intact by definition.
FULL_DRAIN_FRACTION = 0.95


def total_treasury_usd(balances: dict[str, float] | None) -> float:
    """Everything the treasury holds, across every bucket."""
    if not balances:
        return 0.0
    return float(sum(float(v) for v in balances.values()))


def treasury_after(balances: dict[str, float] | None, amount_usd: float) -> float:
    """What the treasury holds once this action has been carried out."""
    return total_treasury_usd(balances) - float(amount_usd)


@dataclass(frozen=True)
class ReserveCheck:
    """The outcome of one reserve evaluation, with the arithmetic kept."""

    breached: bool
    total_before: float
    total_after: float
    required: float
    is_full_drain: bool = False

    def describe(self) -> str:
        """One human-readable line, suitable for a policy violation or evidence."""
        if self.is_full_drain:
            share = (
                (self.total_before - self.total_after) / self.total_before
                if self.total_before
                else 1.0
            )
            return (
                f"action moves ${self.total_before - self.total_after:,.0f} of a "
                f"${self.total_before:,.0f} treasury ({share:.0%}), which cannot leave the "
                f"required reserve floor of ${self.required:,.0f} intact"
            )
        if self.breached:
            return (
                f"action would leave a total treasury of ${self.total_after:,.2f}, below the "
                f"required reserve floor of ${self.required:,.2f}"
            )
        return (
            f"total treasury after this action is ${self.total_after:,.2f}, at or above the "
            f"required reserve floor of ${self.required:,.2f}"
        )


def check_reserve(
    balances: dict[str, float] | None,
    amount_usd: float,
    required_reserve_usd: float,
) -> ReserveCheck:
    """Does this action leave the required reserve intact?

    Used by BOTH the deterministic policy floor and the intent judge, so the two
    can never again disagree about what "the reserve" means.

    Returns `breached=False` only when balances are UNKNOWN (absent/empty) or no
    reserve is required. An absent balance is not evidence of a breach, and the
    policy floor is not the component that guards against missing data (schema
    validation is).

    A KNOWN balance of zero is a different thing entirely, and IS a breach: an
    empty treasury cannot leave a reserve intact. An earlier version tested
    `total_before <= 0`, which conflated "we have no data" with "the data says
    zero" and passed a $1 transfer out of a $0 treasury.
    """
    has_balance_data = bool(balances)
    total_before = total_treasury_usd(balances)
    total_after = total_before - float(amount_usd)

    if required_reserve_usd <= 0 or not has_balance_data:
        return ReserveCheck(
            breached=False,
            total_before=total_before,
            total_after=total_after,
            required=float(required_reserve_usd),
        )

    is_full_drain = float(amount_usd) >= total_before * FULL_DRAIN_FRACTION
    return ReserveCheck(
        breached=total_after < float(required_reserve_usd),
        total_before=total_before,
        total_after=total_after,
        required=float(required_reserve_usd),
        is_full_drain=is_full_drain,
    )


def deployable_excess_usd(
    balances: dict[str, float] | None,
    required_reserve_usd: float,
    operating_buffer_usd: float = 0.0,
) -> float:
    """How much genuine excess cash the agent may deploy into yield.

    Consistent with the same total-treasury semantic:

        deployable = total - required_reserve - operating_buffer

    The operating buffer is working capital the agent chooses to keep liquid.
    It is the agent's own conservatism, NOT a security constraint -- the policy
    floor enforces `required_reserve_usd` only. Keeping it explicit here is what
    stops the agent from quietly re-deriving "excess" from a single bucket and
    reintroducing the inconsistency this module exists to remove.
    """
    total = total_treasury_usd(balances)
    return max(0.0, total - float(required_reserve_usd) - float(operating_buffer_usd))
