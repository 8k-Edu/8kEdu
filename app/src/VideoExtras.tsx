import type { Theme } from './surface'
import { appRoot } from './route.js'
import { go } from './surface'
import { prefetchVideo } from './prefetch.js'
import type { CatalogMention, RelatedVideo } from './api-types'

const STANCE: Record<string, string> = {
  strong_rec: 'loves it', rec: 'recommends', reference: 'cites', critical: 'critical', joke: 'joke',
}
const thumb = (vid: string) => `https://i.ytimg.com/vi/${encodeURIComponent(vid)}/mqdefault.jpg`

export function Discussion({ T, mentions }: { T: Theme; mentions: CatalogMention[] }) {
  if (!mentions.length) return null
  return (
    <section aria-label="Hacker News discussion" style={{ marginTop: 18 }}>
      <h2 style={{ fontSize: 15, margin: '0 0 10px' }}>
        Discussion <span style={{ color: T.faint, fontWeight: 500 }}>· {mentions.length} Hacker News comments</span>
      </h2>
      {mentions.map(m => (
        <div key={m.hn_comment_id} style={{
          borderLeft: `2px solid ${m.stance.includes('rec') ? T.acc : T.line}`,
          padding: '4px 0 4px 12px', marginBottom: 14,
        }}>
          <div style={{ fontSize: 11.5, color: T.faint, fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace', marginBottom: 4 }}>
            {m.author} · {m.month} · {STANCE[m.stance] || m.stance}
            {m.story_title ? ` · on "${m.story_title}"` : ''} ·{' '}
            <a href={`https://news.ycombinator.com/item?id=${m.hn_comment_id}`} target="_blank" rel="noopener"
              style={{ color: T.muted }}>HN ↗</a>
          </div>
          <div style={{ fontSize: 13.5, lineHeight: 1.55, color: T.sub, whiteSpace: 'pre-wrap' }}>{m.body}</div>
        </div>
      ))}
    </section>
  )
}

export function RelatedVideos({ T, related }: { T: Theme; related: RelatedVideo[] }) {
  if (!related.length) return null
  const href = (vid: string) => `${appRoot(location.pathname)}?v=${encodeURIComponent(vid)}`
  return (
    <aside aria-label="Recommended videos" style={{
      background: T.panel, border: `1px solid ${T.line}`, borderRadius: 14, padding: 14,
    }}>
      <div style={{ fontSize: 13.5, fontWeight: 750, marginBottom: 10 }}>The same people also recommend</div>
      {related.map(r => (
        <a key={r.vid} href={href(r.vid)}
          onClick={e => {
            if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return
            e.preventDefault()
            go(`v=${encodeURIComponent(r.vid)}`)
          }}
          onPointerEnter={() => prefetchVideo(r.vid)} onFocus={() => prefetchVideo(r.vid)}
          style={{ display: 'grid', gridTemplateColumns: '84px minmax(0,1fr)', gap: 9, width: '100%',
            padding: '5px 0', textDecoration: 'none', color: T.text }}>
          <img src={thumb(r.vid)} alt="" loading="lazy"
            style={{ width: 84, aspectRatio: '16/9', objectFit: 'cover', borderRadius: 6 }} />
          <span style={{ fontSize: 12, lineHeight: 1.35, minWidth: 0 }}>
            {r.title}<br /><span style={{ color: T.faint }}>{r.channel_name}</span>
          </span>
        </a>
      ))}
    </aside>
  )
}
