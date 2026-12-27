# SPDX-License-Identifier: MIT
# Author: Abu Samet Ibna Haque
"""Command line interface for samity-guard."""

from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from decimal import Decimal
from pathlib import Path
from typing import List, Optional

from . import __version__
from .core import (
    AuditResult,
    Policy,
    audit,
    load_deposits,
    load_loans,
    load_members,
    load_repayments,
    load_withdrawals,
    mask_phone,
    parse_date,
    parse_money,
    reminder_drafts,
)

WEEKDAYS = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
    "friday": 4, "saturday": 5, "sunday": 6,
}


def _read(path: Optional[str]) -> str:
    if not path:
        return ""
    return Path(path).read_text(encoding="utf-8-sig")


def render_text(result: AuditResult, lang: str = "en") -> str:
    lines: List[str] = []
    if lang == "bn":
        lines.append(f"সমিতি হিসাব অডিট — {result.as_of} পর্যন্ত")
        lines.append(
            f"কিটি ব্যালেন্স: ৳{result.kitty_balance} | মোট জমা: ৳{result.total_deposits} "
            f"| ঋণ বিতরণ: ৳{result.total_disbursed} | ফেরত: ৳{result.total_repaid}"
        )
    else:
        lines.append(f"Samity ledger audit — as of {result.as_of}")
        lines.append(
            f"Kitty: Tk {result.kitty_balance} | deposits Tk {result.total_deposits} "
            f"| disbursed Tk {result.total_disbursed} | repaid Tk {result.total_repaid} "
            f"| service charge collected Tk {result.service_charge_collected}"
        )
    lines.append("")
    lines.append("Members:" if lang == "en" else "সদস্য:")
    for r in result.members:
        lines.append(
            f"- {r.member.member_id} {r.member.name} "
            f"({mask_phone(r.member.phone)}) [{r.verdict}] "
            f"savings Tk {r.savings_balance}, arrears Tk {r.arrears} "
            f"({r.missed_weeks} wk), outstanding Tk {r.outstanding_loans}, "
            f"net Tk {r.net_position}, profit share Tk {r.profit_share}"
            + (f", fine Tk {r.fine_due}" if r.fine_due else "")
            + (f" | {'; '.join(r.flags)}" if r.flags else "")
        )
    if result.loans:
        lines.append("")
        lines.append("Loans:" if lang == "en" else "ঋণ:")
        for r in result.loans:
            lines.append(
                f"- {r.loan.loan_id} -> {r.loan.member_id} [{r.verdict}] "
                f"principal Tk {r.loan.principal}, repayable Tk {r.loan.total_repayable}, "
                f"paid Tk {r.paid}, outstanding Tk {r.outstanding}, "
                f"overdue Tk {r.overdue_amount} ({r.overdue_weeks} wk)"
                + (f" | {'; '.join(r.flags)}" if r.flags else "")
            )
    problems = []
    if result.duplicate_receipts:
        problems.append(f"duplicate receipt numbers: {', '.join(result.duplicate_receipts)}")
    if result.duplicate_deposits:
        problems.append(f"duplicate deposit rows: {'; '.join(result.duplicate_deposits)}")
    problems.extend(result.unknown_references)
    problems.extend(result.warnings)
    if problems:
        lines.append("")
        lines.append("Integrity warnings:" if lang == "en" else "সতর্কতা:")
        lines.extend(f"- {p}" for p in problems)
    drafts = reminder_drafts(result)
    if drafts:
        lines.append("")
        lines.append("Reminder drafts (review before sending):")
        for d in drafts:
            lines.append(f"- [{d['member_id']}] {d['en']}")
            lines.append(f"  {d['bn']}")
    return "\n".join(lines) + "\n"


