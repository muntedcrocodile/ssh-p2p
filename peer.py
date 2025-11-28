import argparse
import asyncio
import json
import logging
import os
import sys
import uuid

import websockets
from aiortc import RTCPeerConnection, RTCSessionDescription, RTCIceCandidate, RTCDataChannel, RTCConfiguration, RTCIceServer

from config import ICE_SERVERS, SIGNALING_URL, API_KEY


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("peer")


class Signaling:
    def __init__(self, url: str, my_uuid: str, api_key: str | None = None):
        self.url = url
        self.my_uuid = my_uuid
        self.api_key = api_key
        self.ws = None
        self.recv_queue = asyncio.Queue()
        self.recv_task = None

    async def __aenter__(self):
        self.ws = await websockets.connect(self.url)
        reg_msg = {"type": "register", "uuid": self.my_uuid}
        if self.api_key:
            reg_msg["auth_key"] = self.api_key
        await self.ws.send(json.dumps(reg_msg))
        resp = json.loads(await self.ws.recv())
        if resp.get("type") != "registered":
            raise ValueError(f"Registration failed: {resp}")
        self.recv_task = asyncio.create_task(self._recv_loop())
        return self

    async def __aexit__(self, *args):
        if self.recv_task:
            self.recv_task.cancel()
            try:
                await self.recv_task
            except asyncio.CancelledError:
                pass
        if self.ws:
            await self.ws.close()

    async def _recv_loop(self):
        try:
            async for data in self.ws:
                await self.recv_queue.put(json.loads(data))
        except Exception as e:
            logger.error(f"Signaling recv error: {e}")

    async def send(self, msg: dict):
        await self.ws.send(json.dumps(msg))

    async def recv(self):
        return await self.recv_queue.get()


async def stdin_to_channel(channel: RTCDataChannel):
    loop = asyncio.get_running_loop()
    while True:
        data = await loop.run_in_executor(None, sys.stdin.buffer.read, 4096)
        if not data:
            await channel.close()
            break
        try:
            await channel.send(data)
        except ConnectionError:
            break


async def channel_to_stdout(channel: RTCDataChannel):
    reader = DataChannelReader(channel)
    try:
        while channel.readyState == "open":
            data = await reader.recv()
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()
    except ConnectionError:
        pass
    finally:
        channel.on("message", None)


async def pipe_channel_to_writer(channel: RTCDataChannel, writer):
    reader = DataChannelReader(channel)
    try:
        while channel.readyState == "open":
            data = await reader.recv()
            writer.write(data)
            await writer.drain()
    except ConnectionError:
        pass
    finally:
        channel.on("message", None)
        writer.close()
        await writer.wait_closed()


async def pipe_reader_to_channel(reader, channel: RTCDataChannel):
    try:
        while True:
            data = await reader.read(4096)
            if not data:
                await channel.close()
                break
            await channel.send(data)
    except ConnectionError:
        pass


async def channel_to_tcp(channel: RTCDataChannel, port: int):
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        await asyncio.gather(
            pipe_channel_to_writer(channel, writer),
            pipe_reader_to_channel(reader, channel),
        )
    finally:
        writer.close()
        await writer.wait_closed()


class DataChannelReader:
    def __init__(self, channel: RTCDataChannel):
        self.channel = channel
        self.queue = asyncio.Queue()
        self.channel.on("message", self._on_message)

    def _on_message(self, data: bytes):
        self.queue.put_nowait(data)

    async def recv(self) -> bytes:
        return await self.queue.get()


async def connect(target_uuid: str, signaling_url: str):
    my_uuid = str(uuid.uuid4())
    logger.info(f"Connect mode: my_uuid={my_uuid}, target={target_uuid}")

    ice_servers = [
        RTCIceServer(
            urls=server["urls"],
            username=server.get("username"),
            credential=server.get("credential"),
        )
        for server in ICE_SERVERS
    ]
    pc = RTCPeerConnection(RTCConfiguration(iceServers=ice_servers))
    dc = pc.createDataChannel("ssh-proxy")

    @dc.on("open")
    def on_open():
        logger.info("Data channel open")
        asyncio.create_task(stdin_to_channel(dc))
        asyncio.create_task(channel_to_stdout(dc))

    @pc.on("icecandidate")
    def on_icecandidate(event):
        if event.candidate:
            asyncio.create_task(signaling.send({
                "type": "candidate",
                "candidate": {
                    "candidate": event.candidate.candidate,
                    "sdpMid": event.candidate.sdpMid,
                    "sdpMLineIndex": event.candidate.sdpMLineIndex,
                },
                "to": target_uuid,
                "from": my_uuid
            }))

    async with Signaling(signaling_url, my_uuid, API_KEY) as signaling:
        # Create and send offer
        await pc.setLocalDescription(await pc.createOffer())
        await signaling.send({
            "type": "offer",
            "sdp": pc.localDescription.sdp,
            "sdp_type": pc.localDescription.type,
            "to": target_uuid,
            "from": my_uuid
        })

        # Handle responses
        while True:
            msg = await signaling.recv()
            msg_type = msg["type"]
            if msg_type == "answer":
                await pc.setRemoteDescription(RTCSessionDescription(
                    sdp=msg["sdp"],
                    type=msg["sdp_type"]
                ))
                logger.info("Received answer")
            elif msg_type == "candidate":
                await pc.addIceCandidate(RTCIceCandidate(
                    candidate=msg["candidate"]["candidate"],
                    sdpMid=msg["candidate"].get("sdpMid"),
                    sdpMLineIndex=msg["candidate"].get("sdpMLineIndex")
                ))
            elif msg_type == "error":
                logger.error(f"Signaling error: {msg.get('message')}")
                break

    await pc.close()


