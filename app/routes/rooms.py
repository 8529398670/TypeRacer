"""Multiplayer race rooms: make one, share its code, add bots, race. The rooms
themselves are in app/core/race_rooms.py; this is their HTTP and MCP face.

Anyone signed in to the same instance can see a room and join it with its
code; only its host (whoever made it, then the next person in) picks the
language, adds bots and starts a race.

A room's page keeps a stream open (GET /api/rooms/{room_id}/stream). Unlike
the app's other live screens it is sent the room itself rather than a nudge to
fetch it: racers report progress several times a second, and a fetch per
nudge per watcher would multiply that by the room's size. The event carries
exactly what GET /api/rooms/{room_id} answers, built by the same view(), less
the passage text, which the page fetches when the passage changes."""
from __future__ import annotations

import asyncio
from typing import Annotated, ClassVar, Literal

import msgspec
from msgspec import Meta
from starlette.requests import Request
from starlette.responses import Response

from app.apidocs import PATH, SESSION_ONLY, Reply, route
from app.apidocs import Request as RequestType
from app.core import race_rooms, sse
from app.core.logs import KIND_ADMIN
from app.core.security import actor_from, decrypt_cookie, manager_from, scope_from, still_signed_in
from app.models import races as race_models
from app.routes.helpers import Page, Paged, Refused, cut_page, error, get_config, get_store, run
from app.routes.logs import audit

RoomCode = Annotated[str, PATH, Meta(
    min_length=race_rooms.CODE_LENGTH, max_length=race_rooms.CODE_LENGTH, pattern=r"^[a-z0-9]+$",
    description="The room's six-character code, as in its link /play/race/<code>.", extra={"error": "invalid room"},
)]
LangID = Annotated[str, Meta(
    min_length=1, max_length=40, pattern=r"^[a-z0-9][a-z0-9_-]*$",
    description="A language id from /passages/index.json, such as en, ja or python.", extra={"error": "invalid lang"},
)]
Length = Annotated[Literal["", "short", "medium", "long"], Meta(
    description="Passage length: short, medium, long, or empty for any.", extra={"error": "invalid length"},
)]


class Racer(Reply):
    api_name: ClassVar[str] = "RoomRacer"
    key: Annotated[str, Meta(description="u<account id> for a person, b<n> for a bot.")]
    user_id: Annotated[int, Meta(description="The person's account id; 0 for a bot.")]
    name: Annotated[str, Meta(description="The person's name; empty for a bot (the page names it by level).")]
    bot: Annotated[str, Meta(description="A bot's level (easy, medium, hard, pro); empty for a person.")]
    chars: Annotated[int, Meta(description="Characters typed right so far. For a bot, as of server_now; plan has the rest.")]
    errors: int
    accuracy: Annotated[float, Meta(description="Percent of keystrokes that were right, 0-100.")]
    finished_ms: Annotated[int | None, Meta(description="Milliseconds from the start to the finish, once finished.")]
    place: Annotated[int | None, Meta(description="1 for the winner, once finished.")]
    waiting: Annotated[bool, Meta(description="Joined during a race: races from the next one.")]
    plan: Annotated[list[list[int]], Meta(description="A bot's race as [ms after start_at, characters] points to move along; empty for a person.")]


class RoomReply(Reply):
    api_name: ClassVar[str] = "Room"
    api_doc: ClassVar[str] = "A race room and everyone in it, as of server_now."
    id: str
    host_key: Annotated[str, Meta(description="The racer key of the host, who picks the language, adds bots and starts.")]
    lang: str
    kind: Annotated[str, Meta(description="text or code.")]
    length: str
    state: Annotated[str, Meta(description="lobby, countdown, racing or finished.")]
    round: Annotated[int, Meta(description="How many races this room has started.")]
    passage_id: str
    passage_chars: int
    text: Annotated[str, Meta(description="The passage. Empty in stream events: fetch the room when passage_id or round changes.")]
    start_at: Annotated[int | None, Meta(description="When the race starts, in Unix milliseconds.")]
    ends_at: Annotated[int | None, Meta(description="When the race stops waiting for slow racers, in Unix milliseconds.")]
    server_now: Annotated[int, Meta(description="The server's clock, in Unix milliseconds, to line the page's clock up with.")]
    racers: list[Racer]


