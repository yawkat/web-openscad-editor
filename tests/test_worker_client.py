import subprocess
import textwrap

FAKE_WORKER = """
import assert from "node:assert/strict";
import { createWorkerClient } from "./src/static/editor/workerClient.js";

console.error = () => {};

class FakeWorker {
    constructor() {
        this.listeners = {};
        this.posted = [];
    }
    addEventListener(type, listener) {
        (this.listeners[type] ??= []).push(listener);
    }
    postMessage(message) {
        this.posted.push(message);
    }
    terminate() {
        this.terminated = true;
    }
    emit(type, event) {
        for (const listener of this.listeners[type] ?? []) {
            listener(event);
        }
    }
    reply(data) {
        this.emit("message", { data });
    }
}

function makeClient(worker, options = {}) {
    return createWorkerClient({
        createWorker: () => worker,
        scadInputPath: "model.scad",
        previewStyle: "colors",
        defaultCustomization: { width: 10, label: "a", extra: [1, 2] },
        additionalParamNames: ["extra"],
        ...options,
    });
}
"""


def run_node(script: str):
    subprocess.run(
        ["node", "--input-type=module", "-e", FAKE_WORKER + textwrap.dedent(script)],
        check=True,
        text=True,
    )


def test_render_merges_defaults_and_splits_additional_params():
    run_node(
        """
        const worker = new FakeWorker();
        const client = makeClient(worker);
        client.render({ label: "b" });
        assert.equal(worker.posted.length, 1);
        const msg = worker.posted[0];
        assert.equal(msg.type, "render");
        assert.equal(msg.input, "model.scad");
        assert.equal(msg.previewStyle, "colors");
        assert.deepEqual(msg.normalParams, { width: 10, label: "b" });
        assert.deepEqual(msg.additionalParams, { extra: [1, 2] });
        """
    )


def test_replies_out_of_order_resolve_matching_requests():
    run_node(
        """
        const worker = new FakeWorker();
        const client = makeClient(worker);
        const first = client.render({ width: 1 });
        const second = client.render({ width: 2 });
        const [id1, id2] = worker.posted.map((m) => m.id);
        assert.notEqual(id1, id2);

        worker.reply({ type: "ok", id: id2, glb: "g2", stl: "s2", camera: null });
        worker.reply({ type: "ok", id: id1, glb: "g1", stl: "s1", camera: { distance: 5 } });

        assert.deepEqual(await first, { glb: "g1", stl: "s1", camera: { distance: 5 } });
        assert.deepEqual(await second, { glb: "g2", stl: "s2", camera: null });
        """
    )


def test_error_reply_rejects_with_log():
    run_node(
        """
        const worker = new FakeWorker();
        const client = makeClient(worker);
        const promise = client.render({});
        worker.reply({ type: "error", id: worker.posted[0].id, error: "boom", log: "openscad log", stack: "at x" });
        await assert.rejects(promise, (e) => {
            assert.equal(e.message, "boom");
            assert.equal(e.log, "openscad log\\n\\n---\\nat x");
            return true;
        });
        """
    )


def test_worker_crash_rejects_pending_and_replaces_the_worker():
    run_node(
        """
        const workers = [];
        const client = createWorkerClient({
            createWorker() {
                const worker = new FakeWorker();
                workers.push(worker);
                return worker;
            },
            scadInputPath: "model.scad",
            previewStyle: "colors",
            defaultCustomization: { width: 10 },
            additionalParamNames: [],
        });
        assert.equal(workers.length, 1, "the worker starts right away");

        const first = client.render({});
        const second = client.render({});
        workers[0].emit("error", { message: "wasm trap" });
        for (const promise of [first, second]) {
            await assert.rejects(promise, (e) => {
                assert.equal(e.message, "Worker crashed while rendering");
                assert.equal(e.log, "wasm trap");
                return true;
            });
        }
        assert.ok(workers[0].terminated, "the crashed worker stops working through its queue");

        // A late reply from the old worker is ignored
        workers[0].reply({ type: "ok", id: workers[0].posted[1].id, glb: "g", stl: "late", camera: null });

        // The next request starts a new worker
        const third = client.render({});
        assert.equal(workers.length, 2);
        workers[1].reply({ type: "ok", id: workers[1].posted[0].id, glb: "g", stl: "s", camera: null });
        assert.equal((await third).stl, "s");
        """
    )


def test_worker_failing_with_nothing_pending_fails_the_next_request():
    run_node(
        """
        const workers = [];
        const client = createWorkerClient({
            createWorker() {
                const worker = new FakeWorker();
                workers.push(worker);
                return worker;
            },
            scadInputPath: "model.scad",
            previewStyle: "colors",
            defaultCustomization: { width: 10 },
            additionalParamNames: [],
        });
        // e.g. the worker script failed to load before the first render
        workers[0].emit("error", { message: "failed to load" });
        const promise = client.render({});
        assert.equal(workers.length, 2);
        // The new worker fails too: the request rejects instead of hanging
        workers[1].emit("error", { message: "failed to load" });
        await assert.rejects(promise, /Worker crashed while rendering/);
        """
    )


