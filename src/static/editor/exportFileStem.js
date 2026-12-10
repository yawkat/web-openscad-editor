/**
 * Evaluates the model's `export-file-stem` setting.
 */

import { compileExpression } from "./scope.js";

/**
 * @param {*}      exportFileStem - null or {fixed?: string, js?: string}
 * @param {object} customization  - parameter values, visible to the `js` expression by name
 * @returns {string} the file name without extension; "" when nothing is configured
 */
export function computeExportFileStem(exportFileStem, customization) {
    if (exportFileStem == null) {
        return "";
    }
    if (exportFileStem.js != null) {
        try {
            const evaluated = compileExpression(String(exportFileStem.js), customization)(customization);
            return evaluated == null ? "" : String(evaluated);
        } catch (e) {
            console.warn("Failed to evaluate export-file-stem expression", e);
            return exportFileStem.fixed != null ? String(exportFileStem.fixed) : "";
        }
    }
    if (exportFileStem.fixed != null) {
        return String(exportFileStem.fixed);
    }
    return "";
}
