"""A person's finished races move with their account to another instance
(app/models/races.py: export_races, import_races, left_races), and stay
behind when the account is copied inside one instance."""
from __future__ import annotations

import io
import unittest
from typing import Any

from app.core.db import BUCKET_RACES
from app.models import races, transfer, user_data, users
from app.models.races import record_race
from app.models.transfer import BadBundleError
from app.tests.route_support import RoutesTestCase


def race_lines(store: Any, user_id: int) -> list[dict]:
    return sorted(
        (record for _key, record in store.all(BUCKET_RACES) if record["user_id"] == user_id),
        key=lambda record: record["id"],
    )


class Reader:
    """What a part's import is handed: lines as dicts."""

    def __init__(self, lines: list[dict]) -> None:
        self.lines = lines

    def __iter__(self):
        return iter(self.lines)


class RacesTransfer(RoutesTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.alice = users.create_user(self.store, "Alice", users.ROLE_USER)
        self.bob = users.create_user(self.store, "Bob", users.ROLE_USER)
        self.first = record_race(self.store, self.alice.id, "text", "en", "en-001", 200, 4, 30000)
        self.second = record_race(self.store, self.alice.id, "code", "python", "python-007", 300, 0, 60000)
        self.gone = record_race(self.store, self.alice.id, "text", "en", "en-002", 100, 1, 20000)
        races.delete_race(self.store, self.gone.id, self.alice.id)
        # Someone else's result in the same instance: never Alice's to take.
        self.others = record_race(self.store, self.bob.id, "text", "en", "en-001", 200, 0, 25000)

    def target(self) -> tuple[Any, users.User]:
        _instance, store, _canary = self.second_instance()
        return store, users.create_user(store, "Alice", users.ROLE_USER)

    def bundle(self, user_id: int) -> bytes:
        out = io.BytesIO()
        transfer.export_user_data(self.store, user_id, None, out.write)
        return out.getvalue()

    def bring(self, store: Any, user_id: int, bundle: bytes, dry_run: bool = False) -> transfer.ImportReport:
        return transfer.import_user_data(
            store, user_id, None, io.BytesIO(bundle), transfer.ImportOptions(dry_run=dry_run), 1 << 30,
        )

    def test_races_are_not_copied_but_do_move(self) -> None:
        part = next(each for each in user_data.all_parts() if each.name == "races")
        self.assertTrue(part.not_copied)
        self.assertIsNone(part.copy)
        self.assertTrue(part.transferable())
        self.assertEqual(part.not_transferred(), "")
        self.assertIsNotNone(part.left)

    def test_a_person_s_live_races_arrive_with_their_numbers(self) -> None:
        store, receiver = self.target()
        report = self.bring(store, receiver.id, self.bundle(self.alice.id))
        self.assertEqual(next(part for part in report.parts if part.name == "races").copied, 2)
        arrived = race_lines(store, receiver.id)
        self.assertEqual([record["passage_id"] for record in arrived], ["en-001", "python-007"])
        for record, source in zip(arrived, (self.first, self.second)):
            self.assertEqual(
                (record["wpm"], record["cpm"], record["accuracy"], record["created_at"], record["kind"], record["lang"]),
                (source.wpm, source.cpm, source.accuracy, races.to_iso(source.created_at), source.kind, source.lang),
            )
            self.assertIsNone(record["deleted_at"])
        # Nothing of Bob's came, and the source still has everything.
        self.assertEqual(len(race_lines(store, receiver.id)), 2)
        self.assertEqual(len(race_lines(self.store, self.alice.id)), 3)

    def test_importing_twice_adds_nothing_the_second_time(self) -> None:
        store, receiver = self.target()
        bundle = self.bundle(self.alice.id)
        self.bring(store, receiver.id, bundle)
        report = self.bring(store, receiver.id, bundle)
        part = next(part for part in report.parts if part.name == "races")
        self.assertEqual((part.copied, part.skipped), (0, 2))
        self.assertEqual(len(race_lines(store, receiver.id)), 2)

    def test_a_dry_run_writes_nothing(self) -> None:
        store, receiver = self.target()
        report = self.bring(store, receiver.id, self.bundle(self.alice.id), dry_run=True)
        self.assertEqual(next(part for part in report.parts if part.name == "races").copied, 2)
        self.assertEqual(race_lines(store, receiver.id), [])

    def test_leaving_removes_the_account_s_races_only(self) -> None:
        with self.store.transaction() as tx:
            races.left_races(tx, users.get_user(self.store, self.alice.id))
        self.assertEqual(race_lines(self.store, self.alice.id), [])
        self.assertEqual(len(race_lines(self.store, self.bob.id)), 1)

    def test_a_moved_delete_takes_the_races_and_an_ordinary_one_leaves_them_for_the_purge(self) -> None:
        from app.models import credentials

        credentials.delete_user(self.store, self.alice.id, self.owner.id, moved=True)
        self.assertEqual(race_lines(self.store, self.alice.id), [])
        self.assertEqual(len(race_lines(self.store, self.bob.id)), 1)

    def test_a_move_to_another_instance_carries_the_races_and_deletes_the_source(self) -> None:
        instance, store, _canary = self.second_instance("Target")
        cookie = self.control_cookie
        status, body = self.call(
            "POST", f"/api/owner/instances/{self.iid}/users/{self.alice.id}/move", cookie=cookie,
            body={"to_iid": instance.iid, "csrf_token": self.csrf(cookie)},
        )
        self.assertEqual(status, 200, body)
        moved = [user for user in users.list_users(store) if user.display_name == "Alice"]
        self.assertEqual(len(moved), 1)
        self.assertEqual([record["passage_id"] for record in race_lines(store, moved[0].id)], ["en-001", "python-007"])
        self.assertIsNone(users.get_user(self.store, self.alice.id))
        self.assertEqual(race_lines(self.store, self.alice.id), [])
        self.assertEqual(len(race_lines(self.store, self.bob.id)), 1)

    def test_a_malformed_race_is_a_bad_bundle(self) -> None:
        good = {"id": 1, "kind": "text", "lang": "en", "passage_id": "en-001", "chars": 200, "errors": 0,
                "duration_ms": 30000, "created_at": "2026-01-01T10:00:00+00:00"}
        for change in (
            {"kind": "poem"}, {"lang": "EN"}, {"passage_id": ""}, {"chars": 0}, {"chars": "200"}, {"errors": -1},
            {"duration_ms": 10}, {"duration_ms": True}, {"chars": 5000, "duration_ms": 1000},
            {"created_at": "yesterday"}, {"created_at": "2026-01-01T10:00:00"}, {"created_at": None},
        ):
            store, receiver = self.target()
            with self.subTest(change=change), self.assertRaises(BadBundleError):
                with store.transaction() as tx:
                    user = users.User.from_record(tx.get("users", receiver.id))
                    races.import_races(tx, user, Reader([{**good, **change}]), user_data.IDMap(), user_data.CopyOptions())


if __name__ == "__main__":
    unittest.main()
