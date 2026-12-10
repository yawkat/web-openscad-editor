import subprocess
import textwrap

SETUP = """
import assert from "node:assert/strict";
import { createScriptingApi } from "./src/static/editor/scriptingApi.js";

console.error = () => {};

function makeApi() {
    const current = { width: 10, label: "a", sizes: [1, 2] };
    const applied = [];
    // hooks.onChanged plays the part of main.js's onChanged callback
    const hooks = {};
    const customization = {
        getCurrentCustomization: () => current,
        applyCustomization(values, options) {
            applied.push([values, options]);
            Object.assign(current, values);
            hooks.onChanged?.();
        },
    };
    const rendered = [];
    const client = {
        async render(params) {
            rendered.push(params);
            return { glb: "glb", stl: new Uint8Array([1, 2, 3]), camera: null };
        },
    };
    const config = {
        defaultCustomization: { width: 10, label: "a", sizes: [1, 2] },
        exportFileStem: { js: "label + '-' + width" },
    };
    const ui = { addButton: (o) => ["button", o], openDialog: (o) => ["dialog", o] };
    const { api, notifyCustomizationChanged } = createScriptingApi({ client, customization, config, ui });
    return { api, notifyCustomizationChanged, current, applied, rendered, hooks };
}
"""


def run_node(script: str):
    subprocess.run(
        ["node", "--input-type=module", "-e", SETUP + textwrap.dedent(script)],
        check=True,
        text=True,
    )


def test_get_customization_returns_a_copy():
    run_node(
        """
        const { api, current } = makeApi();
        const copy = api.getCustomization();
        copy.sizes.push(3);
        assert.deepEqual(current.sizes, [1, 2]);
        assert.ok(Object.isFrozen(api));
        """
    )


def test_render_returns_stl_blob():
    run_node(
        """
        const { api, rendered } = makeApi();
        const { stl } = await api.render({ width: 4 });
        assert.deepEqual(rendered, [{ width: 4 }]);
        assert.equal(stl.type, "model/stl");
        assert.deepEqual(Array.from(new Uint8Array(await stl.arrayBuffer())), [1, 2, 3]);
        """
    )


def test_export_file_stem_merges_defaults_and_rejects_unknown_names():
    run_node(
        """
        const { api } = makeApi();
        assert.equal(api.exportFileStem({ label: "x" }), "x-10");
        assert.equal(api.exportFileStem(), "a-10");
        assert.throws(() => api.exportFileStem({ "my-param": 1 }), TypeError);
        assert.throws(() => api.exportFileStem({ toString: 1 }), TypeError);
        """
    )


def test_set_customization_validates_copies_and_merges_by_default():
    run_node(
        """
        const { api, applied } = makeApi();
        const values = { sizes: [5, 6] };
        api.setCustomization(values);
        api.setCustomization({ width: 3 }, { reset: true });
        assert.deepEqual(applied, [
            [{ sizes: [5, 6] }, { reset: false }],
            [{ width: 3 }, { reset: true }],
        ]);
        assert.notEqual(applied[0][0].sizes, values.sizes);
        assert.throws(() => api.setCustomization({ nope: 1 }), /Unknown parameter: nope/);
        assert.throws(() => api.setCustomization(null), TypeError);
        assert.equal(applied.length, 2);
        """
    )


def test_customization_listeners_get_copies_and_can_unsubscribe():
    run_node(
        """
        const { api, notifyCustomizationChanged, current } = makeApi();
        const seen = [];
        api.onCustomizationChange(() => { throw new Error("broken listener"); });
        const unsubscribe = api.onCustomizationChange((values) => {
            seen.push(values.width);
            values.width = 999;
        });
        current.width = 20;
        notifyCustomizationChanged();
        assert.equal(current.width, 20);
        unsubscribe();
        current.width = 30;
        notifyCustomizationChanged();
        assert.deepEqual(seen, [20]);
        assert.throws(() => api.onCustomizationChange("nope"), TypeError);
        """
    )


def test_ui_calls_are_forwarded():
    run_node(
        """
        const { api } = makeApi();
        assert.deepEqual(api.addButton({ label: "Batch" }), ["button", { label: "Batch" }]);
        assert.deepEqual(api.openDialog({ title: "Batch" }), ["dialog", { title: "Batch" }]);
        """
    )


def test_set_customization_ignores_values_the_editor_already_has():
    run_node(
        """
        const { api, applied } = makeApi();
        api.setCustomization({ width: 10, sizes: [1, 2] });
        api.setCustomization({ width: 10 }, { reset: true });
        assert.equal(applied.length, 0);
        api.setCustomization({ width: 11 });
        assert.equal(applied.length, 1);
        """
    )


def test_listener_changes_are_delivered_after_the_current_round():
    run_node(
        """
        const { api, notifyCustomizationChanged, current, hooks } = makeApi();
        hooks.onChanged = notifyCustomizationChanged;
        const calls = [];
        let depth = 0;
        api.onCustomizationChange((values) => {
            depth++;
            calls.push({ width: values.width, depth });
            // Normalize: clamp width, writing back unconditionally
            api.setCustomization({ width: Math.min(values.width, 50) });
            depth--;
        });
        current.width = 80;
        notifyCustomizationChanged();
        // Second round sees the clamped value; nobody is called re-entrantly
        assert.deepEqual(calls, [{ width: 80, depth: 1 }, { width: 50, depth: 1 }]);
        """
    )


def test_listeners_that_never_settle_are_stopped():
    run_node(
        """
        const { api, notifyCustomizationChanged, hooks } = makeApi();
        hooks.onChanged = notifyCustomizationChanged;
        let calls = 0;
        api.onCustomizationChange((values) => {
            calls++;
            api.setCustomization({ width: values.width + 1 });
        });
        notifyCustomizationChanged();
        assert.equal(calls, 20);
        """
    )


def test_parameter_schema_is_a_copy():
    run_node(
        """
        const config = {
            defaultCustomization: { width: 10 },
            exportFileStem: null,
            parameterSchema: { type: "object", properties: { width: { type: "number", default: 10 } } },
        };
        const { api } = createScriptingApi({ client: {}, customization: {}, config, ui: {} });
        const schema = api.getParameterSchema();
        schema.properties.width.default = 99;
        assert.equal(api.getParameterSchema().properties.width.default, 10);
        """
    )
