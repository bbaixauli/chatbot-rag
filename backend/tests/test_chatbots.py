"""Cada chatbot tiene su prompt, su inicio y su widget (#130)."""

import pytest
from fastapi import FastAPI
from sqlalchemy import func, select

from app.db.models import DEFAULT_CHATBOT_ID, AppSetting, Chatbot
from app.services.access import AccessConfig, AccessRepository
from app.services.appearance import Logo
from app.services.chat_config import ChatConfig, ChatConfigRepository
from app.services.prompts import PromptRepository
from app.services.widget import WidgetConfig, WidgetRepository


@pytest.fixture
async def other(app: FastAPI) -> int:
    async with app.state.sessionmaker() as session:
        chatbot = Chatbot(slug="otro", title="Otro", updated_by="test")
        session.add(chatbot)
        await session.commit()
        return chatbot.id


async def test_prompts_are_independent(app: FastAPI, other: int) -> None:
    async with app.state.sessionmaker() as session:
        default = PromptRepository(session, "Inicial", DEFAULT_CHATBOT_ID)
        second = PromptRepository(session, "Inicial", other)
        mine = await default.save("Mío", "admin")
        # El más reciente de otro chatbot no es el vigente de este.
        theirs = await second.save("Suyo", "admin")

        assert (await default.current()).content == "Mío"
        assert (await second.current()).content == "Suyo"
        assert [v.id for v in await default.list_versions()] == [mine.id]
        assert await default.get(theirs.id) is None
        assert await second.get(theirs.id) is theirs


async def test_start_and_widget_are_independent(app: FastAPI, other: int) -> None:
    async with app.state.sessionmaker() as session:
        await ChatConfigRepository(session, other).save(ChatConfig("Hola", ["¿Qué?"]), "admin")
        widgets = WidgetRepository(session, other)
        await widgets.save(WidgetConfig(enabled=True, allowed_origins=("https://a.org",)), "admin")
        await widgets.save_icon(Logo(content_type="image/png", data=b"x"), "admin")
        await session.commit()
    async with app.state.sessionmaker() as session:
        default = WidgetRepository(session, DEFAULT_CHATBOT_ID)
        assert await ChatConfigRepository(session, DEFAULT_CHATBOT_ID).get() == ChatConfig()
        assert await default.get() == WidgetConfig()
        assert await default.get_icon() is None
        assert (await ChatConfigRepository(session, other).get()).welcome_message == "Hola"
        assert (await WidgetRepository(session, other).get()).allows("https://a.org")
        assert await WidgetRepository(session, other).delete_icon() is True
        await session.commit()
        # Sin icono es nulo de verdad (no el `null` de JSON).
        without = select(func.count()).where(Chatbot.widget_icon.is_(None))
        assert await session.scalar(without) == 2


async def test_anonymous_access_is_stored_in_the_chatbot(app: FastAPI) -> None:
    async with app.state.sessionmaker() as session:
        config = AccessConfig(anonymous_allowed=True, private_sessions=True)
        await AccessRepository(session, DEFAULT_CHATBOT_ID).save(config, "admin")
        await session.commit()
    async with app.state.sessionmaker() as session:
        assert await AccessRepository(session, DEFAULT_CHATBOT_ID).get() == config
        assert (await session.get_one(Chatbot, DEFAULT_CHATBOT_ID)).anonymous_allowed is True
        setting = await session.get_one(AppSetting, "access")
        assert setting.value == {"private_sessions": True}
