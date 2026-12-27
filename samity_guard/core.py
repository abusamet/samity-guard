# SPDX-License-Identifier: MIT
# Author: Abu Samet Ibna Haque
"""Offline audit engine for Bangladesh samity (somiti) savings circles.

A samity runs on trust and a paper register: weekly deposits at the Friday
meeting, small loans from the kitty, service charges shared back as profit.
This module reads the register exported to CSV and answers the questions
that break trust when nobody can answer them quickly:

* who is in arrears, by how many meeting-weeks, and since when?
* are there duplicate receipt numbers or duplicate deposit rows?
* which loans are overdue, overpaid, or larger than the borrower's savings
  multiple allows, and is the kitty itself negative?
* what is each member's net position and estimated profit share?

Everything is deterministic, offline and standard-library only. Amounts may
use Bangla digits. Phone numbers are masked in every report.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Dict, Iterable, List, Optional, Sequence

BANGLA_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
CENT = Decimal("0.01")


def parse_money(raw: object) -> Decimal:
    """Parse a taka amount accepting Bangla digits, commas and 'Tk'."""
    if raw is None:
        return Decimal("0")
    text = str(raw).translate(BANGLA_DIGITS).strip()
    for token in ("Tk", "tk", "TK", "৳", ",", " "):
        text = text.replace(token, "")
    if text in ("", "-", "—"):
        return Decimal("0")
    try:
        return Decimal(text).quantize(CENT, rounding=ROUND_HALF_UP)
    except InvalidOperation as exc:
        raise ValueError(f"not a valid amount: {raw!r}") from exc


def parse_date(raw: object) -> Optional[date]:
    if raw is None:
        return None
    text = str(raw).translate(BANGLA_DIGITS).strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            from datetime import datetime

            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"not a valid date: {raw!r} (use YYYY-MM-DD)")


def mask_phone(raw: object) -> str:
    digits = "".join(ch for ch in str(raw or "") if ch.isdigit())
    if len(digits) < 7:
        return "***" if digits else ""
    return f"{digits[:3]}****{digits[-3:]}"


def meeting_days(start: date, end: date, weekday: int) -> List[date]:
    """All meeting days in [start, end] falling on ``weekday`` (Mon=0)."""
    if end < start:
        return []
    first = start + timedelta(days=(weekday - start.weekday()) % 7)
    days = []
    current = first
    while current <= end:
        days.append(current)
        current += timedelta(days=7)
    return days


@dataclass
class Member:
    member_id: str
    name: str
    phone: str = ""
    joined_on: Optional[date] = None
    weekly_deposit: Decimal = Decimal("0")
    shares: Decimal = Decimal("1")
    status: str = "active"  # active | left
    left_on: Optional[date] = None


@dataclass
class Deposit:
    member_id: str
    on: Optional[date]
    amount: Decimal
    method: str = ""
    receipt_no: str = ""


@dataclass
class Loan:
    loan_id: str
    member_id: str
    principal: Decimal
    disbursed_on: Optional[date] = None
    service_charge_pct: Decimal = Decimal("0")
    term_weeks: int = 0
    weekly_installment: Decimal = Decimal("0")
    guarantor_id: str = ""

    @property
    def total_repayable(self) -> Decimal:
        charge = (self.principal * self.service_charge_pct / Decimal("100")).quantize(
            CENT, rounding=ROUND_HALF_UP
        )
        return self.principal + charge

    @property
    def installment(self) -> Decimal:
        if self.weekly_installment > 0:
            return self.weekly_installment
        if self.term_weeks > 0:
            return (self.total_repayable / self.term_weeks).quantize(
                CENT, rounding=ROUND_HALF_UP
            )
        return self.total_repayable


@dataclass
class Repayment:
    loan_id: str
    on: Optional[date]
    amount: Decimal
    receipt_no: str = ""


@dataclass
class Withdrawal:
    member_id: str
    on: Optional[date]
    amount: Decimal
    reason: str = ""


@dataclass
class Policy:
    meeting_weekday: int = 4  # Friday
    grace_weeks: int = 1
    chronic_missed_weeks: int = 4
    late_fine_per_week: Decimal = Decimal("0")
    max_loan_multiple: Decimal = Decimal("3")
    default_overdue_weeks: int = 4


@dataclass
class MemberReport:
    member: Member
    expected_deposits: Decimal
    paid_deposits: Decimal
    arrears: Decimal
    missed_weeks: int
    advance_weeks: Decimal
    fine_due: Decimal
    withdrawn: Decimal
    savings_balance: Decimal
    outstanding_loans: Decimal
    net_position: Decimal
    profit_share: Decimal
    verdict: str
    flags: List[str] = field(default_factory=list)


@dataclass
class LoanReport:
    loan: Loan
    paid: Decimal
    outstanding: Decimal
    expected_paid: Decimal
    overdue_amount: Decimal
    overdue_weeks: int
    savings_at_disbursement: Decimal
    loan_multiple: Optional[Decimal]
    verdict: str
    flags: List[str] = field(default_factory=list)


@dataclass
class AuditResult:
    as_of: date
    members: List[MemberReport]
    loans: List[LoanReport]
    kitty_balance: Decimal
    total_deposits: Decimal
    total_withdrawals: Decimal
    total_disbursed: Decimal
    total_repaid: Decimal
    service_charge_collected: Decimal
    duplicate_receipts: List[str]
    duplicate_deposits: List[str]
    unknown_references: List[str]
    warnings: List[str]

    @property
    def has_problems(self) -> bool:
        if self.kitty_balance < 0 or self.duplicate_receipts or self.duplicate_deposits:
            return True
        if self.unknown_references:
            return True
        if any(m.verdict in ("ARREARS", "CHRONIC_ARREARS") for m in self.members):
            return True
        return any(
            loan.verdict in ("OVERDUE", "DEFAULT_RISK", "OVERPAID") for loan in self.loans
        )


def _rows(text: str) -> List[Dict[str, str]]:
    reader = csv.DictReader(io.StringIO(text.strip("\ufeff")))
    out = []
    for row in reader:
        clean = {
            (k or "").strip().lower(): (v or "").strip()
            for k, v in row.items()
            if k is not None
        }
        if any(clean.values()):
            out.append(clean)
    return out


def load_members(text: str) -> List[Member]:
    members = []
    for row in _rows(text):
        member_id = row.get("member_id") or row.get("id") or ""
        if not member_id:
            raise ValueError("members.csv: every row needs member_id")
        members.append(
            Member(
                member_id=member_id,
                name=row.get("name", member_id),
                phone=row.get("phone", ""),
                joined_on=parse_date(row.get("joined_on") or row.get("join_date")),
                weekly_deposit=parse_money(row.get("weekly_deposit") or row.get("deposit")),
                shares=parse_money(row.get("shares") or "1") or Decimal("1"),
                status=(row.get("status") or "active").lower(),
                left_on=parse_date(row.get("left_on")),
            )
        )
    return members


def load_deposits(text: str) -> List[Deposit]:
    return [
        Deposit(
            member_id=row.get("member_id") or row.get("id") or "",
            on=parse_date(row.get("date")),
            amount=parse_money(row.get("amount")),
            method=row.get("method", ""),
            receipt_no=row.get("receipt_no") or row.get("receipt") or "",
        )
        for row in _rows(text)
    ]


def load_loans(text: str) -> List[Loan]:
    loans = []
    for row in _rows(text):
        loans.append(
            Loan(
                loan_id=row.get("loan_id") or row.get("id") or "",
                member_id=row.get("member_id") or "",
                principal=parse_money(row.get("principal") or row.get("amount")),
                disbursed_on=parse_date(row.get("disbursed_on") or row.get("date")),
                service_charge_pct=parse_money(
                    row.get("service_charge_pct") or row.get("charge_pct")
                ),
                term_weeks=int(parse_money(row.get("term_weeks") or "0")),
                weekly_installment=parse_money(row.get("weekly_installment")),
                guarantor_id=row.get("guarantor_id") or row.get("guarantor") or "",
            )
        )
    return loans


def load_repayments(text: str) -> List[Repayment]:
    return [
        Repayment(
            loan_id=row.get("loan_id") or "",
            on=parse_date(row.get("date")),
            amount=parse_money(row.get("amount")),
            receipt_no=row.get("receipt_no") or row.get("receipt") or "",
        )
        for row in _rows(text)
    ]


def load_withdrawals(text: str) -> List[Withdrawal]:
    return [
        Withdrawal(
            member_id=row.get("member_id") or "",
            on=parse_date(row.get("date")),
            amount=parse_money(row.get("amount")),
            reason=row.get("reason", ""),
        )
        for row in _rows(text)
    ]


def audit(
    members: Sequence[Member],
    deposits: Sequence[Deposit],
    loans: Sequence[Loan] = (),
    repayments: Sequence[Repayment] = (),
    withdrawals: Sequence[Withdrawal] = (),
    as_of: Optional[date] = None,
    policy: Optional[Policy] = None,
) -> AuditResult:
    policy = policy or Policy()
    as_of = as_of or date.today()
    by_id = {m.member_id: m for m in members}
    loan_by_id = {loan.loan_id: loan for loan in loans}
    warnings: List[str] = []
    unknown: List[str] = []

    # --- receipt and duplicate integrity ---------------------------------
    receipt_seen: Dict[str, int] = {}
    for item in list(deposits) + list(repayments):  # type: ignore[arg-type]
        if item.receipt_no:
            receipt_seen[item.receipt_no] = receipt_seen.get(item.receipt_no, 0) + 1
    duplicate_receipts = sorted(r for r, n in receipt_seen.items() if n > 1)

    deposit_key_seen: Dict[str, int] = {}
    for dep in deposits:
        key = f"{dep.member_id}|{dep.on}|{dep.amount}"
        deposit_key_seen[key] = deposit_key_seen.get(key, 0) + 1
        if dep.member_id not in by_id:
            unknown.append(f"deposit for unknown member {dep.member_id!r}")
        elif by_id[dep.member_id].left_on and dep.on and dep.on > by_id[dep.member_id].left_on:  # type: ignore[operator]
            warnings.append(
                f"deposit after leaving: member {dep.member_id} on {dep.on}"
            )
    duplicate_deposits = sorted(k for k, n in deposit_key_seen.items() if n > 1)
    for loan in loans:
        if loan.member_id not in by_id:
            unknown.append(f"loan {loan.loan_id} for unknown member {loan.member_id!r}")
    for rep in repayments:
        if rep.loan_id not in loan_by_id:
            unknown.append(f"repayment for unknown loan {rep.loan_id!r}")
    for wd in withdrawals:
        if wd.member_id not in by_id:
            unknown.append(f"withdrawal for unknown member {wd.member_id!r}")

    paid_by_member: Dict[str, Decimal] = {}
    for dep in deposits:
        if dep.on is None or dep.on <= as_of:
            paid_by_member[dep.member_id] = paid_by_member.get(
                dep.member_id, Decimal("0")
            ) + dep.amount
    withdrawn_by_member: Dict[str, Decimal] = {}
    for wd in withdrawals:
        if wd.on is None or wd.on <= as_of:
            withdrawn_by_member[wd.member_id] = withdrawn_by_member.get(
                wd.member_id, Decimal("0")
            ) + wd.amount
    repaid_by_loan: Dict[str, Decimal] = {}
    for rep in repayments:
        if rep.on is None or rep.on <= as_of:
            repaid_by_loan[rep.loan_id] = repaid_by_loan.get(
                rep.loan_id, Decimal("0")
            ) + rep.amount

    # --- loans ------------------------------------------------------------
    loan_reports: List[LoanReport] = []
    active_loans_per_member: Dict[str, int] = {}
    for loan in loans:
        paid = repaid_by_loan.get(loan.loan_id, Decimal("0"))
        outstanding = loan.total_repayable - paid
        flags: List[str] = []
        if loan.guarantor_id and loan.guarantor_id == loan.member_id:
            flags.append("guarantor is the borrower")
        elif loan.guarantor_id and loan.guarantor_id not in by_id:
            flags.append(f"guarantor {loan.guarantor_id!r} is not a member")
        elif not loan.guarantor_id:
            flags.append("no guarantor recorded")

        savings_at = sum(
            (
                d.amount
                for d in deposits
                if d.member_id == loan.member_id
                and (d.on is None or loan.disbursed_on is None or d.on <= loan.disbursed_on)
            ),
            Decimal("0"),
        ) - sum(
            (
                w.amount
                for w in withdrawals
                if w.member_id == loan.member_id
                and (w.on is None or loan.disbursed_on is None or w.on <= loan.disbursed_on)
            ),
            Decimal("0"),
        )
        multiple = (
            (loan.principal / savings_at).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if savings_at > 0
            else None
        )
        if multiple is not None and multiple > policy.max_loan_multiple:
            flags.append(
                f"loan is {multiple}x savings at disbursement "
                f"(policy max {policy.max_loan_multiple}x)"
            )
        if savings_at <= 0 and loan.principal > 0:
            flags.append("borrower had no savings at disbursement")

        expected_paid = Decimal("0")
        overdue_weeks = 0
        if loan.disbursed_on and loan.installment > 0:
            due_days = meeting_days(
                loan.disbursed_on + timedelta(days=1), as_of, policy.meeting_weekday
            )
            expected_paid = min(
                loan.total_repayable, loan.installment * len(due_days)
            )
        overdue_amount = max(Decimal("0"), expected_paid - paid)
        if loan.installment > 0 and overdue_amount > 0:
            overdue_weeks = int(
                (overdue_amount / loan.installment).to_integral_value(rounding="ROUND_CEILING")
            )

        if paid > loan.total_repayable:
            verdict = "OVERPAID"
        elif outstanding <= 0:
            verdict = "SETTLED"
        elif overdue_weeks > policy.default_overdue_weeks:
            verdict = "DEFAULT_RISK"
        elif overdue_weeks > policy.grace_weeks:
            verdict = "OVERDUE"
        else:
            verdict = "ON_TRACK"
        if verdict not in ("SETTLED", "OVERPAID"):
            active_loans_per_member[loan.member_id] = (
                active_loans_per_member.get(loan.member_id, 0) + 1
            )
        loan_reports.append(
            LoanReport(
                loan=loan,
                paid=paid,
                outstanding=max(Decimal("0"), outstanding),
                expected_paid=expected_paid,
                overdue_amount=overdue_amount,
                overdue_weeks=overdue_weeks,
                savings_at_disbursement=savings_at,
                loan_multiple=multiple,
                verdict=verdict,
                flags=flags,
            )
        )
    for member_id, count in active_loans_per_member.items():
        if count > 1:
            warnings.append(f"member {member_id} has {count} active loans")

    # --- service-charge profit pool ---------------------------------------
    # Collected charge is estimated pro-rata: each repayment first covers
    # principal share, the rest is charge income. Simple, disclosed rule:
    # charge_collected = paid * charge / total_repayable.
    service_collected = Decimal("0")
    for report in loan_reports:
        loan = report.loan
        if loan.total_repayable > 0 and report.paid > 0:
            charge = loan.total_repayable - loan.principal
            service_collected += (
                min(report.paid, loan.total_repayable) * charge / loan.total_repayable
            )
    service_collected = service_collected.quantize(CENT, rounding=ROUND_HALF_UP)

    total_savings_weight = sum(
        (
            max(
                Decimal("0"),
                paid_by_member.get(m.member_id, Decimal("0"))
                - withdrawn_by_member.get(m.member_id, Decimal("0")),
            )
            * m.shares
            for m in members
        ),
        Decimal("0"),
    )

    outstanding_by_member: Dict[str, Decimal] = {}
    for report in loan_reports:
        outstanding_by_member[report.loan.member_id] = (
            outstanding_by_member.get(report.loan.member_id, Decimal("0"))
            + report.outstanding
        )

    # --- members ----------------------------------------------------------
    member_reports: List[MemberReport] = []
    for member in members:
        flags: List[str] = []
        end = member.left_on if (member.status == "left" and member.left_on) else as_of
        if member.joined_on and member.weekly_deposit > 0:
            weeks = len(meeting_days(member.joined_on, end, policy.meeting_weekday))
            expected = member.weekly_deposit * weeks
        else:
            weeks = 0
            expected = Decimal("0")
            if member.status == "active":
                flags.append("no join date or weekly deposit recorded")
        paid = paid_by_member.get(member.member_id, Decimal("0"))
        withdrawn = withdrawn_by_member.get(member.member_id, Decimal("0"))
        arrears = max(Decimal("0"), expected - paid)
        if member.weekly_deposit > 0 and arrears > 0:
            missed = int(
                (arrears / member.weekly_deposit).to_integral_value(rounding="ROUND_CEILING")
            )
        else:
            missed = 0
        advance_weeks = (
            ((paid - expected) / member.weekly_deposit).quantize(
                Decimal("0.1"), rounding=ROUND_HALF_UP
            )
            if member.weekly_deposit > 0 and paid > expected
            else Decimal("0")
        )
        fine = policy.late_fine_per_week * max(0, missed - policy.grace_weeks)
        savings = paid - withdrawn
        outstanding = outstanding_by_member.get(member.member_id, Decimal("0"))
        weight = max(Decimal("0"), savings) * member.shares
        profit = (
            (service_collected * weight / total_savings_weight).quantize(
                CENT, rounding=ROUND_HALF_UP
            )
            if total_savings_weight > 0
            else Decimal("0")
        )
        if withdrawn > paid:
            flags.append("withdrawals exceed deposits")
        if member.status == "left":
            verdict = "LEFT_WITH_BALANCE" if (savings - outstanding) != 0 else "LEFT_SETTLED"
        elif missed >= policy.chronic_missed_weeks:
            verdict = "CHRONIC_ARREARS"
        elif missed > policy.grace_weeks:
            verdict = "ARREARS"
        elif missed > 0:
            verdict = "WITHIN_GRACE"
        elif advance_weeks > 0:
            verdict = "PAID_AHEAD"
        else:
            verdict = "CURRENT"
        member_reports.append(
            MemberReport(
                member=member,
                expected_deposits=expected,
                paid_deposits=paid,
                arrears=arrears,
                missed_weeks=missed,
                advance_weeks=advance_weeks,
                fine_due=fine,
                withdrawn=withdrawn,
                savings_balance=savings,
                outstanding_loans=outstanding,
                net_position=savings - outstanding,
                profit_share=profit,
                verdict=verdict,
                flags=flags,
            )
        )

    total_deposits = sum(paid_by_member.values(), Decimal("0"))
    total_withdrawals = sum(withdrawn_by_member.values(), Decimal("0"))
    total_disbursed = sum((loan.principal for loan in loans), Decimal("0"))
    total_repaid = sum(repaid_by_loan.values(), Decimal("0"))
    kitty = total_deposits + total_repaid - total_withdrawals - total_disbursed
    if kitty < 0:
        warnings.append("kitty balance is negative: loans exceed the fund")

    return AuditResult(
        as_of=as_of,
        members=member_reports,
        loans=loan_reports,
        kitty_balance=kitty,
        total_deposits=total_deposits,
        total_withdrawals=total_withdrawals,
        total_disbursed=total_disbursed,
        total_repaid=total_repaid,
        service_charge_collected=service_collected,
        duplicate_receipts=duplicate_receipts,
        duplicate_deposits=duplicate_deposits,
        unknown_references=sorted(set(unknown)),
        warnings=warnings,
    )


def reminder_drafts(result: AuditResult) -> List[Dict[str, str]]:
    """Polite EN/BN reminder drafts for members in arrears / overdue loans."""
    drafts: List[Dict[str, str]] = []
    for report in result.members:
        if report.verdict in ("ARREARS", "CHRONIC_ARREARS"):
            name = report.member.name
            drafts.append(
                {
                    "member_id": report.member.member_id,
                    "phone_masked": mask_phone(report.member.phone),
                    "en": (
                        f"Assalamu alaikum {name}, your samity deposit is "
                        f"{report.missed_weeks} week(s) behind "
                        f"(Tk {report.arrears}). Please clear it at the next "
                        f"meeting or let us know if you need time."
                    ),
                    "bn": (
                        f"আসসালামু আলাইকুম {name}, আপনার সমিতির জমা "
                        f"{report.missed_weeks} সপ্তাহ বাকি আছে "
                        f"(৳{report.arrears})। পরের মিটিংয়ে পরিশোধ করুন, "
                        f"অথবা সময় লাগলে জানান।"
                    ),
                }
            )
    return drafts