def view(room: race_rooms.Room, with_text: bool = True) -> RoomReply:
    """The room as everyone sees it, read under the rooms' lock so no other
    request changes it halfway."""
    with race_rooms.ROOMS_LOCK:
        return _view(room, with_text)


def _view(room: race_rooms.Room, with_text: bool) -> RoomReply:
    now = race_rooms.now_ms()
    phase = room.phase(now)
    places = room.places(now)
    racers = []
    for racer in room.racers.values():
        chars = room.progress(racer, now)
        if racer.bot:
            accuracy = racer.bot_accuracy if racer.plan else 100.0
            errors = round(chars * (100 - accuracy) / accuracy) if accuracy else 0
        else:
            errors = racer.errors
            accuracy = round(100 * chars / (chars + errors), 1) if chars + errors else 100.0
        racers.append(Racer(
            key=racer.key, user_id=racer.user_id, name=racer.name, bot=racer.bot, chars=chars, errors=errors,
            accuracy=accuracy, finished_ms=room.finish_time(racer, now), place=places.get(racer.key),
            waiting=racer.waiting, plan=[[t, c] for t, c in racer.plan],
        ))
    return RoomReply(
        id=room.id, host_key=room.host_key, lang=room.lang.id, kind=room.lang.kind, length=room.length, state=phase,
        round=room.round, passage_id=room.passage_id, passage_chars=len(room.text), text=room.text if with_text else "",
        start_at=room.start_at, ends_at=room.ends_at, server_now=now, racers=racers,
    )


def _rooms(request: Request) -> race_rooms.Rooms:
    return request.app.state.race_rooms


def _scope(request: Request) -> str:
    return scope_from(request) or ""


def _publish(request: Request, room: race_rooms.Room | None, room_id: str) -> None:
    """Send the room to every page watching it. Handlers run in a worker
    thread, so this hands over to the event loop."""
    hubs: sse.Hubs = request.app.state.race_hubs
    key = f"{_scope(request)}/{room_id}"
    if room is None:
        message = sse.event("gone", room_id)
    else:
        message = sse.event("room", msgspec.json.encode(view(room, with_text=False)).decode("utf-8"))
    loop: asyncio.AbstractEventLoop | None = request.app.state.changes.loop
    if loop is None:
        return
    try:
        loop.call_soon_threadsafe(hubs.publish, key, message)
    except RuntimeError:
        pass


def _call(request: Request, action, *args):  # type: ignore[no-untyped-def]
    """Run a Rooms method, turning its refusal into the route's."""
    try:
        return action(_scope(request), *args)
    except race_rooms.RoomError as refused:
        raise Refused(refused.status, refused.message) from None


def _me(request: Request) -> tuple[int, str]:
    user = actor_from(request).user
    return user.id, user.display_name or user.username or f"#{user.id}"


# ---------------------------------------------------------------------------


class CreateRoom(RequestType):
    lang: LangID
    length: Length = ""


@route(
    "POST /api/rooms", summary="Open a race room",
    tag="Rooms", errors=(400, 409),
    description="Opens a room you host, with a passage in lang. Share its id: anyone signed in here can join "
    "with it. Add bots, then start the race.",
    mcp="rooms_create",
)
def create_room(request: Request, body: CreateRoom) -> RoomReply:
    user_id, name = _me(request)
    room = _call(request, _rooms(request).create, user_id, name, body.lang, body.length)
    audit(request, KIND_ADMIN, "race room opened", {"room": room.id, "lang": room.lang.id})
    return view(room)


class ListRooms(Page):
    pass


class RoomSummary(Reply):
    api_name: ClassVar[str] = "RoomSummary"
    id: str
    host: Annotated[str, Meta(description="The host's name.")]
    lang: str
    length: str
    state: str
    people: int
    bots: int


class RoomsReply(Paged):
    rooms: list[RoomSummary]


