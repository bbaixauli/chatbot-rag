"""Punto de entrada de la API."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette.middleware.sessions import SessionMiddleware

from app.api import (
    admin,
    admin_chatbots,
    appearance,
    auth,
    categories,
    chat,
    chatbots,
    config_models,
    config_transfer,
    conversations,
    documents,
    health,
    sources,
    widget,
)
from app.api import audit as audit_api
from app.api import config as config_api
from app.api import dashboard as dashboard_api
from app.api import status as status_api
from app.core.auth import SessionExpiryMiddleware
from app.core.config import APP_TITLE, MAX_SESSION_SECONDS, Settings, get_settings
from app.core.ldap_auth import ConfigurableLdap
from app.core.logging import RequestContextMiddleware, apply_log_level, configure_logging
from app.core.rate_limit import RateLimiter
from app.core.widget_cors import WidgetCorsMiddleware
from app.db.session import DATABASE_NOT_READY, build_engine, build_sessionmaker
from app.services import audit, dashboard, uploads, web_refresh
from app.services.audit import AuditDeps
from app.services.backends import (
    build_file_store,
    build_task_runner,
    build_vector_store,
    close_vector_store,
)
from app.services.documents import DocumentService
from app.services.embeddings import ConfigurableEmbeddings
from app.services.files import FileStoreError
from app.services.health import HealthChecker
from app.services.llm import ConfigurableLLM
from app.services.rag import Retriever
from app.services.runtime_config import ConfigStore
from app.services.sources import sync as sources_sync
from app.services.sources.sync import SourceSync
from app.services.token_estimates import TokenCalibration
from app.services.tokenizer import ConfigurableTokenizer
from app.services.widget import WidgetSigner

logger = logging.getLogger(__name__)

API_PREFIX = "/api/v1"


def session_max_age(app: FastAPI, settings: Settings) -> int:
    """Duración de la sesión sin actividad (#164): la de la configuración vigente o, antes de
    leerla, la de CHATBOT_SESSION_MAX_AGE_SECONDS."""
    config = getattr(app.state, "config", None)
    if config is None:
        return settings.session_max_age_seconds
    seconds: int = config.current.users.session_max_age_seconds
    return seconds


def create_app(settings: Settings | None = None) -> FastAPI:
    """Construye la aplicación FastAPI con la configuración indicada."""
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_format)
    if settings.uses_example_admin_password:
        # En producción ni siquiera arranca (ver Settings); aquí solo se avisa.
        logger.warning("CHATBOT_ADMIN_PASSWORD tiene el valor de ejemplo de .env.example: cámbiala")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        engine = build_engine(settings.resolved_database_url)
        app.state.engine = engine
        app.state.sessionmaker = build_sessionmaker(engine)
        config = ConfigStore(app.state.sessionmaker, settings)
        try:
            # Primer arranque: copia a la BD la configuración de las variables CHATBOT_*.
            await config.load(seed=True)
        except DATABASE_NOT_READY:
            logger.warning("No se pudo leer la configuración de la BD: se usa la de CHATBOT_*")
        app.state.config = config
        # Nivel de log de la configuración «General» (#164): sustituye al de CHATBOT_LOG_LEVEL.
        apply_log_level(config.current.general.log_level)
        # Sigue la configuración de usuarios; no abre conexiones hasta un inicio de sesión.
        app.state.ldap = ConfigurableLdap(config, ca_file=settings.ldap_ca_cert_file)
        app.state.llm = ConfigurableLLM(config)
        app.state.embeddings = ConfigurableEmbeddings(config)
        app.state.vector_store = build_vector_store(settings)
        app.state.retriever = Retriever(app.state.embeddings, app.state.vector_store, config)
        # Caracteres por token para estimar el prompt, calibrados por modelo (#102).
        app.state.token_calibration = TokenCalibration(app.state.sessionmaker)
        # Recuento exacto del prompt con el tokenizador del servidor, si se configura (#104).
        app.state.tokenizer = ConfigurableTokenizer(config)
        app.state.health = HealthChecker(app.state.vector_store, app.state.embeddings)
        tasks = await build_task_runner(settings)
        app.state.tasks = tasks
        app.state.documents = DocumentService(
            app.state.sessionmaker,
            settings,
            app.state.embeddings,
            app.state.vector_store,
            tasks,
            config,
            files=build_file_store(settings),
        )
        # Orígenes sincronizados de documentos (#179).
        app.state.sources = SourceSync(
            app.state.sessionmaker, app.state.documents, config, settings, tasks
        )
        try:
            # Crea el bucket de S3 si no existe (#151). Si no responde, la aplicación arranca
            # igualmente: las subidas y los enlaces a los originales darán el error.
            await app.state.documents.files.prepare()
        except FileStoreError as exc:
            logger.error("%s", exc)
        try:
            resumed = await app.state.documents.resume_pending()
            if resumed:
                logger.info("Reanudada la indexación de %d documentos", resumed)
            await dashboard.initialize(app.state.sessionmaker)
            # Temporales de subidas que no terminaron (p. ej. un reinicio a mitad, #149).
            await uploads.clean_on_startup(
                app.state.sessionmaker, settings, app.state.documents.files
            )
        except DATABASE_NOT_READY:
            logger.warning("No se pudo consultar la BD al arrancar: ¿falta `alembic upgrade head`?")
        app.state.audit = AuditDeps(app.state.sessionmaker, config, settings)
        # La revisión programada y la actualización de los documentos web las programa la API
        # (no en los tests: sería imprevisible).
        schedulers = (
            [
                asyncio.create_task(audit.scheduler_loop(app.state.audit), name="auditoria"),
                asyncio.create_task(
                    web_refresh.scheduler_loop(app.state.sessionmaker, config, tasks),
                    name="documentos-web",
                ),
                asyncio.create_task(
                    sources_sync.scheduler_loop(app.state.sources), name="origenes"
                ),
            ]
            if settings.environment != "test"
            else []
        )
        yield
        for scheduler in schedulers:
            scheduler.cancel()
        for task in list(app.state.audit.tasks):
            task.cancel()
        await tasks.close()
        await close_vector_store(app.state.vector_store)
        await engine.dispose()

    app = FastAPI(title=APP_TITLE, version=settings.version, lifespan=lifespan)
    app.state.settings = settings
    app.state.rate_limiter = RateLimiter()
    # Tokens del widget y enlaces firmados de sus fuentes (#31).
    app.state.widget_signer = WidgetSigner(settings.session_secret.get_secret_value())
    # Cierre de la sesión por inactividad con la duración de la configuración (#164): va
    # dentro del de sesiones, que solo pone el tope de la cookie.
    app.add_middleware(
        SessionExpiryMiddleware,
        max_age=lambda: session_max_age(app, settings),
    )
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.session_secret.get_secret_value(),
        session_cookie="chatbot_session",
        max_age=MAX_SESSION_SECONDS,
        same_site="strict",
        https_only=settings.session_cookie_secure,
    )
    # CORS solo para el widget (#31), con los orígenes permitidos en la administración.
    app.add_middleware(WidgetCorsMiddleware, path_prefix=f"{API_PREFIX}/widget/")
    # El último middleware añadido es el más externo: el id de petición abarca todo.
    app.add_middleware(RequestContextMiddleware)
    for router in (
        health.router,
        auth.router,
        conversations.router,
        chat.router,
        chatbots.router,
        admin.router,
        admin_chatbots.router,
        config_api.router,
        config_transfer.router,
        config_models.router,
        documents.router,
        sources.router,
        categories.router,
        documents.public_router,
        appearance.router,
        appearance.public_router,
        dashboard_api.router,
        status_api.router,
        audit_api.router,
        widget.public_router,
        widget.router,
    ):
        app.include_router(router, prefix=API_PREFIX)
    return app


app = create_app()
