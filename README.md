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

## Deploy with systemd instead

Use this instead of Docker Compose when you want the app managed directly by the host's systemd. Install the project at `/opt/3xui-python`, create and configure `/opt/3xui-python/.env` as described above, and stop the old `nohup` process or Compose service first. Then run:

```bash
sudo useradd --system --no-create-home --shell /usr/sbin/nologin 3xui-portal
sudo chown -R root:3xui-portal /opt/3xui-python
sudo chmod -R u=rwX,g=rX,o= /opt/3xui-python
sudo install -m 0644 deploy/3xui-usage-portal.service /etc/systemd/system/3xui-usage-portal.service
sudo systemctl daemon-reload
sudo systemctl enable --now 3xui-usage-portal
sudo systemctl status 3xui-usage-portal
```

The unit runs as the dedicated `3xui-portal` user, restarts the app after exits, and stores the audit log in `/var/lib/3xui-portal/usage-checks.jsonl`. It listens on `127.0.0.1:3000`, matching the Nginx upstream. View logs with `sudo journalctl -u 3xui-usage-portal -f`; restart or stop it with `sudo systemctl restart 3xui-usage-portal` or `sudo systemctl stop 3xui-usage-portal`.

The unit file assumes `/opt/3xui-python` and `/usr/bin/python3`; edit those paths in `deploy/3xui-usage-portal.service` if your server uses different locations. Do not run this service and the Compose deployment at the same time because both use port 3000.

## Tests

```bash
python3 -m unittest discover -s tests -v
```
