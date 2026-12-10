import subprocess
import textwrap


def run_node(script: str):
    subprocess.run(
        [
            "node",
            "--input-type=module",
            "-e",
            textwrap.dedent(
                """
                import assert from "node:assert/strict";
                import { computeExportFileStem } from "./src/static/editor/exportFileStem.js";
                console.warn = () => {};
                """
            )
            + textwrap.dedent(script),
        ],
        check=True,
        text=True,
    )


def test_js_expression_uses_parameters():
    run_node(
        """
        const stem = computeExportFileStem({ js: "'plate-' + Text + '-' + size" }, { Text: "Bob", size: 32 });
        assert.equal(stem, "plate-Bob-32");
        """
    )


def test_throwing_expression_falls_back_to_fixed():
    run_node(
        """
        assert.equal(computeExportFileStem({ js: "missing.x", fixed: "fallback" }, { a: 1 }), "fallback");
        assert.equal(computeExportFileStem({ js: "missing.x" }, { a: 1 }), "");
        """
    )


def test_null_expression_result_is_empty():
    run_node(
        """
        assert.equal(computeExportFileStem({ js: "null" }, {}), "");
        """
    )


def test_fixed_and_unset():
    run_node(
        """
        assert.equal(computeExportFileStem({ fixed: "model" }, { a: 1 }), "model");
        assert.equal(computeExportFileStem(null, { a: 1 }), "");
        """
    )


def test_dotted_parameter_names_are_nested():
    run_node(
        """
        const stem = computeExportFileStem({ js: "'box-' + lid.height" }, { "lid.height": 5, width: 2 });
        assert.equal(stem, "box-5");
        """
    )
