"""Reuse one paid edit for a deterministic, inspectable hard-preserve workflow."""
from io import BytesIO
import json
from pathlib import Path

from PIL import Image, ImageDraw

from .production import Production
from .service import ArtService
from .workspace import Workspace, serialize


def main():
    root = Path(".art-verification/provider-acceptance").resolve()
    reports = [json.loads(path.read_text(encoding="utf-8")) for path in root.glob("case_*.json")]
    case = next(report for report in reports if report["case"] == "edit" and report["work"]["state"] == "ready")
    service = ArtService(Workspace(root))
    production, project = Production(service), case["project_id"]
    base, edited = case["work"]["base_version_id"], case["work"]["version_id"]
    with Image.open(BytesIO(service.version_media(base))) as image:
        size = image.size
    resize = production.submit("actual-edit-explicit-resize", project, "local.resize@1", edited,
                               {"width": size[0], "height": size[1], "sampling": "lanczos"})
    if service.work(resize["id"])["state"] == "queued":
        production.run(production.claim())
    resized = service.work(resize["id"])["version_id"]
    with BytesIO() as output:
        mask = Image.new("RGB", size, "black")
        ImageDraw.Draw(mask).rectangle((180, 680, 255, 775), fill="white")
        mask.save(output, format="PNG")
        reference = service.import_png(project, "actual-edit-mask", "底座标记可写区.png", output.getvalue())
    work = production.submit("actual-edit-hard-composite", project, "local.masked_composite@1", base, {}, [
        {"version_id": resized, "role": "edited"}, {"version_id": reference["version"]["id"], "role": "mask"},
    ])
    if service.work(work["id"])["state"] == "queued":
        production.run(production.claim())
    state = service.work(work["id"])
    if state["state"] != "ready":
        raise AssertionError(state)
    with Image.open(BytesIO(service.version_media(base))) as before, Image.open(BytesIO(service.version_media(state["version_id"]))) as after:
        before, after = before.convert("RGBA"), after.convert("RGBA")
        changed_inside, preserved = 0, 0
        for y in range(size[1]):
            for x in range(size[0]):
                if 180 <= x <= 255 and 680 <= y <= 775:
                    changed_inside += before.getpixel((x, y)) != after.getpixel((x, y))
                else:
                    if before.getpixel((x, y)) != after.getpixel((x, y)):
                        raise AssertionError("protected RGBA changed")
                    preserved += 1
    data = service.version_media(state["version_id"])
    (root / "actual-edit-hard-preserve.png").write_bytes(data)
    report = {"work_id": work["id"], "version_id": state["version_id"], "size": size,
              "explicit_resize": resize["id"], "protected_pixels_unchanged": preserved,
              "changed_inside": changed_inside, "new_provider_requests": 0,
              "artistic_review": "the supplied original and the returned local candidate still need normal project review"}
    (root / "hard-preserve-report.json").write_text(serialize(report), encoding="utf-8")
    print(serialize(report))


if __name__ == "__main__":
    main()
