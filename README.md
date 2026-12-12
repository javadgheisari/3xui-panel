# 3x-ui Client Traffic Portal

Enter a 3x-ui client name to see its current data usage. The server calls this panel endpoint for every lookup:

```text
https://panel.astelacademy.ir:20500/SXdaH36ry3U593ZZCh/panel/api/clients/get/{name}
```

The page displays the response's `obj.usedTraffic`, `obj.client.totalGB`, `obj.client.expiryTime`, `obj.client.enable`, and `obj.inboundIds`. Remaining data is calculated as `totalGB - usedTraffic`. A `totalGB` value of zero means unlimited data. This endpoint does not provide separate upload and download counters.

The panel response also contains connection credentials. The portal sends only the fields listed above to the browser; the Bearer token and raw response stay on the server.

## Run locally

Python 3.10 or newer is required. There are no third-party packages.

```bash
cp -n .env.example .env
# For a new setup, edit .env and set XUI_API_TOKEN to an enabled token with access to clients/get.
python3 app.py
```

The server loads `.env` automatically. Open `http://127.0.0.1:8080`, enter a client name, and select **Check usage**. The `.env` file is ignored by Git. Explicit environment variables take precedence over `.env` values.

Each valid usage check is recorded in `usage-checks.jsonl` in the project directory, with a UTC timestamp and username. The log includes checks served from cache and checks that fail at the panel, but excludes invalid names and requests rejected by the rate limit. Set `USAGE_AUDIT_LOG` to choose another path. The file is ignored by Git.

`XUI_CLIENT_URL_TEMPLATE` in `.env.example` already points to the requested panel API. The `{name}` placeholder is replaced with a URL-encoded client name. The panel API is called from the Python server with `Authorization: Bearer <token>`.

## Browser API

The page requests `GET /api/usage?name=<client-name>`. A successful response contains a safe subset of the panel data:

```json
{
  "data": {
    "name": "alice",
    "usedTraffic": 1073741824,
    "totalGB": 21474836480,
    "remainingTraffic": 20401094656,
    "expiryTime": 0,
    "enable": true,
    "inboundIds": [4],
    "fetchedAt": 1794300000000
  }
}
```

## Deploy with Docker Compose

Install Docker Engine with the Compose plugin, then create the server's `.env` file and set its API token:

```bash
cp -n .env.example .env
nano .env
```

Keep the API token on the server. Use a normal `https://` URL with no shell-style trailing backslashes. Start the portal from the project directory:

```bash
docker compose up -d --build
docker compose ps
docker compose logs -f
```

Compose publishes the app on `127.0.0.1:3000`, matching the Nginx upstream, and binds the app to `0.0.0.0` inside its container. The `unless-stopped` restart policy retries the container after the app exits and starts it again after a Docker host reboot. A health check probes `/api/health`; an unhealthy status appears in `docker compose ps` but does not itself restart a running container.

The audit log is stored in the persistent `usage-audit` Docker volume. View it with `docker compose exec usage-portal cat /data/usage-checks.jsonl`. To rebuild after updating the project, run `docker compose up -d --build`. To stop the service, run `docker compose down`; this keeps the audit volume.

If the old `nohup` process is still running, stop it before starting Compose because both cannot bind port 3000 at the same time. Keep HTTPS at the reverse proxy and protect access to this portal if client names or usage data should not be public. The built-in server applies a per-process rate limit and a short cache; apply a shared rate limit at the proxy if you run multiple replicas.

The upstream panel connection verifies its TLS certificate. If the panel returns 401, check the token; if it returns 403, use a token permitted to access the client endpoint.

## Tests

```bash
python3 -m unittest discover -s tests -v
```
