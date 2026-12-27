<p align="center"><img src="assets/banner.svg" alt="samity-guard banner" width="100%"></p>

<h1 align="center">samity-guard</h1>

<p align="center"><strong>Audit the samity register before trust breaks — deposit arrears, duplicate receipts, overdue loans, kitty balance and profit share, offline from CSV.</strong></p>

<p align="center">
  <img src="https://img.shields.io/badge/license-MIT-blue" alt="License: MIT">
  <img src="https://img.shields.io/github/actions/workflow/status/abusamet/samity-guard/ci.yml?branch=main&label=CI" alt="CI">
  <img src="https://img.shields.io/badge/version-0.1.0-informational" alt="Version 0.1.0">
  <img src="https://img.shields.io/badge/python-3.9%2B-yellow" alt="Python 3.9+">
  <img src="https://img.shields.io/badge/PRs-welcome-brightgreen" alt="PRs Welcome">
</p>

## Why This Exists

Thousands of samity (somiti) savings circles in Bangladesh run on a paper
register and trust: weekly deposits at the Friday meeting, small loans from
the kitty, service charges shared back as profit. The bookkeeping is where
it breaks — a missed week nobody noticed, a receipt number written twice,
a loan quietly five weeks overdue, a kitty that went negative because
loans outgrew deposits. Commercial somity software exists, but it is a
full system a small circle must adopt wholesale. `samity-guard` is the
opposite: keep your register, type it into CSV, and audit it offline in
seconds. No account, no server, no data leaves your computer.

## Key Features

- **Meeting-week arrears** — expected deposits counted by actual meeting
  days (Friday by default) from each member's join date; verdicts
  `CURRENT`, `WITHIN_GRACE`, `ARREARS`, `CHRONIC_ARREARS`, `PAID_AHEAD`,
  `LEFT_WITH_BALANCE`, `LEFT_SETTLED`, with optional late fines.
- **Receipt integrity** — duplicate receipt numbers across deposits and
  repayments, duplicate deposit rows, deposits after leaving, and rows
  referencing unknown members or loans.
- **Loan audit** — repayable amount with service charge, expected-vs-paid
  by meeting week, `ON_TRACK` / `OVERDUE` / `DEFAULT_RISK` / `SETTLED` /
  `OVERPAID`, loan-to-savings multiple at disbursement against your policy
  cap, and guarantor checks (missing, self, or not a member).
- **Kitty and profit pool** — fund balance from deposits, repayments,
  withdrawals and disbursements (negative kitty is flagged loudly);
  collected service charge shared back by savings weight and shares.
- **Member net position** — savings minus outstanding loans, ready for
  exit settlement and year-end profit distribution discussions.
- **Reports** — text in English or বাংলা, JSON for AI agents and scripts,
  CSV member sheet for the meeting, and polite EN/BN reminder drafts for
  members in arrears (drafts only — a committee member sends them).
- **Bangla-friendly input** — amounts accept Bangla digits (`৫০০`), commas
  and `Tk`; phone numbers are masked in every output.
- **Automation-ready** — `--strict` exits `2` when problems exist, so a
  weekly close-out script or agent can gate on it.

## Architecture

<p align="center"><img src="assets/architecture.svg" alt="samity-guard architecture" width="100%"></p>

Register CSVs → deterministic audit engine (meeting-week maths, receipt
integrity, loan schedule, kitty/profit pool) → text/JSON/CSV reports and
reminder drafts. Standard library only; the same input always produces
the same report.

## Quick Start

Requires Python 3.9+. No dependencies, nothing to install from a package
index — run it from a clone:

```bash
git clone https://github.com/abusamet/samity-guard.git
cd samity-guard
python -m samity_guard audit \
  --members examples/members.csv \
  --deposits examples/deposits.csv \
  --loans examples/loans.csv \
  --repayments examples/repayments.csv \
  --as-of 2026-12-25
```

Verified output on the bundled fictional example (it deliberately contains
arrears, a duplicate receipt and an over-large loan):

