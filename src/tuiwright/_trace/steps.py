"""Remembers what a test did, for the report written when it fails."""

from __future__ import annotations

import functools
import time
from collections import deque
from collections.abc import Awaitable, Callable, Coroutine
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Concatenate, Final, ParamSpec, TypeVar

if TYPE_CHECKING:
    from tuiwright.screen import Screen
    from tuiwright.session import TuiSession

P = ParamSpec("P")
T = TypeVar("T")

_MAX_STEPS: Final = 1000
_MAX_ARGUMENT: Final = 200

# Set while a step runs, so the calls it makes itself aren't listed too.
_inside: ContextVar[bool] = ContextVar("tuiwright_inside_step", default=False)


@dataclass
class Step:
    """One call the test made, and the screen it led to."""

    call: str
    started: float  # seconds since the session was created
    duration: float = 0.0
    error: str | None = None
    screen: Screen | None = None


@dataclass
class StepLog:
    steps: deque[Step] = field(default_factory=lambda: deque(maxlen=_MAX_STEPS))
    dropped: int = 0
    epoch: float = field(default_factory=time.monotonic)

    async def run(
        self,
        name: str,
        args: list[Any],
        kwargs: dict[str, Any],
        call: Callable[[], Awaitable[T]],
        screen: Callable[[], Screen],
    ) -> T:
        if _inside.get():
            return await call()
        # The app reacts after an action returns, so what an action led to is
        # the screen when the next one starts.
        self.settle(screen())
        started = time.monotonic()
        step = Step(_format_call(name, args, kwargs), started - self.epoch)
        self.dropped += len(self.steps) == _MAX_STEPS
        self.steps.append(step)
        token = _inside.set(True)
        try:
            return await call()
        except BaseException as error:
            step.error = f"{type(error).__name__}: {error}"
            raise
        finally:
            _inside.reset(token)
            step.duration = time.monotonic() - started
            step.screen = screen()

    def settle(self, screen: Screen) -> None:
        if self.steps:
            self.steps[-1].screen = screen


def step(
    method: Callable[Concatenate[TuiSession, P], Coroutine[Any, Any, T]],
) -> Callable[Concatenate[TuiSession, P], Coroutine[Any, Any, T]]:
    """Log calls to a session method."""

    @functools.wraps(method)
    async def wrapper(self: TuiSession, *args: P.args, **kwargs: P.kwargs) -> T:
        return await self._traced(
            method.__name__, list(args), lambda: method(self, *args, **kwargs), kwargs
        )

    return wrapper


def _format_call(name: str, args: list[Any], kwargs: dict[str, Any]) -> str:
    from tuiwright.locator import Locator

    shown = [a.description if isinstance(a, Locator) else _shorten(repr(a)) for a in args]
    # Environments can hold credentials, and reports get shared.
    shown += [f"{k}={'…' if k == 'env' else _shorten(repr(v))}" for k, v in kwargs.items()]
    return f"{name}({', '.join(shown)})"


def _shorten(text: str) -> str:
    return text if len(text) <= _MAX_ARGUMENT else text[: _MAX_ARGUMENT - 1] + "…"
