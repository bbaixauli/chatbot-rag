"""Ajustes de acceso al chat editables desde la administración.

- Con LDAP, `anonymous_allowed`: se puede entrar sin cuenta (#30). Es de cada chatbot (#130);
  aquí, del predeterminado.
- Sin LDAP, `private_sessions`: cada visitante tiene una sesión privada y temporal en lugar
  del historial compartido (#33). Es de toda la aplicación.

En ambos casos la identidad es una sesión anónima `anon:<uuid>` (ver `app.core.auth`).
"""

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import DEFAULT_CHATBOT_ID, AppSetting, Chatbot, utcnow

ACCESS_KEY = "access"


@dataclass(frozen=True, slots=True)
class AccessConfig:
    """Ajustes de acceso (todos desactivados por defecto)."""

    anonymous_allowed: bool = False
    private_sessions: bool = False

    def anonymous_sessions_enabled(self, auth_mode: str) -> bool:
        """Si valen las sesiones anónimas en el modo de autenticación indicado."""
        return self.anonymous_allowed if auth_mode == "ldap" else self.private_sessions


class AccessRepository:
    """Lectura y escritura de los ajustes de acceso."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self) -> AccessConfig:
        setting = await self._session.get(AppSetting, ACCESS_KEY)
        chatbot = await self._session.get(Chatbot, DEFAULT_CHATBOT_ID)
        return AccessConfig(
            anonymous_allowed=chatbot is not None and chatbot.anonymous_allowed,
            private_sessions=setting is not None and setting.value.get("private_sessions") is True,
        )

    async def save(self, config: AccessConfig, author: str) -> AccessConfig:
        chatbot = await self._session.get_one(Chatbot, DEFAULT_CHATBOT_ID)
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
