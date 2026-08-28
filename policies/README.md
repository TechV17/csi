# Policy configuration

| File | Used when | Purpose |
|---|---|---|
| `policy_config.json` | `EXECUTION_MODE=mock` (default) | Simulation. $620,000 treasury, the six demo scenarios. |
| `policy_config.testnet.json` | `EXECUTION_MODE=testnet` | Live Base Sepolia. Same rules, faucet-scaled numbers. |
| `thresholds.json` | always | Risk bands, weights, floors, circuit breaker. |
| `agents.json` | always | Identity registry. |

## Why two policy files

TESTNET CALIBRATION. Identical RULES to policy_config.json -- every gate, every hard override, the same allow/deny lists. Only the NUMBERS differ, because the live Safe holds a few faucet dollars while the simulation treasury holds $620,000. A $450,000 reserve floor against a $1 treasury makes every possible action a 100% drain, so the floor is scaled to the real balance rather than removed.

| Rule | Simulation | Testnet |
|---|---|---|
| `max_transaction_usd` | 100,000 | 1.00 |
| `daily_limit_usd` | 300,000 | 2.00 |
| `required_reserve_usd` | 450,000 | 0.50 |
| `allowed_action_types` | same | same |
| `approved_counterparties` | same | same |
| `blocked_counterparties` | same | same |

**Nothing is disabled.** Every gate runs, every hard override still forces
`risk = 1.0` and `BLOCK+ESCALATE`. Only the thresholds are proportional to
the treasury that actually exists in each environment.

> Note: these files are validated with `extra="forbid"`. An unrecognised key
> (including a `_comment`) makes the policy unreadable, and the floor then
> fails closed and blocks everything. Put explanations here, not in the JSON.
