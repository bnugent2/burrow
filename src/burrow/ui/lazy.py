"""Views whose widgets are built on first use instead of at application start.

Mounting every top-level view up front dominates startup time. A `LazyView` stays an empty
container until `ensure_built` runs, which happens when the user first opens it.

Rules for a lazy view:

* Build the body in `compose_body`, reading current application state each time it runs, and
  do one-time widget setup that used to live in `on_mount` in `body_built`.
* Plain attributes (flags, counters) are always available. Anything that touches child widgets
  must be decorated with `after_build` or only be reachable from the built body (event handlers).
* `after_build` methods return nothing: when the view is not built yet, the call is queued and
  runs, in call order, once the body exists.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from functools import wraps
from typing import Concatenate

from textual.app import ComposeResult
from textual.containers import Vertical


class LazyView(Vertical):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.built = False
        self.wanted = False
        self.build_lock = asyncio.Lock()

    def compose(self) -> ComposeResult:
        if self.wanted:
            yield from self.compose_body()

    def compose_body(self) -> ComposeResult:
        raise NotImplementedError

    def body_built(self) -> None:
        """Finish setting up the body once its widgets are mounted."""

    @property
    def _can_build(self) -> bool:
        # Textual's recompose is a no-op while the widget is being removed.
        return self.is_attached and not self._pruning

    async def ensure_built(self) -> None:
        async with self.build_lock:
            if self.built or not self._can_build:
                return
            self.wanted = True
            await self.recompose()
            if self._can_build:
                self.body_built()
                self.built = True


def after_build[V: LazyView, **P](
    method: Callable[Concatenate[V, P], None],
) -> Callable[Concatenate[V, P], None]:
    """Run `method` now if the view is built, otherwise once it has been built."""

    @wraps(method)
    def wrapper(self: V, *args: P.args, **kwargs: P.kwargs) -> None:
        if not self._can_build:
            return
        if self.built:
            method(self, *args, **kwargs)
            return

        async def run() -> None:
            await self.ensure_built()
            if self.built and self._can_build:
                method(self, *args, **kwargs)

        self.app.call_later(run)

    return wrapper
