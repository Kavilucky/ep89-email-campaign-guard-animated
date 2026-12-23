#!/usr/bin/env python3
"""Локальные тесты без Docker и внешней сети: python -m unittest -v test_core.py"""
import json
import threading
import unittest
import urllib.request
from http.server import HTTPServer, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import adapters
import core
import service
from demo_source import Demo
from engine import Engine
from links import check_link
from store import MemoryStore

PRICES = {"A": "2990", "B": "4500", "C": "1200"}


def draft(n=20, **over):
    base = {"campaign_id": "spring", "subject": "Скидка", "body": "Товар B за 4 500 ₽: http://shop.example/sale",
            "items": [{"sku": "B", "price": "4500"}],
            "recipients": [{"email": f"u{i}@example.com", "consent": True} for i in range(n)]}
    base.update(over)
    return base


class Prices(unittest.TestCase):
    def test_match(self):
        self.assertEqual(core.check_prices(draft(), PRICES), [])

    def test_wrong_declared_price(self):
        errors = core.check_prices(draft(items=[{"sku": "B", "price": "3900"}], body="за 3 900 ₽"), PRICES)
        self.assertTrue(any("в прайсе 4500.00" in e for e in errors))

    def test_old_price_left_in_text(self):
        errors = core.check_prices(draft(body="Было 3 900 ₽, стало 4 500 ₽"), PRICES)
        self.assertEqual(len(errors), 1)

    def test_price_missing_in_text(self):
        self.assertTrue(core.check_prices(draft(body="Скидка!"), PRICES))

    def test_unknown_sku(self):
        self.assertTrue(core.check_prices(draft(items=[{"sku": "Z", "price": "1"}]), PRICES))

    def test_amount_without_items(self):
        self.assertTrue(core.check_prices(draft(items=[]), PRICES))

    def test_amount_formats(self):
        self.assertEqual(core.amounts_in_text("1200 руб., 2 990,50 ₽ и 7 RUB"),
                         [core.money("1200"), core.money("2990.50"), core.money("7")])

    def test_ruble_forms(self):
        self.assertEqual(len(core.amounts_in_text("1 рубль, 2 рубля, 5 рублей, 3 900 р. и 4\u202f500 ₽")), 5)

    def test_bad_price(self):
        for value in ("abc", "-1", "NaN", "Infinity"):
            with self.assertRaises(ValueError):
                core.money(value)


class Draft(unittest.TestCase):
    def test_audience_only_consent_without_duplicates(self):
        rows = [{"email": "A@example.com", "consent": True}, {"email": "a@example.com", "consent": True},
                {"email": "b@example.com", "consent": False}, {"email": "c@example.com", "consent": "true"}]
        self.assertEqual(core.audience(rows), ["a@example.com"])

    def test_invalid_email(self):
        with self.assertRaises(ValueError):
            core.audience([{"email": "x", "consent": True}])

    def test_revision_changes_with_text_and_audience(self):
        first = core.revision_hash(draft())
        self.assertNotEqual(first, core.revision_hash(draft(subject="Другая")))
        self.assertNotEqual(first, core.revision_hash(draft(n=21)))
        self.assertEqual(first, core.revision_hash(draft()))

    def test_validate(self):
        for bad in (draft(subject="a\nBcc: x@example.com"), draft(campaign_id="a b"), draft(n=0), draft(body=" ")):
            with self.assertRaises(ValueError):
                core.validate_draft(bad)

    def test_broken_items(self):
        for bad in (draft(items=[{"price": "1"}]), draft(items=["B"]), draft(recipients=["a@example.com"])):
            with self.assertRaises(ValueError):
                core.validate_draft(bad)

    def test_pilot_size(self):
        emails = [f"u{i}@example.com" for i in range(200)]
        self.assertEqual(len(core.pilot_batch("c", emails)), 10)
        self.assertEqual(len(core.pilot_batch("c", emails[:3])), 1)
        self.assertEqual(core.pilot_batch("c", emails), core.pilot_batch("c", list(reversed(emails))))


