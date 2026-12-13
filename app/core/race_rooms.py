"""Multiplayer race rooms, kept in memory.

A room is a few people (and bots) racing the same passage at the same moment.
It lives only as long as people use it, so it is not a stored record: a
restart ends every room, the way it ends every open page's stream. Finished
races are stored like practice races (app/models/races.py), one per person.

Rooms are keyed by scope: someone in one instance can never find, join or hear
a room of another, even with its code.

The server owns everything that decides a race: the passage, when it starts,
how far each racer is, who finished when, and the bots. A bot's whole race is
planned when the race starts (plan_bot), and every page draws it from the same
plan, so bots move identically for everyone without the server sending a
message per bot step.

Handlers run in worker threads, so every change goes through one lock.
"""
from __future__ import annotations

import json
import random
import secrets
import threading
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

# A room code: six characters with nothing that reads two ways (no 0/o, 1/l/i).
CODE_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
CODE_LENGTH = 6

MAX_RACERS = 8
MAX_ROOMS_PER_SCOPE = 50
# The 3-2-1 every page shows, plus a moment for the passage to arrive.
COUNTDOWN_MS = 4000
# A room nobody has touched for this long is gone.
ROOM_IDLE_SECONDS = 30 * 60
# Someone whose page stopped checking in (closed tab) leaves the lobby after
# this long. The stream checks in every 15 seconds.
LOBBY_AWAY_SECONDS = 45
# The slowest a race waits for: 10 wpm (50 characters a minute), at least one
# minute, at most ten.
SLOWEST_CPM = 50
MIN_RACE_MS = 60_000
MAX_RACE_MS = 600_000
# Faster than this is not a person typing: about 350 words a minute. The same
# limit as a recorded practice race.
MAX_CPM = 1750

LENGTHS = ("", "short", "medium", "long")
# Characters at most for short and medium, as static/js/passages.js counts.
LENGTH_LIMITS = {"wpm": (150, 300), "cpm": (50, 100)}

# Bot speeds in characters a minute, by the language's unit. A cpm language
# (ja, zh, ko) packs more into a character, so its bots type fewer.
BOT_LEVELS = ("easy", "medium", "hard", "pro")
BOT_CPM = {
    "wpm": {"easy": 175, "medium": 300, "hard": 425, "pro": 575},
    "cpm": {"easy": 60, "medium": 110, "hard": 170, "pro": 240},
}

# Every room's one lock, reentrant so a route can read a room (view) while
# nothing else changes it.
ROOMS_LOCK = threading.RLock()

STATE_LOBBY = "lobby"
STATE_COUNTDOWN = "countdown"
STATE_RACING = "racing"
STATE_FINISHED = "finished"


class RoomError(Exception):
    """A refusal: status is the HTTP status the route answers with."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def now_ms() -> int:
    return int(time.time() * 1000)


# ---------------------------------------------------------------------------
# passages: the same static files the page reads
# ---------------------------------------------------------------------------


@dataclass
class Language:
    id: str
    kind: str
    unit: str


class Passages:
    """Reads static/passages/ once per language, like the page's Passages."""

    def __init__(self, root: Path) -> None:
        self.root = root / "passages"
        self._languages: dict[str, Language] | None = None
        self._texts: dict[str, list[tuple[str, str]]] = {}
        self._lock = threading.Lock()

    def languages(self) -> dict[str, Language]:
        with self._lock:
            if self._languages is None:
                index = json.loads((self.root / "index.json").read_text(encoding="utf-8"))
                self._languages = {
                    lang["id"]: Language(lang["id"], lang["kind"], lang.get("unit", "wpm"))
                    for lang in index["languages"]
                }
            return self._languages

    def language(self, lang_id: str) -> Language | None:
        return self.languages().get(lang_id)

    def passages(self, lang: Language) -> list[tuple[str, str]]:
        with self._lock:
            if lang.id not in self._texts:
                path = self.root / lang.kind / f"{lang.id}.json"
                data = json.loads(path.read_text(encoding="utf-8"))
                self._texts[lang.id] = [(item["id"], unicodedata.normalize("NFC", item["text"])) for item in data["passages"]]
            return self._texts[lang.id]

    def length_of(self, lang: Language, text: str) -> str:
        short, medium = LENGTH_LIMITS.get(lang.unit, LENGTH_LIMITS["wpm"])
        if len(text) <= short:
            return "short"
        if len(text) <= medium:
            return "medium"
        return "long"

    def pick(self, lang: Language, length: str, not_id: str = "") -> tuple[str, str]:
        """A random passage of the wanted length ("" is any), other than
        not_id when there is a choice."""
        every = self.passages(lang)
        fits = [item for item in every if not length or self.length_of(lang, item[1]) == length] or every
        fresh = [item for item in fits if item[0] != not_id] if len(fits) > 1 else fits
        return random.choice(fresh)


