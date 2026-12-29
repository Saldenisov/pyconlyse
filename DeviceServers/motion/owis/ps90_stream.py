"""Line boundaries and optional action acknowledgements on a single PS90 socket."""

import socket
from time import monotonic
from typing import Optional


class ProtocolError(ConnectionError):
    """The untagged stream cannot identify an answer to the current query."""


class ReplyStream:
    """Consume CR, LF or CRLF replies, including a split OK from an earlier write."""

    MAX_BYTES = 4096

    def __init__(self):
        self._partial = bytearray()
        self._after_cr = False
        self._ack_started = False
        self._pending_acks = 0
        self.synchronized = True

    def action_sent(self):
        # TERM=2 acknowledges actions. Other modes need not send any reply.
        self._pending_acks = min(self._pending_acks + 1, self.MAX_BYTES)

    def feed(self, chunk: bytes, *, waiting: bool) -> Optional[str]:
        if not chunk:
            raise ConnectionResetError("PS90 closed the stream")
        answer = None
        for byte in chunk:
            skip_lf = self._after_cr and byte == 10
            self._after_cr = byte == 13
            if skip_lf:
                continue
            if byte not in (10, 13):
                if byte > 127 or len(self._partial) >= self.MAX_BYTES:
                    raise ProtocolError("Invalid PS90 ASCII line")
                self._partial.append(byte)
                continue
            line = self._partial.decode("ascii").strip()
            self._partial.clear()
            if line == "OK" and self._pending_acks:
                self._pending_acks -= 1
                self._ack_started = False
            elif self._ack_started or not waiting or answer is not None or line == "OK":
                raise ProtocolError("Unsolicited PS90 reply")
            else:
                answer = line
                # Ordered stream. Any earlier action acknowledgements are past.
                self._pending_acks = 0
        if self._partial and (not waiting or answer is not None):
            if not self._pending_acks or self._partial not in (b"O", b"OK"):
                raise ProtocolError("Unsolicited PS90 data")
            self._ack_started = True
        return answer

    @staticmethod
    def time_left(deadline: float) -> float:
        return max(0.0, deadline - monotonic())

    def read(
        self, sock: socket.socket, timeout: float, *, deadline: Optional[float] = None,
    ) -> str:
        # A trickle of bytes or acknowledgements must not reset either deadline.
        expires = monotonic() + timeout
        if deadline is not None:
            expires = min(expires, deadline)
        remaining = self.MAX_BYTES
        changed_timeout = False
        try:
            while remaining > 0:
                if deadline is not None or remaining < self.MAX_BYTES:
                    left = self.time_left(expires)
                    if not left:
                        raise socket.timeout("PS90 reply deadline expired")
                    sock.settimeout(left)
                    changed_timeout = True
                chunk = sock.recv(min(1024, remaining))
                remaining -= len(chunk)
                answer = self.feed(chunk, waiting=True)
                if answer is not None:
                    # recv may resume after its deadline with a complete line.
                    if monotonic() >= expires:
                        raise socket.timeout("PS90 reply deadline expired")
                    return answer
            raise ProtocolError("PS90 reply exceeded byte budget")
        finally:
            if changed_timeout:
                sock.settimeout(timeout)
