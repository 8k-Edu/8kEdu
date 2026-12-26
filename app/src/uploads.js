// @ts-check
// A learner's own video file: checked here so a wrong file fails before it uploads, sent with
// XHR because fetch cannot report upload progress, then watched like any ingest job.
// The server re-checks all of it — see serve.py upload_video.

/**
 * @typedef {Object} UploadFile
 * @property {string} name
 * @property {number} size
 * @property {string} [type]
 */

/**
 * @typedef {Object} UploadResult
 * @property {string} state
 * @property {string} [error]
 * @property {string} [video]
 * @property {string} [step]
 */

export const UPLOAD_EXTENSIONS = ['.mp4', '.mov', '.webm']
export const UPLOAD_MAX_MB = 500  // serve.py KEDU_UPLOAD_MAX_MB's default; the server has the final say

/**
 * @param {string|null|undefined} videoId
 * @returns {boolean}
 */
export const isUpload = (videoId) => /^up-[0-9a-f]{12}$/.test(videoId || '')

// Where a video's pipeline output lives. Uploads are not served statically (nginx only maps
// YouTube-shaped ids, and the build drops them), so they come through the API.
/**
 * @param {string} base
 * @param {string|null|undefined} videoId
 * @param {string} file
 * @returns {string}
 */
export const dataUrl = (base, videoId, file) => isUpload(videoId)
  ? `${base}/api/upload/${videoId}/${file}`
  : `${base}/${videoId}/${file}`

/**
 * @param {UploadFile|null|undefined} file
 * @param {number} [maxMb]
 * @returns {string|null}
 */
export function uploadProblem(file, maxMb = UPLOAD_MAX_MB) {
  if (!file) return 'pick a video file'
  const ext = (file.name.match(/\.[^.]+$/)?.[0] || '').toLowerCase()
  if (!UPLOAD_EXTENSIONS.includes(ext)) return 'upload an .mp4, .mov or .webm file'
  if (file.size === 0) return 'that file is empty'
  if (file.size > maxMb * 1024 * 1024) return `that file is over the ${maxMb} MB limit`
  return null
}

/**
 * @param {string} base
 * @param {File} file
 * @param {string} [token]
 * @param {(progress: number) => void} [onProgress]
 * @returns {Promise<UploadResult>}
 */
export function uploadVideo(base, file, token, onProgress) {
  return new Promise((resolve) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', `${base}/api/upload?filename=${encodeURIComponent(file.name)}`)
    if (token) xhr.setRequestHeader('Authorization', `Bearer ${token}`)
    xhr.setRequestHeader('Content-Type', file.type || 'application/octet-stream')
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress?.(e.loaded / e.total) }
    xhr.onload = () => {
      try { resolve(/** @type {UploadResult} */ (JSON.parse(xhr.responseText))) } catch { resolve({ state: 'error', error: `upload failed (${xhr.status})` }) }
    }
    xhr.onerror = () => resolve({ state: 'error', error: 'upload failed — check your connection' })
    xhr.send(file)
  })
}
