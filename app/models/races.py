"""Finished typing races: one record per race someone completed.

The passages themselves are static content (static/passages/); a race record
only names the one that was typed. Speed is stored both ways: wpm (correct
characters / 5 per minute) and cpm (correct characters per minute). Languages
without spaces between words (ja, zh, ko) are compared by cpm, the rest by wpm,
and the screen decides which to show from the language list.

Deletes are soft, restorable for RESTORE_WINDOW like files and keys. The purge
job drops them after that, together with the races of deleted accounts.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.core.db import BUCKET_RACES, BUCKET_USERS, Record, Store, Transaction
from app.models import RestoreGoneError, deleted_long_ago, from_iso, mark_deleted, to_iso, unmark_deleted, utc_now
from app.models.user_data import CopyOptions, IDMap, PartReport, register_user_data_not_copied
from app.models.users import User

KINDS = ("text", "code")

# What a race record may hold, as POST /api/races (routes/races.py) takes it.
SLUG = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
SLUG_MAX = 40
MAX_CHARS = 5000
MAX_ERRORS = 20000
MIN_DURATION_MS = 1000
MAX_DURATION_MS = 3_600_000
# Faster than this is not a person typing: about 350 words a minute.
MAX_CPM = 1750


@dataclass
class Race:
    id: int
    user_id: int
    kind: str
    lang: str
    passage_id: str
    wpm: float
    cpm: float
    accuracy: float
    duration_ms: int
    chars: int
    errors: int
    created_at: datetime
    deleted_at: datetime | None = None
    deleted_by: int | None = None

    @property
    def deleted(self) -> bool:
        return self.deleted_at is not None

    def to_record(self) -> Record:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "kind": self.kind,
            "lang": self.lang,
            "passage_id": self.passage_id,
            "wpm": self.wpm,
            "cpm": self.cpm,
            "accuracy": self.accuracy,
            "duration_ms": self.duration_ms,
            "chars": self.chars,
            "errors": self.errors,
            "created_at": to_iso(self.created_at),
            "deleted_at": to_iso(self.deleted_at),
            "deleted_by": self.deleted_by,
        }

    @classmethod
    def from_record(cls, record: Record) -> "Race":
        return cls(
            id=record["id"],
            user_id=record["user_id"],
            kind=record["kind"],
            lang=record["lang"],
            passage_id=record["passage_id"],
            wpm=record["wpm"],
            cpm=record["cpm"],
            accuracy=record["accuracy"],
            duration_ms=record["duration_ms"],
            chars=record["chars"],
            errors=record.get("errors", 0),
            created_at=from_iso(record["created_at"]),
            deleted_at=from_iso(record.get("deleted_at")),
            deleted_by=record.get("deleted_by"),
        )


def record_race(store: Store, user_id: int, kind: str, lang: str, passage_id: str, chars: int, errors: int, duration_ms: int) -> Race:
    """Stores a finished race. Speed and accuracy are worked out here from
    what was typed and how long it took, so a client cannot claim a speed
    that does not follow from its own numbers."""
    minutes = duration_ms / 60000
    cpm = chars / minutes
    accuracy = 100 * chars / (chars + errors) if chars + errors else 0.0
    race = Race(
        id=store.next_sequence(BUCKET_RACES),
        user_id=user_id,
        kind=kind,
        lang=lang,
        passage_id=passage_id,
        wpm=round(cpm / 5, 1),
        cpm=round(cpm, 1),
        accuracy=round(accuracy, 1),
        duration_ms=duration_ms,
        chars=chars,
        errors=errors,
        created_at=utc_now(),
    )
    store.put(BUCKET_RACES, race.id, race.to_record())
    return race


def get_race(store: Store, race_id: int) -> Race | None:
    record = store.get(BUCKET_RACES, race_id)
    return None if record is None else Race.from_record(record)


def list_races(store: Store, user_id: int, lang: str = "") -> list[Race]:
    """The account's live races, newest first."""
    races = [
        Race.from_record(record)
        for _key, record in store.all(BUCKET_RACES)
        if record["user_id"] == user_id and record.get("deleted_at") is None and (not lang or record["lang"] == lang)
    ]
    races.reverse()
    return races


@dataclass
class LangStats:
    lang: str
    races: int
    best_wpm: float
    average_wpm: float
    best_cpm: float
    average_cpm: float
    average_accuracy: float
    last_at: datetime


def stats(store: Store, user_id: int) -> list[LangStats]:
    """Per language: how many races, best and average speed, and average
    accuracy. The language raced most recently comes first."""
    by_lang: dict[str, list[Race]] = {}
    for race in list_races(store, user_id):
        by_lang.setdefault(race.lang, []).append(race)
    rows = []
    for lang, races in by_lang.items():
        count = len(races)
        rows.append(LangStats(
            lang=lang,
            races=count,
            best_wpm=max(race.wpm for race in races),
            average_wpm=round(sum(race.wpm for race in races) / count, 1),
            best_cpm=max(race.cpm for race in races),
            average_cpm=round(sum(race.cpm for race in races) / count, 1),
            average_accuracy=round(sum(race.accuracy for race in races) / count, 1),
            last_at=max(race.created_at for race in races),
        ))
    rows.sort(key=lambda row: row.last_at, reverse=True)
    return rows


