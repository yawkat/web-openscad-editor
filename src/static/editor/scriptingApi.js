/**
 * The experimental scripting API that model pages publish as
 * `window.webOpenscadEditor` (documented in README.md).
 *
 * It lets a project's own scripts render parameter sets and add UI to the
 * editor, e.g. a batch renderer that downloads many variants at once.
 */

import { computeExportFileStem } from "./exportFileStem.js";

// Rounds of change notifications in a row before giving up, for listeners
// that keep changing the values they are notified about
const MAX_NOTIFY_ROUNDS = 20;

function clone(value) {
    return JSON.parse(JSON.stringify(value));
}

/**
 * @param {object} opts
 * @param {object}   opts.client        - from createWorkerClient()
 * @param {object}   opts.customization - from createCustomizationController()
 * @param {object}   opts.config        - from getModelConfig()
 * @param {object}   [opts.ui]          - DOM hooks: {addButton(options), openDialog(options)}
 * @returns {{api: object, notifyCustomizationChanged: function}}
 *   call notifyCustomizationChanged whenever the editor's values change
 */
export function createScriptingApi({ client, customization, config, ui }) {
    const listeners = new Set();
    let notifying = false;
    let changedWhileNotifying = false;

    function checkNames(params) {
        if (!params || typeof params !== "object" || Array.isArray(params)) {
            throw new TypeError("Parameters must be an object");
        }
        for (const name of Object.keys(params)) {
            if (!Object.hasOwn(config.defaultCustomization, name)) {
                throw new TypeError(`Unknown parameter: ${name}`);
            }
        }
    }

    function getCustomization() {
        return clone(customization.getCurrentCustomization());
    }

    /**
     * Changes made by listeners (through setCustomization) are delivered as
     * another round once all listeners have seen the current one, instead of
     * calling listeners while they run.
     */
    function notifyCustomizationChanged() {
        if (listeners.size === 0) {
            return;
        }
        if (notifying) {
            changedWhileNotifying = true;
            return;
        }
        notifying = true;
        try {
            for (let round = 0; round === 0 || changedWhileNotifying; round++) {
                if (round === MAX_NOTIFY_ROUNDS) {
                    console.error("onCustomizationChange listeners keep changing the customization; stopped notifying");
                    break;
                }
                changedWhileNotifying = false;
                for (const listener of [...listeners]) {
                    try {
                        // Each listener gets its own copy, so one can't change another's.
                        listener(getCustomization());
                    } catch (e) {
                        console.error("onCustomizationChange listener failed", e);
                    }
                }
            }
        } finally {
            notifying = false;
            changedWhileNotifying = false;
        }
    }

    const api = Object.freeze({
        getCustomization,

        async render(params) {
            const result = await client.render(params);
            return { stl: new Blob([result.stl], { type: "model/stl" }) };
        },

        getParameterSchema() {
            return clone(config.parameterSchema);
        },

        exportFileStem(params = {}) {
            checkNames(params);
            return computeExportFileStem(config.exportFileStem, { ...config.defaultCustomization, ...params });
        },

        setCustomization(values, { reset = false } = {}) {
            checkNames(values);
            // Setting what the editor already has is not a change: no URL
            // update, render or notification.
            const current = customization.getCurrentCustomization();
            const target = { ...(reset ? config.defaultCustomization : current), ...values };
            if (JSON.stringify(target) === JSON.stringify(current)) {
                return;
            }
            customization.applyCustomization(clone(values), { reset });
        },

        onCustomizationChange(listener) {
            if (typeof listener !== "function") {
                throw new TypeError("Listener must be a function");
            }
            listeners.add(listener);
            return () => listeners.delete(listener);
        },

        addButton(options) {
            return ui.addButton(options);
        },

        openDialog(options) {
            return ui.openDialog(options);
        },
    });

    return { api, notifyCustomizationChanged };
}

/**
 * The DOM side of the API: buttons in the editor's controls and dialogs that
 * look like the editor's own.
 *
 * @param {object} opts
 * @param {Element}  opts.controls     - the controls row below the preview
 * @param {Element}  opts.insertBefore - new buttons go before this element in the row
 * @param {function} opts.getBootstrap - () => window.bootstrap
 */
export function createScriptingUi({ controls, insertBefore, getBootstrap }) {
    function addButton({ label, title, primary = false, onClick } = {}) {
        if (typeof label !== "string" || !label) {
            throw new TypeError("Button label must be a non-empty string");
        }
        const button = document.createElement("button");
        button.type = "button";
        button.className = primary ? "btn btn-primary" : "btn btn-secondary";
        button.textContent = label;
        if (title) {
            button.title = title;
        }
        if (onClick) {
            button.addEventListener("click", onClick);
        }
        controls.insertBefore(button, insertBefore);
        return button;
    }

    function openDialog({ title, content, onClose } = {}) {
        const modal = document.createElement("div");
        modal.className = "modal fade";
        modal.tabIndex = -1;
        modal.setAttribute("aria-hidden", "true");
        modal.innerHTML = `
            <div class="modal-dialog modal-lg modal-dialog-scrollable">
                <div class="modal-content">
                    <div class="modal-header">
                        <h1 class="modal-title fs-5"></h1>
                        <button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button>
                    </div>
                    <div class="modal-body"></div>
                    <div class="modal-footer">
                        <button type="button" class="btn btn-primary" data-bs-dismiss="modal">Close</button>
                    </div>
                </div>
            </div>`;
        modal.querySelector(".modal-title").textContent = title || "";
        const body = modal.querySelector(".modal-body");
        if (content != null) {
            body.append(content);
        }
        const footer = modal.querySelector(".modal-footer");
        document.body.appendChild(modal);

        const instance = new (getBootstrap().Modal)(modal);
        modal.addEventListener("hidden.bs.modal", () => {
            instance.dispose();
            modal.remove();
            if (onClose) {
                onClose();
            }
        });
        instance.show();
        return { element: modal, body, footer, close: () => instance.hide() };
    }

    return { addButton, openDialog };
}
