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

from dataclasses import dataclass
from datetime import datetime

from app.core.db import BUCKET_RACES, BUCKET_USERS, Record, Store
from app.models import RestoreGoneError, deleted_long_ago, from_iso, mark_deleted, to_iso, unmark_deleted, utc_now
from app.models.user_data import register_user_data_not_copied

KINDS = ("text", "code")

register_user_data_not_copied("races", "a typing result belongs to the person who typed it")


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
