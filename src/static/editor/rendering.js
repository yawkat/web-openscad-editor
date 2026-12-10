/**
 * Render orchestration for the editor UI: camera application, progress and
 * error display, and downloads. Talking to the worker is done by the client
 * from workerClient.js.
 */

import { trackUmamiEvent } from "./analytics.js";
import { computeExportFileStem } from "./exportFileStem.js";

// ── camera helper ────────────────────────────────────────────────────

function applyCameraFromSummary(camera, modelViewer) {
    if (!camera) {
        // No camera information (e.g. CadQuery models): let model-viewer
        // frame the model automatically.
        modelViewer.removeAttribute("camera-orbit");
        modelViewer.removeAttribute("camera-target");
        return;
    }
    const rotation = camera.rotation;
    const distance = camera.distance;
    const translation = camera.translation;

    let theta = 25, phi = 55, radius = "auto";
    if (Array.isArray(rotation) && rotation.length === 3) {
        phi = rotation[0];
        theta = rotation[2];
    }
    if (typeof distance === "number") {
        radius = (distance * 0.001) + "m";
    }

    let target = "auto auto auto";
    if (Array.isArray(translation) && translation.length === 3) {
        const tx = translation[0] * 0.001;
        const ty = translation[2] * 0.001;
        const tz = -translation[1] * 0.001;
        target = tx + "m " + ty + "m " + tz + "m";
    }

    modelViewer.setAttribute("camera-orbit", theta + "deg " + phi + "deg " + radius);
    modelViewer.setAttribute("camera-target", target);
}

// ── error helpers ────────────────────────────────────────────────────

function setRenderErrorVisible(dom, visible) {
    if (visible) {
        dom.renderError.classList.remove("d-none");
    } else {
        dom.renderError.classList.add("d-none");
    }
}

function clearRenderError(dom) {
    dom.renderErrorSummary.textContent = "";
    dom.renderErrorLog.textContent = "";
    setRenderErrorVisible(dom, false);
}

function showRenderError(dom, { summary, log }) {
    dom.renderErrorSummary.textContent = summary || "Render failed";
    dom.renderErrorLog.textContent = log || "";
    setRenderErrorVisible(dom, true);
}

/**
 * Show a progress message on the model. With `bar` ({from, to, seconds}, sent
 * by the CadQuery worker during the first render), a progress bar replaces
 * the spinner: it starts at `from` and eases towards `to` over the step's
 * expected duration. Without `bar`, the bar (if shown) keeps its position.
 */
function setProgress(dom, message, bar = null) {
    if (!dom.renderProgress) {
        return;
    }
    dom.renderProgress.textContent = message || "";
    dom.renderProgress.classList.toggle("d-none", !message);
    dom.modelLoadingBox.classList.toggle("has-text", !!message);
    if (!message) {
        dom.modelLoadingBar.classList.add("d-none");
        dom.modelLoadingSpinner.classList.remove("d-none");
        return;
    }
    if (!bar) {
        return;
    }
    dom.modelLoadingSpinner.classList.add("d-none");
    dom.modelLoadingBar.classList.remove("d-none");
    dom.modelLoadingBar.setAttribute("aria-valuenow", String(Math.round(bar.from * 100)));
    const fill = dom.modelLoadingBar.firstElementChild;
    fill.style.transition = "none";
    fill.style.width = `${bar.from * 100}%`;
    // Apply the start position before animating from it
    fill.getBoundingClientRect();
    // Stop short of the next step, which jumps to its own start
    fill.style.transition = `width ${bar.seconds}s ease-out`;
    fill.style.width = `${(bar.from + 0.9 * (bar.to - bar.from)) * 100}%`;
}

// ── downloads ────────────────────────────────────────────────────────

function downloadBytes(bytes, filename, mimeType) {
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([bytes], { type: mimeType }));
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
}

// ── renderer factory ─────────────────────────────────────────────────

/**
 * @param {object} opts
 * @param {object}   opts.client             - from createWorkerClient()
 * @param {*}        opts.exportFileStem     - null or {fixed?: string, js?: string}
 * @param {*}        opts.umamiTrackRender   - null or string[]
 * @param {*}        opts.umamiTrackExport   - null or string[]
 * @param {object}   opts.dom                - from getDomRefs()
 * @param {function} opts.getCustomization   - () => currentCustomization object
 */
