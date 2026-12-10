/**
 * Request/response wrapper around a model worker (OpenSCAD or CadQuery).
 *
 * Every request gets an id that the worker echoes on its replies, so several
 * callers (the editor UI and project scripts) can share one worker. The
 * worker runs requests one at a time in the order they were posted.
 *
 * This module does not touch the page.
 */

/**
 * @param {object} opts
 * @param {function} opts.createWorker         - () => Worker; called again after a worker crashed
 * @param {string}   opts.scadInputPath        - the model file, as the worker knows it
 * @param {string}   opts.previewStyle
 * @param {object}   opts.defaultCustomization - model defaults; also the set of known parameter names
 * @param {string[]} opts.additionalParamNames - names passed with -D instead of the parameter set
 * @param {function} [opts.onProgress]        - (message, bar) for progress that belongs to no
 *     request, such as loading the CadQuery runtime
 * @param {function} [opts.createHelperWorker] - (url) => Worker, for the CadQuery worker's
 *     runtime file helpers
 */
export function createWorkerClient({
    createWorker,
    scadInputPath,
    previewStyle,
    defaultCustomization,
    additionalParamNames,
    onProgress = () => {},
    createHelperWorker = (url) => new Worker(url, { type: "module" }),
}) {
    const pending = new Map();
    let nextId = 1;
    // The current worker, or null after it crashed until the next request
    let worker = null;

    /**
     * Start a helper worker that prepares one of the CadQuery worker's
     * runtime files, and forward its result (see runtimeFilesWorker.js) to
     * the worker that asked for it.
     */
    function startRuntimeFileHelper(target, { helperUrl, task, url }) {
        const helper = createHelperWorker(helperUrl);
        const finish = (message) => {
            helper.terminate();
            if (target === worker) {
                target.postMessage(message);
            }
        };
        helper.addEventListener("message", (event) => {
            if (event.data.error) {
                finish({ type: "runtime-file-failed", task, error: event.data.error });
            } else {
                finish({ type: "runtime-file", task, result: event.data.result });
            }
        });
        helper.addEventListener("error", (event) => {
            finish({ type: "runtime-file-failed", task, error: String(event.message || "helper worker failed") });
        });
        helper.postMessage({ task, url });
    }

    function errorFromReply(data, fallback) {
        const parts = [];
        if (data.log) {
            parts.push(String(data.log));
        }
        if (data.stack) {
            const stack = String(data.stack);
            if (stack.trim()) {
                parts.push("\n---\n" + stack);
            }
        }
        const error = new Error(data.error ? String(data.error) : fallback);
        error.log = parts.join("\n");
        return error;
    }

    /**
     * After an error event the worker's state is unknown: it may have failed
     * to load, or still be working through requests whose replies nobody
     * waits for any more. Replace it, and fail what was pending.
     */
    function discardWorker(target, summary, event) {
        if (target !== worker) {
            return;
        }
        target.terminate();
        worker = null;
        const error = new Error(summary);
        error.log = String(event && event.message ? event.message : event);
        const requests = [...pending.values()];
        pending.clear();
        for (const { reject } of requests) {
            reject(error);
        }
    }

    function startWorker() {
        const target = createWorker();
        worker = target;

        target.addEventListener("error", (event) => {
            console.error("Worker script error", event);
            discardWorker(target, "Worker crashed while rendering", event);
        });

        target.addEventListener("messageerror", (event) => {
            // A reply could not be deserialized, but the worker is fine. It
            // answers requests in order, so the reply most likely belonged to
            // the oldest pending request: fail that one, so it doesn't hang.
            console.error("Worker message error", event);
            if (target !== worker) {
                return;
            }
            const [oldest] = pending.entries();
            if (oldest) {
                const [id, { reject }] = oldest;
                pending.delete(id);
                const error = new Error("Worker message error");
                error.log = String(event && event.message ? event.message : event);
                reject(error);
            }
        });

        target.addEventListener("message", (event) => {
            const data = event.data;
            if (target !== worker || !data || typeof data !== "object") {
                return;
            }
            if (data.type === "prepare-runtime-file") {
                startRuntimeFileHelper(target, data);
                return;
            }
            if (data.type === "progress") {
                if (data.id == null) {
                    onProgress(data.message, data.bar);
                } else {
                    pending.get(data.id)?.onProgress(data.message, data.bar);
                }
                return;
            }
            const request = pending.get(data.id);
            if (!request) {
                return;
            }
            if (data.type === "ok") {
                pending.delete(data.id);
                request.resolve({ glb: data.glb, stl: data.stl, camera: data.camera });
            } else if (data.type === "export-ok") {
                pending.delete(data.id);
                request.resolve(data.bytes);
            } else if (data.type === "error" || data.type === "export-error") {
                pending.delete(data.id);
                console.error("Worker error", data);
                request.reject(errorFromReply(data, data.type === "error" ? "Render failed" : "Export failed"));
            }
        });
        return target;
    }

    // Start right away: the CadQuery worker loads its runtime before the
    // first render arrives.
    startWorker();

    /** Merge params over the defaults and split them the way the workers expect. */
    function buildParams(params) {
        if (!params || typeof params !== "object" || Array.isArray(params)) {
            throw new TypeError("Parameters must be an object");
        }
        for (const name of Object.keys(params)) {
            if (!Object.hasOwn(defaultCustomization, name)) {
                throw new TypeError(`Unknown parameter: ${name}`);
            }
        }
        const merged = JSON.parse(JSON.stringify(defaultCustomization));
        Object.assign(merged, JSON.parse(JSON.stringify(params)));

        const normalParams = {};
        const additionalParams = {};
        for (const [name, value] of Object.entries(merged)) {
            if (additionalParamNames.includes(name)) {
                additionalParams[name] = value;
            } else {
                normalParams[name] = value;
            }
        }
        return { normalParams, additionalParams };
    }

    function request(message, params, onProgress) {
        let built;
        try {
            built = buildParams(params);
        } catch (e) {
            return Promise.reject(e);
        }
        const id = nextId++;
        const promise = new Promise((resolve, reject) => {
            pending.set(id, { resolve, reject, onProgress });
        });
        (worker ?? startWorker()).postMessage({ ...message, id, input: scadInputPath, ...built });
        return promise;
    }

    /**
     * Render one parameter set. Parameters that are not given use the
     * model defaults.
     *
     * @param {object} params
     * @param {object} [options]
     * @param {function} [options.onProgress] - (message, bar) while this render runs
     * @returns {Promise<{glb: ArrayBuffer, stl: ArrayBuffer, camera: object|null}>}
     *   rejects with an Error whose `log` property holds the model's log
     */
    function render(params = {}, { onProgress = null } = {}) {
        // reportProgress tells the CadQuery worker that this render's progress
        // is shown, so it gets the first-render progress bar.
        return request(
            { type: "render", previewStyle: previewStyle || "shaded", reportProgress: onProgress !== null },
            params,
            onProgress ?? (() => {}),
        );
    }

    /**
     * Export one parameter set in another format (only "step", only for
     * CadQuery models). The worker reuses its last build when it was made
     * from the same parameters.
     *
     * @returns {Promise<Uint8Array>}
     */
    function exportFile(params, format) {
        return request({ type: "export", format }, params, () => {});
    }

    return { render, exportFile };
}
