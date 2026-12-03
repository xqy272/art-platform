"""Verify practice recipes really execute their documented outcome."""
from io import BytesIO
import json
import unittest

from PIL import Image

from .errors import WorkbenchError
from .method_examples import execute_example, list_examples, load_example
from .pipeline_common import fingerprint
from .pipeline_media import methods


class MethodExamples(unittest.TestCase):
    def test_normal_revision_and_failure_all_use_real_registry(self):
        actual = {item["id"] for item in methods()}
        recipes = list_examples()
        self.assertGreaterEqual(len({recipe["method"] for recipe in recipes}), 9)
        for recipe in recipes:
            with self.subTest(recipe=recipe["id"]):
                self.assertIn(recipe["method"], actual)
                self.assertTrue(recipe["instructions"] and recipe["references"])
                self.assertIn(recipe, list_examples(recipe["method"]))
                case = load_example(recipe["id"])
                public = case.public()
                json.dumps(public, ensure_ascii=False)  # descriptor doesn't carry bytes or absolute paths
                self.assertEqual(case.params, public["params"])
                for declared in public["inputs"]:
                    self.assertEqual(declared["sha256"], fingerprint(case.inputs[declared["key"]]))
                result = execute_example(recipe["id"])
                changed = execute_example(recipe["id"], "revision")
                self.assertIn(result.primary_file, result.files)
                self.assertNotEqual(result.files["recipe.json"], changed.files["recipe.json"])
                self.assertTrue(any(result.files[name] != changed.files.get(name) for name in result.files
                                    if name.endswith(".png") and not name.startswith("source/")))
                with self.assertRaises(WorkbenchError) as error:
                    execute_example(recipe["id"], "negative")
                self.assertEqual(error.exception.code, recipe["expected_error"])

    def test_documented_preservation_is_observable_in_real_outputs(self):
        # A meaningful check: the documented unaffected items must really be
        # identical in the delivered result, not merely in the recipe text.
        for identifier, prefix in (("impact-shell","stages/dust/"), ("night-ridge","layers/sky.png"),
                                    ("panel-focus","states/normal.png")):
            first = execute_example(identifier)
            next_ = execute_example(identifier, "revision")
            retained = [name for name in first.files if name.startswith(prefix)]
            self.assertTrue(retained)
            for name in retained:
                self.assertEqual(first.files[name], next_.files[name])
        source = load_example("gem-local-mask")
        with Image.open(BytesIO(source.inputs["source"])) as base, Image.open(BytesIO(source.inputs["mask"])) as mask:
            final = execute_example("gem-local-mask", "revision")
            with Image.open(BytesIO(final.files["primary.png"])) as after:
                keep = [(x, y) for y in range(base.height) for x in range(base.width) if not mask.getpixel((x, y))]
                self.assertEqual([base.getpixel(p) for p in keep], [after.getpixel(p) for p in keep])

    def test_unknown_or_writable_variants_are_not_guessed(self):
        for identifier, variant, code in (("unknown", "normal", "example_not_found"),
                                           ("panel-focus", "replace", "example_variant_invalid")):
            with self.assertRaises(WorkbenchError) as error:
                load_example(identifier, variant)
            self.assertEqual(error.exception.code, code)


if __name__ == "__main__":
    unittest.main()
