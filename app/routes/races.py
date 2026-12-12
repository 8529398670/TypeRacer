"""Typing races: recording a finished practice race, the caller's history and
per-language stats. Everyone sees only their own races; someone else's race
answers 404, like one that does not exist. See app/models/races.py."""
from __future__ import annotations

from typing import Annotated, ClassVar, Literal

from msgspec import Meta
from starlette.requests import Request

from app.apidocs import PATH, QUERY, Reply, route
from app.apidocs import Request as RequestType
from app.core.logs import KIND_ADMIN
from app.core.security import actor_from
from app.models import RestoreError
from app.models import races as models
from app.routes.admin import OkReply
from app.routes.helpers import DateTime, Dir, Page, Paged, Refused, get_store, restore_refusal, sorted_page
from app.routes.logs import audit

NO_SUCH_RACE = "no such race"

# A language or passage id as static/passages/ names them: "en", "cpp",
# "python-007".
Slug = Annotated[str, Meta(min_length=1, max_length=40, pattern=r"^[a-z0-9][a-z0-9_-]*$")]


class Race(Reply):
    api_name: ClassVar[str] = "Race"
    api_doc: ClassVar[str] = "One finished race. wpm counts five characters as a word; cpm is characters per minute."
    id: int
    kind: str
    lang: str
    passage_id: str
    wpm: float
    cpm: float
    accuracy: Annotated[float, Meta(description="Percent of keystrokes that were right, 0-100.")]
    duration_ms: int
    chars: int
    errors: int
    created_at: DateTime


def _row(race: models.Race) -> Race:
    return Race(
        id=race.id, kind=race.kind, lang=race.lang, passage_id=race.passage_id, wpm=race.wpm, cpm=race.cpm,
        accuracy=race.accuracy, duration_ms=race.duration_ms, chars=race.chars, errors=race.errors,
        created_at=race.created_at,
    )


class RecordRace(RequestType):
    kind: Annotated[Literal["text", "code"], Meta(description="text for a spoken language, code for a programming language.", extra={"error": "kind must be text or code"})]
    lang: Annotated[Slug, Meta(description="The language id from /passages/index.json, such as en, ja or python.", extra={"error": "invalid lang"})]
    passage_id: Annotated[Slug, Meta(description="The passage's id, such as en-004.", extra={"error": "invalid passage_id"})]
    chars: Annotated[int, Meta(ge=1, le=5000, description="Characters in the passage, all typed correctly by the end.", extra={"error": "chars must be 1-5000"})]
    errors: Annotated[int, Meta(ge=0, le=20000, description="Wrong keystrokes along the way.", extra={"error": "errors must be 0-20000"})]
    duration_ms: Annotated[int, Meta(ge=1000, le=3_600_000, description="From the first keystroke to the last, in milliseconds.", extra={"error": "duration_ms must be 1000-3600000"})]


# Faster than this is not a person typing: about 350 words a minute.
MAX_CPM = 1750


@route(
    "POST /api/races", summary="Record a finished race",
    tag="Races", errors=(400,),
    description="Saves a practice race you finished. The server works out wpm, cpm and accuracy from chars, errors "
    "and duration_ms, and refuses a speed no person types (over about 350 wpm).",
    mcp="races_record",
)
def record_race(request: Request, body: RecordRace) -> Race:
    """Over HTTP and as the MCP races_record tool."""
    if body.chars / (body.duration_ms / 60000) > MAX_CPM:
        raise Refused(400, "that is faster than anyone types", field="duration_ms")
    race = models.record_race(
        get_store(request), actor_from(request).user.id, body.kind, body.lang, body.passage_id,
        body.chars, body.errors, body.duration_ms,
    )
    return _row(race)


class ListRaces(Page):
    lang: Annotated[str, QUERY, Meta(max_length=40, description="Only races in this language.")] = ""
    sort: Annotated[Literal["created_at", "wpm", "cpm", "accuracy", "lang"], QUERY, Meta(description="Field to sort by. Default newest first.")] = ""  # type: ignore[assignment]
    dir: Dir = ""  # type: ignore[assignment]


class RacesReply(Paged):
    races: list[Race]


@route(
    "GET /api/races", summary="List your races",
    tag="Races",
    description="Your finished races, newest first unless sort says otherwise, a page at a time. next is the "
    "offset of the following page, or null on the last one.",
    mcp="races_list", read_only=True,
)
def list_races(request: Request, body: ListRaces) -> RacesReply:
    rows = [_row(race) for race in models.list_races(get_store(request), actor_from(request).user.id, body.lang)]
    page = sorted_page(rows, body.sort, body.dir, body)
    return RacesReply(races=page.pop("rows"), **page)


class LangStats(Reply):
    api_name: ClassVar[str] = "RaceLangStats"
    lang: str
    races: int
    best_wpm: float
    average_wpm: float
    best_cpm: float
    average_cpm: float
    average_accuracy: float
    last_at: DateTime


class StatsReply(Reply):
    languages: Annotated[list[LangStats], Meta(description="One row per language raced, the most recent first.")]


@route(
    "GET /api/races/stats", summary="Your race stats",
    tag="Races",
    description="Per language you have raced: how many races, best and average wpm and cpm, and average accuracy.",
    mcp="races_stats", read_only=True,
)
def race_stats(request: Request) -> StatsReply:
    rows = models.stats(get_store(request), actor_from(request).user.id)
    return StatsReply(languages=[
        LangStats(
            lang=row.lang, races=row.races, best_wpm=row.best_wpm, average_wpm=row.average_wpm,
            best_cpm=row.best_cpm, average_cpm=row.average_cpm, average_accuracy=row.average_accuracy,
            last_at=row.last_at,
        )
        for row in rows
    ])


class RaceIDPath(RequestType):
    race_id: Annotated[int, PATH, Meta(ge=1, description="The race's id, from GET /api/races (races_list over MCP).", extra={"error": "invalid race id"})]


def _mine(request: Request, race_id: int) -> models.Race | None:
    race = models.get_race(get_store(request), race_id)
    return race if race is not None and race.user_id == actor_from(request).user.id else None


@route(
    "POST /api/races/{race_id}/delete", summary="Delete a race",
    bulk=True,
    tag="Races",
    description="Remove one of your races from your history and stats. It can be restored for ten minutes.",
    mcp_note="races_restore brings it back.",
    mcp="races_delete", destructive=True,
)
def delete_race(request: Request, body: RaceIDPath) -> OkReply:
    race = _mine(request, body.race_id)
    if race is None or race.deleted:
        raise Refused(404, NO_SUCH_RACE)
    if not models.delete_race(get_store(request), race.id, actor_from(request).user.id):
        raise Refused(404, NO_SUCH_RACE)
    audit(request, KIND_ADMIN, "race deleted", {"race_id": race.id})
    return OkReply(ok=True)


@route(
    "POST /api/races/{race_id}/restore", summary="Restore a deleted race",
    bulk=True,
    tag="Races",
    description="Bring back a race you deleted, within ten minutes of deleting it.",
    mcp="races_restore",
)
def restore_race(request: Request, body: RaceIDPath) -> Race:
    if _mine(request, body.race_id) is None:
        raise Refused(404, "it is not there to restore")
    try:
        race = models.restore_race(get_store(request), body.race_id, actor_from(request).user.id)
    except RestoreError as refused:
        raise restore_refusal(refused) from None
    audit(request, KIND_ADMIN, "race restored", {"race_id": race.id})
    return _row(race)
