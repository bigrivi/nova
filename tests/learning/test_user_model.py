import pytest

from nova.learning.skill_extractor import EditSignal, TurnContext
from nova.learning.user_model import Preference, UserModel, UserProfile


class _MockLLM:
    """Reply with a fixed extraction payload."""

    def __init__(self, reply: str) -> None:
        self.reply = reply

    async def chat_stream(self, messages, model="gpt-4o", **kw):
        from novakit.llm.provider import Done, TextDelta

        yield TextDelta(content=self.reply)
        yield Done(content=self.reply)


class _FailingLLM:
    async def chat_stream(self, messages, model="gpt-4o", **kw):
        raise RuntimeError("boom")
        yield


def _turn(**kw) -> TurnContext:
    base = {
        "session_id": "s1",
        "messages": [{"role": "user", "content": "use tabs please"}],
        "tool_call_count": 5,
        "user_id": "u1",
        "edits": [EditSignal(path="a.py", old_text="x = 1\n", new_text="x\t= 1\n")],
    }
    base.update(kw)
    return TurnContext(**base)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_load_missing_returns_empty(tmp_path):
    um = UserModel(str(tmp_path / "test.db"))
    await um.connect()
    profile = await um.load("u1")
    assert profile.user_id == "u1"
    assert profile.preferences == []
    await um.close()


@pytest.mark.asyncio
async def test_update_without_llm_is_noop(tmp_path):
    um = UserModel(str(tmp_path / "test.db"))
    await um.connect()
    turn = _turn()
    await um.update("u1", turn)
    profile = await um.load("u1")
    assert profile.preferences == []
    await um.close()


@pytest.mark.asyncio
async def test_update_without_edits_is_noop(tmp_path):
    llm = _MockLLM('{"preferences": ["uses tabs"]}')
    um = UserModel(str(tmp_path / "test.db"), llm=llm)  # type: ignore[arg-type]
    await um.connect()
    await um.update("u1", _turn(edits=[]))
    profile = await um.load("u1")
    assert profile.preferences == []
    await um.close()


@pytest.mark.asyncio
async def test_update_persists_llm_preferences(tmp_path):
    llm = _MockLLM(
        '{"preferences": ["uses tabs", "dislikes added comments", "uses tabs"]}'
    )
    um = UserModel(str(tmp_path / "test.db"), llm=llm)  # type: ignore[arg-type]
    await um.connect()
    await um.update("u1", _turn())
    profile = await um.load("u1")
    assert [p.text for p in profile.preferences] == [
        "uses tabs",
        "dislikes added comments",
    ]
    await um.close()


@pytest.mark.asyncio
async def test_update_dedupes_against_stored(tmp_path):
    llm = _MockLLM('{"preferences": ["uses tabs", "new pref"]}')
    um = UserModel(str(tmp_path / "test.db"), llm=llm)  # type: ignore[arg-type]
    await um.connect()
    first = await um.load("u1")
    first.preferences = [Preference(text="uses tabs")]
    await um._save("u1", first)
    await um.update("u1", _turn())
    profile = await um.load("u1")
    assert [p.text for p in profile.preferences] == ["uses tabs", "new pref"]
    # The repeat observation raised evidence rather than duplicating.
    assert profile.preferences[0].evidence == 2
    await um.close()


@pytest.mark.asyncio
async def test_update_llm_error_is_noop(tmp_path):
    um = UserModel(str(tmp_path / "test.db"), llm=_FailingLLM())  # type: ignore[arg-type]
    await um.connect()
    await um.update("u1", _turn())
    profile = await um.load("u1")
    assert profile.preferences == []
    await um.close()


@pytest.mark.asyncio
async def test_update_empty_preferences_is_noop(tmp_path):
    llm = _MockLLM('{"preferences": []}')
    um = UserModel(str(tmp_path / "test.db"), llm=llm)  # type: ignore[arg-type]
    await um.connect()
    await um.update("u1", _turn())
    profile = await um.load("u1")
    assert profile.preferences == []
    await um.close()


@pytest.mark.asyncio
async def test_render_bounded(tmp_path):
    um = UserModel(str(tmp_path / "test.db"))
    profile = UserProfile(user_id="u1", preferences=[Preference(text="a" * 600)])
    text = um.render(profile)
    assert len(text) <= 500


def test_render_includes_preferences():
    from nova.learning.user_model import UserModel, UserProfile

    um = UserModel(":memory:")
    profile = UserProfile(
        user_id="u1",
        preferences=[Preference(text="Python"), Preference(text="pandas")],
    )
    text = um.render(profile)
    assert "Python" in text
    assert "pandas" in text
    assert "[User model]" in text


def test_render_empty_profile_is_empty():
    from nova.learning.user_model import UserModel, UserProfile

    um = UserModel(":memory:")
    assert um.render(UserProfile(user_id="u1")) == ""
