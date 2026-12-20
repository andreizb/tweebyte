# syntax=docker/dockerfile:1
# Tweebyte frontend — multi-stage: build the Angular production bundle, then serve it
# (and same-origin reverse-proxy the API/actuator to the gateway) with nginx.

# --- Stage 1: build ---------------------------------------------------------------
FROM --platform=$BUILDPLATFORM node:24-alpine@sha256:da569d43a16b0fb87cfd57abdbf55e8bf7175a19683ebca4328bbddb68061a4c AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --ignore-scripts
COPY . .
# Mandatory quality gates — the image FAILS to build if ESLint, the unit tests, or the 90%
# coverage threshold (vitest.config.mts) fail. Mirrors the backend's bound Maven verify gates,
# so "building the project" enforces frontend quality the same way the services do.
RUN npm run lint
RUN npm run test
# defaultConfiguration=production (angular.json) → optimized, hashed, no source maps.
RUN npm run build

# --- Stage 2: serve ---------------------------------------------------------------
FROM scratch AS site
COPY nginx-main.conf /etc/nginx/nginx.conf
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist/tweebyte/browser /usr/share/nginx/html
# Prod runtime config (real backend, same-origin) overrides the bundled dev config.
COPY --chmod=644 deploy/config.json /usr/share/nginx/html/assets/config.json

FROM nginx:1.30-alpine@sha256:8eb04fe3b385090e9aa02961f77398ad09b6bf33ab07f6669a5bb7acce22c0d3
COPY --from=site / /
USER nginx:nginx
EXPOSE 80
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s \
    CMD wget -qO- http://localhost/ >/dev/null 2>&1 || exit 1
