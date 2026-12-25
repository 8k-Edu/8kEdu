import { useEffect, useRef, useState } from 'react'
import { SignIn } from './SignIn'
import { useIdentity } from './identity'
import { signOut } from './supa.js'
import { P } from './surface'
import { UPLOAD_EXTENSIONS, uploadProblem, uploadVideo } from './uploads.js'

type Theme = import('./surface').Theme

type Job =
  | { phase: 'uploading'; pct: number }
  | { phase: 'analyzing'; step?: string }
  | { phase: 'error'; error: string }

interface Usage {
  limit?: number | null
  used?: number
}

interface Billing {
  ingest?: Usage
}

interface IngestStatus {
  state?: string
  step?: string
  error?: string
  video?: string
}

interface FileAnalysisProps {
  T: Theme
  token: string
  onOpen: (videoId: string) => void
  onUsed?: () => void
}

function FileAnalysis({ T, token, onOpen, onUsed }: FileAnalysisProps) {
  const [job, setJob] = useState<Job | null>(null)
  const input = useRef<HTMLInputElement | null>(null)
  const poll = useRef<ReturnType<typeof setInterval> | null>(null)
  useEffect(() => () => {
    if (poll.current !== null) clearInterval(poll.current)
  }, [])

  const watch = (vid: string) => {
    const pollOnce = async () => {
      try {
        const raw: unknown = await fetch(P + `/api/ingest/status?video=${vid}`).then(r => r.json())
        const s = raw as IngestStatus
        if (s.state === 'done') { if (poll.current !== null) clearInterval(poll.current); onOpen(vid) }
        else if (s.state === 'error') { if (poll.current !== null) clearInterval(poll.current); setJob({ phase: 'error', error: s.error ?? 'analysis failed' }) }
        else setJob({ phase: 'analyzing', step: s.step })
      } catch { /* keep polling */ }
    }
    poll.current = setInterval(() => { void pollOnce() }, 2500)
  }
  const pick = async (file: File | undefined) => {
    if (!file) return
    const problem = uploadProblem(file)
    if (problem) { setJob({ phase: 'error', error: problem }); return }
    setJob({ phase: 'uploading', pct: 0 })
    const out = await uploadVideo(P, file, token, (pct) => setJob({ phase: 'uploading', pct }))
    if (out.state === 'error') { setJob({ phase: 'error', error: out.error ?? 'upload failed' }); return }
    onUsed?.()
    if (out.state === 'done') { if (out.video) onOpen(out.video); return }
    setJob({ phase: 'analyzing', step: out.step })
    if (out.video) watch(out.video)
  }

  const busy = job?.phase === 'uploading' || job?.phase === 'analyzing'
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      <input ref={input} type="file" accept={UPLOAD_EXTENSIONS.join(',') + ',video/mp4,video/quicktime,video/webm'}
        style={{ display: 'none' }} onChange={e => { void pick(e.target.files?.[0]); e.target.value = '' }} />
      <button onClick={() => input.current?.click()} disabled={busy}
        style={{ background: 'transparent', color: T.acc, border: `1px dashed ${T.acc}88`, borderRadius: 8, padding: '12px', fontSize: 13.5, fontWeight: 600, cursor: busy ? 'default' : 'pointer', opacity: busy ? .6 : 1 }}>
        or upload a video file (.mp4, .mov, .webm)
      </button>
      {job?.phase === 'uploading' && (
        <div role="progressbar" aria-valuenow={Math.round(job.pct * 100)} aria-valuemin={0} aria-valuemax={100}
          aria-label="upload progress">
          <div style={{ height: 6, borderRadius: 3, background: T.line, overflow: 'hidden' }}>
            <div style={{ width: `${Math.round(job.pct * 100)}%`, height: '100%', background: T.acc, transition: 'width .2s' }} />
          </div>
          <div style={{ color: T.muted, fontSize: 12, marginTop: 4 }}>uploading… {Math.round(job.pct * 100)}%</div>
        </div>
      )}
      {job?.phase === 'analyzing' && (
        <div role="status" style={{ color: T.acc, fontSize: 12.5 }}>
          analyzing — {job.step || 'starting'}… this takes a minute or two
        </div>
      )}
      {job?.phase === 'error' && <div role="alert" style={{ color: '#e5484d', fontSize: 12.5 }}>{job.error}</div>}
    </div>
  )
}

