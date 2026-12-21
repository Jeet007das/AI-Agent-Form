// Local same-origin gateway (no dependencies): serves the three built host apps and proxies the two APIs.
// Mirrors infra/nginx/default.conf used by Docker Compose.
//   node infra/gateway/server.mjs        → http://localhost:8090 (8080 is often taken locally)
import { createReadStream, existsSync, statSync } from "node:fs";
import { request } from "node:http";
import { createServer } from "node:http";
import { extname, join, normalize, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = resolve(fileURLToPath(import.meta.url), "../../..");
const PORT = Number(process.env.GATEWAY_PORT ?? 8090);
// Loopback only, on IPv4 and IPv6, so "localhost" always reaches this gateway and nothing else.
const HOSTS = (process.env.GATEWAY_HOSTS ?? "127.0.0.1,::1").split(",");
const UPSTREAMS = {
  "/assistant-api/": process.env.ASSISTANT_URL ?? "http://127.0.0.1:8100",
  "/host-api/": process.env.HOST_API_URL ?? "http://127.0.0.1:8200",
};
const APPS = {
  "/react/": "apps/react-overview/dist",
  "/react-b/": "apps/react-overview/dist-b",
  "/angular/": "apps/angular-technical/dist/angular-technical/browser",
  "/vue/": "apps/vue-commercial/dist",
  "/vue-b/": "apps/vue-commercial/dist-b",
  "/": "infra/gateway/public",
};
const TYPES = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript",
  ".css": "text/css",
  ".svg": "image/svg+xml",
  ".json": "application/json",
  ".map": "application/json",
  ".ico": "image/x-icon",
  ".png": "image/png",
  ".woff2": "font/woff2",
};
const SECURITY = {
  "X-Content-Type-Options": "nosniff",
  "Referrer-Policy": "no-referrer",
  "X-Frame-Options": "DENY",
  "Content-Security-Policy":
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'",
};

// Identity headers come only from an authenticating proxy (AUTH_MODE=proxy), never from the browser.
const STRIPPED = new Set(["x-authenticated-user", "x-authenticated-tenant"]);

function proxy(req, res, target) {
  const url = new URL(req.url, target);
  const headers = Object.fromEntries(Object.entries(req.headers).filter(([name]) => !STRIPPED.has(name)));
  const upstream = request(
    url,
    {
      method: req.method,
      headers: {
        ...headers,
        host: url.host,
        "x-forwarded-proto": "http",
        "x-forwarded-for": req.socket.remoteAddress ?? "",
      },
    },
    (up) => {
      res.writeHead(up.statusCode ?? 502, up.headers);
      up.pipe(res);
    },
  );
  upstream.setTimeout(180_000, () => upstream.destroy(new Error("timeout")));
  upstream.on("error", () => {
    if (!res.headersSent) res.writeHead(502, { "content-type": "application/json" });
    res.end(
      JSON.stringify({
        error: { code: "UPSTREAM_UNAVAILABLE", message: "A backend service is not running.", retryable: true },
      }),
    );
  });
  req.pipe(upstream);
}

function serveStatic(req, res, prefix, dir) {
  const base = resolve(ROOT, dir);
  const path = decodeURIComponent(new URL(req.url, "http://x").pathname).slice(prefix.length);
  let file = normalize(join(base, path));
  if (!file.startsWith(base)) return void res.writeHead(403).end();
  if (!existsSync(file) || statSync(file).isDirectory()) file = join(base, "index.html"); // SPA fallback
  if (!existsSync(file)) {
    res.writeHead(404, { "content-type": "text/plain" });
    return void res.end(`Not built yet: run "npm run build" (missing ${dir}).`);
  }
  const immutable = /\/assets\/|\.[0-9a-f]{8,}\./.test(file);
  res.writeHead(200, {
    "content-type": TYPES[extname(file)] ?? "application/octet-stream",
    "cache-control": immutable ? "public, max-age=31536000, immutable" : "no-cache",
    ...SECURITY,
  });
  createReadStream(file).pipe(res);
}

const handler = (req, res) => {
  const url = req.url ?? "/";
  for (const [prefix, target] of Object.entries(UPSTREAMS)) if (url.startsWith(prefix)) return proxy(req, res, target);
  for (const [prefix, dir] of Object.entries(APPS)) {
    if (url === prefix.slice(0, -1) && prefix !== "/") return void res.writeHead(301, { location: prefix }).end();
    if (url.startsWith(prefix)) return serveStatic(req, res, prefix, dir);
  }
  res.writeHead(404).end();
};

for (const host of HOSTS) {
  createServer(handler)
    .on("error", (error) => console.warn(`gateway: cannot listen on ${host}:${PORT} (${error.code})`))
    .listen(PORT, host, () => console.log(`gateway on http://${host.includes(":") ? `[${host}]` : host}:${PORT}`));
}
