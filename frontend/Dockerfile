# ---------------------------------------------------------------- stage 1: build
# Pinned Node so the image is reproducible regardless of the host toolchain.
FROM node:24.18-alpine AS build

WORKDIR /build

# Manifests first: this layer is cached until the dependencies actually change.
COPY package.json ./
RUN npm install --no-audit --no-fund

COPY . .
RUN npm run build

# ------------------------------------------------------------- stage 2: serve
FROM nginx:1.27-alpine

# Where the backend lives. Overridable so the same image works in compose,
# Kubernetes, or behind a different service name.
ENV BACKEND_HOST=backend \
    BACKEND_PORT=8000

COPY --from=build /build/dist/frontend/browser /usr/share/nginx/html
COPY security-headers.conf /etc/nginx/security-headers.conf
# nginx substitutes ${BACKEND_HOST}/${BACKEND_PORT} from the environment at
# startup via its built-in templating, so the upstream is configurable without
# rebuilding the image.
COPY nginx.conf /etc/nginx/templates/default.conf.template

EXPOSE 8080

# nginx:alpine ships an entrypoint that renders /etc/nginx/templates/*.template
# and then execs nginx, so no custom entrypoint is needed.
HEALTHCHECK --interval=15s --timeout=3s --start-period=5s --retries=5 \
  CMD wget -qO- http://127.0.0.1:8080/index.html >/dev/null 2>&1 || exit 1