# ---------------------------------------------------------------------------
# bots
# ---------------------------------------------------------------------------


def plan_bot(total: int, cpm: float, rng: random.Random) -> list[tuple[int, int]]:
    """A bot's whole race as (ms after the start, characters done) points.
    The page moves the bot along straight lines between them. Speed wobbles
    from stretch to stretch, and now and then it stops for a moment, the way
    a person fixing a typo does."""
    per_ms = cpm / 60000
    t = rng.uniform(250, 700)
    done = 0
    points = [(0, 0), (round(t), 0)]
    while done < total:
        if rng.random() < 0.12:
            t += rng.uniform(300, 1000)
            points.append((round(t), done))
        speed = per_ms * rng.uniform(0.8, 1.2)
        step = max(1, min(total - done, round(speed * rng.uniform(700, 1500))))
        t += step / speed
        done += step
        points.append((round(t), done))
    return points


def plan_at(plan: list[tuple[int, int]], elapsed: int) -> int:
    """Characters done elapsed ms after the start."""
    if not plan:
        return 0
    if elapsed >= plan[-1][0]:
        return plan[-1][1]
    for (t0, c0), (t1, c1) in zip(plan, plan[1:]):
        if t0 <= elapsed < t1:
            return c0 + int((c1 - c0) * (elapsed - t0) / (t1 - t0)) if t1 > t0 else c1
    return 0


# ---------------------------------------------------------------------------
# rooms
# ---------------------------------------------------------------------------


@dataclass
class Racer:
    key: str  # "u12" for account 12, "b3" for a bot
    user_id: int = 0
    name: str = ""
    bot: str = ""  # the bot's level; "" for a person
    chars: int = 0
    errors: int = 0
    finished_ms: int | None = None
    # Joined while a race was on: races from the next one.
    waiting: bool = False
    plan: list[tuple[int, int]] = field(default_factory=list)
    bot_accuracy: float = 100.0
    seen: float = field(default_factory=time.monotonic)


@dataclass
class Room:
    id: str
    scope: str
    host_key: str
    lang: Language
    length: str
    passage_id: str = ""
    text: str = ""
    state: str = STATE_LOBBY
    round: int = 0
    start_at: int | None = None
    ends_at: int | None = None
    racers: dict[str, Racer] = field(default_factory=dict)
    next_bot: int = 1
    touched: float = field(default_factory=time.monotonic)

    def phase(self, now: int) -> str:
        """The state as of now: a countdown turns into a race at start_at, and
        a race ends when every person racing has finished or time runs out."""
        if self.state == STATE_COUNTDOWN and self.start_at is not None and now >= self.start_at:
            self.state = STATE_RACING
        if self.state == STATE_RACING:
            people = [racer for racer in self.racers.values() if not racer.bot and not racer.waiting]
            if (self.ends_at is not None and now >= self.ends_at) or all(racer.finished_ms is not None for racer in people):
                self.state = STATE_FINISHED
        return self.state

    def elapsed(self, now: int) -> int:
        return 0 if self.start_at is None else max(0, now - self.start_at)

    def progress(self, racer: Racer, now: int) -> int:
        if racer.bot and self.start_at is not None and self.state != STATE_LOBBY:
            return plan_at(racer.plan, self.elapsed(now))
        return racer.chars

    def finish_time(self, racer: Racer, now: int) -> int | None:
        """When racer finished, in ms after the start: a bot from its plan,
        once the race has got that far."""
        if racer.bot:
            if racer.waiting or not racer.plan or self.start_at is None or self.state == STATE_LOBBY:
                return None
            end = racer.plan[-1][0]
            return end if self.elapsed(now) >= end else None
        return racer.finished_ms

    def places(self, now: int) -> dict[str, int]:
        done = sorted(
            ((t, key) for key, racer in self.racers.items() if (t := self.finish_time(racer, now)) is not None),
        )
        return {key: place for place, (_t, key) in enumerate(done, start=1)}


@dataclass
class Finish:
    """What a person's finishing line returns: enough to store the race."""
    kind: str
    lang: str
    passage_id: str
    chars: int
    errors: int
    duration_ms: int