```text
Samity ledger audit — as of 2026-12-25
Kitty: Tk -8000.00 | deposits Tk 16000.00 | disbursed Tk 30000.00 | repaid Tk 6000.00 | service charge collected Tk 545.45

Members:
- M01 Rahima Begum (017****001) [CURRENT] savings Tk 4000.00, arrears Tk 0 (0 wk), outstanding Tk 6000.00, net Tk -2000.00, profit share Tk 90.91
- M02 Karim Uddin (018****002) [CHRONIC_ARREARS] savings Tk 2000.00, arrears Tk 2000.00 (4 wk), outstanding Tk 21000.00, net Tk -19000.00, profit share Tk 45.45
- M03 Nusrat Jahan (019****003) [CURRENT] savings Tk 8000.00, arrears Tk 0 (0 wk), outstanding Tk 0, net Tk 8000.00, profit share Tk 363.63
- M04 Delwar Hossain (016****004) [CHRONIC_ARREARS] savings Tk 2000.00, arrears Tk 2000.00 (4 wk), outstanding Tk 0, net Tk 2000.00, profit share Tk 45.45

Loans:
- L01 -> M01 [ON_TRACK] principal Tk 10000.00, repayable Tk 11000.00, paid Tk 5000.00, outstanding Tk 6000.00, overdue Tk 0 (0 wk) | loan is 6.67x savings at disbursement (policy max 3.00x)
- L02 -> M02 [DEFAULT_RISK] principal Tk 20000.00, repayable Tk 22000.00, paid Tk 1000.00, outstanding Tk 21000.00, overdue Tk 5000.00 (5 wk) | loan is 20.00x savings at disbursement (policy max 3.00x)

Integrity warnings:
- duplicate receipt numbers: R-008
- duplicate deposit rows: M04|2026-11-13|500.00
- kitty balance is negative: loans exceed the fund
```

### Your own register

| File | Required columns |
| --- | --- |
| `members.csv` | `member_id,name,phone,joined_on,weekly_deposit,shares,status` |
| `deposits.csv` | `member_id,date,amount,method,receipt_no` |
| `loans.csv` | `loan_id,member_id,principal,disbursed_on,service_charge_pct,term_weeks,guarantor_id` |
| `repayments.csv` | `loan_id,date,amount,receipt_no` |
| `withdrawals.csv` | `member_id,date,amount,reason` |

Useful flags: `--meeting-day saturday`, `--grace-weeks 2`,
`--late-fine 50`, `--max-loan-multiple 2`, `--lang bn`,
`--format json|csv`, `--strict`.

### As a library

```python
from datetime import date
from samity_guard import audit, load_members, load_deposits

result = audit(
    load_members(open("members.csv").read()),
    load_deposits(open("deposits.csv").read()),
    as_of=date(2026, 12, 25),
)
print(result.kitty_balance, result.has_problems)
```

## Agentic Prompts & Automation

- [`prompts/system_agent.md`](prompts/system_agent.md) — a treasurer-agent
  system prompt: never invent figures, always run the audit first, drafts
  stay drafts, loan approval stays with the committee.
- [`prompts/automation_workflow.md`](prompts/automation_workflow.md) — the
  weekly meeting close-out: export CSVs, strict audit, fix integrity
  warnings before messaging anyone, monthly member sheet, yearly profit
  distribution starting point.

## Honest Limitations

- This audits what you typed; it cannot verify the paper register, cash in
  hand, or bKash/Nagad statements. A clean audit of wrong CSVs is still
  wrong.
- Profit share uses a disclosed simple rule (collected service charge
  pro-rata to savings × shares), not time-weighted balances. Your
  committee's own rule wins.
- Expected deposits assume a fixed weekly amount from the join date;
  mid-cycle amount changes need a new member row or manual adjustment.
- It is not accounting software and not a substitute for cooperative
  registration, audit, or legal advice.

## Roadmap

- Time-weighted profit-share option
- Rotation (lottery) samity payout order audit
- bKash/Nagad statement cross-check for deposit rows
- Printable Bangla member passbook sheet

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Every verdict change needs a test,
and sample data must stay obviously fictional.

## License

MIT — see [LICENSE](LICENSE). Copyright (c) 2026 Abu Samet Ibna Haque.
