"""Access gate and spend caps for a public deployment.

Every spoken turn costs real money on the owner's API key, so on a public URL the three routes
that reach a model (`/api/session`, `/api/chat`, `/api/voice`) are gated. Everything that costs
nothing to serve - the register, the early warnings, the KPIs, the CSV exports, the health
endpoint - stays open, so the project is still browsable by someone without the code.

Two separate protections, because they fail differently:

- The access code keeps crawlers and drive-by traffic out. It is not a secret: a demo code shared
  on a CV is public the moment it is read, which is exactly why it is not the thing protecting
  the bill.
- The caps bound the damage. Even with the code in hand, a visitor gets `session_turns` per call
  and everyone together gets `daily_turns` per day. That is the part that actually protects the
  card on file, so set the caps even if you skip the code.

Counting is in memory and per process. That suits one small instance (which is all this app can
run as anyway, since sessions live in memory in agent.py) and means a restart forgives the day.
"""

from __future__ import annotations

import threading
from datetime import datetime, timezone
from typing import Callable


class DemoBlocked(Exception):
    """Refused for a demo-policy reason. main.py turns this into an HTTP error."""

    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code, self.message = status_code, message


class DemoGuard:
    def __init__(self, access_code: str = "", daily_turns: int = 0, session_turns: int = 0,
                 now_fn: Callable[[], datetime] | None = None):
        self.access_code = (access_code or "").strip()
        self.daily_turns = max(0, int(daily_turns or 0))
        self.session_turns = max(0, int(session_turns or 0))
        # Injected for the same reason RiskService takes one: a limit you cannot freeze is a
        # limit you cannot test.
        self.now = now_fn or (lambda: datetime.now(timezone.utc))
        self._lock = threading.Lock()
        self._day: str | None = None
        self._used_today = 0
        self._per_session: dict[str, int] = {}

    @property
    def enabled(self) -> bool:
        """Off by default, so running locally is unchanged."""
        return bool(self.access_code or self.daily_turns or self.session_turns)

    def _roll_day(self) -> None:
        """Caller must hold the lock."""
        today = self.now().date().isoformat()
        if today != self._day:
            self._day, self._used_today, self._per_session = today, 0, {}

    def consume(self, session_id: str = "", code: str = "") -> None:
        """Check the code and reserve one model turn. Raises DemoBlocked if it is not allowed.

        Reserved up front rather than counted afterwards: a turn that fails halfway has still
        been paid for, and counting only successes would let a failing loop run free.
        """
        if self.access_code and (code or "").strip() != self.access_code:
            raise DemoBlocked(401, "This demo needs an access code.")
        with self._lock:
            self._roll_day()
            if self.daily_turns and self._used_today >= self.daily_turns:
                raise DemoBlocked(429, "The demo has used up today's budget. It resets at midnight UTC. "
                                       "The register below is still live.")
            used = self._per_session.get(session_id, 0)
            if session_id and self.session_turns and used >= self.session_turns:
                raise DemoBlocked(429, f"This call has reached its limit of {self.session_turns} turns. "
                                       "Start a new call to carry on.")
            self._used_today += 1
            if session_id:
                self._per_session[session_id] = used + 1

    def status(self) -> dict:
        """Reported by /api/health so the page can explain itself before a visitor hits a wall."""
        with self._lock:
            self._roll_day()
            return {
                "enabled": self.enabled,
                "code_required": bool(self.access_code),
                "daily_turns": self.daily_turns or None,
                "turns_used_today": self._used_today,
                "turns_left_today": max(0, self.daily_turns - self._used_today) if self.daily_turns else None,
                "session_turns": self.session_turns or None,
            }
