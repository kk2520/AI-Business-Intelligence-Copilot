"""Tests for accounts. The most important ones prove that users stay separated."""

import os
import unittest
from datetime import timedelta
from unittest import mock

import pandas as pd
from sqlalchemy import select

from src import accounts
from src.accounts import AccountError

PASSWORD = "correct horse battery"
OTHER = "another long phrase"


class AccountTestCase(unittest.TestCase):
    def setUp(self):
        # Weak hashing settings keep the tests fast.
        patcher = mock.patch.dict(accounts.SCRYPT, {"n": 16, "r": 1, "p": 1})
        patcher.start()
        self.addCleanup(patcher.stop)
        # One shared in-memory database
        self.engine = accounts.create_app_engine("sqlite://")
        self.addCleanup(self.engine.dispose)
        accounts.create_user(self.engine, "Boss", PASSWORD, "admin")
        accounts.create_user(self.engine, "ann", PASSWORD)
        accounts.create_user(self.engine, "ben", PASSWORD)
        self.boss, self.ann, self.ben = (
            accounts.sign_in(self.engine, n, PASSWORD) for n in ("boss", "ann", "ben")
        )

    def get_row(self, name):
        with self.engine.connect() as connection:
            query = select(accounts.users).where(accounts.users.c.username == name)
            return connection.execute(query).one()

    def fails(self, words=""):
        return self.assertRaisesRegex(AccountError, words)


class SignInTests(AccountTestCase):
    def test_passwords_are_stored_as_salted_hashes(self):
        ann, ben = self.get_row("ann").password_hash, self.get_row("ben").password_hash
        self.assertTrue(ann.startswith("scrypt$"))
        self.assertNotIn(PASSWORD, ann)
        self.assertNotEqual(ann, ben)  # The same password, but another salt.

    def test_real_settings_are_strong(self):
        mock.patch.stopall()
        with mock.patch.dict(accounts.SCRYPT, {"n": 2**15, "r": 8, "p": 3}):
            stored = accounts.hash_password(PASSWORD)
        self.assertTrue(stored.startswith("scrypt$32768$8$3$"))
        self.assertTrue(accounts.verify_password(PASSWORD, stored))
        self.assertFalse(accounts.verify_password(PASSWORD + "x", stored))

    def test_all_failures_look_the_same(self):
        accounts.set_access(self.engine, self.boss, self.ben.id, "user", False)
        messages = set()
        for name, password in [("ann", "wrong"), ("nobody", PASSWORD), ("ben", PASSWORD),
                               ("' OR 1=1 --", "x"), ("ann", "x" * 10_000)]:  # fmt: skip
            with self.fails() as caught:
                accounts.sign_in(self.engine, name, password)
            messages.add(str(caught.exception))
        self.assertEqual(len(messages), 1)

    def test_lock_after_five_mistakes(self):
        for _ in range(accounts.MAX_FAILURES):
            with self.fails():
                accounts.sign_in(self.engine, "ann", "wrong")
        with self.fails():
            accounts.sign_in(self.engine, "ann", PASSWORD)  # Right, but too late.
        later = accounts._now() + accounts.LOCK_TIME + timedelta(seconds=1)
        with mock.patch("src.accounts._now", return_value=later):
            self.assertEqual(accounts.sign_in(self.engine, "ANN ", PASSWORD).username, "ann")
        self.assertEqual(self.get_row("ann").failures, 0)

    def test_weak_passwords_and_bad_names(self):
        for password in ["short", "x" * 129, "aaaaaaaaaaaaaa", "Password12345!", "zoe-is-my-name"]:
            with self.fails():
                accounts.create_user(self.engine, "zoe", password)
        for name in ["", "ab", "a b c", "../etc", "ann", "ANN"]:
            with self.fails():
                accounts.create_user(self.engine, name, PASSWORD)

    def test_password_change_ends_other_sessions(self):
        with self.fails("current password is wrong"):
            accounts.change_password(self.engine, self.ann, "wrong", OTHER)
        with self.fails("differs"):
            accounts.change_password(self.engine, self.ann, PASSWORD, PASSWORD)
        renewed = accounts.change_password(self.engine, self.ann, PASSWORD, OTHER)
        self.assertIsNone(accounts.refresh_user(self.engine, self.ann))
        self.assertIsNotNone(accounts.refresh_user(self.engine, renewed))
        accounts.sign_in(self.engine, "ann", OTHER)


