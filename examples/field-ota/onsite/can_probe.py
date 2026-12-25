#!/usr/bin/env python3
"""Read the glove MCU version through the observed SocketCAN protocol.

The vendor reference tool sends a classic CAN frame with ``05 00 02`` and
the target replies with ``05 02 00 <major> <minor> <micro>``.  The reference
installation script used different TX/RX IDs, while the real target replies
on the request ID.  This probe accepts the configured RX ID and the request
ID when the response payload is a valid version frame.  It never sends an OTA
stage or firmware data frame.
"""

import argparse
import errno
import select
import socket
import struct
import sys
import time


AF_CAN = getattr(socket, "AF_CAN", 29)
SOL_CAN_RAW = getattr(socket, "SOL_CAN_RAW", 101)
CAN_RAW = getattr(socket, "CAN_RAW", 1)
CAN_RAW_RECV_OWN_MSGS = 4
CAN_EFF_FLAG = 0x80000000
CAN_RTR_FLAG = 0x40000000
CAN_ERR_FLAG = 0x20000000
CAN_SFF_MASK = 0x7FF
FRAME = struct.Struct("=IB3x8s")

ADDR_VERSION = 0x05
READ = 0x00
VERSION_QUERY = bytes((ADDR_VERSION, READ, 0x02))
STOP_REPORT = bytes((0x07, 0x01, 0x06, 0x00))


class CanProbeError(RuntimeError):
    pass


def parse_can_id(value):
    try:
        text = str(value).strip()
        parsed = int(text, 16 if text.lower().startswith("0x") else 10)
    except (TypeError, ValueError) as exc:
        raise ValueError("CAN ID must be decimal or 0x-prefixed integer") from exc
    if not 0 <= parsed <= CAN_SFF_MASK:
        raise ValueError("standard CAN ID must be in range 0..0x7ff")
    return parsed


def unpack_frame(raw):
    if len(raw) < FRAME.size:
        return None
    can_id, dlc, payload = FRAME.unpack(raw[:FRAME.size])
    if can_id & (CAN_RTR_FLAG | CAN_ERR_FLAG):
        return None
    if can_id & CAN_EFF_FLAG:
        return None
    return can_id & CAN_SFF_MASK, payload[:min(dlc, 8)]


def _send(sock, can_id, payload):
    if len(payload) > 8:
        raise ValueError("classic CAN payload cannot exceed 8 bytes")
    sock.send(FRAME.pack(can_id, len(payload), payload.ljust(8, b"\0")))


def _receive(sock, deadline):
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        readable, _, _ = select.select([sock], [], [], remaining)
        if not readable:
            return None
        try:
            frame = unpack_frame(sock.recv(FRAME.size))
        except OSError as exc:
            if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                continue
            raise
        if frame is not None:
            return frame


def query(interface, tx_id, rx_id, timeout_ms=1200, drain_ms=150,
          accept_tx_response=True):
    sock = socket.socket(AF_CAN, socket.SOCK_RAW, CAN_RAW)
    try:
        try:
            sock.setsockopt(SOL_CAN_RAW, CAN_RAW_RECV_OWN_MSGS, 0)
        except OSError:
            pass
        sock.bind((interface,))
        # Stop the periodic report stream used by the vendor tool.  A target
        # may ignore this frame, so it is deliberately not treated as a reply.
        _send(sock, tx_id, STOP_REPORT)
        drain_deadline = time.monotonic() + max(0, drain_ms) / 1000.0
        while time.monotonic() < drain_deadline:
            _receive(sock, drain_deadline)
        _send(sock, tx_id, VERSION_QUERY)
        deadline = time.monotonic() + max(1, timeout_ms) / 1000.0
        expected = {rx_id}
        if accept_tx_response:
            expected.add(tx_id)
        seen = []
        while True:
            frame = _receive(sock, deadline)
            if frame is None:
                break
            can_id, payload = frame
            if len(seen) < 12:
                seen.append((can_id, payload.hex()))
            if can_id not in expected:
                continue
            if len(payload) < 5 or payload[0] != ADDR_VERSION:
                continue
            # The source tool reads bytes 2, 3 and 4 as major/minor/micro.
            major, minor, micro = payload[2:5]
            return {
                "version": f"{major}.{minor}.{micro}",
                "raw": "V" + f"{major}.{minor}.{micro}",
                "response_id": can_id,
                "configured_rx_id": rx_id,
                "rx_id_mismatch": can_id != rx_id,
                "payload": payload.hex(),
                "seen": seen,
            }
        detail = ", ".join(f"0x{can_id:03x}#{payload}" for can_id, payload in seen)
        raise CanProbeError(
            f"CAN version response timed out on {interface} "
            f"tx=0x{tx_id:03x} rx=0x{rx_id:03x}; observed {detail or 'no frames'}"
        )
    finally:
        sock.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("interface")
    parser.add_argument("tx_id", type=parse_can_id)
    parser.add_argument("rx_id", type=parse_can_id)
    parser.add_argument("--timeout-ms", type=int, default=1200)
    parser.add_argument("--drain-ms", type=int, default=150)
    parser.add_argument("--strict-rx-id", action="store_true",
                        help="do not accept a valid version response on tx_id")
    args = parser.parse_args(argv)
    try:
        result = query(args.interface, args.tx_id, args.rx_id,
                       timeout_ms=args.timeout_ms, drain_ms=args.drain_ms,
                       accept_tx_response=not args.strict_rx_id)
    except (CanProbeError, OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(f"MCU version: {result['raw']}")
    print("CAN response: "
          f"id=0x{result['response_id']:03x} "
          f"configured_rx=0x{result['configured_rx_id']:03x} "
          f"payload={result['payload']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
