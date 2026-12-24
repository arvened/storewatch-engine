"""Billing: order -> invoice -> payment match -> renewal, in test/dry mode (no network)."""

import json
import os
import sys
import tempfile
import unittest
from datetime import date
from unittest import mock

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


    # --- one client's trouble never harms the others (24.12.2026) ---
    def refuse(self, bad):
        real = bl.send

        def send(to, *a, **k):
            if to == bad:
                raise RuntimeError("Brevo HTTP 400")
            return real(to, *a, **k)
        return mock.patch.object(bl, "send", send)

    def test_refused_address_does_not_lose_other_orders(self):
        os.environ["BILLING_LIVE"] = "yes"
        self.order("a.json", email="one@example.de")
        self.order("b.json", email="refused@example.de")
        self.order("c.json", email="three@example.de")
        with self.refuse("refused@example.de"):
            self.assertRaises(bl.Partly, bl.intake)
        c = bl.load("clients.json", [])
        self.assertEqual([x["status"] for x in c], ["invoiced", "ordered", "invoiced"])
        self.assertEqual([x["invoices"][0]["no"] for x in c if x.get("invoices")], ["EPI-2027-001", "EPI-2027-002"])
        self.assertEqual(os.listdir(os.path.join(bl.B, "inbox")), [])
        sent = len(self.outbox())
        bl.intake()                                     # too early for the next try: quiet, nothing sent twice
        self.assertEqual(len(self.outbox()), sent)
        bl.status_file()
        self.assertIn("INVOICE NOT SENT", open(os.path.join(bl.B, "status.md")).read())
        c[1]["next_try"] = 0
        bl.save("clients.json", c)
        bl.intake()
        c = bl.load("clients.json", [])
        self.assertEqual((c[1]["status"], c[1]["invoices"][0]["no"], "tries" in c[1]), ("invoiced", "EPI-2027-003", False))

    def test_same_order_file_again_is_one_client(self):
        self.order()
        bl.intake()
        self.order()
        bl.intake()
        self.assertEqual(len(bl.load("clients.json", [])), 1)
        self.assertEqual(len(self.outbox()), 1)

    def paid(self, plan="brand", **kw):
        self.order(plan=plan, **kw)
        bl.intake()
        c = bl.load("clients.json", [])
        c[-1].update(status="active", start="2027-01-04", paid_until="2027-02-03")
        bl.save("clients.json", c)
        return c[-1]

    def test_welcome_is_sent_once_and_retried(self):
        os.environ.update(BILLING_LIVE="yes", MONO_TOKEN="x")
        self.order()
        bl.intake()
        it = {"id": "p1", "time": 1799056800, "amount": 19900, "_cur": "EUR", "description": "EPI-2027-001"}
        with mock.patch.object(bl, "statements", lambda: [it]), self.refuse("buyer@example.de"):
            self.assertRaises(bl.Partly, bl.payments)
        self.assertEqual(bl.load("clients.json", [])[0]["status"], "active")       # the payment itself is saved
        with mock.patch.object(bl, "statements", lambda: self.fail("no open invoices")):
            bl.payments()
            bl.payments()
        self.assertEqual(sum("Payment received" in m["subject"] for m in self.outbox()), 1)

    def test_a_failed_step_does_not_stop_the_next(self):
        ran = []
        self.assertRaises(bl.Partly, bl.steps, lambda: 1 / 0, lambda: ran.append(1))
        self.assertEqual(ran, [1])

    # --- found by the independent check of 24.12.2026 ---
    def test_countries_written_as_words(self):
        self.assertEqual(bl.read_countries("Germany, France"), (["DE", "FR"], []))
        self.assertEqual(bl.read_countries("PL; Österreich and Czech Republic"), (["AT", "CZ", "PL"], []))
        self.assertEqual(bl.read_countries("all EU countries"), ([], []))
        self.assertEqual(bl.read_countries("Benelux"), ([], ["benelux"]))

    def test_things_to_look_at_reach_the_status_file(self):
        self.order(brands="Aaa, Bbb", countries="Benelux")
        bl.intake()
        bl.status_file()
        text = open(os.path.join(bl.B, "status-test.md")).read()
        self.assertIn("countries not understood: Benelux (report covers all)", text)
        self.assertIn("not included: Bbb", text)

    def test_double_click_is_one_invoice(self):
        self.order("a.json")
        self.order("b.json", received_at="2026-12-21T10:00:20Z")
        self.order("c.json", received_at="2026-12-21T10:01:00Z", brands="Other")
        bl.intake()
        self.assertEqual([c["brands"] for c in bl.load("clients.json", [])], [["Ronnefeldt"], ["Other"]])
        self.assertEqual(len(self.outbox()), 2)

    def test_corrected_order_is_shown(self):
        self.order("a.json")
        self.order("b.json", received_at="2026-12-21T10:05:00Z", company="TEEHAUS GmbH", vat="DE999")
        bl.intake()
        c = bl.load("clients.json", [])
        self.assertEqual((len(c), len(self.outbox())), (1, 1))
        self.assertIn("another vat", c[0]["check"][0])

    def test_payment_in_two_parts(self):
        self.live_paid([(10000, "EPI-2027-001"), (9900, "EPI-2027-001")])
        self.assertEqual(bl.load("clients.json", [])[0]["status"], "active")

    def test_bank_is_asked_again_after_a_part(self):
        self.live_paid([(10000, "EPI-2027-001")])
        self.assertEqual(bl.load("clients.json", [])[0]["status"], "invoiced")
        self.pay([(9900, "EPI-2027-001")], first=1)
        self.assertEqual(bl.load("clients.json", [])[0]["status"], "active")

    def test_payment_without_number_is_shown(self):
        self.live_paid([(19900, "Teehaus GmbH, price reports")])
        bl.status_file()
        text = open(os.path.join(bl.B, "status.md")).read()
        self.assertIn("PAYMENT WITHOUT AN INVOICE NUMBER: 2027-01-04, 199.00 EUR", text)
        self.assertNotIn("price reports", text)

    def pay(self, lines, first=0):
        os.environ["MONO_TOKEN"] = "x"
        its = [{"id": f"p{first + i}", "time": 1799056800, "amount": a, "_cur": "EUR", "description": d} for i, (a, d) in enumerate(lines)]
        with mock.patch.object(bl, "statements", lambda: its):
            bl.payments()

    def live_paid(self, lines):
        os.environ["BILLING_LIVE"] = "yes"
        self.order()
        bl.intake()
        self.pay(lines)

    def test_late_renewal_buys_a_full_month(self):
        self.live_paid([(19900, "EPI-2027-001")])                 # paid until 10 February
        bl.TODAY = date(2027, 2, 3)
        bl.renew()
        self.assertTrue(any("continue without a break" in m["textContent"] for m in self.outbox()))
        bl.TODAY = date(2027, 3, 19)
        bl.renew()
        self.assertEqual(bl.load("clients.json", [])[0]["status"], "lapsed")
        it = {"id": "late", "time": 1805450400, "amount": 19900, "_cur": "EUR", "description": "EPI-2027-002"}     # 19 March
        with mock.patch.object(bl, "statements", lambda: [it]):
            bl.payments()
        bl.renew()
        c = bl.load("clients.json", [])[0]
        self.assertEqual((c["status"], c["paid_until"], len(c["invoices"])), ("active", "2027-04-21", 2))

    def test_live_without_mail_key_is_a_failure(self):
        os.environ["BILLING_LIVE"] = "yes"
        for k in ("BILLING_DRY", "BREVO_API_KEY"):
            os.environ.pop(k, None)
        self.order()
        self.assertRaises(bl.Partly, bl.intake)
        self.assertEqual(bl.load("clients.json", [])[0]["status"], "ordered")

    def test_unknown_brand_does_not_ask_for_everything(self):
        os.makedirs(os.path.join(self.tmp, "pages", "brands"))
        with open(os.path.join(self.tmp, "pages", "brands", "index.json"), "w") as f:
            json.dump({"brands": []}, f)
        self.paid()
        p = os.path.join(self.tmp, "needs.txt")
        bl.needs(p)
        self.assertEqual(open(p).read(), "")

    # --- weekly reports ---
    def reports_env(self, build):
        with open(os.path.join(self.tmp, "niches.json"), "w") as f:
            json.dump({"niches": []}, f)
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
        import brand_report
        return mock.patch.object(brand_report, "build", build)

    def test_report_once_a_week_and_missed_one_is_caught_up(self):
        self.paid("portfolio", brands="Aaa, Bbb")
        prevs, broken = [], {"Bbb"}

        def build(brand, pairs, prev, countries):
            if brand in broken:
                raise ValueError("broken")
            prevs.append((brand, prev and os.path.basename(os.path.dirname(prev))))
            return "<html>", "shop\n", {"offers": 1, "shops": 1, "products_compared": 0}
        count = lambda: sum("weekly report" in m["subject"] for m in self.outbox())
        with self.reports_env(build):
            self.assertRaises(bl.Partly, bl.reports, "x")          # Monday: Bbb fails, Aaa still goes out
            self.assertEqual(count(), 1)
            broken.clear()
            bl.TODAY = date(2027, 1, 5)
            bl.reports("x")                                        # Tuesday: only the missing one
            bl.reports("x")
            self.assertEqual(count(), 2)
            bl.TODAY = date(2027, 1, 11)
            bl.reports("x")
        self.assertEqual(count(), 4)
        self.assertEqual(prevs[-2:], [("Aaa", "2027-01-04"), ("Bbb", "2027-01-05")])

    def test_report_without_data_is_not_sent_and_is_flagged(self):
        self.paid()
        with self.reports_env(lambda *a: ("", "", {"offers": 0, "shops": 0, "products_compared": 0})):
            self.assertRaises(bl.Partly, bl.reports, "x")
        self.assertFalse(any("weekly report" in m["subject"] for m in self.outbox()))

    # --- price-drop alerts ---
    def test_alerts_by_plan_once_and_after_failed_email(self):
        import importlib
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
        A = importlib.import_module("price_alerts")
        with open(os.path.join(self.tmp, "niches.json"), "w") as f:
            json.dump({"niches": []}, f)
        self.paid("brand", name="x.json", email="small@example.de")
        self.paid("portfolio", name="y.json")
        price = [100.0, "2027-01-04"]
        read = lambda *a: {"s|1": {"url": "https://s.de", "shop": "s.de", "country": "DE", "product": "Rose 100 ml",
                                   "price": price[0], "eur": price[0], "day": price[1], "link": "https://s.de"}}
        mails = lambda: [m for m in self.outbox() if "Price drop" in m["subject"]]
        with mock.patch.object(A, "read", read):
            bl.alerts("x")
            self.assertEqual(mails(), [])
            price[:] = [70.0, "2027-01-05"]
            with mock.patch.object(bl, "send", side_effect=RuntimeError("mail down")):
                self.assertRaises(bl.Partly, bl.alerts, "x")
            bl.alerts("x")
            bl.alerts("x")
        self.assertEqual(len(mails()), 1)
        self.assertIn("buyer@example.de", mails()[0]["textContent"])
        self.assertIn("€100.00 -> €70.00 (-30%)", mails()[0]["textContent"])