class IsolationTests(AccountTestCase):
    def setUp(self):
        super().setUp()
        self.data = pd.DataFrame(
            {"Code": ["001", None], "Mixed": [85123.0, "85123A"], "Amount": [1.5, None],
             "Day": pd.to_datetime(["2025-01-01", None])}
        )  # fmt: skip
        self.notes = accounts.save_dataset(self.engine, self.ann, "Ann's sales", self.data, ("Day converted",))
        self.id = int(accounts.list_datasets(self.engine, self.ann)["id"].iloc[0])

    def test_nobody_else_can_see_open_or_delete_a_dataset(self):
        for other in (self.ben, self.boss):  # Administrators are no exception.
            self.assertTrue(accounts.list_datasets(self.engine, other).empty)
            with self.fails("does not exist"):
                accounts.load_dataset(self.engine, other, self.id)
            with self.fails("does not exist"):
                accounts.delete_dataset(self.engine, other, self.id)
        self.assertEqual(accounts.load_dataset(self.engine, self.ann, self.id)[0], "Ann's sales")

    def test_values_survive(self):
        _, data = accounts.load_dataset(self.engine, self.ann, self.id)
        self.assertEqual(data["Code"][0], "001")
        self.assertEqual(data["Mixed"].tolist(), ["85123", "85123A"])
        self.assertEqual(
            accounts.list_datasets(self.engine, self.ann)["changes"][0], ["Day converted"]
        )
        self.assertIn("Mixed holds mixed values", self.notes[0])
        self.assertEqual(data["Day"][0], pd.Timestamp("2025-01-01"))
        self.assertEqual(data.isna().sum().tolist(), [1, 0, 1, 1])

    def test_delete_and_limits(self):
        accounts.delete_dataset(self.engine, self.ann, self.id)
        self.assertTrue(accounts.list_datasets(self.engine, self.ann).empty)
        with mock.patch("src.accounts.MAX_DATASETS", 0), self.fails("Delete one"):
            accounts.save_dataset(self.engine, self.ann, "x", self.data)
        with mock.patch("src.accounts.MAX_DATASET_BYTES", 10), self.fails("larger"):
            accounts.save_dataset(self.engine, self.ann, "x", self.data)
        with self.fails("name"):
            accounts.save_dataset(self.engine, self.ann, "  ", self.data)

    def test_start_page_belongs_to_one_user(self):
        accounts.save_start_page(self.engine, self.ann, "SQL Copilot")
        self.assertEqual(accounts.get_start_page(self.engine, self.ann), "SQL Copilot")
        self.assertIsNone(accounts.get_start_page(self.engine, self.ben))


class AdminTests(AccountTestCase):
    def test_users_cannot_administer(self):
        actions = [
            lambda u: accounts.list_users(self.engine, u),
            lambda u: accounts.add_user(self.engine, u, "eve", PASSWORD, "admin"),
            lambda u: accounts.reset_password(self.engine, u, self.ben.id, OTHER),
            lambda u: accounts.set_access(self.engine, u, u.id, "admin", True),
            lambda u: accounts.get_audit_log(self.engine, u),
        ]
        # A changed object in the session does not help: the database decides.
        forged = accounts.User(self.ann.id, "ann", "admin", self.ann.session_version, False)
        for action in actions:
            for user in (self.ann, forged):
                with self.fails("Only an administrator"):
                    action(user)

    def test_access_changes_apply_at_once(self):
        accounts.set_access(self.engine, self.boss, self.ann.id, "user", False)
        self.assertIsNone(accounts.refresh_user(self.engine, self.ann))
        with self.fails("your own access"):
            accounts.set_access(self.engine, self.boss, self.boss.id, "user", True)
        with self.fails("does not exist"):
            accounts.set_access(self.engine, self.boss, 999, "user", True)

    def test_first_password_must_be_changed(self):
        accounts.add_user(self.engine, self.boss, "zoe", PASSWORD, "user")
        zoe = accounts.sign_in(self.engine, "zoe", PASSWORD)
        self.assertTrue(zoe.must_change_password)
        self.assertFalse(accounts.change_password(self.engine, zoe, PASSWORD, OTHER).must_change_password)

    def test_audit_log(self):
        with self.fails():
            accounts.sign_in(self.engine, "ann", "a secret typo")
        accounts.reset_password(self.engine, self.boss, self.ann.id, OTHER)
        log = accounts.get_audit_log(self.engine, self.boss)
        self.assertEqual(log["action"].tolist()[:2], ["password reset", "sign-in failed"])
        self.assertNotIn("secret typo", log.to_string())
        self.assertNotIn(OTHER, log.to_string())


class ConfigurationTests(unittest.TestCase):
    @mock.patch("src.accounts.load_dotenv")
    def test_unclear_values_keep_the_door_closed(self, _):
        for value, expected in [("", False), ("false", False), ("0", False), ("true", True),
                                ("1", True), ("flase", True)]:  # fmt: skip
            with mock.patch.dict(os.environ, {"APP_AUTH_ENABLED": value}):
                self.assertEqual(accounts.is_enabled(), expected, value)

    @mock.patch("src.accounts.load_dotenv")
    def test_production_is_strict(self, _):
        with mock.patch.dict(
            os.environ, {"APP_ENV": "production", "APP_AUTH_ENABLED": "false", "APP_DATABASE_URL": ""}
        ):
            self.assertTrue(accounts.is_enabled())
            for url, words in [(None, "must be set"), ("nonsense", "not valid"),
                               ("mysql+pymysql://u:secret@db.example.com/x", "ssl_ca")]:  # fmt: skip
                with self.assertRaisesRegex(AccountError, words) as caught:
                    accounts.create_app_engine(url)
                self.assertNotIn("secret", str(caught.exception))
            accounts.create_app_engine("sqlite://").dispose()

    def test_tls_options_reach_the_driver(self):
        url = accounts.make_url("mysql+pymysql://u:p@db.example.com/x?ssl_ca=/a.crt&ssl_check_hostname=true")
        _, options = url.get_dialect()().create_connect_args(url)
        self.assertEqual(options["ssl"], {"ca": "/a.crt", "check_hostname": True})

    def test_unusable_database(self):
        for url in ["nonsense", "sqlite:///Z:/no/such/folder/x.db"]:
            with self.assertRaisesRegex(AccountError, "could not be opened"):
                accounts.create_app_engine(url)


if __name__ == "__main__":
    unittest.main()