const parseVideoId = (url: string): string | null => {
  const m = url.match(/(?:v=|youtu\.be\/|embed\/|shorts\/)([\w-]{11})/) || url.match(/^([\w-]{11})$/)
  return m ? m[1] : null
}

interface AnalyzeOwnProps {
  T: Theme
  onOpen: (videoId: string) => void
}

// The landing's "Analyze your own video": sign in, then hand over a YouTube link. Analysis
// spends a paid model, so the server takes an account and a daily free tier (serve.py
// _claim_ingest); saying so up front beats a refusal after the click.
export function AnalyzeOwn({ T, onOpen }: AnalyzeOwnProps) {
  const [identity, setIdentity] = useIdentity()
  const [usage, setUsage] = useState<Usage | null>(null)
  const [url, setUrl] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const signedIn = !!identity?.token && !identity.anonymous
  const refreshUsage = () => {
    if (!signedIn || !identity) { setUsage(null); return }
    fetch(P + '/api/billing', { headers: { Authorization: `Bearer ${identity.token}` } })
      .then(r => r.json()).then((raw: unknown) => setUsage((raw as Billing).ingest || null)).catch(() => setUsage(null))
  }
  useEffect(refreshUsage, [signedIn, identity?.token])

  const analyzeLink = () => {
    const id = parseVideoId(url.trim())
    if (!id) { setErr('paste a YouTube link (or 11-char video id)'); return }
    sessionStorage.setItem('8kedu-auto-process', id)
    onOpen(id)
  }
  const left = usage?.limit == null ? null : Math.max(0, usage.limit - (usage.used || 0))

  return (
    <section aria-labelledby="analyze-own" style={{ maxWidth: 640, margin: '28px auto 0', padding: '0 16px' }}>
      <div style={{ border: `1px solid ${T.line}`, borderRadius: 14, background: T.panel, padding: '18px 20px',
        display: 'flex', flexDirection: 'column', gap: 12 }}>
        <div>
          <h2 id="analyze-own" style={{ margin: 0, fontSize: 19, color: T.text, letterSpacing: '-.01em' }}>
            Analyze your own video
          </h2>
          <p style={{ margin: '5px 0 0', color: T.sub, fontSize: 13.5, lineHeight: 1.5 }}>
            Paste a YouTube link or upload a recording, and get it back as touchable widgets. Free with an account
            {left != null ? ` — ${left} of ${usage?.limit ?? 0} left today` : ' — one video a day'}.
          </p>
        </div>
        {identity === undefined ? null : !identity || !signedIn ? (
          <SignIn T={T} onIdentity={setIdentity} />
        ) : (
          <>
            <div style={{ display: 'flex', gap: 8 }}>
              <input value={url} onChange={e => { setUrl(e.target.value); setErr(null) }}
                onKeyDown={e => e.key === 'Enter' && analyzeLink()} placeholder="YouTube link"
                aria-label="YouTube link"
                style={{ flex: 1, minWidth: 0, background: T.bg, color: T.text, border: `1px solid ${T.line}`, borderRadius: 8, padding: '10px 12px', fontSize: 14 }} />
              <button onClick={analyzeLink} disabled={left === 0}
                style={{ background: T.acc, color: T.accText, border: 'none', borderRadius: 8, padding: '10px 16px', fontSize: 14, fontWeight: 700, cursor: 'pointer', opacity: left === 0 ? .5 : 1 }}>
                analyze →
              </button>
            </div>
            {err && <div role="alert" style={{ color: '#e5484d', fontSize: 12.5 }}>{err}</div>}
            {left !== 0 && <FileAnalysis T={T} token={identity.token ?? ''} onOpen={onOpen} onUsed={refreshUsage} />}
            {left === 0 && <div style={{ color: T.muted, fontSize: 12.5 }}>
              {(usage?.limit ?? 1) === 1
                ? "You've used today's free video analysis — it resets at midnight UTC."
                : "You've used today's free analyses — they reset at midnight UTC."}
            </div>}
            <div style={{ color: T.faint, fontSize: 12 }}>
              Signed in as {identity.email || identity.handle} ·{' '}
              <button onClick={async () => { await signOut(); setIdentity(null) }}
                style={{ background: 'none', border: 'none', color: T.muted, cursor: 'pointer', textDecoration: 'underline', padding: 0, fontSize: 12 }}>
                sign out
              </button>
            </div>
          </>
        )}
      </div>
    </section>
  )
}