class Rooms:
    def __init__(self, passages: Passages) -> None:
        self.passages = passages
        self.rooms: dict[tuple[str, str], Room] = {}
        self.lock = ROOMS_LOCK

    # -- finding --------------------------------------------------------------

    def _prune(self) -> None:
        now = time.monotonic()
        for key, room in list(self.rooms.items()):
            if now - room.touched > ROOM_IDLE_SECONDS:
                del self.rooms[key]
                continue
            if room.state in (STATE_LOBBY, STATE_FINISHED):
                for racer in list(room.racers.values()):
                    if not racer.bot and now - racer.seen > LOBBY_AWAY_SECONDS:
                        self._remove(room, racer.key)
                if key in self.rooms and not any(not racer.bot for racer in room.racers.values()):
                    del self.rooms[key]

    def _room(self, scope: str, room_id: str) -> Room:
        room = self.rooms.get((scope, room_id))
        if room is None:
            raise RoomError(404, "no such room")
        room.touched = time.monotonic()
        return room

    def get(self, scope: str, room_id: str) -> Room:
        with self.lock:
            self._prune()
            room = self._room(scope, room_id)
            room.phase(now_ms())
            return room

    def open_rooms(self, scope: str) -> list[Room]:
        """Rooms in scope that are waiting for racers, newest first."""
        with self.lock:
            self._prune()
            now = now_ms()
            found = [room for (room_scope, _id), room in self.rooms.items() if room_scope == scope and room.phase(now) != STATE_RACING]
            return sorted(found, key=lambda room: room.touched, reverse=True)

    def seen(self, scope: str, room_id: str, user_id: int) -> bool:
        """The page of user_id is still there, watching the room: keeps them
        in its lobby. False once the room is gone, which ends the stream."""
        with self.lock:
            room = self.rooms.get((scope, room_id))
            if room is None:
                return False
            racer = room.racers.get(f"u{user_id}")
            if racer is not None:
                racer.seen = time.monotonic()
            return True

    # -- people ----------------------------------------------------------------

    def create(self, scope: str, user_id: int, name: str, lang_id: str, length: str) -> Room:
        lang = self._language(lang_id)
        if length not in LENGTHS:
            raise RoomError(400, "invalid length")
        with self.lock:
            self._prune()
            if sum(1 for room_scope, _id in self.rooms if room_scope == scope) >= MAX_ROOMS_PER_SCOPE:
                raise RoomError(409, "too many rooms are open; try again later")
            while True:
                room_id = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
                if (scope, room_id) not in self.rooms:
                    break
            racer = Racer(key=f"u{user_id}", user_id=user_id, name=name)
            room = Room(id=room_id, scope=scope, host_key=racer.key, lang=lang, length=length)
            room.racers[racer.key] = racer
            self._new_passage(room)
            self.rooms[(scope, room_id)] = room
            return room

    def join(self, scope: str, room_id: str, user_id: int, name: str) -> Room:
        with self.lock:
            self._prune()
            room = self._room(scope, room_id)
            key = f"u{user_id}"
            racer = room.racers.get(key)
            if racer is not None:
                racer.seen = time.monotonic()
                racer.name = name
                return room
            if len(room.racers) >= MAX_RACERS:
                raise RoomError(409, "this room is full")
            racing = room.phase(now_ms()) in (STATE_COUNTDOWN, STATE_RACING)
            room.racers[key] = Racer(key=key, user_id=user_id, name=name, waiting=racing)
            return room

    def leave(self, scope: str, room_id: str, user_id: int) -> Room | None:
        """The room as it is now, or None when the last person left and it
        went with them."""
        with self.lock:
            room = self._room(scope, room_id)
            key = f"u{user_id}"
            if key not in room.racers:
                raise RoomError(404, "you are not in this room")
            self._remove(room, key)
            if not any(not racer.bot for racer in room.racers.values()):
                del self.rooms[(scope, room_id)]
                return None
            return room

    def _remove(self, room: Room, key: str) -> None:
        room.racers.pop(key, None)
        if room.host_key == key:
            people = [racer for racer in room.racers.values() if not racer.bot]
            if people:
                room.host_key = people[0].key

    # -- the host's choices ---------------------------------------------------

    def _host_room(self, scope: str, room_id: str, user_id: int) -> Room:
        room = self._room(scope, room_id)
        if room.host_key != f"u{user_id}":
            raise RoomError(403, "only the host can do that")
        return room

    def set_options(self, scope: str, room_id: str, user_id: int, lang_id: str, length: str) -> Room:
        lang = self._language(lang_id)
        if length not in LENGTHS:
            raise RoomError(400, "invalid length")
        with self.lock:
            room = self._host_room(scope, room_id, user_id)
            if room.phase(now_ms()) in (STATE_COUNTDOWN, STATE_RACING):
                raise RoomError(409, "wait for this race to end")
            room.lang, room.length = lang, length
            self._new_passage(room)
            self._reset(room)
            return room

    def add_bot(self, scope: str, room_id: str, user_id: int, level: str) -> Room:
        if level not in BOT_LEVELS:
            raise RoomError(400, "invalid level")
        with self.lock:
            room = self._host_room(scope, room_id, user_id)
            if len(room.racers) >= MAX_RACERS:
                raise RoomError(409, "this room is full")
            key = f"b{room.next_bot}"
            room.next_bot += 1
            racing = room.phase(now_ms()) in (STATE_COUNTDOWN, STATE_RACING)
            room.racers[key] = Racer(key=key, bot=level, waiting=racing)
            return room

    def remove_bot(self, scope: str, room_id: str, user_id: int, bot_key: str) -> Room:
        with self.lock:
            room = self._host_room(scope, room_id, user_id)
            racer = room.racers.get(bot_key)
            if racer is None or not racer.bot:
                raise RoomError(404, "no such bot")
            if room.phase(now_ms()) in (STATE_COUNTDOWN, STATE_RACING):
                raise RoomError(409, "wait for this race to end")
            del room.racers[bot_key]
            return room

    def start(self, scope: str, room_id: str, user_id: int) -> Room:
        """Counts down to a race. A room that has raced gets a new passage."""
        with self.lock:
            room = self._host_room(scope, room_id, user_id)
            now = now_ms()
            if room.phase(now) in (STATE_COUNTDOWN, STATE_RACING):
                raise RoomError(409, "a race is already on")
            if room.round > 0:
                self._new_passage(room)
            self._reset(room)
            room.round += 1
            room.state = STATE_COUNTDOWN
            room.start_at = now + COUNTDOWN_MS
            total = len(room.text)
            limit = min(MAX_RACE_MS, max(MIN_RACE_MS, round(total / SLOWEST_CPM * 60000)))
            room.ends_at = room.start_at + limit
            rng = random.Random(secrets.randbits(64))
            for racer in room.racers.values():
                if racer.bot:
                    cpm = BOT_CPM.get(room.lang.unit, BOT_CPM["wpm"])[racer.bot]
                    racer.plan = plan_bot(total, cpm, rng)
                    racer.bot_accuracy = round(rng.uniform(92, 99.5), 1)
            return room

    # -- racing --------------------------------------------------------------

    def progress(self, scope: str, room_id: str, user_id: int, chars: int, errors: int) -> tuple[Room, Finish | None]:
        """Where a person has got to. chars is the characters typed right so
        far. Returns the finish to store when this is the one that ends their
        race."""
        with self.lock:
            room = self._room(scope, room_id)
            racer = room.racers.get(f"u{user_id}")
            if racer is None:
                raise RoomError(404, "you are not in this room")
            now = now_ms()
            if room.phase(now) != STATE_RACING or racer.waiting:
                raise RoomError(409, "no race is on for you")
            if racer.finished_ms is not None:
                return room, None
            total = len(room.text)
            if chars > total:
                raise RoomError(400, "chars is past the end of the passage")
            elapsed = room.elapsed(now)
            if chars > 0 and (elapsed < 1000 or chars / (elapsed / 60000) > MAX_CPM):
                raise RoomError(400, "that is faster than anyone types")
            racer.seen = time.monotonic()
            racer.chars = chars
            racer.errors = max(racer.errors, errors)
            if chars < total:
                return room, None
            racer.finished_ms = elapsed
            room.phase(now)
            return room, Finish(room.lang.kind, room.lang.id, room.passage_id, total, racer.errors, elapsed)

    # -- inside the lock ------------------------------------------------------

    def _language(self, lang_id: str) -> Language:
        lang = self.passages.language(lang_id)
        if lang is None:
            raise RoomError(400, "invalid lang")
        return lang

    def _new_passage(self, room: Room) -> None:
        room.passage_id, room.text = self.passages.pick(room.lang, room.length, room.passage_id)

    def _reset(self, room: Room) -> None:
        room.state = STATE_LOBBY
        room.start_at = room.ends_at = None
        for racer in room.racers.values():
            racer.chars = racer.errors = 0
            racer.finished_ms = None
            racer.waiting = False
            racer.plan = []
