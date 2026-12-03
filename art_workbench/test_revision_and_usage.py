"""Known defects lead to repair; usage is not an invented lifetime quota."""
import json
import unittest
from unittest.mock import patch

from . import test_deepening_boundaries as boundaries
from .connections import Connections
from .errors import WorkbenchError
from .plans import Plans
from .production import Production
from . import test_task_journeys as journeys
from .work_results import WorkResults
from .workspace import Workspace, serialize


class UsagePolicy(unittest.TestCase):
    setUp = boundaries.DeepeningBoundaries.setUp

    def sent(self, defaults=None):
        Connections(self.ws).save("usage-policy-chat", {"name": "local", "kind": "chat", "model": "fixture",
            "base_url": "http://127.0.0.1:9", "defaults": defaults or {}, "is_default": True})
        conv = self.collab.create("usage-policy-conv", self.a, "调用统计")["id"]
        self.collab.send("usage-policy-message", conv, {"text": "请先检查现有方法", "entry_action": "send"})
        return conv

    def test_default_can_exceed_both_old_eight_turns_and_thirty_lifetime_requests(self):
        conv = self.sent()
        with self.ws.transaction(write=True) as db:
            db.execute("INSERT INTO project_limits(project_id,settled) VALUES(?,29)", (self.a,))
        calls = []
        def response(*args, **kwargs):
            calls.append(args)
            if len(calls) <= 33:
                return {"output": [{"type": "function_call", "call_id": "observe-" + str(len(calls)),
                    "name": "list_methods", "arguments": "{}"}]}
            return {"output": [{"type": "message", "content": [{"type": "output_text", "text": "已核对，继续依据当前成果制作。"}]}]}
        def evolving_observation(*args):
            return {"observation": len(calls)}
        with patch.object(Connections, "http", response), patch.object(self.runtime, "dispatch", evolving_observation):
            self.runtime.run(self.runtime.claim())
        self.assertEqual(len(calls), 34)
        self.assertEqual(self.collab.read(conv)["turns"][0]["state"], "completed")
        with self.ws.transaction() as db:
            budget = db.execute("SELECT * FROM project_limits").fetchone()
            self.assertIsNone(budget["max_requests"])
            self.assertEqual(budget["settled"], 63)
            self.assertEqual(budget["reserved"], 0)

    def test_identical_operations_without_new_results_pause_the_loop_not_the_project(self):
        conv = self.sent()
        def response(*args, **kwargs):
            return {"output": [{"type": "function_call", "call_id": "repeat", "name": "list_methods", "arguments": "{}"}]}
        with patch.object(Connections, "http", response):
            self.runtime.run(self.runtime.claim())
        turn = self.collab.read(conv)["turns"][0]
        self.assertEqual(turn["error"]["code"], "agent_no_progress")
        with self.ws.transaction() as db:
            self.assertIsNone(db.execute("SELECT max_requests FROM project_limits").fetchone()[0])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM external_requests").fetchone()[0], 3)

    def test_explicit_limits_still_hold_without_twenty_request_ceiling(self):
        Connections(self.ws).save("explicit-thirty-five", {"name": "local", "kind": "chat", "model": "fixture",
            "base_url": "http://127.0.0.1:9", "defaults": {"max_requests": 35}})
        conv = self.sent({"max_requests": 1})
        with patch.object(Connections, "http", return_value={"output": [
            {"type": "function_call", "call_id": "read", "name": "list_methods", "arguments": "{}"}]}):
            self.runtime.run(self.runtime.claim())
        self.assertEqual(self.collab.read(conv)["turns"][0]["error"]["code"], "agent_limit_reached")

    def test_migration_removes_only_implicit_thirty_and_preserves_counters_and_chosen_limit(self):
        with self.ws.transaction(write=True) as db:
            db.execute("DROP TABLE project_limits")
            db.execute("CREATE TABLE project_limits(project_id TEXT PRIMARY KEY,max_requests INTEGER NOT NULL DEFAULT 30,reserved INTEGER NOT NULL DEFAULT 0,settled INTEGER NOT NULL DEFAULT 0)")
            db.execute("INSERT INTO project_limits VALUES(?,30,1,29)", (self.a,))
            db.execute("INSERT INTO project_limits VALUES(?,30,0,25)", (self.b,))
            db.execute("PRAGMA user_version=11")
        self.ws.command(self.b + ".budget", "explicit-saved-thirty", {"max_requests": 30}, lambda db: {"max_requests": 30})
        upgraded = Workspace(self.ws.root)
        with upgraded.transaction() as db:
            self.assertEqual(tuple(db.execute("SELECT max_requests,reserved,settled FROM project_limits WHERE project_id=?", (self.a,)).fetchone()), (None, 1, 29))
            self.assertEqual(tuple(db.execute("SELECT max_requests,reserved,settled FROM project_limits WHERE project_id=?", (self.b,)).fetchone()), (30, 0, 25))

    def test_old_importer_twelve_is_retired_but_frozen_connection_and_chosen_limit_are_preserved(self):
        configs = Connections(self.ws)
        imported = configs.save("old-import-command:chat", {"name": "旧工作台对话", "kind": "chat", "model": "fixture",
            "base_url": "http://127.0.0.1:9", "api_key": "fixture-secret", "defaults": {"max_requests": 12, "reasoning_effort": "high"}})
        chosen = configs.save("user-chosen-twelve", {"name": "自定义", "kind": "chat", "model": "fixture",
            "base_url": "http://127.0.0.1:9", "defaults": {"max_requests": 12}})
        old = configs.selected("chat", imported["id"], 1)
        self.assertEqual(configs.retire_imported_request_limits(), [imported["id"]])
        self.assertEqual(configs.retire_imported_request_limits(), [])
        self.assertIsNone(configs.request_limit(old))
        self.assertEqual(configs.selected("chat", imported["id"], 1), old)
        latest = configs.selected("chat", imported["id"])
        self.assertNotIn("max_requests", latest["defaults"])
        self.assertEqual(configs.secret(latest), "fixture-secret")
        self.assertEqual(configs.request_limit(configs.selected("chat", chosen["id"], 1)), 12)


