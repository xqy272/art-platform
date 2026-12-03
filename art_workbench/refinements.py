"""Preview and submit one normalized local recipe against one immutable base."""
from __future__ import annotations

import json

from .errors import WorkbenchError
from .pipeline_refine import METHOD
from .production import Production
from .references import freeze_reference, reference_shape
from .service import version_for
from .workspace import new_id, serialize, sha, timestamp


class Refinements:
    def __init__(self, service):
        self.service, self.ws = service, service.workspace

    def normalize(self, project, body):
        if not isinstance(body, dict) or set(body) - {"base_version_id", "operation", "scope", "settings", "refs"}:
            raise WorkbenchError(422, "invalid_refinement", "需要确切基底、类型化范围和加工参数。")
        from .pipeline_catalog import validate_params
        params = {k: body.get(k) for k in ("operation", "scope", "settings")}
        validate_params(METHOD, params)
        refs = body.get("refs", [])
        if not isinstance(refs, list) or len(refs) > 12:
            raise WorkbenchError(422, "invalid_refinement", "精修参考格式无效。")
        with self.ws.transaction() as db:
            version = version_for(db, body.get("base_version_id"), project)
            frozen = [freeze_reference(db, project, reference_shape(r, recipe=True)) for r in refs]
        return {"base_version_id": version["id"], "base_sha256": version["blob"], "params": params, "refs": frozen}

    def preview(self, key, project, body):
        recipe = self.normalize(project, body)
        digest = sha(serialize(recipe).encode())
        with self.ws.transaction() as db:
            _, old = self.ws.previous_command(db, f"{project}.refinement.preview", key, body)
        if old:
            return old
        production = Production(self.service)
        row = {"refs": serialize(recipe["refs"]), "base_version_id": recipe["base_version_id"], "project_id": project, "method": METHOD}
        inputs = production.inputs(row)
        from .pipeline_media import execute
        result = execute(METHOD, inputs, recipe["params"])
        raw = result.files[result.metadata["primary_file"]]
        report = {"method": METHOD, "recipe_hash": digest, "base_version_id": recipe["base_version_id"],
                  "base_sha256": recipe["base_sha256"], "metadata": result.metadata,
                  "files": {name: sha(data) for name, data in result.files.items()}, "artistic_review": "pending"}
        with self.ws.media_guard:
            preview_blob = self.ws.put_blob(raw)
            report_blob = self.ws.put_blob(serialize(report).encode())
            def apply(db):
                identifier = new_id("refinement")
                db.execute("INSERT INTO refinement_previews VALUES(?,?,?,?,?,?,?,?)",
                           (identifier, project, recipe["base_version_id"], digest, serialize(recipe), preview_blob, report_blob, timestamp()))
                return {"id": identifier, "recipe_hash": digest, "base_version_id": recipe["base_version_id"],
                        "base_sha256": recipe["base_sha256"], "preview_url": f"/api/v2/refinements/{identifier}/preview",
                        "report": report}
            return self.ws.command(f"{project}.refinement.preview", key, body, apply)

    def submit(self, key, identifier, body):
        with self.ws.transaction() as db:
            row = db.execute("SELECT * FROM refinement_previews WHERE id=?", (identifier,)).fetchone()
        if row is None:
            raise WorkbenchError(404, "refinement_missing", "没有找到此精修预览。")
        recipe = self.normalize(row["project_id"], body.get("recipe"))
        digest = sha(serialize(recipe).encode())
        if digest != row["recipe_hash"] or body.get("recipe_hash") != digest:
            raise WorkbenchError(409, "refinement_preview_stale", "范围、基底或参数已改动，请重新预览后确认。")
        return Production(self.service).submit(key, row["project_id"], METHOD, recipe["base_version_id"], recipe["params"], recipe["refs"])

    def media(self, identifier):
        with self.ws.transaction() as db:
            row = db.execute("SELECT preview_blob FROM refinement_previews WHERE id=?", (identifier,)).fetchone()
        if row is None:
            raise WorkbenchError(404, "refinement_missing", "没有找到此精修预览。")
        return self.ws.read_blob(row["preview_blob"])
