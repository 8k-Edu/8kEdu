// @ts-check

/**
 * A widget spec as analyze.py produces it or agent/widget_store.py saves it. Pipeline specs
 * carry no id; saved ones add id and replaces_key (see timeline.mergeConcepts).
 *
 * @typedef {Object} WidgetSpec
 * @property {string} widget
 * @property {number} [time]
 * @property {string} [title]
 * @property {string} [explanation]
 * @property {string} [answer]
 * @property {string} [frame]
 * @property {boolean} [has_concept]
 * @property {WidgetParams} [params]
 * @property {string} [id]
 * @property {boolean} [user_made]
 * @property {string} [replaces_key]
 */

/**
 * @typedef {string|number|boolean|null|{[key: string]: WidgetParamValue}|WidgetParamValue[]} WidgetParamValue
 */

/**
 * @typedef {{[key: string]: WidgetParamValue}} WidgetParams
 */

/**
 * @typedef {Object} RefinementRequest
 * @property {string} text
 * @property {number|null|undefined} time
 * @property {string} ask
 * @property {string} video
 * @property {boolean} cloud
 * @property {WidgetSpec} current_spec
 * @property {string} [replaces]
 * @property {string} [replaces_key]
 */

/**
 * @param {WidgetSpec} spec
 * @param {WidgetParams|null|undefined} [liveParams]
 * @returns {WidgetSpec}
 */
export const buildRefinementSource = (spec, liveParams) => {
  const params = { ...(spec.params ?? {}), ...(liveParams ?? {}) }
  return { ...spec, params }
}

/**
 * @param {number} revision
 * @param {string} outcome
 * @returns {number}
 */
export const nextRefinementRevision = (revision, outcome) => outcome === 'success' ? revision + 1 : revision

/**
 * @param {WidgetSpec} spec
 * @param {number} revision
 * @returns {string}
 */
export const widgetInstanceKey = (spec, revision) => `${spec.time}-${spec.widget}-${revision}`

/**
 * @param {{
 *   spec: WidgetSpec,
 *   liveParams?: WidgetParams|null,
 *   instruction: string,
 *   text: string,
 *   time?: number|null,
 *   video: string,
 *   cloud: boolean,
 *   replaces?: string,
 *   replacesKey?: string,
 * }} request
 * @returns {RefinementRequest}
 */
export const buildRefinementRequest = ({ spec, liveParams, instruction, text, time, video, cloud, replaces, replacesKey }) => ({
  text,
  time: spec.time ?? time,
  ask: instruction,
  video,
  cloud,
  current_spec: buildRefinementSource(spec, liveParams),
  ...(replaces ? { replaces } : { replaces_key: replacesKey }),
})
