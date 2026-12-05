"""Drive a Blender camera through the native daemon, with periodic full-state repair."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import re
import shlex
import signal
import socket
import sys
import struct
import time

from snapshot_order import InputOrder, RECORD
from aioquic.asyncio import connect
from aioquic.quic.configuration import QuicConfiguration


def source_command(a, holds):
    source_program = Path(__file__).with_name('snapshot_source.py').read_text()
    cmd = [a.remote_python if a.ssh else sys.executable, '-u', '-c', source_program,
           '--port', str(a.port), '--bind', '0.0.0.0' if a.ssh else '127.0.0.1',
           '--holds', str(holds), '--drop-every', str(a.drop_every)]
    if a.ssh:
        ssh = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8']
        if a.identity:
            ssh += ['-o', 'IdentitiesOnly=yes', '-i', str(a.identity)]
        if cpus := os.environ.get('QK_G5_INPUT_CPUS'):
            cmd = ['taskset', '-c', cpus, *cmd]
        cmd = ssh + ['--', a.ssh, shlex.join(cmd)]
    return cmd


async def open_source_stream(a, source):
    line = await asyncio.wait_for(source.stdout.readline(), 15)
    if not line:
        raise RuntimeError('source did not start; check SSH and remote Python/aioquic')
    ready = json.loads(line)
    cfg = QuicConfiguration(is_client=True, alpn_protocols=['hidra-snp'], server_name='qk-trial')
    cfg.load_verify_locations(cadata=ready['cert'].encode())
    return connect(a.host, a.port, configuration=cfg), ready['token']


async def probe(a):
    source = await asyncio.create_subprocess_exec(*source_command(a, 0), stdout=asyncio.subprocess.PIPE)
    try:
        connection, token = await open_source_stream(a, source)
        async with connection as conn:
            reader, writer = await conn.create_stream()
            writer.write(token.encode())
            payload = await reader.read()
            if not payload or len(payload) % RECORD.size:
                raise RuntimeError('probe received an incomplete snapshot stream')
            writer.write(b'K')
            await writer.drain()
            end = json.loads(await source.stdout.readline())
            if end.get('snapshots') != len(payload) // RECORD.size or await source.wait():
                raise RuntimeError('probe failed snapshot count check')
        print('Authenticated QUIC/UDP probe passed.', flush=True)
    finally:
        if source.returncode is None:
            source.kill()
            await source.wait()


async def trial(a, hid):
    expected = [('WS'[i % 2], value) for i in range(a.holds) for value in ('PRESS', 'RELEASE')]
    with (a.out/'snapshot-daemon.log').open('x') as log, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        daemon = await asyncio.create_subprocess_exec(str(a.daemon.resolve()), '--udp-edges', '127.0.0.1:0',
            '--hid-fd', str(hid.fileno()), '--edge-trace', str(a.out/'snapshot-worker.csv'),
            '--benchmark-snapshots', '--deadline-ms', '0', '--stuck-ms', '0', '--watchdog-ms', '0',
            pass_fds=(hid.fileno(),), stderr=log)
        source = None
        destination = None
        try:
            for _ in range(250):
                m = re.search(r'udp_port=(\d+)', (a.out/'snapshot-daemon.log').read_text())
                if m:
                    break
                await asyncio.sleep(.02)
            else:
                raise RuntimeError('native daemon did not start')
            destination = ('127.0.0.1', int(m[1]))
            source = await asyncio.create_subprocess_exec(*source_command(a, a.holds), stdout=asyncio.subprocess.PIPE)
            connection, token = await open_source_stream(a, source)
            intents = []
            end = {}
            received = 0
            order = InputOrder()

            async def edges(trace):
                async for line in source.stdout:
                    row = json.loads(line)
                    if row['kind'] == 'end':
                        end.update(row)
                        return
                    if row['kind'] != 'edge':
                        raise ValueError('unexpected source record')
                    row['host_ns'] = time.monotonic_ns()
                    if row['revision'] != len(intents) + 1:
                        raise ValueError('nonconsecutive source intention revision')
                    row['forwarded'] = not row['omit'] and order.edge(row['revision'], row['key'], row['down'])
                    if row['forwarded']:
                        direction = 'down' if row['down'] else 'up'
                        udp.sendto(f"{direction} {row['key']}".encode(), destination)
                    trace.write(json.dumps(row) + '\n')
                    intents.append(row)

            async with connection as conn:
                reader, writer = await conn.create_stream()
                writer.write(token.encode())

                async def snapshots(trace):
                    nonlocal received
                    while True:
                        try:
                            record = await reader.readexactly(RECORD.size)
                        except asyncio.IncompleteReadError as exc:
                            if exc.partial:
                                raise ValueError('truncated snapshot') from exc
                            break
                        version, seq, ms, mods, bitmap, revision = RECORD.unpack(record)
                        if version != 2 or seq != received:
                            raise ValueError('snapshot version or sequence mismatch')
                        trace.write(f"{seq},{ms},{time.monotonic_ns()},{bitmap[2]},{bitmap[3]},{revision}\n")
                        merged = order.snapshot(revision, bitmap)
                        udp.sendto(struct.pack('!IIQI32s', 1, seq, ms, mods, merged), destination)
                        received += 1
                    writer.write(b'K')
                    await writer.drain()

                with (a.out/'snapshot-intents.jsonl').open('x') as it, (a.out/'snapshot-arrivals.csv').open('x') as st:
                    st.write('seq,source_ms,host_ns,bitmap_byte_2,bitmap_byte_3,revision\n')
                    await asyncio.gather(edges(it), snapshots(st))
            if await source.wait() or received == 0 or received != end.get('snapshots'):
                raise RuntimeError('incomplete source or snapshot stream')
            await asyncio.sleep(.5)
            observation_end = time.monotonic_ns()
        finally:
            if source and source.returncode is None:
                source.kill()
                await source.wait()
            if daemon.returncode is None:
                daemon.send_signal(signal.SIGTERM)
                if destination:
                    udp.sendto(b'quit', destination)
                try:
                    await asyncio.wait_for(daemon.wait(), 2)
                except TimeoutError:
                    daemon.kill()
                    await daemon.wait()
    records = [json.loads(line) for line in (a.out/'motion-events.jsonl').read_text().splitlines()]
    records = [r for r in records if r['ns'] <= observation_end]
    dispatch = [(r['key'], r['value']) for r in records if r['kind'] == 'event']
    count = re.search(r'\[benchmark\] snapshots=(\d+)', (a.out/'snapshot-daemon.log').read_text())
    omit = [r['hold'] for r in intents if r['omit']]
    intent_ok = [(r['key'].upper(), 'PRESS' if r['down'] else 'RELEASE') for r in intents] == expected
    expected_omit = list(range(a.drop_every, a.holds+1, a.drop_every)) if a.drop_every else []
    passed = (dispatch == expected and intent_ok and omit == expected_omit and
              not any(r['kind'] == 'failure' for r in records) and daemon.returncode == 0 and
              count is not None and int(count[1]) == received)
    summary = dict(endpoint='Blender event dispatch', path='WAN' if a.ssh else 'loopback',
                   holds=a.holds, withheld=omit, expected=len(expected), observed=len(dispatch),
                   ordering='source-revision-per-key', stale_edges=order.stale_edges,
                   protected_snapshots=order.protected_snapshots,
                   exact_order=dispatch == expected, snapshots=received, skipped_slots=end['skipped_slots'],
                   first_intent_at_relay_ns=intents[0]['host_ns'] if intents else None,
                   last_dispatch_ns=max((r['ns'] for r in records if r['kind']=='event'), default=None),
                   daemon_snapshots=int(count[1]) if count else None, passed=passed)
    (a.out/'snapshot-summary.json').write_text(json.dumps(summary, indent=2)+'\n')
    print(json.dumps(summary), flush=True)
    if not passed:
        raise RuntimeError('camera trial failed qualification; retain the trace')


async def main(a):
    if a.holds < 1 or a.drop_every < 0 or (a.ssh and not a.host):
        raise ValueError('invalid hold count, omission interval or missing controller address')
    a.host = a.host or '127.0.0.1'
    if a.probe:
        try:
            await asyncio.wait_for(probe(a), 16)
        except asyncio.TimeoutError as exc:
            raise RuntimeError('QUIC probe timed out; check UDP 4445 to the controller from this workstation') from exc
        return
    if not a.out or not a.daemon:
        raise ValueError('the trial requires --out and --daemon')
    if a.progress:
        for _ in range(250):
            if a.progress.exists() and 'progress=continue' in a.progress.read_text():
                break
            await asyncio.sleep(.1)
        else:
            raise RuntimeError('capture did not start')
    with socket.socket(fileno=a.hid_fd) if a.hid_fd is not None else socket.socket(socket.AF_UNIX) as hid:
        if a.hid_fd is None:
            hid.connect(str(a.out/'camera.sock'))
        await asyncio.wait_for(trial(a, hid), 45 + 2*a.holds)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--probe', action='store_true')
    p.add_argument('--out', type=Path)
    p.add_argument('--daemon', type=Path)
    p.add_argument('--hid-fd', type=int)
    p.add_argument('--progress', type=Path)
    p.add_argument('--holds', type=int, default=28)
    p.add_argument('--drop-every', type=int, default=4)
    p.add_argument('--port', type=int, default=4445)
    p.add_argument('--ssh')
    p.add_argument('--host')
    p.add_argument('--identity', type=Path)
    p.add_argument('--remote-python', default='.venvs/qk-snapshot/bin/python')
    asyncio.run(main(p.parse_args()))
