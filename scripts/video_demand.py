"""Profile a video-only MPEG-TS file as a sequence of periodic byte demands."""
import argparse
import json
import math
from pathlib import Path
import subprocess


def profile(path, rates):
    data = json.loads(subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_packets", "-show_entries",
         "packet=stream_index,pts_time,pos,size", "-of", "json", str(path)]))["packets"]
    if len({row["stream_index"] for row in data}) != 1 or len(data) < 2:
        raise ValueError("expected one stream with at least two pictures")
    times = [float(row["pts_time"]) for row in data]
    gaps = [b-a for a,b in zip(times,times[1:])]
    positions = [int(row["pos"]) for row in data]
    if min(gaps)<=0 or any(a>=b for a,b in zip(positions,positions[1:])):
        raise ValueError("expected strictly increasing PTS and packet file offsets")
    # Assign file preamble to picture zero and trailing bytes to the last picture.
    offsets = [0,*positions[1:],path.stat().st_size]
    sizes = [b-a for a,b in zip(offsets,offsets[1:])]
    horizon = times[-1]-times[0]+1/60
    out = dict(pictures=len(sizes), duration_s=horizon, ts_bytes=sum(sizes),
               mean_mbit_s=8*sum(sizes)/1e6/horizon, mean_picture_bytes=sum(sizes)/len(sizes),
               p99_picture_bytes=sorted(sizes)[math.ceil(.99*len(sizes))-1],
               max_picture_bytes=max(sizes), constant_service_scenarios=[])
    for rate in rates:
        if rate<=0:
            raise ValueError("goodput must be positive")
        free = times[0]
        responses = []
        for release, size in zip(times,sizes):
            free = max(free,release)+8*size/(rate*1e6)
            responses.append((free-release)*1000)
        out["constant_service_scenarios"].append(dict(mbit_s=rate,
            isolated_largest_ms=max(sizes)*8/(rate*1000), max_fifo_ms=max(responses),
            over_one_period=sum(r>1000/60+1e-6 for r in responses)))
    return out


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("file",type=Path)
    p.add_argument("--mbit",nargs="+",type=float,default=[12,20,100])
    a=p.parse_args()
    print(json.dumps(profile(a.file,a.mbit),indent=2))