class Links(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), Demo)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def check(self, path):
        return check_link(self.base + path, {"127.0.0.1"})

    def test_public_page(self):
        self.assertEqual(self.check("/sale"), (True, "200"))

    def test_author_sees_but_stranger_does_not(self):
        req = urllib.request.Request(self.base + "/private", headers={"Cookie": "session=author"})
        with urllib.request.urlopen(req) as res:
            self.assertEqual(res.status, 200)
        self.assertEqual(self.check("/private"), (False, "ответ 403"))

    def test_login_redirect_and_password_page(self):
        self.assertFalse(self.check("/members")[0])
        self.assertEqual(self.check("/login"), (False, "страница просит пароль"))

    def test_missing_page(self):
        self.assertFalse(self.check("/nothing")[0])

    def test_foreign_host_and_scheme(self):
        self.assertFalse(check_link(self.base + "/sale", {"shop.example"})[0])
        self.assertFalse(check_link("file:///etc/passwd", {"127.0.0.1"})[0])


class Flow(unittest.TestCase):
    def setUp(self):
        self.sent, self.link_ok, self.fail_on = [], True, None
        self.engine = Engine(MemoryStore(), PRICES, {"shop.example"}, self.send,
                             lambda url, hosts: (self.link_ok, "200" if self.link_ok else "ответ 403"),
                             wait_seconds=600, batch=7)

    def send(self, email, subject, body, tag):
        if email == self.fail_on:
            raise TimeoutError
        self.sent.append(email)

    def approve(self, n=40):
        report = self.engine.check(draft(n))
        self.engine.approve("spring", report["check_id"])
        return report

    def run_all(self, start=0):
        for step in range(20):
            state = self.engine.tick("spring", start + step * 601)
        return state

    def test_nothing_before_approval(self):
        self.engine.check(draft())
        self.assertEqual(self.engine.tick("spring", 0), "CHECKED")
        self.assertEqual(self.sent, [])

    def test_blocked_cannot_be_approved(self):
        self.link_ok = False
        report = self.engine.check(draft())
        self.assertEqual(report["state"], "BLOCKED")
        with self.assertRaises(ValueError):
            self.engine.approve("spring", report["check_id"])

    def test_edit_voids_approval(self):
        old = self.approve()
        self.engine.check(draft(40, subject="Правка"))
        self.assertEqual(self.engine.tick("spring", 0), "CHECKED")
        with self.assertRaises(ValueError):
            self.engine.approve("spring", old["check_id"])

    def test_pilot_five_percent_then_wait(self):
        self.approve(200)
        self.assertEqual(self.engine.tick("spring", 1000), "PILOT")
        self.assertEqual(len(self.sent), 10)
        self.assertEqual(self.engine.tick("spring", 1599), "PILOT")
        self.assertEqual(len(self.sent), 10)

    def test_everyone_exactly_once(self):
        self.approve(40)
        self.assertEqual(self.run_all(), "DONE")
        self.assertEqual(len(self.sent), 40)
        self.assertEqual(len(set(self.sent)), 40)

    def test_repeat_campaign_does_not_resend(self):
        self.approve(40)
        self.run_all()
        self.approve(41)
        self.run_all(100000)
        self.assertEqual(len(self.sent), 41)

    def test_link_broken_after_pilot_stops(self):
        self.approve()
        self.engine.tick("spring", 0)
        self.link_ok = False
        self.assertEqual(self.engine.tick("spring", 601), "STOPPED")
        self.assertEqual(len(self.sent), 2)

    def test_provider_error_stops_queue(self):
        self.approve()
        self.engine.tick("spring", 0)
        self.engine.delivery_error("spring", self.sent[0], "550")
        self.assertEqual(self.engine.tick("spring", 601), "STOPPED")
        self.assertEqual(len(self.sent), 2)

    def test_send_failure_stops_and_is_not_retried(self):
        self.approve(40)
        self.engine.tick("spring", 0)
        rest = [e for e in core.audience(draft(40)["recipients"]) if e not in self.sent]
        self.fail_on = rest[2]
        self.assertEqual(self.engine.tick("spring", 601), "STOPPED")
        count = len(self.sent)
        self.engine.tick("spring", 1300)
        self.assertEqual(len(self.sent), count)
        self.assertEqual(self.engine.store.problems("spring"), [rest[2]])

    def test_resume_after_failure_without_resending(self):
        self.approve(40)
        self.engine.tick("spring", 0)
        rest = [e for e in core.audience(draft(40)["recipients"]) if e not in self.sent]
        self.fail_on = sorted(rest)[5]
        self.engine.tick("spring", 601)
        self.assertEqual(self.engine.store.campaign("spring")["state"], "STOPPED")
        failed, self.fail_on = self.fail_on, None
        self.approve(40)
        self.assertEqual(self.run_all(5000), "DONE")
        self.assertNotIn(failed, self.sent)
        self.assertEqual(len(self.sent), 39)
        self.assertEqual(len(set(self.sent)), 39)

    def test_unfinished_reservation_stops_release(self):
        self.approve(40)
        self.engine.tick("spring", 0)
        self.engine.tick("spring", 601)
        self.engine.store.reserve("spring", "lost@example.com", "x")
        self.assertEqual(self.engine.tick("spring", 1300), "STOPPED")

    def test_dry_run_does_not_spend_addresses(self):
        self.engine.live = False
        self.approve(40)
        self.run_all()
        self.sent.clear()
        self.engine.live = True
        self.approve(40)
        self.assertEqual(self.run_all(100000), "DONE")
        self.assertEqual(len(self.sent), 40)

    def test_manual_stop(self):
        self.approve()
        self.engine.stop("spring", "вручную")
        self.assertEqual(self.engine.tick("spring", 0), "STOPPED")
        self.assertEqual(self.sent, [])

    def test_no_new_check_while_sending(self):
        self.approve()
        self.engine.tick("spring", 0)
        with self.assertRaises(ValueError):
            self.engine.check(draft(subject="Правка"))

    def test_typos_are_only_hints(self):
        self.engine.typos = lambda text: ["полчить"]
        report = self.engine.check(draft())
        self.assertEqual(report["state"], "CHECKED")
        self.assertIn("возможная опечатка: полчить", report["warnings"])
        self.engine.typos = lambda text: None
        self.assertIn("не проверено", self.engine.check(draft())["warnings"][0])


