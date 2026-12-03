"""Resolve purpose-specific choices in the same transaction as message receipt."""
from __future__ import annotations

import json

from .errors import WorkbenchError
from .workspace import event, serialize

PURPOSES = ("assistant", "image", "video")
KINDS = {"assistant": ("chat", "cli"), "image": ("image",), "video": ("video",)}
INHERIT = {"mode": "inherit"}


def saved_choices(db, table, field, identifier):
    row = db.execute(f"SELECT rev,choices FROM {table} WHERE {field}=?", (identifier,)).fetchone()
    return (row["rev"], json.loads(row["choices"])) if row else (0, {})


def lookup(db, role, connection_id=None, rev=None):
    if connection_id:
        row = db.execute("""SELECT v.config FROM connection_versions v JOIN connections c ON c.id=v.connection_id
                          WHERE c.id=? AND v.rev=COALESCE(?,c.config_version)""", (connection_id, rev)).fetchone()
        if row:
            config = json.loads(row["config"])
            if config["kind"] in KINDS[role]:
                return config
        raise WorkbenchError(409, "model_selection_missing", "找不到适用于此用途的连接版本。", purpose=role)
    for kind in KINDS[role]:
        row = db.execute("SELECT id,config_version FROM connections WHERE kind=? AND is_default=1", (kind,)).fetchone()
        if row:
            return lookup(db, role, row["id"], row["config_version"])
    return None


def validate_choices(db, values):
    if not isinstance(values, dict) or set(values) - set(PURPOSES):
        raise WorkbenchError(422, "invalid_model_choices", "请选择助手、图像和视频用途。")
    choices = {}
    for role, choice in values.items():
        if not isinstance(choice, dict) or choice.get("mode") not in ("inherit", "explicit", "disabled"):
            raise WorkbenchError(422, "invalid_model_choice", "请选择继承、指定连接或关闭。", purpose=role)
        if choice["mode"] == "explicit":
            if (set(choice) != {"mode", "connection_id", "connection_rev"} or not isinstance(choice["connection_id"], str)
                    or type(choice["connection_rev"]) is not int or choice["connection_rev"] < 1):
                raise WorkbenchError(422, "invalid_model_choice", "请指定已配置的连接及其版本。", purpose=role)
            lookup(db, role, choice["connection_id"], choice["connection_rev"])
        elif set(choice) != {"mode"}:
            raise WorkbenchError(422, "invalid_model_choice", "继承或关闭时不应附带连接数据。", purpose=role)
        choices[role] = dict(choice)
    return choices


def selection(db, project, conversation=None, overrides=None):
    rev, thread = saved_choices(db, "conversation_settings", "conversation_id", conversation)
    project_rev, project_choices = saved_choices(db, "project_model_settings", "project_id", project)
    override = validate_choices(db, overrides) if overrides is not None else {}
    resolved = {}
    for role in PURPOSES:
        layers = {"turn": override.get(role, INHERIT), "conversation": thread.get(role, INHERIT),
                  "project": project_choices.get(role, INHERIT)}
        source, choice = next(((s, c) for s, c in layers.items() if c["mode"] != "inherit"), ("workspace", INHERIT))
        if choice["mode"] == "disabled":
            resolved[role] = {"source": source, "state": "disabled"}
        else:
            try:
                config = lookup(db, role, choice.get("connection_id"), choice.get("connection_rev"))
            except WorkbenchError:
                config = None
            resolved[role] = {"source": source, "state": "configured" if config else "unconfigured"}
            if config:
                resolved[role].update(connection_id=config["id"], connection_rev=config["config_version"],
                                      name=config["name"], model=config["model"], protocol=config["protocol"],
                                      kind=config["kind"])
    return {"settings_rev": rev if conversation else project_rev, "project_settings_rev": project_rev,
            "choices": {role: (thread if conversation else project_choices).get(role, INHERIT) for role in PURPOSES},
            "resolved": resolved}


def frozen_config(db, models, role):
    item = models.get(role, {})
    if item.get("state") != "configured":
        raise WorkbenchError(409, "model_disabled" if item.get("state") == "disabled" else "connection_missing",
                             "此用途已关闭。" if item.get("state") == "disabled" else "此轮未绑定该用途的连接。",
                             purpose=role)
    return lookup(db, role, item["connection_id"], item["connection_rev"])


def update_choices(workspace, key, identifier, body, *, project_level=False):
    from .collaboration import conversation_for
    from .service import project_for
    expected = body.get("settings_rev")
    if type(expected) is not int or expected < 0:
        raise WorkbenchError(422, "settings_revision_required", "需要当前设置修订。")

    def apply(db):
        if project_level:
            project_for(db, identifier)
            table, column, project, thread = "project_model_settings", "project_id", identifier, None
        else:
            project = conversation_for(db, identifier)["project_id"]
            table, column, thread = "conversation_settings", "conversation_id", identifier
        current = selection(db, project, thread)
        if current["settings_rev"] != expected:
            raise WorkbenchError(409, "settings_changed", "模型选择已被更新；请重新读取，草稿仍可继续编辑。",
                                 current=current)
        choices = {**current["choices"], **validate_choices(db, body.get("choices"))}
        db.execute(f"""INSERT INTO {table}({column},rev,choices) VALUES (?,?,?)
                     ON CONFLICT({column}) DO UPDATE SET rev=excluded.rev,choices=excluded.choices""",
                   (identifier, expected + 1, serialize(choices)))
        event(db, project, "models.settings_changed", identifier, settings_rev=expected + 1)
        return selection(db, project, thread)
    return workspace.command(f"{identifier}.model_settings", key, body, apply)