def delete_race(store: Store, race_id: int, actor_id: int) -> bool:
    """Soft delete. False when there is no live race by that id."""
    found = False

    def mutate(record: Record) -> None:
        nonlocal found
        found = record.get("deleted_at") is None
        mark_deleted(record, actor_id)

    store.update_value(BUCKET_RACES, race_id, mutate)
    return found


def restore_race(store: Store, race_id: int, actor_id: int) -> Race:
    """Puts a deleted race back. Raises a RestoreError when it cannot be."""
    record = store.update_value(BUCKET_RACES, race_id, lambda record: unmark_deleted(record, actor_id, False, None))
    if record is None:
        raise RestoreGoneError()
    return Race.from_record(record)


def purge_races(store: Store) -> int:
    """Drops races deleted past their undo window, and those of accounts that
    no longer exist."""
    users = {key for key, _record in store.all(BUCKET_USERS)}
    return store.delete_where(BUCKET_RACES, lambda _key, record: deleted_long_ago(record) or record["user_id"] not in users)


def _whole(value: Any, low: int, high: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


def export_races(tx: Transaction, user: User, out: Any) -> None:
    """One line per live race of the account's own. A multiplayer race is
    stored as one record per racer, so no line holds another person's result;
    the others' stay where they are. A deleted race is not carried."""
    for _key, record in tx.all(BUCKET_RACES):
        if record["user_id"] == user.id and record.get("deleted_at") is None:
            race = Race.from_record(record)
            out.write({
                "id": race.id, "kind": race.kind, "lang": race.lang, "passage_id": race.passage_id,
                "chars": race.chars, "errors": race.errors, "duration_ms": race.duration_ms,
                "created_at": to_iso(race.created_at),
            })


def import_races(tx: Transaction, user: User, reader: Any, ids: IDMap, options: CopyOptions) -> PartReport:
    """Each line becomes a race of user's, under a new id and with its own
    created_at. It is checked as POST /api/races checks one, and wpm, cpm and
    accuracy are worked out again from chars, errors and duration_ms, as
    record_race does. A race the account already has (same passage, time and
    numbers) is skipped, so importing a bundle twice adds nothing."""
    from app.models.transfer import BadBundleError

    report = PartReport()
    have = {
        (record["passage_id"], record["created_at"], record["chars"], record["errors"], record["duration_ms"])
        for _key, record in tx.all(BUCKET_RACES)
        if record["user_id"] == user.id and record.get("deleted_at") is None
    }
    for line in reader:
        if line.get("kind") not in KINDS:
            raise BadBundleError("races: kind must be text or code")
        for field in ("lang", "passage_id"):
            value = line.get(field)
            if not isinstance(value, str) or len(value) > SLUG_MAX or not SLUG.match(value):
                raise BadBundleError(f"races: invalid {field}")
        if not _whole(line.get("chars"), 1, MAX_CHARS):
            raise BadBundleError(f"races: chars must be 1-{MAX_CHARS}")
        if not _whole(line.get("errors"), 0, MAX_ERRORS):
            raise BadBundleError(f"races: errors must be 0-{MAX_ERRORS}")
        if not _whole(line.get("duration_ms"), MIN_DURATION_MS, MAX_DURATION_MS):
            raise BadBundleError(f"races: duration_ms must be {MIN_DURATION_MS}-{MAX_DURATION_MS}")
        if line["chars"] / (line["duration_ms"] / 60000) > MAX_CPM:
            raise BadBundleError("races: faster than anyone types")
        stamp = line.get("created_at")
        try:
            when = from_iso(stamp) if isinstance(stamp, str) else None
        except ValueError:
            when = None
        if when is None or when.tzinfo is None:
            raise BadBundleError("races: created_at is not a time")
        key = (line["passage_id"], to_iso(when), line["chars"], line["errors"], line["duration_ms"])
        if key in have:
            report.skipped += 1
            continue
        have.add(key)
        minutes = line["duration_ms"] / 60000
        cpm = line["chars"] / minutes
        accuracy = 100 * line["chars"] / (line["chars"] + line["errors"])
        race = Race(
            id=tx.next_sequence(BUCKET_RACES), user_id=user.id, kind=line["kind"], lang=line["lang"],
            passage_id=line["passage_id"], wpm=round(cpm / 5, 1), cpm=round(cpm, 1), accuracy=round(accuracy, 1),
            duration_ms=line["duration_ms"], chars=line["chars"], errors=line["errors"], created_at=when,
        )
        tx.put(BUCKET_RACES, race.id, race.to_record())
        if isinstance(line.get("id"), int):
            ids.set("races", line["id"], race.id)
        report.copied += 1
    return report


def left_races(tx: Transaction, user: User) -> None:
    """The account's races went with it: dropped here, so the move leaves none
    behind for the purge job to find."""
    tx.delete_where(BUCKET_RACES, lambda _key, record: record["user_id"] == user.id)


register_user_data_not_copied(
    "races", "a typing result belongs to the person who typed it",
    export=export_races, import_=import_races, left=left_races,
)
