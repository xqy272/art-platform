"""Install the pinned renderer and curated effects. The worker never downloads files."""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
from pathlib import Path
from urllib.request import Request, urlopen
from zipfile import ZipFile


HERE = Path(__file__).resolve().parent
LOCK = json.loads((HERE / "runtime.lock.json").read_text(encoding="utf-8"))


def fetch(url, limit):
    with urlopen(Request(url, headers={"User-Agent": "local-2d-studio"}), timeout=30) as response:
        result = response.read(limit + 1)
    if len(result) > limit:
        raise ValueError("上游文件超出安装大小上限")
    return result


def git_blob(payload):
    return hashlib.sha1(f"blob {len(payload)}\0".encode() + payload).hexdigest()


def install(cache=None):
    release = LOCK["release"]
    archive = ((cache / "EffekseerForWebGL170e.zip").read_bytes() if cache else fetch(release["url"], 8 * 1024**2))
    if hashlib.sha256(archive).hexdigest() != release["sha256"]:
        raise ValueError("Effekseer 发布包校验失败")
    with ZipFile(io.BytesIO(archive)) as zip_file:
        outputs = {name: zip_file.read(name) for name in release["files"]}
    for name, expected in release["files"].items():
        if hashlib.sha256(outputs[name]).hexdigest() != expected:
            raise ValueError("Effekseer 文件校验失败：" + name)
    materials = LOCK["materials"]

    def material(entry):
        name, sha = entry
        if cache:
            data = (cache / "web" / name).read_bytes()
        else:
            url = f"https://api.github.com/repos/{materials['repository']}/git/blobs/{sha}"
            data = base64.b64decode(json.loads(fetch(url, 4 * 1024**2))["content"], validate=False)
        if git_blob(data) != sha:
            raise ValueError("特效素材校验失败：" + name)
        return name, data

    with ThreadPoolExecutor(max_workers=4) as pool:
        outputs.update(pool.map(material, materials["files"].items()))
    destination = HERE.parent / "tools" / LOCK["renderer"]
    outputs["LICENSE"] = (HERE / "EFFEKSEER_LICENSE").read_bytes()
    outputs["NOTICE.md"] = (HERE / "NOTICE.md").read_bytes()
    for name, payload in outputs.items():
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(target.suffix + ".part")
        temporary.write_bytes(payload)
        temporary.replace(target)
    print(f"本地特效渲染包已校验：{LOCK['renderer']}，{len(LOCK['presets'])} 个预设")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, help="可选：含已下载发布包和 web/ 素材的验证缓存")
    install(parser.parse_args().cache)
