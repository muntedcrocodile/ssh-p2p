# WebRTC SSH Proxy

## Overview

This project enables SSH tunneling over WebRTC DataChannels using a FastAPI signaling server. Peers connect via UUIDs, establishing a P2P data channel for proxying TCP traffic (e.g., SSH port 22).

Files:
- [`config.py`](config.py): Config for ICE servers (STUN/TURN), signaling URL, API key.
- [`server.py`](server.py): FastAPI WebSocket signaling server.
- [`peer.py`](peer.py): Dual-mode client: `--listen` (forward to TCP) or positional target (stdin/stdout proxy).
- [`requirements.txt`](requirements.txt): Dependencies.

## Quick Start

1. Install dependencies:
   ```
   pip install -r requirements.txt
   ```

2. Run signaling server (local dev):
   ```
   uvicorn server:app --host 0.0.0.0 --port 8000
   ```

3. On **target server** (listener/forwarder):
   ```
   python peer.py --listen --uuid my-unique-peer-uuid --port 22
   ```

4. On **client** (SSH proxy):
   ```
   ssh -o ProxyCommand='python peer.py my-unique-peer-uuid' user@dummy-host
   ```
   The `dummy-host` is ignored; the proxy routes via WebRTC to target SSHD.

## Configuration (Environment Variables)

Update before running peers/server:

```
# Signaling (auto-detected for nginx proxy)
SIGNALING_HOST=yourdomain.com
SIGNALING_PORT=443
SIGNALING_SCHEME=wss

# Optional auth (all peers must use same)
SIGNALING_API_KEY=supersecret

# TURN for NAT traversal (optional, STUN default)
TURN_URL=turn:your-turn:3478
TURN_USERNAME=user
TURN_PASSWORD=pass
```

## Production Deployment (HTTPS + Nginx)

Run uvicorn on localhost:8000, proxy with nginx:

```
server {
    listen 443 ssl http2;
    server_name yourdomain.com;

    ssl_certificate /path/to/fullchain.pem;
    ssl_certificate_key /path/to/privkey.pem;

    location /ws {
        proxy_pass http://127.0.0.1:8000/ws;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "Upgrade";
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 3600s;
        proxy_send_timeout 3600s;
    }
}
```

Set `SIGNALING_*` env vars accordingly.

## Architecture Flow

```mermaid
sequenceDiagram
    participant Client as 3: Client`npython peer.py <target_uuid>
    participant Server as 1: Server`nserver.py /ws
    participant Target as 2: Target`npython peer.py --listen --uuid <uuid>
    participant SSHD as Target SSHD:22

    Note over Client,Target: Connect WS to Server
    Client->>Server: register temp_uuid (+auth)
    Target->>Server: register uuid (+auth)
    Client->>Server: {"type":"offer", ..., "to":uuid}
    Server->>Target: forward
    Target->>Server: {"type":"answer", ..., "to":temp_uuid}
    Server->>Client: forward
    Client->>Server: {"type":"candidate", ...}
    Target->>Server: candidates
    Note over Client,Target: ICE complete, DataChannel("ssh-proxy") opens
    Client->>Target: stdin bytes over DC
    Target->>SSHD: TCP forward
    SSHD->>Target: TCP response
    Target->>Client: stdout bytes over DC
```

## Features

- Bidirectional binary data proxy via RTCDataChannel.
- NAT traversal with STUN (Google) + optional TURN.
- Optional signaling auth (API_KEY).
- Logging, error handling, graceful closes.
- Single connection per listener (resumes on reconnect? No, restarts).

## Local Docker Deployment

For end-to-end local testing with TURN/STUN:

1. Start stack:
   ```
   docker compose up -d
   ```

2. Set env for peers:
   ```
   export TURN_URL=turn:localhost:3478
   export TURN_USERNAME=webrtc
   export TURN_PASSWORD=user
   export SIGNALING_URL=ws://localhost:8000/ws
   ```

3. Run **Target** (listener):
   ```
   python peer.py --listen --uuid test-uuid --signaling $SIGNALING_URL
   ```

4. Run **Client** (SSH proxy):
   ```
   ssh -o ProxyCommand="python peer.py test-uuid --signaling \$SIGNALING_URL" user@dummy
   ```

Notes:
- coturn: user `webrtc:user` (edit [`turnserver.conf`](turnserver.conf))
- signaling: ws://localhost:8000/ws (insecure local)
- Set `EXTERNAL_IP=<your-public-ip>` in `.env` for docker-compose if remote NAT.
- Logs: `docker compose logs -f`

## Troubleshooting

- **Connection fails**: Check logs, firewall UDP, STUN/TURN, signaling reachable (wss://).
- **No audio/video**: Data-only, no media tracks.
- **SSH hangs**: Ensure **Target** peer forwards to correct port (22), SSHD running on Target.
- **Deps issues**: aiortc may need system libs (ffmpeg libs for media, but optional).

## Next: Tests

Optional pytest for unit/integration.