class RevisionFlow(unittest.TestCase):
    setUp = boundaries.DeepeningBoundaries.setUp
    fixture = journeys.TaskJourneys.fixture
    task = journeys.TaskJourneys.task
    goal = journeys.TaskJourneys.goal
    prompt = journeys.TaskJourneys.prompt

    def reviewed_source(self):
        conv, sent, plan, work, _ = self.fixture(mismatch=False)
        with self.ws.transaction(write=True) as db:
            params = json.loads(db.execute("SELECT params FROM work_orders WHERE id=?", (work,)).fetchone()[0])
            params["background"] = "transparent"
            db.execute("UPDATE work_orders SET params=? WHERE id=?", (serialize(params), work))
            wait = dict(db.execute("""SELECT q.*,w.state AS work_state,w.method,w.params,w.base_version_id
                FROM work_waits q JOIN work_orders w ON w.id=q.work_id WHERE q.work_id=?""", (work,)).fetchone())
            version = db.execute("SELECT * FROM versions WHERE work_id=?", (work,)).fetchone()
            inspection = WorkResults(self.service).inspect(db, wait, version)
            digest = self.ws.put_blob(serialize(inspection).encode())
            db.execute("UPDATE work_consumptions SET inspection_blob=? WHERE work_id=?", (digest, work))
            context = json.loads(db.execute("SELECT context FROM chat_turns WHERE id=?", (sent["turn_id"],)).fetchone()[0])
            context["result_events"][-1]["inspection_blob"] = digest
            db.execute("UPDATE chat_turns SET state='queued',context=? WHERE id=?", (serialize(context), sent["turn_id"]))
            db.execute("UPDATE art_plans SET state='reviewing' WHERE id=?", (plan["id"],))
        return conv, sent, plan, work, digest, version["id"]

    def model(self, work, digest, version, *, paid=False):
        calls = []
        def transport(*args, **kwargs):
            calls.append(args[4])
            if len(calls) == 1:
                name, params = "review_result", {"work_id": work, "inspection_sha256": digest,
                    "outcome": "needs_revision", "note": "primary.png alpha_range=[180,180]；透明底要求未满足。"}
            elif len(calls) == 2:
                self.assertIn("revise_plan", serialize(calls[-1]))
                self.assertIn('"phase":"revise"', calls[-1]["instructions"])
                name, params = "revise_plan", {"work_id": work, "inspection_sha256": digest,
                    "summary": "按检查保留已有姿态，先处理背景再拆帧。",
                    "steps": [{"id": "repair", "title": "修复现有候选", "method": "provider.edit@1" if paid else "local.canvas@1",
                        "base_version_id": version, "params": {"prompt": "保留已有姿态，去除背景，输出透明图。"} if paid else
                        {"width": 80, "height": 80, "fit": "pad"}}]}
            else:
                raise AssertionError("Must park at real work or concrete generation approval")
            return {"output": [{"type": "function_call", "call_id": "repair-" + str(len(calls)), "name": name, "arguments": serialize(params)}]}
        return calls, transport

    def test_review_to_local_repair_continues_in_same_turn_without_user_retyping(self):
        conv, sent, plan, work, digest, version = self.reviewed_source()
        original = self.service.version_media(version)
        calls, response = self.model(work, digest, version)
        with patch.object(Connections, "http", response):
            self.runtime.run(self.runtime.claim())
        current = Plans(self.service).get(plan["id"])
        self.assertEqual(current["rev"], 2)
        self.assertEqual(current["state"], "running")
        self.assertEqual(self.collab.read(conv)["turns"][0]["state"], "waiting_work")
        self.assertEqual(len(calls), 2)
        self.assertEqual(current["objective"], self.goal)
        self.assertEqual(self.service.work(current["steps"][0]["work_id"])["state"], "queued")
        self.assertEqual(self.service.version_media(version), original)
        self.assertEqual([d["label"] for d in current["deliverables"]], ["行走", "跳跃", "攻击"])

    def test_paid_repair_stops_at_exact_proposal_and_does_not_dispatch_media(self):
        conv, _, plan, work, digest, version = self.reviewed_source()
        calls, response = self.model(work, digest, version, paid=True)
        with patch.object(Connections, "http", response):
            self.runtime.run(self.runtime.claim())
        latest = Plans(self.service).get(plan["id"])
        proposal = self.service.work(latest["steps"][0]["work_id"])
        self.assertEqual(proposal["state"], "waiting_approval")
        self.assertEqual(proposal["base_version_id"], version)
        self.assertIn("去除背景", proposal["params"]["prompt"])
        with self.ws.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM external_requests WHERE work_id IS NOT NULL").fetchone()[0], 0)
        self.assertEqual(len(calls), 2)

    def test_original_unfinished_step_is_rebound_to_repair_and_runs_after_reinspection(self):
        conv, sent, plan, work, digest, version = self.reviewed_source()
        with self.ws.transaction(write=True) as db:
            db.execute("INSERT INTO art_plan_steps VALUES(?,1,'next',1,'pending',?,NULL)", (plan["id"], serialize({
                "method": "local.canvas@1", "params": {"width": 96, "height": 96, "fit": "pad"},
                "base_step": "make", "depends_on": ["make"], "refs": [], "base": None})))
        calls, response = self.model(work, digest, version)
        with patch.object(Connections, "http", response):
            self.runtime.run(self.runtime.claim())
        latest = Plans(self.service).get(plan["id"])
        self.assertEqual([s["step_id"] for s in latest["steps"]], ["repair", "next"])
        self.assertEqual(latest["steps"][1]["base_step"], "repair")
        production = Production(self.service)
        production.run(production.claim())
        with self.ws.transaction() as db:
            revised = self.service.work(latest["steps"][0]["work_id"])["version_id"]
        def reviewer(*args, **kwargs):
            with self.ws.transaction() as db:
                inspected = db.execute("SELECT work_id,inspection_blob FROM work_consumptions ORDER BY event_seq DESC LIMIT 1").fetchone()
            return {"output": [{"type": "function_call", "call_id": "fixed-review", "name": "review_result",
                "arguments": serialize({"work_id": inspected["work_id"], "inspection_sha256": inspected["inspection_blob"],
                    "outcome": "technical_pass_needs_human", "note": "文件可用，艺术效果待审阅。"})}]}
        with patch.object(Connections, "http", reviewer):
            self.runtime.run(self.runtime.claim())
        final = Plans(self.service).get(plan["id"])
        following = self.service.work(final["steps"][1]["work_id"])
        self.assertEqual(following["base_version_id"], revised)
        self.assertEqual(following["state"], "queued")
        self.assertEqual(self.collab.read(conv)["turns"][0]["state"], "waiting_work")

    def test_human_guidance_is_not_a_truncated_technical_log_and_stale_review_cannot_repair(self):
        conv, _, plan, work, digest, _ = self.reviewed_source()
        turn = self.runtime.claim()
        WorkResults(self.service).review(turn, {"work_id": work, "inspection_sha256": digest,
            "outcome": "needs_revision", "note": "primary.png alpha_range=[180,180] version_technical_internal"}, "failed-background-review")
        task = self.task(conv)
        self.assertEqual(task["decision"]["kind"], "revision")
        self.assertIn("背景", task["decision"]["summary"])
        self.assertNotIn("primary.png", task["decision"]["summary"])
        self.assertNotIn("alpha_range", task["decision"]["summary"])
        with self.assertRaises(WorkbenchError):
            Plans(self.service).revise(turn, {"work_id": work, "inspection_sha256": "changed", "summary": "fix",
                "steps": [{"id": "repair", "method": "local.canvas@1", "params": {"width": 80, "height": 80}}]}, "stale-repair-plan")
        self.assertEqual(Plans(self.service).get(plan["id"])["rev"], 1)