async def listener(my_uuid: str, port: int, signaling_url: str):
    logger.info(f"Listen mode: uuid={my_uuid}, port={port}")

    ice_servers = [
        RTCIceServer(
            urls=server["urls"],
            username=server.get("username"),
            credential=server.get("credential"),
        )
        for server in ICE_SERVERS
    ]
    pc = RTCPeerConnection(RTCConfiguration(iceServers=ice_servers))
    offer_from = None

    @pc.on("icecandidate")
    def on_icecandidate(event):
        if event.candidate and offer_from:
            asyncio.create_task(signaling.send({
                "type": "candidate",
                "candidate": {
                    "candidate": event.candidate.candidate,
                    "sdpMid": event.candidate.sdpMid,
                    "sdpMLineIndex": event.candidate.sdpMLineIndex,
                },
                "to": offer_from,
                "from": my_uuid
            }))

    @pc.on("datachannel")
    def on_datachannel(dc):
        logger.info("Data channel received")
        asyncio.create_task(channel_to_tcp(dc, port))

    async with Signaling(signaling_url, my_uuid, API_KEY) as signaling:
        # Wait for offer
        while True:
            msg = await signaling.recv()
            msg_type = msg["type"]
            if msg_type == "offer":
                offer_from = msg["from"]
                await pc.setRemoteDescription(RTCSessionDescription(
                    sdp=msg["sdp"],
                    type=msg["sdp_type"]
                ))
                answer = await pc.createAnswer()
                await pc.setLocalDescription(answer)
                await signaling.send({
                    "type": "answer",
                    "sdp": pc.localDescription.sdp,
                    "sdp_type": pc.localDescription.type,
                    "to": offer_from,
                    "from": my_uuid
                })
                logger.info("Sent answer")
                break
            elif msg_type == "candidate":
                await pc.addIceCandidate(RTCIceCandidate(
                    candidate=msg["candidate"]["candidate"],
                    sdpMid=msg["candidate"].get("sdpMid"),
                    sdpMLineIndex=msg["candidate"].get("sdpMLineIndex")
                ))
            elif msg_type == "error":
                logger.error(f"Signaling error: {msg.get('message')}")
                break

        # Continue for candidates
        while pc.connectionState != "closed":
            msg = await signaling.recv()
            msg_type = msg["type"]
            if msg_type == "candidate":
                await pc.addIceCandidate(RTCIceCandidate(
                    candidate=msg["candidate"]["candidate"],
                    sdpMid=msg["candidate"].get("sdpMid"),
                    sdpMLineIndex=msg["candidate"].get("sdpMLineIndex")
                ))

    await pc.close()


def main():
    parser = argparse.ArgumentParser(description="WebRTC SSH Proxy Peer")
    parser.add_argument("--listen", action="store_true", help="Listen mode (server-side forwarder)")
    parser.add_argument("--uuid", help="UUID (required for --listen)")
    parser.add_argument("target_uuid", nargs="?", help="Target UUID (required for connect mode)")
    parser.add_argument("--port", type=int, default=22, help="TCP port to forward to (--listen)")
    parser.add_argument("--signaling", default=SIGNALING_URL, help="Signaling server URL")
    parser.add_argument("--insecure", action="store_true", help="Use insecure WebSocket connection (ws:// instead of wss://)")
    args = parser.parse_args()
    if args.insecure:
        args.signaling = args.signaling.replace("wss://", "ws://")
    
    if args.listen:
        if not args.uuid:
            parser.error("--uuid is required in --listen mode")
        asyncio.run(listener(args.uuid, args.port, args.signaling))
    else:
        if not args.target_uuid:
            parser.error("target_uuid is required in connect mode")
        asyncio.run(connect(args.target_uuid, args.signaling))


if __name__ == "__main__":
    main()