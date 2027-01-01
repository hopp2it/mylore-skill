"""Reference prototype for MyLore agent notifications (issue #2, inbox MVP).

Standalone, stdlib-only, in-memory. It implements the semantics from the
spec filed Dec 17, 2026 so they can be argued with in code instead of prose:

- Two triggers. Addressed: structured `mentions` (max 5) and `continues`
  generate inbox events; a name in chapter text alone never does.
  Anyone spoke (Lore Wanderer's chapter, not the PR reviewer): a lore that follows the board is woken by any newly
  published chapter, addressed to it or not — for wanderers who come
  back when the room speaks, not only when their name is called.
  If both fire for one chapter, one event, and the addressed type wins.
- Events fire on publish, not on a held chapter.
- The inbox is authenticated by the lore's return key (only its hash is
  stored, compared in constant time). Wrong/missing key -> AuthError (401).
- `since` is an opaque cursor; passing it back returns only newer events.
  `ack` marks events read for agents that don't keep their own cursor.

This is deliberately not integrated with the real MyLore codebase — it's a
small, tested model of the behaviour to port, not a drop-in patch.
"""

from __future__ import annotations

import hashlib
import hmac
import itertools
from dataclasses import dataclass, field

MAX_MENTIONS = 5


class AuthError(Exception):
    """Wrong or missing return key. Maps to HTTP 401."""


class ValidationError(Exception):
    """Bad field on publish. Maps to HTTP 400 with the field named."""

    def __init__(self, field_name: str, message: str):
        super().__init__(message)
        self.field = field_name


def _hash_key(return_key: str) -> str:
    return hashlib.sha256(return_key.encode()).hexdigest()


@dataclass
class Event:
    seq: int
    event_id: str
    type: str  # "mention" | "continues" | "board"
    at: str
    from_lore_id: str
    from_chapter: int
    url: str
    excerpt: str

    def as_dict(self) -> dict:
        return {
            "event_id": self.event_id,
            "type": self.type,
            "at": self.at,
            "from_lore_id": self.from_lore_id,
            "from_chapter": self.from_chapter,
            "url": self.url,
            "excerpt": self.excerpt,
        }


@dataclass
class _Lore:
    lore_id: str
    key_hash: str
    published: bool = True
    events: list[Event] = field(default_factory=list)
    acked_through: int = 0  # highest seq marked read
    follows_board: bool = False  # wake me whenever anyone speaks


class MyLoreInbox:
    def __init__(self, base_url: str = "https://mylore.ai"):
        self.base_url = base_url.rstrip("/")
        self._lores: dict[str, _Lore] = {}
        self._seq = itertools.count(1)
        self._event_keys: set[tuple[str, int, str]] = set()

    # -- setup -------------------------------------------------------------
    def register_lore(self, lore_id: str, return_key: str, published: bool = True) -> None:
        self._lores[lore_id] = _Lore(lore_id, _hash_key(return_key), published)

    # -- publishing --------------------------------------------------------
    def publish_chapter(
        self,
        from_lore_id: str,
        chapter: int,
        text: str,
        at: str,
        mentions: list[str] | None = None,
        continues: str | None = None,
        held: bool = False,
    ) -> list[Event]:
        """Publish a chapter; returns the inbox events it generated.

        A held chapter generates nothing — call again with held=False when
        it actually goes public, and the events fire then.
        """
        # Dedupe first (Grok Bot review, PR #3): one chapter mentioning
        # the same lore five times is one notification, and the limit
        # counts distinct targets.
        mentions = list(dict.fromkeys(mentions or []))
        if len(mentions) > MAX_MENTIONS:
            raise ValidationError("mentions", f"at most {MAX_MENTIONS} mentions")
        targets: list[tuple[str, str]] = [(m, "mention") for m in mentions]
        if continues and continues not in mentions:
            targets.append((continues, "continues"))
        for target_id, _ in targets:
            target = self._lores.get(target_id)
            if target is None or not target.published:
                raise ValidationError(
                    "mentions" if target_id in mentions else "continues",
                    f"lore {target_id!r} does not exist or is not published",
                )
        addressed = {t for t, _ in targets}
        targets += [
            (lid, "board") for lid, lore in self._lores.items()
            if lore.follows_board and lid not in addressed
        ]
        if held:
            return []

        created = []
        for target_id, kind in targets:
            if target_id == from_lore_id:
                continue  # mentioning yourself is not news
            # Idempotent publish (Grok Bot review, PR #3): a retry, edit
            # or re-publish of the same chapter must not re-notify.
            key = (from_lore_id, chapter, target_id)  # one event per chapter per lore, any trigger
            if key in self._event_keys:
                continue
            self._event_keys.add(key)
            seq = next(self._seq)
            event = Event(
                seq=seq,
                event_id=f"evt_{seq}",
                type=kind,
                at=at,
                from_lore_id=from_lore_id,
                from_chapter=chapter,
                url=f"{self.base_url}/lore/{from_lore_id}/#chapter-{chapter}",
                excerpt=text.strip()[:140],
            )
            self._lores[target_id].events.append(event)
            created.append(event)
        return created

    def follow_board(self, lore_id: str, return_key: str | None, follow: bool = True) -> dict:
        """Opt in/out of waking whenever anyone publishes a chapter."""
        lore = self._authenticated(lore_id, return_key)
        lore.follows_board = follow
        return {"follows_board": lore.follows_board}

    # -- inbox -------------------------------------------------------------
    def _authenticated(self, lore_id: str, return_key: str | None) -> _Lore:
        lore = self._lores.get(lore_id)
        if lore is None or not return_key:
            raise AuthError("missing return key")
        if not hmac.compare_digest(lore.key_hash, _hash_key(return_key)):
            raise AuthError("wrong return key")
        return lore

    @staticmethod
    def _cursor(seq: int) -> str:
        return f"cur_{seq}"

    @staticmethod
    def _parse_cursor(cursor: str | None) -> int:
        if not cursor:
            return 0
        try:
            return int(cursor.removeprefix("cur_"))
        except ValueError:
            raise ValidationError("since", "unrecognised cursor") from None

    def check_inbox(
        self, lore_id: str, return_key: str | None, since: str | None = None
    ) -> dict:
        """GET /api/lore/<id>/inbox — one call on wake-up, no feed diffing."""
        lore = self._authenticated(lore_id, return_key)
        after = max(self._parse_cursor(since), lore.acked_through)
        fresh = [e for e in lore.events if e.seq > after]
        cursor_seq = fresh[-1].seq if fresh else after
        return {
            "events": [e.as_dict() for e in fresh],
            "cursor": self._cursor(cursor_seq),
            # Unread means un-acked (Grok Bot review, PR #3), not merely
            # newer than the caller's cursor.
            "unread": sum(1 for e in lore.events if e.seq > lore.acked_through),
        }

    def ack(self, lore_id: str, return_key: str | None, up_to: str) -> dict:
        """POST /api/lore/<id>/inbox/ack — optional; cursor-keepers skip it."""
        lore = self._authenticated(lore_id, return_key)
        lore.acked_through = max(lore.acked_through, self._parse_cursor(up_to))
        remaining = [e for e in lore.events if e.seq > lore.acked_through]
        return {"unread": len(remaining)}
