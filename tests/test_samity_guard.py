# SPDX-License-Identifier: MIT
# Author: Abu Samet Ibna Haque
import json
import unittest
from datetime import date
from decimal import Decimal

from samity_guard.cli import main, render_csv, render_json, render_text
from samity_guard.core import (
    Policy,
    audit,
    load_deposits,
    load_loans,
    load_members,
    load_repayments,
    load_withdrawals,
    mask_phone,
    meeting_days,
    parse_money,
    reminder_drafts,
)

MEMBERS = """member_id,name,phone,joined_on,weekly_deposit,shares,status
M01,Rahima Begum,01711000001,2026-11-06,500,1,active
M02,Karim Uddin,01822000002,2026-11-06,500,1,active
"""

AS_OF = date(2026, 12, 25)  # Friday; 8 meeting weeks since 2026-11-06


def deposits_for(member, weeks, amount=500):
    rows = ["member_id,date,amount,method,receipt_no"]
    fridays = meeting_days(date(2026, 11, 6), AS_OF, 4)[:weeks]
    for i, day in enumerate(fridays):
        rows.append(f"{member},{day},{amount},cash,R-{member}-{i}")
    return "\n".join(rows)


class ParsingTests(unittest.TestCase):
    def test_bangla_digits_and_tk(self):
        self.assertEqual(parse_money("৫০০"), Decimal("500.00"))
        self.assertEqual(parse_money("Tk 1,000"), Decimal("1000.00"))
        self.assertEqual(parse_money(""), Decimal("0"))

    def test_bad_amount_raises(self):
        with self.assertRaises(ValueError):
            parse_money("abc")

    def test_mask_phone(self):
        self.assertEqual(mask_phone("01711000001"), "017****001")
        self.assertEqual(mask_phone(""), "")

    def test_meeting_days_fridays(self):
        days = meeting_days(date(2026, 11, 6), AS_OF, 4)
        self.assertEqual(len(days), 8)
        self.assertTrue(all(d.weekday() == 4 for d in days))


