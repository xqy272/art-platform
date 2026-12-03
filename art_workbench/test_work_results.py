"""Production result recovery, event deduplication, dependencies and safe supplements."""
import json
import unittest
from unittest.mock import patch

from . import test_deepening_boundaries as boundaries
from .agent_runtime import AgentRuntime
from .connections import Connections
from .errors import WorkbenchError
from .plans import Plans
from .production import Production
from .work_results import WorkResults
from .workspace import event, serialize


class WorkResultFlow(unittest.TestCase):
    setUp = boundaries.DeepeningBoundaries.setUp

    def ready_turn(self, text="请用这版提灯从左 20、上 20 开始裁切 393×761，给我候选"):
        Connections(self.ws).save("result-connection", {"kind": "chat", "name": "fixture", "model": "fixture",
            "base_url": "http://127.0.0.1:9", "defaults": {"max_requests": 3}})
        conv = self.collab.create("result-conversation", self.a, "候选检查")["id"]
        sent = self.collab.send("result-message", conv, {
            "text": text, "entry_action": "send", "refs": [{"version_id": self.base["id"], "purpose": "base"}]})
        return conv, sent

    def plan(self, turn, text):
        return Plans(self.service).propose(turn, {"user_quote": text, "method": "local.crop@1",
            "base_version_id": self.base["id"], "params": boundaries.RECT}, "result-plan")

    def model(self, calls):
        return {"output": [{"type": "function_call", "call_id": identifier, "name": name, "arguments": serialize(args)}
                            for identifier, name, args in calls]}

    def reviewer(self, config, method, path, body, **kwargs):
        with self.ws.transaction() as db:
            last = db.execute("SELECT * FROM work_consumptions ORDER BY event_seq DESC LIMIT 1").fetchone()
        self.assertIn(last["inspection_blob"], serialize(body))
        review_calls = [item for item in body["input"] if item.get("name") == "review_result"]
        reviewed = any(json.loads(item["arguments"])["work_id"] == last["work_id"] for item in review_calls)
        if reviewed:
            return {"output": [{"type": "message", "content": [{"type": "output_text", "text": "技术检查通过，候选待人审。"}]}]}
        return self.model([
            ("inspect-" + str(last["event_seq"]), "inspect_result", {"work_id": last["work_id"]}),
            ("review-" + str(last["event_seq"]), "review_result", {"work_id": last["work_id"],
                "inspection_sha256": last["inspection_blob"], "outcome": "technical_pass_needs_human", "note": "按实际文件核对"})])

    def test_park_restart_duplicate_results_do_not_poll_model_or_move_branch(self):
        conv, sent = self.ready_turn()
        requests = []
        def transport(_, config, method, path, body, **kwargs):
            requests.append(body)
            return self.model([("one-crop", "propose_plan", {"user_quote": "从左 20、上 20 开始裁切 393×761",
                "method": "local.crop@1", "base_version_id": self.base["id"], "params": boundaries.RECT})])
        with patch.object(Connections, "http", transport):
            self.runtime.run(self.runtime.claim())
            for _ in range(3):
                self.assertIsNone(self.runtime.claim())
        self.assertEqual(len(requests), 1)
        state = self.collab.read(conv)
        self.assertEqual(state["turns"][0]["state"], "waiting_work")
        source_message = next(m for m in state["messages"] if m["role"] == "assistant")
        work = state["turns"][0]["plan"]["steps"][0]["work_id"]
        # Another branch and saved message become current while work finishes.
        self.collab.send("result-other-branch", conv, {"text": "先只讨论材质", "entry_action": "send"})
        with self.ws.transaction(write=True) as db:
            db.execute("UPDATE chat_turns SET state='completed' WHERE id!=?", (sent["turn_id"],))
            head = db.execute("SELECT head_id FROM conversations WHERE id=?", (conv,)).fetchone()[0]
        self.service.render_crop(self.service.claim_crop())
        candidate = self.service.work(work)["version_id"]
        with self.ws.transaction(write=True) as db:
            event(db, self.a, "asset.version_ready", self.base["asset_id"], work_id=work, version_id=candidate)
        recovered = AgentRuntime(self.service)
        self.addCleanup(recovered.pool.shutdown)
        with patch.object(Connections, "http", self.reviewer):
            claimed = recovered.claim()
            self.assertEqual(claimed["id"], sent["turn_id"])
            recovered.run(claimed)
        with self.ws.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM work_orders").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM work_consumptions").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT head_id FROM conversations WHERE id=?", (conv,)).fetchone()[0], head)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM adoption").fetchone()[0], 0)
        self.assertEqual(self.collab.read(conv)["turns"][0]["plan"]["state"], "completed")
        self.assertEqual(WorkResults(self.service).consume(), 0)
        self.assertIn("技术检查", next(m for m in self.collab.read(conv)["messages"] if m["id"] == source_message["id"])["text"])

    def test_one_sequence_decision_runs_second_step_only_after_result_review(self):
        text = "请先裁切提灯再缩放，给我两个可查的制作回执"
        conv, sent = self.ready_turn(text)
        turn = self.runtime.claim()
        plan = Plans(self.service).propose_sequence(turn, {"user_quote": text, "steps": [
            {"id": "crop", "method": "local.crop@1", "base_version_id": self.base["id"], "params": boundaries.RECT},
            {"id": "resize", "method": "local.resize@1", "base_step": "crop", "params": {"width": 196, "height": 380}},
        ]}, "result-sequence-plan")
        self.assertTrue(WorkResults(self.service).park(turn))
        Plans(self.service).decide("result-sequence-confirm", plan["id"], {
            "action": "confirm", "plan_rev": 1, "proposal_hash": plan["proposal_hash"]})
        self.service.render_crop(self.service.claim_crop())
        with patch.object(Connections, "http", self.reviewer):
            self.runtime.run(self.runtime.claim())
        with self.ws.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM work_orders").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT state FROM chat_turns WHERE id=?", (sent["turn_id"],)).fetchone()[0], "waiting_work")
        production = Production(self.service)
        production.run(production.claim())
        with patch.object(Connections, "http", self.reviewer):
            self.runtime.run(self.runtime.claim())
        plan = Plans(self.service).get(plan["id"])
        self.assertEqual(plan["state"], "completed", plan)
        self.assertEqual([s["state"] for s in plan["steps"]], ["completed", "completed"])
        self.assertEqual(WorkResults(self.service).consume(), 0)

    def test_invalid_dependency_and_cross_project_do_not_create_plan(self):
        text = "请裁切并缩放提灯"
        _, _ = self.ready_turn(text)
        turn = self.runtime.claim()
        with self.assertRaises(WorkbenchError):
            Plans(self.service).propose_sequence(turn, {"user_quote": text, "steps": [
                {"id": "a", "method": "local.crop@1", "base_step": "b", "params": boundaries.RECT},
                {"id": "b", "method": "local.crop@1", "base_step": "a", "params": boundaries.RECT},
            ]}, "result-bad-dependencies")
        with self.ws.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM art_plans").fetchone()[0], 0)

    def test_stop_after_claim_keeps_late_result_from_publishing(self):
        text = "请用这版提灯从左 20、上 20 裁切 393×761，给我候选"
        conv, sent = self.ready_turn(text)
        turn = self.runtime.claim()
        plan = self.plan(turn, text)
        WorkResults(self.service).park(turn)
        claimed = self.service.claim_crop()
        self.collab.control("result-stop-turn", sent["turn_id"], "stop")
        self.service.render_crop(claimed)
        self.assertEqual(self.service.work(plan["steps"][0]["work_id"])["state"], "stopped")
        self.assertEqual(WorkResults(self.service).consume(), 0)
        with self.ws.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM versions WHERE work_id=?", (claimed["id"],)).fetchone()[0], 0)

    def test_supplement_only_applies_when_work_revision_accepts_it(self):
        text = "请用这版提灯从左 20、上 20 裁切 393×761，给我候选"
        conv, sent = self.ready_turn(text)
        turn = self.runtime.claim()
        plan = self.plan(turn, text)
        work = plan["steps"][0]["work_id"]
        steer = self.collab.send("result-supplement-send", conv, {
            "text": "请把左边坐标改成 21，其余保持", "entry_action": "steer", "target_turn_id": sent["turn_id"]})
        self.runtime.apply_steers(turn, [], [])
        self.assertEqual(next(t for t in self.collab.read(conv)["turns"] if t["id"] == steer["turn_id"])["state"], "seen_model")
        result = self.runtime.dispatch(turn, "apply_supplement", {
            "steer_turn_id": steer["turn_id"], "work_id": work, "seen_plan_rev": 1,
            "params": {**boundaries.RECT, "x": 21}}, "apply-exact-supplement")
        self.assertEqual(result["effective_rev"], 2)
        self.assertEqual(self.service.work(work)["params"]["x"], 21)
        self.assertEqual(next(t for t in self.collab.read(conv)["turns"] if t["id"] == steer["turn_id"])["state"], "applied")
