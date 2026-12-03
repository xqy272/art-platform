"""Goal, candidate, decisions and continuations form one branch-bound journey."""
from io import BytesIO
import json
import unittest
from unittest.mock import patch

from PIL import Image

from . import test_deepening_boundaries as boundaries
from .connections import Connections
from .errors import WorkbenchError
from .naming import artifact_title, repair_generated_names
from .pipeline_media import execute
from .plans import Plans, may_propose
from .production import Production
from .task_context import can_continue, current
from .work_results import WorkResults
from .workspace import serialize


class TaskJourneys(unittest.TestCase):
    setUp = boundaries.DeepeningBoundaries.setUp
    goal = "做一个横版角色的行走、跳跃、攻击动画，非像素风即可。"
    prompt = "为横版2D游戏制作原创角色“苔铃”的动画母版设计图，女性山道巡守人，绿色短披风，使用长剑。" * 4

    def fixture(self, key="journey-fixture", *, mismatch=True, legacy=False):
        self.assertTrue(may_propose(self.goal))
        for kind in ("chat", "image"):
            Connections(self.ws).save(key + "-" + kind, {"name": "fixture", "kind": kind, "model": "fixture",
                "base_url": "http://127.0.0.1:9", "defaults": {"max_requests": 3}})
        conv = self.collab.create(key, self.a, "角色动画")["id"]
        sent = self.collab.send(key + "-message", conv, {"text": self.goal, "entry_action": "send"})
        turn = self.runtime.claim()
        turn["assistant_id"] = self.runtime.create_assistant(turn)
        plan = Plans(self.service).propose(turn, {"user_quote": self.goal, "method": "provider.generate@1",
            "params": {"prompt": self.prompt, "size": "64x64"}}, key + "-plan")
        self.assertTrue(WorkResults(self.service).park(turn))
        work = plan["steps"][0]["work_id"]
        # Publish a local synthetic result; no provider request or approval is
        # created by this fixture, and no credential leaves the workspace.
        with self.ws.transaction(write=True) as db:
            db.execute("UPDATE work_orders SET state='running',attempt=1 WHERE id=?", (work,))
            row = dict(db.execute("SELECT * FROM work_orders WHERE id=?", (work,)).fetchone())
        buf = BytesIO()
        Image.new("RGBA", (96 if mismatch else 64, 64), (40, 100, 60, 180)).save(buf, "PNG")
        Production(self.service).publish(row, {"primary.png": buf.getvalue()}, {
            "kind": "image", "media_kind": "image", "primary_file": "primary.png",
            "technical": {"requested_size": "64x64", "actual_size": "96x64" if mismatch else "64x64",
                          "size_matches_request": not mismatch}})
        self.assertEqual(WorkResults(self.service).consume(), 1)
        reviewer = self.runtime.claim()
        with self.ws.transaction() as db:
            consumed = db.execute("SELECT * FROM work_consumptions WHERE work_id=?", (work,)).fetchone()
        reviewed = WorkResults(self.service).review(reviewer, {"work_id": work,
            "inspection_sha256": consumed["inspection_blob"],
            "outcome": "needs_revision" if mismatch else "technical_pass_needs_human", "note": "实际画幅与要求不符" if mismatch else "文件检查通过，待人审"},
            key + "-review")
        if mismatch:
            WorkResults(self.service).park(reviewer)
        else:
            with self.ws.transaction(write=True) as db:
                db.execute("UPDATE chat_turns SET state='completed' WHERE id=?", (reviewer["id"],))
        if legacy:
            with self.ws.transaction(write=True) as db:
                row = db.execute("SELECT detail FROM art_plans WHERE id=?", (plan["id"],)).fetchone()
                detail = json.loads(row[0])
                detail.pop("review", None)
                db.execute("UPDATE art_plans SET detail=? WHERE id=?", (serialize(detail), plan["id"]))
                db.execute("UPDATE assets SET name=? WHERE id=(SELECT asset_id FROM versions WHERE work_id=?)", (self.prompt[:100], work))
        return conv, sent, plan, work, reviewed

    def task(self, conv):
        return self.collab.read(conv)["activities"][-1]

    def resolve(self, task, choice, key="journey-resolve"):
        return Plans(self.service).resolve_review(key, task["id"], {"plan_rev": task["rev"],
            "proposal_hash": task["proposal_hash"], "decision_hash": task["decision"]["hash"], "choice": choice})

    def test_static_source_does_not_complete_three_animations_and_legacy_review_is_actionable(self):
        conv, _, _, work, _ = self.fixture(legacy=True)
        task = self.task(conv)
        self.assertEqual(task["title"], "苔铃 · 角色动画")
        self.assertEqual(task["objective"], self.goal)
        self.assertEqual(task["pending_outputs"], ["行走", "跳跃", "攻击"])
        self.assertEqual(task["status"], "partial")
        self.assertFalse(task["decision"]["requires_choice"])
        self.assertEqual([o["id"] for o in task["decision"]["options"]], ["fit_canvas", "keep_canvas"])
        self.assertIn("96 × 64", task["decision"]["summary"])
        self.assertNotIn(self.prompt[:80], task["title"])
        with self.ws.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM external_requests").fetchone()[0], 0)

    def test_canvas_choice_is_exact_idempotent_local_and_preserves_source_and_goal(self):
        conv, _, plan, work, _ = self.fixture()
        task = self.task(conv)
        source = self.service.version_media(task["versions"][0]["id"])
        invalid = {**task, "decision": {**task["decision"], "hash": "changed"}}
        with self.assertRaises(WorkbenchError):
            self.resolve(invalid, "fit_canvas", "stale-review")
        fixed = self.resolve(task, "fit_canvas")
        self.assertEqual(fixed["rev"], 2)
        self.assertEqual(self.resolve(task, "fit_canvas"), fixed)
        production = Production(self.service)
        production.run(production.claim())
        WorkResults(self.service).consume()
        self.assertIsNone(self.runtime.claim(), "local canvas choice must not issue a model request")
        latest = self.task(conv)
        self.assertEqual(latest["pending_outputs"], ["行走", "跳跃", "攻击"])
        self.assertEqual(latest["status"], "partial")
        self.assertIsNone(latest["decision"])
        self.assertEqual(len(latest["versions"]), 2)
        self.assertEqual(self.service.version_media(task["versions"][0]["id"]), source)
        produced = self.service.work(fixed["steps"][0]["work_id"])["version_id"]
        with Image.open(BytesIO(self.service.version_media(produced))) as image:
            self.assertEqual(image.size, (64, 64))
            self.assertEqual(image.getbbox(), (0, 10, 64, 53))
        with self.ws.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM external_requests").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM work_orders").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM adoption").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM art_plan_steps WHERE plan_id=? AND plan_rev=1", (plan["id"],)).fetchone()[0], 1)

    def test_keep_canvas_then_continue_inherits_goal_and_exact_version_without_new_attachment(self):
        conv, _, _, _, _ = self.fixture()
        original = self.task(conv)
        self.resolve(original, "keep_canvas")
        bound = self.task(conv)
        sent = self.collab.send("journey-continue", conv, {"text": "可以继续", "entry_action": "send",
            "task_id": bound["id"], "task_rev": bound["rev"]})
        turn = self.runtime.claim()
        context = json.loads(turn["context"])
        self.assertTrue(context["continues_task"])
        self.assertEqual(context["task"]["objective"], self.goal)
        self.assertEqual(context["task"]["allowed_base_versions"], [original["versions"][0]["id"]])
        plan = Plans(self.service).propose(turn, {"user_quote": "可以继续", "title": "苔铃 · 动画素材整理",
            "method": "local.canvas@1", "base_version_id": original["versions"][0]["id"],
            "params": {"width": 96, "height": 64}}, "journey-followup")
        self.assertEqual(plan["root_plan_id"], bound["root_id"])
        self.assertEqual(plan["state"], "needs_decision")
        self.assertEqual(plan["objective"], self.goal)
        self.assertEqual(self.task(conv)["pending_outputs"], ["行走", "跳跃", "攻击"])
        with self.ws.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM external_requests").fetchone()[0], 0)

    def test_questions_quoted_continuation_new_goal_and_unrelated_branch_do_not_authorize(self):
        conv, _, _, _, _ = self.fixture()
        task = self.task(conv)
        for text in ("为什么不能继续？", "先别继续", "> 可以继续", "图上写着可以继续", "继续做另一个新角色"):
            self.assertFalse(can_continue(text, task), text)
        for text in ("可以继续", "请继续完成剩下的动画", "继续", "按原计划继续"):
            self.assertTrue(can_continue(text, task), text)
        sent = self.collab.send("journey-question", conv, {"text": "为什么画幅不一样？", "entry_action": "send"})
        turn = self.runtime.claim()
        self.assertFalse(json.loads(turn["context"])["continues_task"])
        self.assertNotIn(sent["turn_id"], self.task(conv)["turn_ids"])
        with self.assertRaises(WorkbenchError):
            self.collab.send("journey-wrong-branch", conv, {"text": "继续", "parent_id": None, "entry_action": "send",
                "task_id": task["id"], "task_rev": task["rev"]})

    def test_stale_choice_and_vague_continue_cannot_bypass_unresolved_canvas(self):
        self.goal += "画布必须为64×64。"
        conv, _, _, _, _ = self.fixture()
        task = self.task(conv)
        self.collab.send("journey-vague", conv, {"text": "可以继续", "entry_action": "send"})
        turn = self.runtime.claim()
        with self.assertRaises(WorkbenchError) as error:
            Plans(self.service).propose(turn, {"user_quote": "可以继续", "method": "provider.generate@1",
                "params": {"prompt": "再做一张图"}}, "journey-no-bypass")
        self.assertEqual(error.exception.code, "task_decision_required")
        with self.ws.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM work_orders").fetchone()[0], 1)

    def test_provider_default_size_is_a_warning_and_does_not_block_explicit_continuation(self):
        conv, _, _, _, _ = self.fixture()
        task = self.task(conv)
        self.assertFalse(task["decision"]["requires_choice"])
        self.collab.send("default-size-continue", conv, {"text": "可以继续", "entry_action": "send"})
        turn = self.runtime.claim()
        plan = Plans(self.service).propose(turn, {"user_quote": "可以继续", "method": "local.canvas@1",
            "base_version_id": task["versions"][0]["id"], "params": {"width": 96, "height": 64}}, "default-size-plan")
        self.assertEqual(plan["root_plan_id"], task["root_id"])
        self.assertEqual(plan["state"], "needs_decision")

    def test_default_canvas_warning_can_pass_technical_review_without_imposing_a_user_constraint(self):
        conv, sent, _, work, _ = self.fixture()
        with self.ws.transaction(write=True) as db:
            db.execute("UPDATE chat_turns SET state='running' WHERE id=?", (sent["turn_id"],))
            turn = dict(db.execute("SELECT * FROM chat_turns WHERE id=?", (sent["turn_id"],)).fetchone())
            inspection = db.execute("SELECT inspection_blob FROM work_consumptions WHERE work_id=?", (work,)).fetchone()[0]
        receipt = WorkResults(self.service).review(turn, {"work_id": work, "inspection_sha256": inspection,
            "outcome": "technical_pass_needs_human", "note": "尺寸不是用户约束；文件可用，保留原画幅。"}, "warning-can-pass")
        self.assertEqual(receipt["state"], "completed")
        self.assertEqual(self.task(conv)["pending_outputs"], ["行走", "跳跃", "攻击"])

    def test_automatic_names_repaired_once_but_manual_names_and_asset_identity_survive(self):
        conv, _, _, work, _ = self.fixture(legacy=True)
        task = self.task(conv)
        asset = task["versions"][0]["asset_id"]
        with self.ws.transaction() as db:
            before = tuple(db.execute("SELECT id,blob FROM versions WHERE work_id=?", (work,)).fetchone())
        self.assertEqual(repair_generated_names(self.ws), [asset])
        self.assertEqual(repair_generated_names(self.ws), [])
        with self.ws.transaction() as db:
            self.assertEqual(db.execute("SELECT name FROM assets WHERE id=?", (asset,)).fetchone()[0], "苔铃 · 角色设定")
            self.assertEqual(tuple(db.execute("SELECT id,blob FROM versions WHERE work_id=?", (work,)).fetchone()), before)
        with self.ws.transaction(write=True) as db:
            db.execute("UPDATE assets SET name=? WHERE id=?", (self.prompt[:100], asset))
            db.execute("INSERT INTO asset_metadata(asset_id,rev,tags) VALUES(?,1,'[]')", (asset,))
        self.assertEqual(repair_generated_names(self.ws), [])
        self.assertEqual(artifact_title("provider.generate@1", {"prompt": "x" * 1000}), "图像")

    def test_pad_preserves_hidden_rgba_and_contain_does_not_stretch_or_drop_pixels(self):
        source = Image.new("RGBA", (9, 6), (20, 30, 40, 0))
        source.putpixel((8, 5), (10, 80, 100, 255))
        stream = BytesIO()
        source.save(stream, "PNG")
        result = execute("local.canvas@1", {"source": stream.getvalue()}, {"width": 15, "height": 12, "fit": "pad"})
        with Image.open(BytesIO(result.files["primary.png"])) as padded:
            self.assertEqual(padded.crop((3, 3, 12, 9)).tobytes(), source.tobytes())
        with self.assertRaises(WorkbenchError):
            execute("local.canvas@1", {"source": stream.getvalue()}, {"width": 8, "height": 6, "fit": "pad"})

    def test_complete_bad_tool_batch_executes_nothing_and_gets_one_bounded_correction(self):
        Connections(self.ws).save("repair-chat", {"kind": "chat", "name": "fixture", "model": "fixture",
            "base_url": "http://127.0.0.1:9", "defaults": {"max_requests": 3}})
        conv = self.collab.create("repair-conv", self.a, "工具校验")["id"]
        self.collab.send("repair-send", conv, {"text": "请生成一张角色图", "entry_action": "send"})
        bodies = []
        def response(_, config, method, path, body, **kwargs):
            bodies.append(body)
            if len(bodies) == 1:
                return {"id": "complete-invalid-args", "output": [
                    {"type": "function_call", "call_id": "read", "name": "list_assets", "arguments": "{}"},
                    {"type": "function_call", "call_id": "unknown", "name": "invented_method", "arguments": "{}"}]}
            self.assertIn("tool_batch_not_executed", serialize(body))
            return {"output": [{"type": "message", "content": [{"type": "output_text", "text": "已保留原目标，请先核对制作方案。"}]}]}
        dispatched = []
        original = self.runtime.dispatch
        def dispatch(*args):
            dispatched.append(args)
            return original(*args)
        with patch.object(Connections, "http", response), patch.object(self.runtime, "dispatch", dispatch):
            self.runtime.run(self.runtime.claim())
        self.assertEqual(dispatched, [])
        self.assertEqual(len(bodies), 2)
        self.assertEqual(self.collab.read(conv)["turns"][0]["state"], "completed")

    def test_invalid_complete_wire_reply_is_preserved_without_executing_and_can_be_diagnosed(self):
        Connections(self.ws).save("wire-chat", {"kind": "chat", "name": "fixture", "model": "fixture", "base_url": "http://127.0.0.1:9"})
        conv = self.collab.create("wire-conv", self.a, "原始回执")["id"]
        self.collab.send("wire-send", conv, {"text": "请生成一张角色图", "entry_action": "send"})
        bad = {"id": "complete-invalid-id", "status": "completed", "output": [
            {"type": "function_call", "call_id": "", "name": "list_assets", "arguments": "{}"}]}
        with patch.object(Connections, "http", return_value=bad):
            self.runtime.run(self.runtime.claim())
        with self.ws.transaction() as db:
            row = db.execute("SELECT * FROM external_requests").fetchone()
            receipt = json.loads(row["receipt"])
            self.assertEqual(row["state"], "completed_invalid")
            self.assertEqual(json.loads(self.ws.read_blob(receipt["unvalidated_response_blob"])), bad)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM work_orders").fetchone()[0], 0)
            self.assertEqual(tuple(db.execute("SELECT reserved,settled FROM project_limits WHERE project_id=?", (self.a,)).fetchone()), (0, 1))

    def test_independent_tasks_and_branch_variants_require_an_exact_target(self):
        conv, sent, _, _, _ = self.fixture(mismatch=False)
        parent = self.collab.read(conv)["head_id"]
        independent = self.collab.send("independent-request", conv, {"text": "请制作一个全新的森林场景图，给我候选",
            "entry_action": "send"})
        turn = self.runtime.claim()
        turn["assistant_id"] = self.runtime.create_assistant(turn)
        other = Plans(self.service).propose(turn, {"user_quote": "请制作一个全新的森林场景图，给我候选",
            "title": "森林场景", "method": "provider.generate@1", "params": {"prompt": "森林场景"}},
            "independent-plan")
        WorkResults(self.service).park(turn)
        with self.ws.transaction() as db:
            head = db.execute("SELECT head_id FROM conversations WHERE id=?", (conv,)).fetchone()[0]
            self.assertIsNone(current(db, conv, head), "two unrelated active goals must not be guessed")
        # A sibling starts before the independent goal. Its bound context must
        # have no candidate/work or goal from that other branch.
        self.collab.send("sibling-continuation", conv, {"text": "继续", "parent_id": parent, "entry_action": "send"})
        sibling = self.runtime.claim()
        context = json.loads(sibling["context"])
        self.assertTrue(context["continues_task"])
        self.assertEqual(context["task"]["objective"], self.goal)
        self.assertNotIn(other["id"], serialize(context["task"]))

    def test_real_action_bindings_count_only_the_matching_motion_and_not_repeated_stills(self):
        from .task_context import has_motion
        self.assertFalse(has_motion([{"file": "a.png"}, {"file": "b.png"}], {"a.png": "same", "b.png": "same"}))
        self.assertTrue(has_motion([{"file": "a.png"}, {"file": "b.png"}], {"a.png": "one", "b.png": "two"}))
        conv, _, _, _, _ = self.fixture(mismatch=False)
        before = self.task(conv)
        self.collab.send("motion-bound-continue", conv, {"text": "继续", "entry_action": "send"})
        turn = self.runtime.claim()
        turn["assistant_id"] = self.runtime.create_assistant(turn)
        base = before["versions"][0]["id"]
        plan = Plans(self.service).propose_sequence(turn, {"user_quote": "继续", "title": "苔铃 · 角色动画",
            "deliverables": [{"label": "行走", "kind": "sequence"}],
            "steps": [{"id": "walk", "method": "sequence.edit@1", "params": {
                "frames": ["f1", "f2"], "durations_ms": [100, 100]},
                "produces": ["行走"], "base_version_id": base}]}, "motion-bound-plan")
        Plans(self.service).decide("motion-bound-confirm", plan["id"], {
            "action": "confirm", "plan_rev": 1, "proposal_hash": plan["proposal_hash"]})
        self.assertEqual([d["label"] for d in plan["deliverables"]], ["行走", "跳跃", "攻击"])
        work = Plans(self.service).get(plan["id"])["steps"][0]["work_id"]
        streams = []
        for color in ((50, 60, 70, 255), (70, 90, 110, 255)):
            data = BytesIO()
            Image.new("RGBA", (8, 8), color).save(data, "PNG")
            streams.append(data.getvalue())
        result = execute("sequence.edit@1", {"f1": streams[0], "f2": streams[1]},
                         {"frames": ["f1", "f2"], "durations_ms": [100, 100]})
        with self.ws.transaction(write=True) as db:
            db.execute("UPDATE work_orders SET state='running',attempt=1 WHERE id=?", (work,))
            row = dict(db.execute("SELECT * FROM work_orders WHERE id=?", (work,)).fetchone())
        Production(self.service).publish(row, result.files, result.metadata)
        self.assertEqual(self.task(conv)["pending_outputs"], ["跳跃", "攻击"])

    def test_normal_continue_exposes_plan_tools_with_original_goal_and_results(self):
        conv, _, _, _, _ = self.fixture(mismatch=False)
        self.collab.send("normal-continuation-tools", conv, {"text": "可以继续", "entry_action": "send"})
        seen = []
        def response(_, config, method, path, body, **kwargs):
            seen.append(body)
            self.assertIn("propose_plan", {t["name"] for t in body["tools"]})
            self.assertIn("propose_sequence", {t["name"] for t in body["tools"]})
            self.assertIn(self.goal, body["instructions"])
            self.assertIn("pending_outputs", body["instructions"])
            return {"output": [{"type": "message", "content": [{"type": "output_text", "text": "继续原动画目标，现有设定图保留。"}]}]}
        with patch.object(Connections, "http", response):
            self.runtime.run(self.runtime.claim())
        self.assertEqual(len(seen), 1)
        self.assertEqual(self.collab.read(conv)["turns"][-1]["state"], "completed")

    def test_explicit_revision_message_inherits_task_but_an_unbound_new_request_does_not(self):
        conv, _, _, _, _ = self.fixture(mismatch=False)
        task = self.task(conv)
        self.collab.send("bound-revision-message", conv, {"text": "请裁切这版候选，给我新的候选",
            "entry_action": "send", "task_id": task["id"], "task_rev": task["rev"]})
        turn = self.runtime.claim()
        self.assertTrue(json.loads(turn["context"])["continues_task"])
        plan = Plans(self.service).propose(turn, {"user_quote": "请裁切这版候选，给我新的候选",
            "method": "local.canvas@1", "base_version_id": task["versions"][0]["id"],
            "params": {"width": 80, "height": 80}}, "bound-revision-plan")
        self.assertEqual(plan["root_plan_id"], task["root_id"])
        self.assertEqual(plan["objective"], self.goal)

    def test_named_crop_labels_the_output_without_renaming_source_or_changing_fingerprint_on_retry(self):
        old_name = self.service.workbench(self.a)["assets"][0]["name"]
        crop = Production(self.service).submit("named-local-crop", self.a, "local.crop@1", self.base["id"],
            boundaries.RECT, title="提灯 · 轮廓候选")
        self.service.render_crop(self.service.claim_crop())
        snapshot = self.service.workbench(self.a)
        candidate = next(v for v in snapshot["assets"][0]["versions"] if v["work_id"] == crop["id"])
        self.assertEqual(snapshot["assets"][0]["name"], old_name)
        self.assertEqual(candidate["title"], "提灯 · 轮廓候选")
        self.assertEqual(self.service.work(crop["id"])["title"], "提灯 · 轮廓候选")
        repeated = Production(self.service).submit("named-local-crop", self.a, "local.crop@1", self.base["id"],
            boundaries.RECT, title="提灯 · 轮廓候选")
        self.assertEqual(repeated["id"], crop["id"])
        with self.assertRaises(WorkbenchError):
            Production(self.service).submit("named-local-crop", self.a, "local.crop@1", self.base["id"],
                boundaries.RECT, title="不同名称")