@route(
    "GET /api/rooms", summary="List open race rooms",
    tag="Rooms",
    description="Rooms here that are not in the middle of a race, newest first, a page at a time.",
    mcp="rooms_list", read_only=True,
)
def list_rooms(request: Request, body: ListRooms) -> RoomsReply:
    rows = []
    for room in _rooms(request).open_rooms(_scope(request)):
        host = room.racers.get(room.host_key)
        rows.append(RoomSummary(
            id=room.id, host=host.name if host else "", lang=room.lang.id, length=room.length, state=room.state,
            people=sum(1 for racer in room.racers.values() if not racer.bot),
            bots=sum(1 for racer in room.racers.values() if racer.bot),
        ))
    page = cut_page(rows, body)
    return RoomsReply(rooms=page.pop("rows"), **page)


class RoomPath(RequestType):
    room_id: RoomCode


@route(
    "GET /api/rooms/{room_id}", summary="A race room",
    tag="Rooms", errors=(404,),
    description="The room, its passage and everyone in it.",
    mcp="rooms_get", read_only=True,
)
def get_room(request: Request, body: RoomPath) -> RoomReply:
    return view(_call(request, _rooms(request).get, body.room_id))


@route(
    "POST /api/rooms/{room_id}/join", summary="Join a race room",
    tag="Rooms", errors=(404, 409),
    description="Join the room. During a race you join the next one. Joining a room you are in changes nothing.",
    mcp="rooms_join",
)
def join_room(request: Request, body: RoomPath) -> RoomReply:
    user_id, name = _me(request)
    room = _call(request, _rooms(request).join, body.room_id, user_id, name)
    _publish(request, room, room.id)
    return view(room)


class LeftReply(Reply):
    ok: bool
    closed: Annotated[bool, Meta(description="You were the last person in it, so the room is gone.")]


@route(
    "POST /api/rooms/{room_id}/leave", summary="Leave a race room",
    tag="Rooms", errors=(404,),
    description="Leave the room. The host's part passes to the next person; the room closes with its last person.",
    mcp="rooms_leave",
)
def leave_room(request: Request, body: RoomPath) -> LeftReply:
    user_id, _name = _me(request)
    room = _call(request, _rooms(request).leave, body.room_id, user_id)
    _publish(request, room, body.room_id)
    return LeftReply(ok=True, closed=room is None)


class RoomOptions(RequestType):
    room_id: RoomCode
    lang: LangID
    length: Length = ""


@route(
    "POST /api/rooms/{room_id}/options", summary="Change a room's language",
    tag="Rooms", errors=(400, 403, 404, 409),
    description="The host picks the language and passage length between races. A new passage is chosen.",
    mcp="rooms_options",
)
def room_options(request: Request, body: RoomOptions) -> RoomReply:
    user_id, _name = _me(request)
    room = _call(request, _rooms(request).set_options, body.room_id, user_id, body.lang, body.length)
    _publish(request, room, room.id)
    return view(room)


class AddBot(RequestType):
    room_id: RoomCode
    level: Annotated[Literal["easy", "medium", "hard", "pro"], Meta(
        description="How fast it types: easy, medium, hard or pro.", extra={"error": "invalid level"},
    )] = "medium"


@route(
    "POST /api/rooms/{room_id}/bots", summary="Add a bot to a room",
    tag="Rooms", errors=(400, 403, 404, 409),
    description="The host adds a bot racer. A room holds eight racers, bots included.",
    mcp="rooms_add_bot",
)
def add_bot(request: Request, body: AddBot) -> RoomReply:
    user_id, _name = _me(request)
    room = _call(request, _rooms(request).add_bot, body.room_id, user_id, body.level)
    _publish(request, room, room.id)
    return view(room)


class BotPath(RequestType):
    room_id: RoomCode
    bot_key: Annotated[str, PATH, Meta(
        min_length=2, max_length=8, pattern=r"^b[0-9]+$", description="The bot's racer key, such as b2.",
        extra={"error": "invalid bot"},
    )]