export function createRenderer({
    client,
    exportFileStem,
    umamiTrackRender,
    umamiTrackExport,
    dom,
    getCustomization,
}) {
    let isRendering = false;
    let isDirty = false;
    // The last render's result, and the parameters it was rendered with
    let lastResult = null;
    let lastParams = null;
    let isInitialRender = true;
    let isExporting = false;

    function setExporting(exporting) {
        isExporting = exporting;
        if (dom.downloadStepButton) {
            dom.downloadStepButton.disabled = exporting || isRendering;
        }
        if (dom.downloadStepState) {
            dom.downloadStepState.classList.toggle("d-none", !exporting);
        }
    }

    /** Name a download after the parameters its model was made from. */
    function exportFilename(params, extension) {
        return computeExportFileStem(exportFileStem, params) + "." + extension;
    }

    function setRendering(rendering) {
        isRendering = rendering;
        dom.renderButton.disabled = rendering;
        dom.downloadStlButton.disabled = rendering;
        if (dom.downloadStepButton) {
            dom.downloadStepButton.disabled = rendering || isExporting;
        }
        if (rendering) {
            lastResult = null;
            lastParams = null;
            dom.renderState.classList.remove("d-none");
            dom.modelViewer.classList.add("is-outdated");
            dom.modelViewer.setAttribute("aria-busy", "true");
            if (dom.modelLoadingOverlay) {
                dom.modelLoadingOverlay.classList.remove("d-none");
            }
        } else {
            setProgress(dom, "");
            dom.renderState.classList.add("d-none");
            dom.modelViewer.classList.remove("is-outdated");
            dom.modelViewer.setAttribute("aria-busy", "false");
            if (dom.modelLoadingOverlay) {
                dom.modelLoadingOverlay.classList.add("d-none");
            }
            if (isDirty) {
                isDirty = false;
                startRender();
            }
        }
    }

    /**
     * Show progress of the editor's own renders, and of shared work such as
     * loading the CadQuery runtime. That starts before the first render, so
     * progress shows regardless of the render state; it is cleared when the
     * render finishes.
     */
    function showProgress(message, bar) {
        setProgress(dom, message, bar);
        if (bar && dom.modelLoadingOverlay) {
            dom.modelLoadingOverlay.classList.remove("d-none");
        }
    }

    // ── render control ──────────────────────────────────────────────

    async function startRender() {
        if (isRendering) {
            // Only one render runs at a time. Render the latest parameters
            // once the current render is done, instead of queueing requests
            // that the worker would work through one by one.
            isDirty = true;
            return;
        }
        const params = JSON.parse(JSON.stringify(getCustomization()));
        clearRenderError(dom);
        setRendering(true);
        let result;
        try {
            result = await client.render(params, { onProgress: showProgress });
        } catch (e) {
            showRenderError(dom, { summary: e && e.message, log: e && e.log });
            setRendering(false);
            return;
        }
        lastResult = result;
        lastParams = params;
        const previousUrl = dom.modelViewer.src;
        dom.modelViewer.src = URL.createObjectURL(new Blob([result.glb], { type: "model/gltf-binary" }));
        if (previousUrl && previousUrl.startsWith("blob:")) {
            URL.revokeObjectURL(previousUrl);
        }
        applyCameraFromSummary(result.camera, dom.modelViewer);
        clearRenderError(dom);
        setRendering(false);
        if (!isInitialRender && umamiTrackRender !== null) {
            trackUmamiEvent("render", umamiTrackRender, params);
        }
        isInitialRender = false;
    }

    function triggerAutoRender() {
        if (dom.autoRenderCheckbox.checked) {
            startRender();
        }
    }

    // ── UI event handlers ───────────────────────────────────────────

    dom.renderErrorCopy.addEventListener("click", async () => {
        const text = dom.renderErrorLog.textContent || "";
        try {
            await navigator.clipboard.writeText(text);
        } catch (e) {
            console.warn("Failed to copy log to clipboard", e);
        }
    });

    dom.renderButton.addEventListener("click", function () {
        if (!this.disabled) {
            startRender();
        }
    });

    dom.downloadStlButton.addEventListener("click", function () {
        if (lastResult != null) {
            downloadBytes(lastResult.stl, exportFilename(lastParams, "stl"), "application/octet-stream");
            if (umamiTrackExport !== null) {
                trackUmamiEvent("export-stl", umamiTrackExport, lastParams);
            }
        }
    });

    if (dom.downloadStepButton) {
        // STEP files are generated on demand from the last render, since
        // exporting is slower than tessellating.
        dom.downloadStepButton.addEventListener("click", async function () {
            if (lastResult == null || isExporting) {
                return;
            }
            // A render may start while exporting and clear lastParams.
            const params = lastParams;
            setExporting(true);
            let bytes;
            try {
                bytes = await client.exportFile(params, "step");
            } catch (e) {
                setExporting(false);
                showRenderError(dom, {
                    summary: "Export failed: " + ((e && e.message) || "unknown error"),
                    log: (e && e.log) || "",
                });
                return;
            }
            setExporting(false);
            downloadBytes(bytes, exportFilename(params, "step"), "application/octet-stream");
            if (umamiTrackExport !== null) {
                trackUmamiEvent("export-step", umamiTrackExport, params);
            }
        });
    }

    return {
        startRender,
        triggerAutoRender,
        showProgress,
    };
}
