"""Ajustes de acceso al chat editables desde la administración.

- Con LDAP, `anonymous_allowed`: se puede entrar sin cuenta (#30). Es de cada chatbot (#130).
- Sin LDAP, `private_sessions`: cada visitante tiene una sesión privada y temporal en lugar
  del historial compartido (#33). Es de toda la aplicación.

En ambos casos la identidad es una sesión anónima `anon:<uuid>` (ver `app.core.auth`).
"""

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AppSetting, Chatbot, utcnow
from app.services.chatbots import anonymous_access_available, check_access

ACCESS_KEY = "access"


@dataclass(frozen=True, slots=True)
class AccessConfig:
    """Ajustes de acceso a un chatbot (todos desactivados por defecto)."""

    anonymous_allowed: bool = False
    private_sessions: bool = False

    def anonymous_sessions_enabled(self, auth_mode: str) -> bool:
        """Si se puede usar el chatbot con una sesión anónima en ese modo de autenticación."""
        return self.anonymous_allowed if auth_mode == "ldap" else self.private_sessions


async def private_sessions_enabled(session: AsyncSession) -> bool:
    """Sin LDAP, si cada visitante tiene su sesión privada."""
    setting = await session.get(AppSetting, ACCESS_KEY)
    return setting is not None and setting.value.get("private_sessions") is True


async def anonymous_sessions_enabled(session: AsyncSession, auth_mode: str) -> bool:
    """Si valen las sesiones anónimas: con LDAP, si algún chatbot permite el acceso anónimo;
    sin LDAP, si hay sesiones privadas."""
    if auth_mode == "ldap":
        return await anonymous_access_available(session)
    return await private_sessions_enabled(session)


class AccessRepository:
    """Lectura y escritura de los ajustes de acceso de un chatbot (y los de la aplicación)."""

    def __init__(self, session: AsyncSession, chatbot_id: int) -> None:
        self._session = session
        self._chatbot_id = chatbot_id

    async def get(self) -> AccessConfig:
        chatbot = await self._session.get(Chatbot, self._chatbot_id)
        return AccessConfig(
            anonymous_allowed=chatbot is not None and chatbot.anonymous_allowed,
            private_sessions=await private_sessions_enabled(self._session),
        )

    async def save(self, config: AccessConfig, author: str) -> AccessConfig:
        chatbot = await self._session.get_one(Chatbot, self._chatbot_id)
        check_access(chatbot.ldap_group_dn, config.anonymous_allowed)
        if chatbot.anonymous_allowed != config.anonymous_allowed:
            chatbot.anonymous_allowed = config.anonymous_allowed
            chatbot.updated_by = author
            chatbot.updated_at = utcnow()
        value = {"private_sessions": config.private_sessions}
        setting = await self._session.get(AppSetting, ACCESS_KEY)
        if setting is None:
            self._session.add(AppSetting(key=ACCESS_KEY, value=value, updated_by=author))
        else:
            setting.value = value
            setting.updated_by = author
            setting.updated_at = utcnow()
        await self._session.flush()
        return config
