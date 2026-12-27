# Automation workflow — weekly meeting close-out

Trigger: after each weekly meeting (default Friday), when the register rows
for that meeting have been typed into the CSV files.

1. Export/update `members.csv`, `deposits.csv`, `loans.csv`,
   `repayments.csv`, `withdrawals.csv` from the register.
2. Run the strict audit and save the JSON:
   `python -m samity_guard audit --members members.csv --deposits deposits.csv --loans loans.csv --repayments repayments.csv --as-of <meeting-date> --format json --strict > audit-<meeting-date>.json`
3. If exit code is 2, read `duplicate_receipts`, `unknown_references` and
   `warnings` first — fix register typing errors before messaging members.
4. Send the committee group a short summary: kitty balance, members in
   arrears, loans overdue, any integrity warnings.
5. For each entry in `reminder_drafts`, a committee member reviews the
   EN/BN draft and sends it personally. Never bulk-send without review.
6. Monthly: run with `--format csv` and share the member sheet at the
   meeting so every member can verify their own line.
7. Yearly: before profit distribution, run the audit and use
   `profit_share` per member as the starting point for the committee's
   decision; record the agreed distribution as withdrawals.
