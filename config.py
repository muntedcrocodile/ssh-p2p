import os

STUN_SERVERS = [
    {"urls": "stun:stun.l.google.com:19302"},
    {"urls": "stun:stun1.l.google.com:19302"},
    {"urls": "stun:freestun.net:3478?transport=udp"},
]

TURN_URL = os.getenv("TURN_URL", "turn:freestun.net:3478?transport=udp")
TURN_USERNAME = os.getenv("TURN_USERNAME", "free")
TURN_PASSWORD = os.getenv("TURN_PASSWORD", "free")

ICE_SERVERS = STUN_SERVERS.copy()
if all([TURN_URL, TURN_USERNAME, TURN_PASSWORD]):
    ICE_SERVERS.append({
        "urls": TURN_URL,
        "username": TURN_USERNAME,
        "credential": TURN_PASSWORD,
    })

SIGNALING_HOST = os.getenv("SIGNALING_HOST", "localhost")
SIGNALING_PORT = int(os.getenv("SIGNALING_PORT", "8000"))
SIGNALING_SCHEME = os.getenv("SIGNALING_SCHEME", "wss")
WS_PATH = "/ws"
SIGNALING_URL = f"{SIGNALING_SCHEME}://{SIGNALING_HOST}:{SIGNALING_PORT}{WS_PATH}"

API_KEY = os.getenv("SIGNALING_API_KEY")