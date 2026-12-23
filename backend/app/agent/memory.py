"""Thread-safe, bounded in-memory conversation storage isolated by session ID."""

from collections import OrderedDict
from dataclasses import dataclass
from threading import Lock
from typing import Literal

ChatRole = Literal["user", "model"]


@dataclass(frozen=True)
class ChatTurn:
    role: ChatRole
    text: str


class ConversationMemory:
    """Stores recent turns and compact verified tool context per session."""

    def __init__(
        self,
        max_messages_per_session: int = 20,
        max_sessions: int = 500,
        max_context_notes: int = 8,
    ) -> None:
        if max_messages_per_session < 1:
            raise ValueError("max_messages_per_session must be at least 1.")
        if max_sessions < 1:
            raise ValueError("max_sessions must be at least 1.")
        self._max_messages = max_messages_per_session
        self._max_sessions = max_sessions
        self._max_context_notes = max_context_notes
        self._sessions: OrderedDict[str, list[ChatTurn]] = OrderedDict()
        self._context_notes: dict[str, list[str]] = {}
        self._lock = Lock()

    def _evict_if_needed(self) -> None:
        while len(self._sessions) >= self._max_sessions:
            evicted_id, _ = self._sessions.popitem(last=False)
            self._context_notes.pop(evicted_id, None)

    def get_history(self, session_id: str) -> list[ChatTurn]:
        """Return a snapshot copy of the conversation history for a session."""
        with self._lock:
            turns = self._sessions.get(session_id)
            if turns is None:
                return []
            self._sessions.move_to_end(session_id)
            return list(turns)

    def get_context_notes(self, session_id: str) -> list[str]:
        """Return verified tool context notes recorded for a session."""
        with self._lock:
            notes = self._context_notes.get(session_id)
            if not notes:
                return []
            return list(notes)

    def append_exchange(
        self,
        session_id: str,
        user_message: str,
        model_reply: str,
        *,
        context_note: str | None = None,
    ) -> None:
        """Atomically record a completed user/model turn pair and trim excess history."""
        with self._lock:
            turns = self._sessions.get(session_id)
            if turns is None:
                self._evict_if_needed()
                turns = []
                self._sessions[session_id] = turns
            else:
                self._sessions.move_to_end(session_id)

            turns.append(ChatTurn(role="user", text=user_message))
            turns.append(ChatTurn(role="model", text=model_reply))

            if len(turns) > self._max_messages:
                del turns[:-self._max_messages]

            if context_note:
                notes = self._context_notes.setdefault(session_id, [])
                notes.append(context_note)
                if len(notes) > self._max_context_notes:
                    del notes[:-self._max_context_notes]

    def clear_session(self, session_id: str) -> None:
        """Remove all stored history and tool context for a specific session."""
        with self._lock:
            self._sessions.pop(session_id, None)
            self._context_notes.pop(session_id, None)

    def session_count(self) -> int:
        """Return the number of currently tracked sessions."""
        with self._lock:
            return len(self._sessions)