if __name__ == "__main__":
    unittest.main()


class BankText(unittest.TestCase):
    """Pasted bank details -> short English fields (sample texts, not real details)."""
    SWIFT_UA = """Поповнення з-за кордону
Отримувач: FOP TEST SELLER
IBAN: UA21 3220 0100 0002 6007 2331 5661 2
Адреса отримувача: 01001, Ukraine, Kyiv, Test str. 1
Банк отримувача: JSC UNIVERSAL BANK
SWIFT: UNJSUAUKXXX
Банк-посередник: TEST INTERMEDIARY BANK AG
SWIFT: TESTDEFFXXX
Важливо знати
Шаблон для призначення платежу: ____________"""
    SEPA_EN = """SEPA
Beneficiary
FOP TEST SELLER
IBAN
UA213220010000026007233156612
BIC
UNJSUAUKXXX"""

    def test_ukrainian_swift_block(self):
        p = bl.invoice_pdf.parse_bank(self.SWIFT_UA)
        self.assertEqual(p["iban"], "UA21 3220 0100 0002 6007 2331 5661 2")
        self.assertEqual(p["bic"], "UNJSUAUKXXX")          # not the intermediary's
        self.assertEqual(p["beneficiary"], "FOP TEST SELLER")
        self.assertEqual(p["address"], "01001, Ukraine, Kyiv, Test str. 1")
        self.assertEqual(p["bank"], "JSC UNIVERSAL BANK")

    def test_label_on_its_own_line(self):
        p = bl.invoice_pdf.parse_bank(self.SEPA_EN)
        self.assertEqual(p["iban"], "UA213220010000026007233156612")
        self.assertEqual(p["bic"], "UNJSUAUKXXX")
        self.assertEqual(p["beneficiary"], "FOP TEST SELLER")

    def test_blocks_in_english_only(self):
        s = {"NAME": "FOP TEST SELLER", "ADDRESS": "x", "TAX_ID": "1", "BANK_SEPA": self.SEPA_EN, "BANK_SWIFT": self.SWIFT_UA}
        blocks = bl.invoice_pdf.payment_blocks(s)
        self.assertEqual([b[0] for b in blocks], ["SEPA transfer (from the EU/EEA)", "SWIFT transfer"])
        text = " ".join(f"{k} {v}" for _, f in blocks for k, v in f)
        self.assertNotIn("Важливо", text)
        self.assertNotIn("___", text)
        self.assertIn("Beneficiary address 01001", text)
        self.assertTrue(all("NOT FOUND" not in l for l in bl.invoice_pdf.check(s)))


