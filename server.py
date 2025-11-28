import asyncio
import json
from typing import Dict

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from starlette.websockets import WebSocketState

from config import API_KEY

app = FastAPI()

peers: Dict[str, WebSocket] = {}


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    registered_uuid: str | None = None
    try:
        while True:
            data = await websocket.receive_text()
            msg = json.loads(data)
            msg_type = msg.get("type")
            if msg_type == "register":
                uuid_ = msg["uuid"]
                auth_key = msg.get("auth_key")
                if API_KEY and auth_key != API_KEY:
                    await websocket.close(code=4001, reason="Invalid API key")
                    return
                if uuid_ in peers:
                    await websocket.close(code=4001, reason="UUID already registered")
                    return
                peers[uuid_] = websocket
                registered_uuid = uuid_
                await websocket.send_text(json.dumps({"type": "registered", "uuid": uuid_}))
            elif msg_type in ["offer", "answer", "candidate"]:
                to_uuid = msg.get("to")
                if not to_uuid or to_uuid not in peers:
                    await websocket.send_text(json.dumps({"type": "error", "message": "Target peer not found"}))
                    continue
                await peers[to_uuid].send_text(json.dumps(msg))
            else:
                await websocket.send_text(json.dumps({"type": "error", "message": "Unknown message type"}))
    except WebSocketDisconnect:
        pass
    except Exception as e:
        print(f"WebSocket error: {e}")
    finally:
        if registered_uuid and registered_uuid in peers:
            del peers[registered_uuid]