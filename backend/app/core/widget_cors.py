"""CORS de las rutas del widget (#31), con los orígenes permitidos de cada chatbot.

`CORSMiddleware` de Starlette fija los orígenes al arrancar; aquí se leen de la BD en cada
petición (cambian sin reiniciar). Solo afecta a las rutas del widget: el resto de la API
sigue sin CORS. No se admiten credenciales (el widget usa un token, no la cookie).

Las cabeceras se añaden también a las respuestas de error de un origen permitido, para que
el widget pueda leer el motivo (p. ej. un 403 porque se ha desactivado el acceso anónimo).
Que el origen esté permitido no basta para usar el widget: lo comprueban los endpoints.
"""

from urllib.parse import parse_qs

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import PlainTextResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.db.session import DATABASE_NOT_READY
from app.services.chatbots import find_chatbot
from app.services.widget import WidgetRepository

ALLOWED_METHODS = "GET, POST"
ALLOWED_HEADERS = "Authorization, Content-Type"
# El widget lee Retry-After al superar el límite de peticiones.
EXPOSED_HEADERS = "Retry-After"
PREFLIGHT_MAX_AGE = "600"


class WidgetCorsMiddleware:
    """ASGI puro: no retiene las respuestas en streaming (SSE) del chat."""

    def __init__(self, app: ASGIApp, path_prefix: str) -> None:
        self.app = app
        self.path_prefix = path_prefix

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not str(scope["path"]).startswith(self.path_prefix):
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        origin = headers.get("origin")
        if not origin:
            await self.app(scope, receive, send)
            return
        allowed = await self._allowed(scope, origin)
        if scope["method"] == "OPTIONS" and "access-control-request-method" in headers:
            response: Response = (
                Response(status_code=204, headers=self._preflight_headers(origin))
                if allowed
                else PlainTextResponse("Origen no permitido", status_code=403)
            )
            await response(scope, receive, send)
            return
        if not allowed:
            await self.app(scope, receive, send)
            return

        async def send_with_cors(message: Message) -> None:
            if message["type"] == "http.response.start":
                response_headers = MutableHeaders(scope=message)
                response_headers["Access-Control-Allow-Origin"] = origin
                response_headers["Access-Control-Expose-Headers"] = EXPOSED_HEADERS
                response_headers.add_vary_header("Origin")
            await send(message)

        await self.app(scope, receive, send_with_cors)

    @staticmethod
    def _preflight_headers(origin: str) -> dict[str, str]:
        return {
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Methods": ALLOWED_METHODS,
            "Access-Control-Allow-Headers": ALLOWED_HEADERS,
            "Access-Control-Max-Age": PREFLIGHT_MAX_AGE,
            "Vary": "Origin",
        }

    @staticmethod
    async def _allowed(scope: Scope, origin: str) -> bool:
        sessionmaker = getattr(scope["app"].state, "sessionmaker", None)
        if sessionmaker is None:
            return False
        try:
            async with sessionmaker() as session:
                # El del parámetro `chatbot`, que va también en la petición previa (preflight).
                query = parse_qs(scope["query_string"].decode("latin-1"))
                chatbot = await find_chatbot(session, query.get("chatbot", [None])[0])
                if chatbot is None:
                    return False
                widget = await WidgetRepository(session, chatbot.id).get()
        except DATABASE_NOT_READY:
            return False
        return widget.allows(origin)
