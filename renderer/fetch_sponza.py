"""Fetch the pinned Khronos Crytek Sponza glTF and its referenced assets."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from urllib.parse import unquote
from urllib.request import urlopen

REV = "4995a638c96dbc94376d3d6164e70fee3ac7f7a2"
BASE = f"https://raw.githubusercontent.com/KhronosGroup/glTF-Sample-Assets/{REV}/Models/Sponza/"


def fetch(output):
    def download(name):
        dest = output / unquote(name)
        if not dest.resolve().is_relative_to(output.resolve()):
            raise ValueError(f"Invalid asset path {name}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        temp = dest.with_suffix(dest.suffix + ".part")
        with urlopen(BASE + name, timeout=60) as src, temp.open("wb") as out:
            while chunk := src.read(1024 * 1024):
                out.write(chunk)
        temp.replace(dest)
        return dest

    scene = download("glTF/Sponza.gltf")
    doc = json.loads(scene.read_text())
    assets = {"glTF/" + obj["uri"] for obj in doc["buffers"] + doc["images"]}
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(download, sorted(assets | {"README.md"})))
    print(f"{scene} | {len(assets)} external assets | {REV}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    fetch(parser.parse_args().output)