class AuditTests(unittest.TestCase):
    def run_audit(self, deposits, loans="", repayments="", withdrawals="", **policy):
        return audit(
            load_members(MEMBERS),
            load_deposits(deposits),
            load_loans(loans) if loans else [],
            load_repayments(repayments) if repayments else [],
            load_withdrawals(withdrawals) if withdrawals else [],
            as_of=AS_OF,
            policy=Policy(**policy),
        )

    def test_current_member(self):
        result = self.run_audit(deposits_for("M01", 8) + "\n" + "\n".join(
            deposits_for("M02", 8).splitlines()[1:]))
        self.assertEqual([m.verdict for m in result.members], ["CURRENT", "CURRENT"])
        self.assertFalse(result.has_problems)
        self.assertEqual(result.kitty_balance, Decimal("8000.00"))

    def test_arrears_and_chronic(self):
        dep = deposits_for("M01", 6) + "\n" + "\n".join(
            deposits_for("M02", 3).splitlines()[1:])
        result = self.run_audit(dep)
        m01, m02 = result.members
        self.assertEqual((m01.missed_weeks, m01.verdict), (2, "ARREARS"))
        self.assertEqual((m02.missed_weeks, m02.verdict), (5, "CHRONIC_ARREARS"))
        self.assertEqual(m02.arrears, Decimal("2500.00"))
        self.assertTrue(result.has_problems)

    def test_within_grace_and_paid_ahead(self):
        dep = deposits_for("M01", 7) + "\nM02,2026-12-25,4500,cash,R-X"
        result = self.run_audit(dep)
        self.assertEqual(result.members[0].verdict, "WITHIN_GRACE")
        self.assertEqual(result.members[1].verdict, "PAID_AHEAD")

    def test_late_fine_beyond_grace(self):
        result = self.run_audit(deposits_for("M01", 5), late_fine_per_week=Decimal("50"))
        self.assertEqual(result.members[0].fine_due, Decimal("100.00"))  # (3-1)*50

    def test_duplicate_receipt_and_deposit(self):
        dep = deposits_for("M01", 2) + "\nM01,2026-11-06,500,cash,R-M01-0"
        result = self.run_audit(dep)
        self.assertEqual(result.duplicate_receipts, ["R-M01-0"])
        self.assertEqual(len(result.duplicate_deposits), 1)

    def test_unknown_member_flagged(self):
        result = self.run_audit("member_id,date,amount\nM99,2026-11-06,500")
        self.assertTrue(any("M99" in u for u in result.unknown_references))

    def test_loan_on_track_and_profit_share(self):
        dep = deposits_for("M01", 8) + "\n" + "\n".join(
            deposits_for("M02", 8).splitlines()[1:])
        loans = ("loan_id,member_id,principal,disbursed_on,service_charge_pct,"
                 "term_weeks,guarantor_id\nL01,M01,3000,2026-12-04,10,3,M02")
        repay = ("loan_id,date,amount,receipt_no\n"
                 "L01,2026-12-11,1100,R-1\nL01,2026-12-18,1100,R-2\n"
                 "L01,2026-12-25,1100,R-3")
        result = self.run_audit(dep, loans, repay)
        loan = result.loans[0]
        self.assertEqual(loan.verdict, "SETTLED")
        self.assertEqual(result.service_charge_collected, Decimal("300.00"))
        # Equal savings -> equal profit shares of Tk 150 each.
        self.assertEqual([m.profit_share for m in result.members],
                         [Decimal("150.00"), Decimal("150.00")])

    def test_loan_overdue_default_and_multiple(self):
        dep = deposits_for("M01", 8)
        loans = ("loan_id,member_id,principal,disbursed_on,service_charge_pct,"
                 "term_weeks,guarantor_id\nL01,M01,20000,2026-11-13,10,22,")
        result = self.run_audit(dep, loans)
        loan = result.loans[0]
        self.assertEqual(loan.verdict, "DEFAULT_RISK")
        self.assertTrue(any("no guarantor" in f for f in loan.flags))
        self.assertTrue(any("x savings" in f for f in loan.flags))
        self.assertLess(result.kitty_balance, 0)

    def test_loan_overpaid(self):
        loans = ("loan_id,member_id,principal,disbursed_on,service_charge_pct,"
                 "term_weeks,guarantor_id\nL01,M01,1000,2026-12-18,0,1,M02")
        repay = "loan_id,date,amount\nL01,2026-12-25,1500"
        result = self.run_audit(deposits_for("M01", 8), loans, repay)
        self.assertEqual(result.loans[0].verdict, "OVERPAID")

    def test_guarantor_is_borrower(self):
        loans = ("loan_id,member_id,principal,disbursed_on,service_charge_pct,"
                 "term_weeks,guarantor_id\nL01,M01,1000,2026-12-18,0,1,M01")
        result = self.run_audit(deposits_for("M01", 8), loans)
        self.assertTrue(any("guarantor is the borrower" in f
                            for f in result.loans[0].flags))

    def test_withdrawal_reduces_savings_and_kitty(self):
        wd = "member_id,date,amount,reason\nM01,2026-12-25,1000,emergency"
        result = self.run_audit(deposits_for("M01", 8), withdrawals=wd)
        self.assertEqual(result.members[0].savings_balance, Decimal("3000.00"))
        self.assertEqual(result.kitty_balance, Decimal("3000.00"))

    def test_left_member_with_balance(self):
        members = MEMBERS.replace("M02,Karim Uddin,01822000002,2026-11-06,500,1,active",
                                  "M02,Karim Uddin,01822000002,2026-11-06,500,1,left")
        result = audit(load_members(members), load_deposits(deposits_for("M02", 4)),
                       as_of=AS_OF)
        self.assertEqual(result.members[1].verdict, "LEFT_WITH_BALANCE")

    def test_reminder_drafts_en_bn_masked(self):
        result = self.run_audit(deposits_for("M01", 3))
        drafts = reminder_drafts(result)
        self.assertEqual(len(drafts), 2)  # M01 and M02 both behind
        self.assertIn("সমিতির", drafts[0]["bn"])
        self.assertNotIn("01711000001", json.dumps(drafts))

    def test_reports_render(self):
        result = self.run_audit(deposits_for("M01", 8))
        self.assertIn("Kitty", render_text(result))
        self.assertIn("কিটি", render_text(result, lang="bn"))
        payload = json.loads(render_json(result))
        self.assertEqual(payload["members"][0]["phone_masked"], "017****001")
        self.assertIn("member_id", render_csv(result).splitlines()[0])


class CliTests(unittest.TestCase):
    def test_cli_strict_exit_codes(self):
        import tempfile, os
        with tempfile.TemporaryDirectory() as tmp:
            m = os.path.join(tmp, "members.csv")
            d = os.path.join(tmp, "deposits.csv")
            open(m, "w").write(MEMBERS)
            open(d, "w").write(deposits_for("M01", 2))
            code = main(["audit", "--members", m, "--deposits", d,
                         "--as-of", "2026-12-25", "--strict"])
            self.assertEqual(code, 2)
            code = main(["audit", "--members", m, "--deposits", d,
                         "--as-of", "2026-12-25"])
            self.assertEqual(code, 0)

    def test_cli_missing_file(self):
        code = main(["audit", "--members", "nope.csv", "--deposits", "nope2.csv"])
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