def render_json(result: AuditResult) -> str:
    def money(value: Decimal) -> str:
        return str(value)

    payload = {
        "as_of": str(result.as_of),
        "kitty_balance": money(result.kitty_balance),
        "total_deposits": money(result.total_deposits),
        "total_withdrawals": money(result.total_withdrawals),
        "total_disbursed": money(result.total_disbursed),
        "total_repaid": money(result.total_repaid),
        "service_charge_collected": money(result.service_charge_collected),
        "has_problems": result.has_problems,
        "members": [
            {
                "member_id": r.member.member_id,
                "name": r.member.name,
                "phone_masked": mask_phone(r.member.phone),
                "verdict": r.verdict,
                "expected_deposits": money(r.expected_deposits),
                "paid_deposits": money(r.paid_deposits),
                "arrears": money(r.arrears),
                "missed_weeks": r.missed_weeks,
                "fine_due": money(r.fine_due),
                "savings_balance": money(r.savings_balance),
                "outstanding_loans": money(r.outstanding_loans),
                "net_position": money(r.net_position),
                "profit_share": money(r.profit_share),
                "flags": r.flags,
            }
            for r in result.members
        ],
        "loans": [
            {
                "loan_id": r.loan.loan_id,
                "member_id": r.loan.member_id,
                "verdict": r.verdict,
                "principal": money(r.loan.principal),
                "total_repayable": money(r.loan.total_repayable),
                "paid": money(r.paid),
                "outstanding": money(r.outstanding),
                "overdue_amount": money(r.overdue_amount),
                "overdue_weeks": r.overdue_weeks,
                "loan_multiple": str(r.loan_multiple) if r.loan_multiple else None,
                "flags": r.flags,
            }
            for r in result.loans
        ],
        "duplicate_receipts": result.duplicate_receipts,
        "duplicate_deposits": result.duplicate_deposits,
        "unknown_references": result.unknown_references,
        "warnings": result.warnings,
        "reminder_drafts": reminder_drafts(result),
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def render_csv(result: AuditResult) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        ["member_id", "name", "phone_masked", "verdict", "savings_balance",
         "arrears", "missed_weeks", "fine_due", "outstanding_loans",
         "net_position", "profit_share"]
    )
    for r in result.members:
        writer.writerow(
            [r.member.member_id, r.member.name, mask_phone(r.member.phone),
             r.verdict, r.savings_balance, r.arrears, r.missed_weeks,
             r.fine_due, r.outstanding_loans, r.net_position, r.profit_share]
        )
    return buffer.getvalue()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="samity-guard",
        description="Offline audit for Bangladesh samity (somiti) savings circles: "
        "deposit arrears, duplicate receipts, loan overdue, kitty balance, profit share.",
    )
    parser.add_argument("--version", action="version", version=f"samity-guard {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("audit", help="audit CSV exports of the register")
    run.add_argument("--members", required=True, help="members.csv")
    run.add_argument("--deposits", required=True, help="deposits.csv")
    run.add_argument("--loans", help="loans.csv (optional)")
    run.add_argument("--repayments", help="repayments.csv (optional)")
    run.add_argument("--withdrawals", help="withdrawals.csv (optional)")
    run.add_argument("--as-of", help="audit date YYYY-MM-DD (default: today)")
    run.add_argument("--meeting-day", default="friday", choices=sorted(WEEKDAYS),
                     help="weekly meeting day (default: friday)")
    run.add_argument("--grace-weeks", type=int, default=1)
    run.add_argument("--chronic-weeks", type=int, default=4)
    run.add_argument("--late-fine", default="0", help="fine per missed week beyond grace, taka")
    run.add_argument("--max-loan-multiple", default="3",
                     help="max loan as multiple of savings at disbursement")
    run.add_argument("--format", choices=["text", "json", "csv"], default="text")
    run.add_argument("--lang", choices=["en", "bn"], default="en")
    run.add_argument("--strict", action="store_true",
                     help="exit 2 when arrears/overdue/integrity problems exist")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        policy = Policy(
            meeting_weekday=WEEKDAYS[args.meeting_day],
            grace_weeks=args.grace_weeks,
            chronic_missed_weeks=args.chronic_weeks,
            late_fine_per_week=parse_money(args.late_fine),
            max_loan_multiple=parse_money(args.max_loan_multiple),
        )
        result = audit(
            members=load_members(_read(args.members)),
            deposits=load_deposits(_read(args.deposits)),
            loans=load_loans(_read(args.loans)) if args.loans else [],
            repayments=load_repayments(_read(args.repayments)) if args.repayments else [],
            withdrawals=load_withdrawals(_read(args.withdrawals)) if args.withdrawals else [],
            as_of=parse_date(args.as_of),
            policy=policy,
        )
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if args.format == "json":
        sys.stdout.write(render_json(result))
    elif args.format == "csv":
        sys.stdout.write(render_csv(result))
    else:
        sys.stdout.write(render_text(result, lang=args.lang))
    if args.strict and result.has_problems:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