def test_unknown_parameter_rejects_without_posting():
    run_node(
        """
        const worker = new FakeWorker();
        const client = makeClient(worker);
        await assert.rejects(client.render({ nope: 1 }), TypeError);
        await assert.rejects(client.render([1]), TypeError);
        assert.equal(worker.posted.length, 0);
        """
    )


def test_params_are_copied_before_posting():
    run_node(
        """
        const worker = new FakeWorker();
        const client = makeClient(worker);
        const params = { extra: [3, 4] };
        client.render(params);
        params.extra.push(5);
        assert.deepEqual(worker.posted[0].additionalParams, { extra: [3, 4] });
        """
    )


def test_export_posts_params_and_resolves_bytes():
    run_node(
        """
        const worker = new FakeWorker();
        const client = makeClient(worker);
        const promise = client.exportFile({ width: 3 }, "step");
        const msg = worker.posted[0];
        assert.equal(msg.type, "export");
        assert.equal(msg.format, "step");
        assert.equal(msg.input, "model.scad");
        assert.deepEqual(msg.normalParams, { width: 3, label: "a" });
        assert.deepEqual(msg.additionalParams, { extra: [1, 2] });
        worker.reply({ type: "export-ok", id: msg.id, format: "step", bytes: "STEP" });
        assert.equal(await promise, "STEP");

        const failing = client.exportFile({}, "step");
        worker.reply({ type: "export-error", id: worker.posted[1].id, error: "no result", log: "log" });
        await assert.rejects(failing, (e) => {
            assert.equal(e.message, "no result");
            assert.equal(e.log, "log");
            return true;
        });
        """
    )


def test_progress_goes_to_its_request_or_the_shared_listener():
    run_node(
        """
        const worker = new FakeWorker();
        const shared = [];
        const client = makeClient(worker, { onProgress: (message, bar) => shared.push([message, bar]) });
        const own = [];
        client.render({}, { onProgress: (message) => own.push(message) });
        client.render({});
        const [id1, id2] = worker.posted.map((m) => m.id);

        worker.reply({ type: "progress", message: "Loading runtime", bar: { from: 0 } });
        worker.reply({ type: "progress", id: id1, message: "Rendering 1", bar: null });
        worker.reply({ type: "progress", id: id2, message: "Rendering 2", bar: null });

        assert.deepEqual(shared, [["Loading runtime", { from: 0 }]]);
        assert.deepEqual(own, ["Rendering 1"]);
        """
    )


def test_runtime_file_helper_result_is_forwarded():
    run_node(
        """
        const worker = new FakeWorker();
        const helpers = [];
        makeClient(worker, {
            createHelperWorker(url) {
                const helper = new FakeWorker();
                helper.url = url;
                helper.terminated = false;
                helper.terminate = () => { helper.terminated = true; };
                helpers.push(helper);
                return helper;
            },
        });

        worker.reply({ type: "prepare-runtime-file", helperUrl: "helper.js", task: "ocp", url: "ocp.zip" });
        worker.reply({ type: "prepare-runtime-file", helperUrl: "helper.js", task: "site", url: "site.zip" });
        assert.equal(helpers.length, 2);
        assert.equal(helpers[0].url, "helper.js");
        assert.deepEqual(helpers[0].posted, [{ task: "ocp", url: "ocp.zip" }]);

        helpers[0].emit("message", { data: { result: "module" } });
        helpers[1].emit("message", { data: { error: "404" } });
        assert.ok(helpers[0].terminated && helpers[1].terminated);
        assert.deepEqual(worker.posted, [
            { type: "runtime-file", task: "ocp", result: "module" },
            { type: "runtime-file-failed", task: "site", error: "404" },
        ]);
        """
    )


def test_inherited_object_names_are_unknown_parameters():
    run_node(
        """
        const worker = new FakeWorker();
        const client = makeClient(worker);
        await assert.rejects(client.render({ toString: 5 }), /Unknown parameter: toString/);
        assert.equal(worker.posted.length, 0);
        """
    )


def test_message_error_fails_only_the_oldest_request_and_keeps_the_worker():
    run_node(
        """
        const worker = new FakeWorker();
        const client = makeClient(worker);
        const first = client.render({});
        const second = client.render({});
        worker.emit("messageerror", { message: "could not clone" });
        await assert.rejects(first, (e) => {
            assert.equal(e.message, "Worker message error");
            assert.equal(e.log, "could not clone");
            return true;
        });
        assert.ok(!worker.terminated);
        worker.reply({ type: "ok", id: worker.posted[1].id, glb: "g", stl: "s", camera: null });
        assert.equal((await second).stl, "s");
        // Nothing pending: nothing to fail
        worker.emit("messageerror", { message: "again" });
        """
    )


def test_only_renders_with_progress_report_it():
    run_node(
        """
        const worker = new FakeWorker();
        const client = makeClient(worker);
        client.render({}, { onProgress: () => {} });
        client.render({});
        client.exportFile({}, "step");
        assert.deepEqual(worker.posted.map((m) => m.reportProgress), [true, false, undefined]);
        """
    )
