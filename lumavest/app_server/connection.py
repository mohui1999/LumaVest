"""JSONL connection adapter for the transport-neutral App Server."""

from __future__ import annotations

from typing import TextIO

from .protocol import ProtocolError, decode_line, encode_line
from .server import AppServer


class JsonlConnection:
    """Adapt one AppServer instance to a newline-delimited stream."""

    def __init__(self, server: AppServer) -> None:
        self.server = server

    def handle_line(self, line: str) -> str:
        if not line.strip():
            return ""
        try:
            message = decode_line(line)
            responses = self.server.handle(message)
        except ProtocolError as exc:
            responses = [
                {
                    "messageType": "ack",
                    "messageId": "invalid-message",
                    "protocolVersion": "lasp/1",
                    "payload": {"status": "rejected"},
                    "error": {"code": "invalid_message", "message": str(exc)},
                }
            ]
        return "\n".join(encode_line(response) for response in responses)

    def serve(self, reader: TextIO, writer: TextIO) -> None:
        for line in reader:
            response = self.handle_line(line)
            if response:
                writer.write(response + "\n")
                writer.flush()


def run_jsonl_stdio(server: AppServer) -> None:
    import sys

    JsonlConnection(server).serve(sys.stdin, sys.stdout)