class Api(unittest.TestCase):
    def test_token_and_flow(self):
        engine = Engine(MemoryStore(), PRICES, {"shop.example"}, lambda *a: None, lambda u, h: (True, "200"))
        with mock.patch.dict("os.environ", {"GUARD_API_TOKEN": "t", "TELEGRAM_CHAT_ID": ""}):
            server = ThreadingHTTPServer(("127.0.0.1", 0), service.make_handler(engine))
            threading.Thread(target=server.serve_forever, daemon=True).start()

            def call(path, body, token="t"):
                req = urllib.request.Request(f"http://127.0.0.1:{server.server_port}{path}",
                                             data=json.dumps(body).encode(), headers={"Authorization": "Bearer " + token})
                try:
                    with urllib.request.urlopen(req) as res:
                        return res.status, json.load(res)
                except urllib.error.HTTPError as err:
                    return err.code, json.load(err)
            try:
                self.assertEqual(call("/check", draft(), "wrong")[0], 401)
                self.assertEqual(call("/unknown", {})[0], 404)
                self.assertEqual(call("/check", {"campaign_id": "x"})[0], 400)
                report = call("/check", draft())[1]
                call("/approve", {"campaign_id": "spring", "check_id": report["check_id"]})
                self.assertEqual(call("/tick", {})[1], {"spring": "PILOT"})
            finally:
                server.shutdown()
                server.server_close()


class Messages(unittest.TestCase):
    def test_buttons_only_for_clean_version(self):
        report = {"campaign_id": "c", "check_id": "1", "recipients": 1, "state": "CHECKED", "errors": [], "warnings": []}
        self.assertIn("reply_markup", adapters.approval_message(report, "s", "b"))
        report.update(state="BLOCKED", errors=["x"])
        self.assertNotIn("reply_markup", adapters.approval_message(report, "s", "b"))

    def test_dry_run_by_default(self):
        with mock.patch.dict("os.environ", {}, clear=True), mock.patch("smtplib.SMTP") as smtp:
            adapters.make_sender()("a@example.com", "s", "b", "t")
            smtp.assert_not_called()

    def test_demo_files(self):
        here = Path(__file__).parent
        prices = json.loads((here / "config.example.json").read_text(encoding="utf-8"))["pricelist"]
        broken = json.loads((here / "campaign_broken.json").read_text(encoding="utf-8"))
        fixed = json.loads((here / "campaign_fixed.json").read_text(encoding="utf-8"))
        self.assertTrue(core.check_prices(broken, prices))
        self.assertEqual(core.check_prices(fixed, prices), [])
        self.assertEqual(len(core.audience(fixed["recipients"])), 20)


if __name__ == "__main__":
    unittest.main()
