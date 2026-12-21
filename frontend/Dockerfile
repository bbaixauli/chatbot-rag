# Imagen del frontend: compila la SPA y la sirve con nginx, que redirige /api al backend.
FROM node:26-alpine AS build
WORKDIR /app
# Red con un proxy que inspecciona TLS (opcional, ver docs/despliegue.md, «Construir detrás de
# un proxy»): CA en docker/ca/*.crt o, con --build-arg CA_PROXY=host:puerto, la que presente el
# proxy para CA_HOST. Sin ellas, npm usa solo las CA públicas, como siempre.
ARG CA_PROXY=""
ARG CA_HOST=registry.npmjs.org
RUN --mount=type=bind,source=docker,target=/tmp/docker \
    CA_PROXY="$CA_PROXY" CA_HOST="$CA_HOST" \
    node /tmp/docker/ca-corporativa.mjs /tmp/docker/ca /usr/local/share/ca-npm.pem
ENV NODE_EXTRA_CA_CERTS=/usr/local/share/ca-npm.pem
COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci
COPY . .
RUN npm run build

FROM nginx:1.28-alpine
# nginx sustituye las variables de entorno en las plantillas al arrancar.
ENV CHATBOT_BACKEND_URL=http://backend:8000 \
    CHATBOT_MAX_BODY_SIZE=60m \
    CHATBOT_TRUSTED_PROXIES= \
    NGINX_ENVSUBST_FILTER=^CHATBOT_
COPY docker/default.conf.template /etc/nginx/templates/default.conf.template
# Configuración de los proxies de confianza (IP real del cliente), generada al arrancar.
COPY --chmod=755 docker/25-proxies-de-confianza.sh /docker-entrypoint.d/
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD wget -q -O /dev/null http://127.0.0.1:8080/ || exit 1
