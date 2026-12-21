# Same-origin gateway: builds the assistant SDK and the three host apps, serves them, proxies both APIs.
# Build context: repository root (see compose.yaml).
FROM node:24-slim AS build
ENV NG_CLI_ANALYTICS=false CI=1
WORKDIR /src
COPY package.json package-lock.json ./
COPY packages/ui-assistant/package.json packages/ui-assistant/
COPY packages/demo-theme/package.json packages/demo-theme/
COPY apps/react-overview/package.json apps/react-overview/
COPY apps/angular-technical/package.json apps/angular-technical/
COPY apps/vue-commercial/package.json apps/vue-commercial/
COPY tests/e2e/package.json tests/e2e/
RUN PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm ci --no-audit --no-fund
COPY packages/ packages/
COPY apps/ apps/
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.28-alpine
COPY infra/nginx/default.conf /etc/nginx/conf.d/default.conf
COPY infra/gateway/public/ /usr/share/nginx/html/
COPY --from=build /src/apps/react-overview/dist/ /usr/share/nginx/html/react/
COPY --from=build /src/apps/react-overview/dist-b/ /usr/share/nginx/html/react-b/
COPY --from=build /src/apps/angular-technical/dist/angular-technical/browser/ /usr/share/nginx/html/angular/
COPY --from=build /src/apps/vue-commercial/dist/ /usr/share/nginx/html/vue/
COPY --from=build /src/apps/vue-commercial/dist-b/ /usr/share/nginx/html/vue-b/
EXPOSE 8080
