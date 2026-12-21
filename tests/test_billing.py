"""Billing: order -> invoice -> payment match -> renewal, in test/dry mode (no network)."""

import json
import os
import sys
import tempfile
import unittest
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "billing"))
import billing as bl  # noqa: E402

SELLER = {"INVOICE_NAME": "FOP Test Seller", "INVOICE_ADDRESS": "Kyiv, Ukraine", "INVOICE_TAX_ID": "0000000000",
          "INVOICE_BANK_SEPA": "Beneficiary: FOP Test Seller\nIBAN: UA00 TEST\nBIC: TESTUA00",
          "INVOICE_BANK_SWIFT": "Beneficiary: FOP Test Seller\nIBAN: UA00 TEST\nSWIFT: TESTUA00\nCorrespondent: TEST BANK"}
ORDER = {"received_at": "2026-12-21T10:00:00Z", "plan": "brand", "brands": "Ronnefeldt", "company": "Teehaus GmbH",
         "country": "DE", "address": "Strasse 1, Berlin", "vat": "DE123456789", "email": "buyer@example.de",
         "contact": "Anna", "countries": "DE, AT", "terms_accepted": True}


class Billing(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        bl.DATA = self.tmp
        bl.B = os.path.join(self.tmp, "billing")
        bl.TODAY = date(2027, 1, 4)
        os.makedirs(os.path.join(bl.B, "inbox"))
        self.env = dict(os.environ)
        os.environ.update(SELLER)
        os.environ.update({"BILLING_DRY": "1", "BILLING_TEST_TO": "test@example.org"})
        os.environ.pop("BILLING_LIVE", None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.env)

    def order(self, name="o1.json", **kw):
        json.dump({**ORDER, **kw}, open(os.path.join(bl.B, "inbox", name), "w"))

    def outbox(self):
        d = os.path.join(bl.B, "outbox")
        return [json.load(open(os.path.join(d, f))) for f in sorted(os.listdir(d))] if os.path.isdir(d) else []

    def test_order_to_invoice_in_test_mode(self):
        self.order()
        self.order("bad.json", email="not-an-email")
        bl.intake()
        self.assertFalse(os.path.exists(os.path.join(bl.B, "clients.json")))   # test mode never touches real clients
        c = json.load(open(os.path.join(bl.B, "clients-test.json")))
        self.assertEqual(len(c), 1)
        self.assertEqual(c[0]["status"], "invoiced")
        self.assertEqual(c[0]["countries"], ["AT", "DE"])
        inv = c[0]["invoices"][0]
        self.assertEqual(inv["no"], "TEST-2027-001")
        self.assertTrue(os.path.exists(os.path.join(bl.B, "invoices", "TEST-2027-001.pdf")))
        self.assertTrue(os.path.exists(os.path.join(bl.B, "rejected", "bad.json")))
        mail = self.outbox()[0]
        self.assertEqual(mail["to"][0]["email"], "test@example.org")      # test mode: never the real client
        self.assertTrue(mail["subject"].startswith("[TEST]"))
        self.assertNotIn("bcc", mail)
        self.assertEqual(mail["sender"]["email"], "partners@eupriceindex.com")
        self.assertEqual(mail["replyTo"]["email"], "eupriceindex@gmail.com")

    def test_invoice_waits_without_bank_details(self):
        os.environ.pop("INVOICE_BANK_SEPA")
        os.environ.pop("INVOICE_BANK_SWIFT")
        self.order()
        bl.intake()
        c = bl.load("clients.json", [])
        self.assertEqual(c[0]["status"], "ordered")
        os.environ.update(SELLER)
        bl.intake()                                   # next run: details are there now
        c = bl.load("clients.json", [])
        self.assertEqual(c[0]["status"], "invoiced")

    def test_payment_match_and_renewal(self):
        os.environ["BILLING_LIVE"] = "yes"
        self.order()
        bl.intake()
        clients, state = bl.load("clients.json", []), bl.load("state.json", {})
        # Monday 4 Jan 2027 payment -> plan starts the next Monday, 11 Jan, runs to 10 Feb
        it = {"id": "p1", "time": 1799056800, "amount": 19900, "_cur": "EUR",
              "description": "From: Teehaus GmbH", "comment": "Invoice epi 2027 001"}
        self.assertTrue(bl.apply_payment(clients, state, it))
        self.assertFalse(bl.apply_payment(clients, state, it))       # same bank line twice: ignored
        c = clients[0]
        self.assertEqual(c["status"], "active")
        self.assertEqual(c["start"], "2027-01-11")
        self.assertEqual(c["paid_until"], "2027-02-10")
        bl.save("clients.json", clients)
        bl.save("state.json", state)
        bl.TODAY = date(2027, 2, 2)                    # 8 days before the end: no invoice yet
        bl.renew()
        self.assertEqual(len(bl.load("clients.json", [])[0]["invoices"]), 1)
        bl.TODAY = date(2027, 2, 3)                    # 7 days before: next month's invoice
        bl.renew()
        bl.renew()                                     # not twice
        inv = bl.load("clients.json", [])[0]["invoices"]
        self.assertEqual([i["no"] for i in inv], ["EPI-2027-001", "EPI-2027-002"])
        self.assertEqual(inv[1]["period_start"], "2027-02-11")

    def test_short_payment_waits(self):
        os.environ["BILLING_LIVE"] = "yes"
        self.order()
        bl.intake()
        clients, state = bl.load("clients.json", []), bl.load("state.json", {})
        it = {"id": "p2", "time": 1799056800, "amount": 15000, "_cur": "EUR", "description": "EPI-2027-001"}
        self.assertTrue(bl.apply_payment(clients, state, it))
        self.assertEqual(clients[0]["invoices"][0]["status"], "partial")
        self.assertEqual(clients[0]["status"], "invoiced")

    def test_live_mode_goes_to_client_with_copy(self):
        os.environ["BILLING_LIVE"] = "yes"
        self.order()
        bl.intake()
        mail = self.outbox()[0]
        self.assertEqual(mail["to"][0]["email"], "buyer@example.de")
        self.assertEqual(mail["bcc"][0]["email"], "eupriceindex@gmail.com")

    def test_swift_details_outside_sepa(self):
        s, _ = bl.invoice_pdf.seller()
        self.assertIn("Correspondent", bl.bank_block("US", s))
        self.assertNotIn("Correspondent", bl.bank_block("DE", s))


if __name__ == "__main__":
    unittest.main()
