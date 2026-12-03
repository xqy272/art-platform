"""Durable waits and an idempotent result consumer independent of browser presence."""
from __future__ import annotations

from io import BytesIO
import json

from PIL import Image

from .errors import WorkbenchError
from .workspace import event, new_id, serialize, sha, timestamp


def register_wait(db, plan, rev, step_id, work):
    row = db.execute("""SELECT p.turn_id,t.message_id,t.context FROM art_plans p JOIN chat_turns t ON t.id=p.turn_id
                        WHERE p.id=? AND p.rev=?""", (plan, rev)).fetchone()
    source = db.execute("SELECT epoch FROM work_orders WHERE id=?", (work,)).fetchone()
    context = json.loads(row["context"])
    db.execute("""INSERT OR IGNORE INTO work_waits VALUES (?,?,?,?,?,?,?,?,?,'pending',?)""",
               (new_id("wait"), row["turn_id"], row["message_id"], context.get("branch_parent_id"),
                plan, rev, step_id, work, source["epoch"], timestamp()))
    # A user decision can create work after the text response has finished.
    db.execute("""UPDATE chat_turns SET state='waiting_work',updated_at=?
                  WHERE id=? AND state IN ('waiting_decision','completed')""", (timestamp(), row["turn_id"]))


class WorkResults:
    def __init__(self, service):
        self.service, self.ws = service, service.workspace

    def park(self, turn):
        with self.ws.transaction(write=True) as db:
            current = db.execute("SELECT state,epoch FROM chat_turns WHERE id=?", (turn["id"],)).fetchone()
            if not current or current["state"] != "running" or current["epoch"] != turn["epoch"]:
                return False
            plan = db.execute("SELECT * FROM art_plans WHERE turn_id=? ORDER BY rev DESC LIMIT 1", (turn["id"],)).fetchone()
            if not plan or plan["state"] in ("completed", "dismissed", "stopped"):
                return False
            pending = db.execute("SELECT 1 FROM work_waits WHERE turn_id=? AND state='pending'", (turn["id"],)).fetchone()
            if plan["state"] == "blocked" and turn.get("_planning_revision") and not pending:
                return False
            state = "waiting_work" if pending else "waiting_decision" if plan["state"] in ("needs_decision", "blocked") else None
            if not state:
                return False
            db.execute("UPDATE chat_turns SET state=?,updated_at=? WHERE id=?", (state, timestamp(), turn["id"]))
            if turn.get("assistant_id"):
                db.execute("UPDATE messages SET state='complete',text=CASE WHEN text='' THEN ? ELSE text END WHERE id=?",
                           ("制作已登记，等待实际结果。" if pending else "计划已保存，等待核对范围。", turn["assistant_id"]))
            event(db, json.loads(turn["context"])["project_id"], "turn." + state, turn["id"], plan_id=plan["id"])
        return True

    def consume(self):
        """Cursor is only a scan optimization; pending waits also reconcile old events."""
        with self.ws.media_guard, self.ws.transaction(write=True) as db:
            maximum = db.execute("SELECT COALESCE(MAX(seq),0) FROM events").fetchone()[0]
            cursor = db.execute("SELECT value FROM meta WHERE key='agent_result_cursor'").fetchone()
            after = int(cursor[0]) if cursor and str(cursor[0]).isdecimal() else 0
            if after > maximum:
                after = 0
            # Bound scan progress. A wait registered after publication remains
            # discoverable by work identity even after this cursor advances.
            batch = db.execute("SELECT seq FROM events WHERE seq>? ORDER BY seq LIMIT 250", (after,)).fetchall()
            next_cursor = batch[-1]["seq"] if batch else after
            db.execute("INSERT INTO meta VALUES('agent_result_cursor',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                       (str(next_cursor),))
            rows = db.execute("""
                SELECT q.*,w.state AS work_state,w.epoch AS current_epoch,w.method,w.params,w.base_version_id,
                       w.project_id,t.context,t.state AS turn_state,t.epoch AS turn_epoch
                FROM work_waits q JOIN work_orders w ON w.id=q.work_id JOIN chat_turns t ON t.id=q.turn_id
                WHERE q.state='pending' AND t.state IN ('waiting_work','stopped') LIMIT 128
            """).fetchall()
            resumed = set()
            for row in rows:
                if row["turn_state"] == "stopped" or row["current_epoch"] != row["work_epoch"]:
                    db.execute("UPDATE work_waits SET state='superseded' WHERE id=?", (row["id"],))
                    continue
                if row["work_state"] not in ("ready", "failed", "stopped", "paused", "acceptance_unknown", "interrupted"):
                    continue
                result = db.execute("SELECT * FROM versions WHERE work_id=? ORDER BY created_at,id LIMIT 1", (row["work_id"],)).fetchone()
                result_event = db.execute("""SELECT * FROM events WHERE project_id=?
                    AND (json_extract(payload,'$.work_id')=? OR entity_id=?)
                    AND kind IN ('asset.version_ready','work.failed','work.stopped','work.paused','work.acceptance_unknown',
                                 'work.controlled','work.stop','work.interrupted') ORDER BY seq DESC LIMIT 1""",
                    (row["project_id"], row["work_id"], row["work_id"])).fetchone()
                if not result_event:
                    continue
                version = result["id"] if result else None
                inspection = self.inspect(db, row, result)
                blob = self.ws.put_blob(serialize(inspection).encode())
                inserted = db.execute("""INSERT OR IGNORE INTO work_consumptions VALUES(?,?,?,?,?,?,?)""",
                    (row["id"], result_event["seq"], row["turn_id"], row["work_id"], version, blob, timestamp())).rowcount
                if not inserted:
                    continue
                db.execute("UPDATE work_waits SET state='consumed' WHERE id=?", (row["id"],))
                success = row["work_state"] == "ready" and inspection["technical_pass"]
                db.execute("UPDATE art_plan_steps SET state=? WHERE plan_id=? AND plan_rev=? AND step_id=?",
                           ("completed" if success else "blocked", row["plan_id"], row["plan_rev"], row["step_id"]))
                db.execute("UPDATE art_plans SET state=?,updated_at=? WHERE id=? AND rev=?",
                           ("reviewing" if success else "blocked", timestamp(), row["plan_id"], row["plan_rev"]))
                step_detail = json.loads(db.execute("SELECT detail FROM art_plan_steps WHERE plan_id=? AND plan_rev=? AND step_id=?",
                    (row["plan_id"], row["plan_rev"], row["step_id"])).fetchone()[0])
                if step_detail.get("local_decision"):
                    plan_detail = json.loads(db.execute("SELECT detail FROM art_plans WHERE id=? AND rev=?",
                        (row["plan_id"], row["plan_rev"])).fetchone()[0])
                    plan_detail["review"] = {"work_id": row["work_id"], "version_id": version,
                        "inspection_blob": blob, "outcome": "technical_pass_needs_human" if success else "needs_revision",
                        "note": "本地画布处理已核对文件；角色比例、姿态与动画效果仍待审阅。" if success else "画布处理未完成，请查看制作记录。"}
                    db.execute("UPDATE art_plans SET state=?,detail=?,updated_at=? WHERE id=? AND rev=?",
                               ("completed" if success else "blocked", serialize(plan_detail), timestamp(), row["plan_id"], row["plan_rev"]))
                    db.execute("UPDATE chat_turns SET state=?,updated_at=? WHERE id=? AND state='waiting_work'",
                               ("completed" if success else "waiting_decision", timestamp(), row["turn_id"]))
                    event(db, row["project_id"], "work.result_consumed", row["work_id"], turn_id=row["turn_id"],
                          version_id=version, result_event_seq=result_event["seq"], inspection_blob=blob, local_decision=True)
                    continue
                current = db.execute("SELECT context FROM chat_turns WHERE id=?", (row["turn_id"],)).fetchone()
                context = json.loads(current["context"])
                notification = {"work_id": row["work_id"], "work_epoch": row["work_epoch"], "event_seq": result_event["seq"],
                                "version_id": version, "inspection_blob": blob, "step_id": row["step_id"],
                                "plan_id": row["plan_id"], "plan_rev": row["plan_rev"]}
                context.setdefault("result_events", []).append(notification)
                context["phase"] = "review" if success else "revise"
                db.execute("""UPDATE chat_turns SET context=?,state='queued',error=NULL,updated_at=?
                              WHERE id=? AND state='waiting_work'""", (serialize(context), timestamp(), row["turn_id"]))
                event(db, row["project_id"], "work.result_consumed", row["work_id"], turn_id=row["turn_id"],
                      version_id=version, result_event_seq=result_event["seq"], inspection_blob=blob)
                resumed.add(row["turn_id"])
            return len(resumed)

    def inspect(self, db, wait, version):
        evidence = {"work_id": wait["work_id"], "state": wait["work_state"], "version_id": version["id"] if version else None,
                    "technical_pass": False, "artistic_status": "requires_human_review", "auto_adopted": False}
        if not version:
            return evidence
        raw = self.ws.read_blob(version["blob"])
        with Image.open(BytesIO(raw)) as decoded:
            evidence.update(width=decoded.width, height=decoded.height, sha256=sha(raw), decoded=True)
        evidence["technical_pass"] = (evidence["sha256"] == version["blob"]
                                      and (evidence["width"], evidence["height"]) == (version["width"], version["height"]))
        if wait["method"] == "local.crop@1":
            from .media import crop_png
            base = db.execute("SELECT blob FROM versions WHERE id=?", (wait["base_version_id"],)).fetchone()
            expected = crop_png(self.ws.read_blob(base["blob"]), json.loads(wait["params"]))
            evidence.update(crop_matches_frozen_input=expected == raw, original_sha256=base["blob"])
            evidence["technical_pass"] &= expected == raw
        meta = db.execute("SELECT detail,files FROM version_metadata WHERE version_id=?", (version["id"],)).fetchone()
        if meta:
            evidence["metadata"] = json.loads(meta["detail"])
            evidence["files"] = [{"name": name, "sha256": digest} for name, digest in json.loads(meta["files"]).items()]
            evidence["contract_issues"] = []
            from .review_guidance import technical_issues
            evidence["contract_issues"].extend(technical_issues(evidence["metadata"], json.loads(wait["params"])))
            technical = evidence["metadata"].get("technical", {})
            if technical.get("size_matches_request") is False:
                from .task_context import canvas_required
                plan = db.execute("SELECT * FROM art_plans WHERE id=? AND rev=?", (wait["plan_id"], wait["plan_rev"])).fetchone()
                evidence["contract_issues"].append({"code": "canvas_size_mismatch",
                    "expected": technical.get("requested_size"), "actual": technical.get("actual_size"),
                    "requires_resolution": canvas_required(db, plan, technical.get("requested_size")) if plan else False,
                    "message": "实际画幅与生成参数不同；只有用户或项目明确规定尺寸时才构成交付冲突。"})
        return evidence

    def review(self, turn, args, key):
        """Record actual result review before enabling dependencies; never adopt."""
        def apply(db):
            row = db.execute("""SELECT c.*,q.plan_id,q.plan_rev FROM work_consumptions c JOIN work_waits q ON q.id=c.wait_id
                JOIN work_orders w ON w.id=c.work_id AND w.epoch=q.work_epoch
                JOIN chat_turns t ON t.id=c.turn_id WHERE c.turn_id=? AND c.work_id=? AND t.state='running' AND t.epoch=?""",
                (turn["id"], args["work_id"], turn["epoch"])).fetchone()
            if not row:
                raise WorkbenchError(404, "result_not_available", "这轮没有此项已消费的结果。")
            actual = json.loads(self.ws.read_blob(row["inspection_blob"]))
            if args["inspection_sha256"] != row["inspection_blob"]:
                raise WorkbenchError(409, "result_review_changed", "检查回执已变化，请核对实际证据。")
            outcome = {"technical_pass": "technical_pass_needs_human"}.get(args["outcome"], args["outcome"])
            if outcome not in ("technical_pass_needs_human", "needs_revision"):
                raise WorkbenchError(422, "invalid_result_review", "请说明技术通过待人审或需要返工。")
            if outcome == "technical_pass_needs_human" and not actual["technical_pass"]:
                raise WorkbenchError(409, "technical_check_failed", "实际技术检查未通过，不能记为技术合格。")
            if outcome == "technical_pass_needs_human" and any(i.get("requires_resolution", True) for i in actual.get("contract_issues", [])):
                raise WorkbenchError(409, "result_contract_unresolved", "文件可读，但交付条件仍有差异；请处理后再标记通过。")
            state = "authorized" if actual["technical_pass"] and outcome == "technical_pass_needs_human" else "blocked"
            pending = db.execute("SELECT 1 FROM art_plan_steps WHERE plan_id=? AND plan_rev=? AND state='pending'",
                                 (row["plan_id"], row["plan_rev"])).fetchone()
            if state == "authorized" and not pending:
                state = "completed"
            plan = db.execute("SELECT * FROM art_plans WHERE id=? ORDER BY rev DESC LIMIT 1", (row["plan_id"],)).fetchone()
            if plan["rev"] != row["plan_rev"]:
                raise WorkbenchError(409, "result_review_changed", "此制作已有新修订，请检查当前步骤的结果。")
            detail = json.loads(plan["detail"])
            detail["review"] = {"work_id": args["work_id"], "version_id": row["version_id"],
                                "inspection_blob": row["inspection_blob"], "outcome": outcome,
                                "note": str(args["note"])[:4000], "issues": actual.get("contract_issues", [])}
            db.execute("UPDATE art_plans SET state=?,detail=?,updated_at=? WHERE id=? AND rev=?",
                       (state, serialize(detail), timestamp(), row["plan_id"], row["plan_rev"]))
            source = db.execute("SELECT context FROM chat_turns WHERE id=?", (turn["id"],)).fetchone()
            updated_context = json.loads(source[0])
            updated_context["phase"] = "revise" if state == "blocked" else "execute" if pending else "review"
            db.execute("UPDATE chat_turns SET context=? WHERE id=?", (serialize(updated_context), turn["id"]))
            event(db, json.loads(turn["context"])["project_id"], "plan.result_reviewed", row["plan_id"],
                  work_id=args["work_id"], outcome=outcome, inspection_blob=row["inspection_blob"],
                  note=str(args["note"])[:4000], turn_id=turn["id"])
            return {"plan_id": row["plan_id"], "plan_rev": row["plan_rev"], "state": state, "auto_adopted": False,
                    **({"next_action": "revise_plan", "work_id": args["work_id"], "inspection_sha256": row["inspection_blob"],
                        "instruction": "检查问题已记录。继续提出具体修复工序并保留原目标剩余项，不让用户重新说明已知问题。"}
                       if state == "blocked" else {})}
        receipt = self.ws.command(f"{turn['id']}.result_review", key, args, apply)
        with self.ws.transaction() as db:
            turn["context"] = db.execute("SELECT context FROM chat_turns WHERE id=?", (turn["id"],)).fetchone()[0]
        if receipt["state"] == "authorized":
            from .plans import Plans
            Plans(self.service).launch(receipt["plan_id"], receipt["plan_rev"])
        return receipt
