"""Adapt Nova's persistence-aware compaction controller to novakit's port."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Awaitable, Callable
from typing import TYPE_CHECKING

from novakit.agent.llm_stream import EventData
from novakit.events import AgentEvent, AgentEventFrame
from novakit.llm import LLMProvider
from novakit.session.models import Message, SessionContext

from nova.db import get_default_data_source

if TYPE_CHECKING:
    from nova.agent.compaction import CompactionController
    from nova.db import DataSourceProtocol


Emit = Callable[[AgentEvent, EventData], Awaitable[None]]


class _ModelOverrideProvider(LLMProvider):
    """Force one model name on a wrapped provider.

    The compactor plans against the main model (its window decides when to
    compact) but summarises with this one, so the override swaps only the
    model handed to the wrapped provider's calls.
    """

    def __init__(self, inner: LLMProvider, model: str) -> None:
        self._inner = inner
        self._model = model

    async def chat(self, messages, model="gpt-4o", stream=False, tools=None, **kwargs):
        return await self._inner.chat(
            messages, model=self._model, stream=stream, tools=tools, **kwargs
        )

    def chat_stream(self, messages, model="gpt-4o", tools=None, **kwargs):
        return self._inner.chat_stream(
            messages, model=self._model, tools=tools, **kwargs
        )

    async def count_tokens(self, text: str, model: str | None = None) -> int:
        return await self._inner.count_tokens(text, model)


class NovaCompactor:
    """Resolve Nova's database lazily and delegate to its existing controller."""

    def __init__(
        self,
        controller: CompactionController,
        data_source: DataSourceProtocol | None = None,
        *,
        llm: LLMProvider | None = None,
        model: str = "",
    ) -> None:
        """Bind the controller and an optional cheap summary route.

        Args:
            controller: Nova's compaction controller (plans on the main route).
            data_source: Persistent store, resolved lazily when omitted.
            llm: Provider to summarise with; None summarises with the
                caller's provider. A different provider instance than the
                caller's is what makes a cross-provider route work.
            model: Model the summary call is asked for; empty keeps the
                name the controller passes.
        """
        self._controller = controller
        self._data_source = data_source
        self._llm = llm
        self._model = model

    @property
    def compacted(self) -> bool:
        """Whether the last delegated pass changed history."""
        return self._controller.compacted

    @property
    def force_next(self) -> bool:
        """Whether the next delegated pass must ignore token pressure."""
        return self._controller.force_next

    @force_next.setter
    def force_next(self, value: bool) -> None:
        self._controller.force_next = value

    async def maybe_compact(
        self,
        messages: list[Message | dict[str, object]],
        session: SessionContext | dict[str, object] | None,
        llm: LLMProvider,
        emit: Emit,
        tools: list[dict[str, object]] | None = None,
    ) -> AsyncGenerator[AgentEventFrame, None]:
        """Run compaction with Nova's explicit or default persistent store.

        Args:
            messages: Current visible session history.
            session: Active session context or persisted row.
            llm: Provider used to generate a summary.
            emit: Event callback for context and compaction frames.
            tools: Tool schemas forwarded to the summary request.

        Yields:
            The controller's context and compaction event frames.
        """
        data_source = self._data_source or await get_default_data_source()
        effective_llm = self._llm or llm
        if self._model and self._model != getattr(llm, "model", ""):
            effective_llm = _ModelOverrideProvider(effective_llm, self._model)
        async for frame in self._controller.maybe_compact(
            messages,
            session,
            data_source,
            effective_llm,
            emit,
            tools=tools,
        ):
            yield frame


__all__ = ["NovaCompactor"]