class MixedBankText(unittest.TestCase):
    """One pasted text with a SEPA account first and the Ukrainian account for SWIFT after it (sample data)."""
    MIXED = """Поповнення з-за кордону
SEPA
Receiver: TEST SELLER
IBAN: GB00 TEST 0000 0000 0000 00
BIC: TESTGB21
Address: 1 Test Street, London
SWIFT
Receiver: PE TEST SELLER
IBAN: UA21 3220 0100 0002 6007 2331 5661 2
SWIFT/BIC: UNJSUAUKXXX
Receiver address: 01001, Kyiv, Ukraine
Correspondent bank: TEST BANK AG
SWIFT: TESTDEFFXXX
Шаблон для призначення платежу: ____"""

    def test_swift_takes_the_ukrainian_account(self):
        p = bl.invoice_pdf.parse_bank(self.MIXED, prefer="UA")
        self.assertTrue(p["iban"].startswith("UA21"))
        self.assertEqual(p["bic"], "UNJSUAUKXXX")
        self.assertEqual(p["beneficiary"], "PE TEST SELLER")
        self.assertEqual(p["address"], "01001, Kyiv, Ukraine")

    def test_sepa_keeps_the_first_account(self):
        p = bl.invoice_pdf.parse_bank(self.MIXED)
        self.assertTrue(p["iban"].startswith("GB00"))
        self.assertEqual(p["bic"], "TESTGB21")
        self.assertEqual(p["beneficiary"], "TEST SELLER")