@route(
    "POST /api/rooms/{room_id}/bots/{bot_key}/remove", summary="Remove a bot from a room",
    tag="Rooms", errors=(403, 404, 409),
    description="The host takes a bot out, between races.",
    mcp="rooms_remove_bot",
)
def remove_bot(request: Request, body: BotPath) -> RoomReply:
    user_id, _name = _me(request)
    room = _call(request, _rooms(request).remove_bot, body.room_id, user_id, body.bot_key)
    _publish(request, room, room.id)
    return view(room)


@route(
    "POST /api/rooms/{room_id}/start", summary="Start a race",
    tag="Rooms", errors=(403, 404, 409),
    description="The host starts the countdown. A room that has raced before gets a new passage first.",
    mcp="rooms_start",
)
def start_race(request: Request, body: RoomPath) -> RoomReply:
    user_id, _name = _me(request)
    room = _call(request, _rooms(request).start, body.room_id, user_id)
    _publish(request, room, room.id)
    return view(room)


class Progress(RequestType):
    room_id: RoomCode
    chars: Annotated[int, Meta(ge=0, le=5000, description="Characters of the passage typed right so far.", extra={"error": "chars must be 0-5000"})]
    errors: Annotated[int, Meta(ge=0, le=20000, description="Wrong keystrokes so far.", extra={"error": "errors must be 0-20000"})] = 0


class SavedRace(Reply):
    api_name: ClassVar[str] = "RoomResult"
    id: int
    wpm: float
    cpm: float
    accuracy: float
    duration_ms: int


class ProgressAnswer(Reply):
    ok: bool
    finished: Annotated[bool, Meta(description="This report finished your race.")]
    result: Annotated[SavedRace | None, Meta(description="Your stored result, when this report finished your race (none for a view link).")]


@route(
    "POST /api/rooms/{room_id}/progress", summary="Report race progress",
    tag="Rooms", errors=(400, 404, 409),
    description="How far you have got, a few times a second while racing. Reaching the passage's end finishes "
    "your race and stores it with your history, timed from the start by the server.",
    mcp="rooms_progress",
)
def report_progress(request: Request, body: Progress) -> ProgressAnswer:
    user_id, _name = _me(request)
    room, finish = _call(request, _rooms(request).progress, body.room_id, user_id, body.chars, body.errors)
    _publish(request, room, room.id)
    if finish is None:
        return ProgressAnswer(ok=True, finished=False, result=None)
    stored = race_models.record_race(
        get_store(request), user_id, finish.kind, finish.lang, finish.passage_id, finish.chars, finish.errors,
        finish.duration_ms,
    )
    return ProgressAnswer(ok=True, finished=True, result=SavedRace(
        id=stored.id, wpm=stored.wpm, cpm=stored.cpm, accuracy=stored.accuracy, duration_ms=stored.duration_ms,
    ))


@route(
    "GET /api/rooms/{room_id}/stream", summary="Watch a race room",
    tag="Rooms", access=SESSION_ONLY, reply_type="text/event-stream", errors=(404,),
)
async def stream_room(request: Request, body: RoomPath) -> Response:
    """What the Race screen opens. Each "room" event is the room as GET
    /api/rooms/{room_id} answers it, without the text; "gone" means it closed.
    Every tick also tells the room the page is still there, which keeps its
    person in the lobby.

    A browser session only: EventSource cannot send an Authorization header."""
    if request.method == "HEAD":
        return Response(headers=sse.HEADERS)
    rooms, scope = _rooms(request), _scope(request)
    user_id = actor_from(request).user.id
    room = await run(_call, request, rooms.get, body.room_id)
    cfg, manager = get_config(request), manager_from(request)
    credential = decrypt_cookie(cfg, request.cookies.get(cfg.session_cookie_name, ""))
    hub = request.app.state.race_hubs.for_key(f"{scope}/{body.room_id}")
    client = hub.join()
    if client is None:
        return error(503, "too many live streams")

    async def allowed() -> bool:
        return await run(still_signed_in, manager, credential) and await run(rooms.seen, scope, body.room_id, user_id)

    opening = sse.event("room", msgspec.json.encode(view(room, with_text=False)).decode("utf-8"))
    return sse.EventStream(hub, client, allowed, opening=(sse.retry(sse.RETRY_MS), opening))
