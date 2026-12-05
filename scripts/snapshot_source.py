"""Timing source on the controller. Stdout is the authenticated SSH edge/management path."""
import argparse
import asyncio
import hmac
import json
from pathlib import Path
import secrets
import struct
import subprocess
import tempfile
import time

from aioquic.asyncio import serve
from aioquic.quic.configuration import QuicConfiguration


def emit(**row):
    print(json.dumps(row), flush=True)


async def course(writer, holds, drop_every):
    period = 2_000_000_000
    start = time.monotonic_ns() + 100_000_000
    stop = start + holds * period
    intents = [(start + i * period + offset, i + 1, down)
               for i in range(holds) for offset, down in [(0, True), (1_800_000_000, False)]]
    state = bytearray(32)
    edge = slot = seq = skipped = 0
    epoch = start - 45_833_333
    while True:
        snapshot_due = epoch + slot * 1_000_000_000 // 120
        edge_due = intents[edge][0] if edge < len(intents) else stop
        due = min(snapshot_due, edge_due, stop)
        await asyncio.sleep(max(0, due - time.monotonic_ns()) / 1e9)
        now = time.monotonic_ns()
        if edge < len(intents) and edge_due <= now:
            _, hold, down = intents[edge]
            key, usage = ('w', 26) if hold % 2 else ('s', 22)
            state[usage // 8] = (1 << (usage % 8)) if down else 0
            omit = not down and drop_every > 0 and hold % drop_every == 0
            emit(kind='edge', revision=edge + 1, hold=hold, key=key, down=down, omit=omit, due_ns=edge_due, issue_ns=now)
            edge += 1
            continue
        if now >= stop:
            break
        if now >= snapshot_due:
            writer.write(struct.pack('!IIQI32sI', 2, seq, now // 1_000_000, 0, bytes(state), edge))
            await writer.drain()
            seq += 1
            next_slot = max(slot + 1, (now - epoch) * 120 // 1_000_000_000 + 1)
            skipped += next_slot - slot - 1
            slot = next_slot
    return seq, skipped


async def serve_trial(a):
    token = secrets.token_hex(32)
    done = asyncio.get_running_loop().create_future()
    active = False

    async def session(reader, writer):
        nonlocal active
        try:
            request = await asyncio.wait_for(reader.readexactly(64), 5)
            if active or not hmac.compare_digest(request, token.encode()):
                writer.close()
                return
            active = True
            seq, skipped = await course(writer, a.holds, a.drop_every)
            writer.write_eof()
            if await asyncio.wait_for(reader.readexactly(1), 10) != b'K':
                raise RuntimeError('receiver did not acknowledge stream completion')
            emit(kind='end', snapshots=seq, skipped_slots=skipped)
            done.set_result(None)
        except Exception as exc:
            if active and not done.done() and 'request' in locals() and hmac.compare_digest(request, token.encode()):
                done.set_exception(exc)
            writer.close()

    with tempfile.TemporaryDirectory() as tmp:
        cert, key = (Path(tmp) / name for name in ('cert.pem', 'key.pem'))
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
                        '-subj', '/CN=qk-trial', '-addext', 'subjectAltName=DNS:qk-trial',
                        '-keyout', str(key), '-out', str(cert)], check=True, stderr=subprocess.DEVNULL)
        cfg = QuicConfiguration(is_client=False, alpn_protocols=['hidra-snp'])
        cfg.load_cert_chain(str(cert), str(key))
        server = await serve(a.bind, a.port, configuration=cfg,
                             stream_handler=lambda r, w: asyncio.create_task(session(r, w)))
        try:
            emit(kind='ready', cert=cert.read_text(), token=token)
            await asyncio.wait_for(done, 30 + 2 * a.holds)
        finally:
            server.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bind', required=True)
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--holds', type=int, required=True)
    parser.add_argument('--drop-every', type=int, required=True)
    asyncio.run(serve_trial(parser.parse_args()))
