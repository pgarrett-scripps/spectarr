from __future__ import annotations

import unittest

from spectarr_converter.models import OutputFormat
from spectarr_converter.recipes import compile_recipe


class RecipeCompilerTests(unittest.TestCase):
    def test_compiles_backend_recipe_and_job_overrides(self) -> None:
        recipe = compile_recipe(
            {
                "name": "custom-search",
                "converter": "rawbridge",
                "output_format": "MGF",
                "parameters": {"mz_precision": 64, "filters": []},
            },
            {"filters": [{"kind": "ms_level", "levels": [2]}], "intensity_precision": 32},
        )
        self.assertEqual(recipe.output_format, OutputFormat.MGF)
        self.assertIn("msLevel 2", recipe.arguments)
        self.assertIn("--inten32", recipe.arguments)

    def test_compiles_contiguous_peak_picking_levels_as_a_range(self) -> None:
        recipe = compile_recipe(
            {
                "name": "search",
                "converter": "rawbridge",
                "output_format": "MGF",
                "parameters": {
                    "filters": [{"kind": "peak_picking", "ms_levels": [1, 2]}],
                },
            }
        )
        self.assertIn("peakPicking vendor msLevel=1-2", recipe.arguments)

    def test_rejects_noncontiguous_ms_level_ranges(self) -> None:
        with self.assertRaisesRegex(ValueError, "continuous range"):
            compile_recipe(
                {
                    "name": "search",
                    "converter": "rawbridge",
                    "output_format": "MGF",
                    "parameters": {
                        "filters": [{"kind": "peak_picking", "ms_levels": [1, 3]}],
                    },
                }
            )

    def test_supports_mzxml(self) -> None:
        recipe = compile_recipe(
            {"name": "legacy", "converter": "rawbridge", "output_format": "mzXML", "parameters": {}}
        )
        self.assertEqual(recipe.output_format, OutputFormat.MZXML)
        self.assertIn("--mzXML", recipe.arguments)

    def test_rejects_untyped_overrides(self) -> None:
        with self.assertRaisesRegex(ValueError, "override"):
            compile_recipe(
                {"name": "safe", "converter": "rawbridge", "output_format": "mzML", "parameters": {}},
                {"raw_arguments": ["--exec"]},
            )

    def test_accepts_jobs_queued_before_the_converter_changed(self) -> None:
        old_defaults = {"stored_centroids": False, "loss_policy": {"deny": [], "require": []}, "timeout_seconds": 0}
        recipe = compile_recipe(
            {"name": "old", "converter": "msconvert", "output_format": "mzML", "parameters": old_defaults}
        )
        self.assertIn("--mzML", recipe.arguments)

    def test_ignores_the_version_pin_of_the_previous_converter(self) -> None:
        old = {"name": "old", "converter": "msconvert", "converter_version": "3.0.25", "output_format": "mzML"}
        self.assertIsNone(compile_recipe(old).converter_version)
        self.assertEqual(compile_recipe({**old, "converter": "rawbridge"}).converter_version, "3.0.25")

    def test_rejects_retired_converters_and_settings(self) -> None:
        with self.assertRaisesRegex(ValueError, "Queue this job again"):
            compile_recipe({"name": "old", "converter": "msconvert-rs", "output_format": "mzML"})
        for parameters in (
            {"stored_centroids": True},
            {"compression_level": 0},
            {"loss_policy": {"deny": ["precision-reduction"]}},
        ):
            with self.subTest(parameters=parameters), self.assertRaisesRegex(ValueError, "no longer supported"):
                compile_recipe(
                    {"name": "old", "converter": "rawbridge", "output_format": "mzML", "parameters": parameters}
                )

    def test_presets_expand_to_fixed_arguments(self) -> None:
        sage = compile_recipe(
            {"name": "Sage", "converter": "rawbridge", "output_format": "mzML", "parameters": {"preset": "sage"}}
        )
        self.assertIn("peakPicking vendor msLevel=1-", sage.arguments)
        self.assertIn("--gzip", sage.arguments)
        with self.assertRaisesRegex(ValueError, "produces mgf"):
            compile_recipe(
                {
                    "name": "Casanovo",
                    "converter": "rawbridge",
                    "output_format": "mzML",
                    "parameters": {"preset": "casanovo_mgf"},
                }
            )

    def test_relative_threshold_uses_the_base_peak(self) -> None:
        item = {"kind": "threshold", "threshold_type": "relative", "value": 0.01}
        recipe = compile_recipe(
            {"name": "t", "converter": "rawbridge", "output_format": "mzML", "parameters": {"filters": [item]}}
        )
        self.assertIn("threshold bpi-relative 0.01 most-intense", recipe.arguments)


if __name__ == "__main__":
    unittest.main()
