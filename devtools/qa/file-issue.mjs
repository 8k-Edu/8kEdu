#!/usr/bin/env node
// Files Linear issues from CI failures. `test` and `visual` group an artifact by console-error
// signature; the summary kinds file one issue per kind that stays open until a human closes it.
import { createHash } from 'node:crypto'
import { existsSync, readFileSync } from 'node:fs'

const KINDS = {
  test: { token: 'qa', label: 'ci', noun: 'test', artifact: 'extension/test-results/console-errors.json' },
  visual: { token: 'visual', label: 'ci', noun: 'visual', artifact: 'extension/test-results/console-errors.json' },
  nightly: { token: 'nightly', label: 'ci', noun: 'nightly E2E', artifact: '' },
  quality: { token: 'quality', label: 'ci', noun: 'quality', artifact: '' },
  deploy: { token: 'deploy', label: 'deploy', noun: 'deploy', artifact: '' },
  uptime: { token: 'uptime', label: 'uptime', noun: 'uptime', artifact: '' },
}

const KIND = (process.env.QA_KIND || 'test').toLowerCase()
const kind = KINDS[KIND]
if (!kind) {
  console.error(`[qa] unknown QA_KIND=${KIND}; expected one of ${Object.keys(KINDS).join(', ')}`)
  process.exit(2)
}

const MODE = (process.env.QA_MODE || 'fail').toLowerCase()
const PREFIX = process.env.QA_TITLE_PREFIX || kind.token
const LABEL = process.env.QA_LABEL || kind.label
const ARTIFACT = process.env.QA_ARTIFACT || kind.artifact
const TEAM = process.env.QA_TEAM_ID || 'f5654686-8fef-463f-9841-abc068fcfda1'
const KEY = process.env.LINEAR_API_KEY || ''
const CLIENT_ID = process.env.LINEAR_CLIENT_ID || ''
const CLIENT_SECRET = process.env.LINEAR_CLIENT_SECRET || ''
const AUTHOR = (process.env.QA_PR_AUTHOR || '').toLowerCase()
const DRY_RUN = process.env.QA_DRY_RUN === '1'

const log = (...args) => console.log('[qa]', ...args)
const short = (text, limit) => {
  const clean = String(text || '').replace(/```/g, "'''").replace(/\s+/g, ' ').trim()
  return clean.length > limit ? `${clean.slice(0, limit - 1)}…` : clean
}

let payload = {}
if (ARTIFACT && existsSync(ARTIFACT)) {
  try {
    payload = JSON.parse(readFileSync(ARTIFACT, 'utf8'))
  } catch (error) {
    log(`artifact at ${ARTIFACT} is not JSON (${short(error.message, 120)}); ignoring it`)
  }
}
const data = payload && typeof payload === 'object' ? payload : {}
const errors = Array.isArray(data) ? data : Array.isArray(data.errors) ? data.errors : []
const summary = process.env.QA_SUMMARY || data.summary || ''
const details = Array.isArray(data.details) ? data.details : []
const RUN_URL = process.env.QA_RUN_URL || data.runUrl || ''

const sig = (error) =>
  createHash('sha256').update(`${error.text || ''}|${error.url || ''}`).digest('hex').slice(0, 10)

const groups = new Map()
for (const error of errors) {
  const id = sig(error)
  if (!groups.has(id)) groups.set(id, [])
  groups.get(id).push(error)
}

const groupedTitle = (id, first) => {
  const target = short(first.test || first.spec || 'a test', 80)
  const what = KIND === 'test' || KIND === 'visual' ? 'Console error' : `${kind.noun} failure`
  return `[${PREFIX}-${id}] ${what} in ${target}: ${short(first.text, 70)}`
}

const describeGroup = (id, group) => {
  const first = group[0]
  const rows = group
    .map((error) => `- \`${short(error.kind || 'error', 24)}\` ${short(error.text, 300)}\n  ${error.url || ''}`)
    .join('\n')
  const stacks = group
    .map((error) => (error.stack ? `\n<details><summary>${short(error.text, 80)}</summary>\n\n\`\`\`\n${String(error.stack).slice(0, 4000)}\n\`\`\`\n</details>` : ''))
    .join('')
  return [
    `Filed from the ${kind.noun} job${RUN_URL ? ` ([run](${RUN_URL}))` : ''}.`,
    '',
    `**Failing test:** ${short(first.test || first.spec || 'unknown', 200)}`,
    first.file ? `**File:** \`${first.file}\`` : '',
    '',
    '### Errors',
    rows,
    stacks,
    '',
    `Signature \`${id}\` — a recurrence updates nothing and files no duplicate.`,
  ]
    .filter(Boolean)
    .join('\n')
}

const describeSummary = () => [
  `Filed from the ${kind.noun} job${RUN_URL ? ` ([run](${RUN_URL}))` : ''}.`,
  '',
  details.length
    ? `### Failures\n${details.map((detail) => `- ${short(detail, 300)}`).join('\n')}`
    : 'No further detail was recorded.',
  '',
  'A recovery comments here; closing it needs a human — the app token has no `update` scope.',
].join('\n')

const candidates = errors.length
  ? [...groups].map(([id, group]) => ({
      key: `${PREFIX}-${id}`,
      title: groupedTitle(id, group[0]),
      body: describeGroup(id, group),
    }))
  : summary
    ? [{ key: PREFIX, title: `[${PREFIX}] ${short(summary, 120)}`, body: describeSummary() }]
    : []

if (MODE !== 'recover' && !candidates.length) {
  log(ARTIFACT && !existsSync(ARTIFACT)
    ? `no artifact at ${ARTIFACT} and no summary; nothing to file`
    : 'no errors or summary in the payload; nothing to file')
  process.exit(0)
}

if (DRY_RUN) {
  if (MODE === 'recover') {
    log(`would comment on an open issue titled with [${PREFIX}]`)
  } else {
    for (const candidate of candidates) {
      log(`would file [${candidate.key}] label=${LABEL} ${candidate.title}`)
    }
    log(`done (dry run): ${candidates.length} issue(s), ${groups.size ? `${groups.size} signature(s)` : 'one summary issue'}`)
  }
  process.exit(0)
}

if (!(CLIENT_ID && CLIENT_SECRET) && !KEY) {
  log('no Linear credential (client credentials or API key); skipping')
  process.exit(0)
}

// CI asks for a fresh app-actor token per run rather than storing one: no refresh token to rotate,
// no 24h expiry to beat. See devtools/qa/README.md.
let bearer = null
if (CLIENT_ID && CLIENT_SECRET) {
  const body = new URLSearchParams({
    grant_type: 'client_credentials',
    scope: 'read,issues:create,comments:create',
    client_id: CLIENT_ID,
    client_secret: CLIENT_SECRET,
  })
  const response = await fetch('https://api.linear.app/oauth/token', {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body,
  })
  const tokens = await response.json().catch(() => ({}))
  if (!response.ok || !tokens.access_token) {
    throw new Error(`Linear token ${response.status}: ${JSON.stringify(tokens)}`)
  }
  bearer = tokens.access_token
}

const gql = async (query, variables = {}) => {
  const response = await fetch('https://api.linear.app/graphql', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Authorization: bearer ? `Bearer ${bearer}` : KEY,
    },
    body: JSON.stringify({ query, variables }),
  })
  const body = await response.json().catch(() => ({}))
  if (!response.ok || body.errors) {
    throw new Error(`Linear ${response.status}: ${JSON.stringify(body.errors || body)}`)
  }
  return body.data
}

if (MODE === 'recover') {
  const token = `[${PREFIX}]`
  const found = await gql(
    `query($team: ID!, $q: String!) { issues(filter: { team: { id: { eq: $team } }, title: { contains: $q } }, first: 10) { nodes { id identifier url state { type } } } }`,
    { team: TEAM, q: token },
  )
  const open = found.issues.nodes.find((node) => !['completed', 'canceled'].includes(node.state.type))
  if (!open) {
    log(`no open ${PREFIX} issue; nothing to comment on`)
    process.exit(0)
  }
  // The app token only has comments:create, so recovery is a comment, not a close.
  const body = `Recovered: the ${kind.noun} check passed${RUN_URL ? ` ([run](${RUN_URL}))` : ''}. Closing this issue needs the app token's \`update\` scope, which it does not request; a human closes it.`
  await gql(`mutation($input: CommentCreateInput!) { commentCreate(input: $input) { success } }`, {
    input: { issueId: open.id, body },
  })
  log(`commented on ${open.identifier}; left open for a human to close`)
  process.exit(0)
}

const owners = JSON.parse(readFileSync(new URL('./owners.json', import.meta.url), 'utf8'))
const assigneeId = owners[AUTHOR] || process.env.QA_DEFAULT_ASSIGNEE || null
if (AUTHOR && !owners[AUTHOR] && !process.env.QA_DEFAULT_ASSIGNEE) {
  log(`no Linear user mapped for GitHub @${AUTHOR}; filing unassigned (add them to owners.json)`)
}

// `ci`, `deploy` and `uptime` are workspace labels; team labels alone would miss them.
const labels = await gql(
  `query($team: String!) {
    team(id: $team) { labels(first: 100) { nodes { id name } } }
    issueLabels(first: 100) { nodes { id name } }
  }`,
  { team: TEAM },
)
const existingLabels = new Map(
  [...labels.team.labels.nodes, ...labels.issueLabels.nodes].map((label) => [label.name.toLowerCase(), label.id]),
)
// Creating a label needs the `write` scope, which the app deliberately does not request. Attach the
// kind's label when it exists and file without it otherwise.
if (!existingLabels.has(LABEL)) log(`team has no \`${LABEL}\` label; filing without one`)

// Closed issues do not describe today's failure, so a recurrence refiles; only an open one dedupes.
const states = await gql(
  `query($team: String!) { team(id: $team) { states(first: 50) { nodes { id name type } } } }`,
  { team: TEAM },
)
const targetState =
  states.team.states.nodes.find((state) => state.name.toLowerCase() === 'todo') ||
  states.team.states.nodes.find((state) => state.type === 'unstarted')

let filed = 0
let skipped = 0
for (const candidate of candidates) {
  const found = await gql(
    `query($team: ID!, $q: String!) { issues(filter: { team: { id: { eq: $team } }, title: { contains: $q } }, first: 10) { nodes { identifier url state { type } } } }`,
    { team: TEAM, q: `[${candidate.key}]` },
  )
  const open = found.issues.nodes.find((node) => !['completed', 'canceled'].includes(node.state.type))
  if (open) {
    log(`${candidate.key}: already open as ${open.identifier}; skipping`)
    skipped += 1
    continue
  }
  if (found.issues.nodes.length) log(`${candidate.key}: previous issue closed; filing again`)

  const input = {
    teamId: TEAM,
    ...(targetState ? { stateId: targetState.id } : {}),
    title: candidate.title,
    description: candidate.body,
    ...(existingLabels.has(LABEL) ? { labelIds: [existingLabels.get(LABEL)] } : {}),
  }
  if (assigneeId) input.assigneeId = assigneeId

  let created
  try {
    created = await gql(
      `mutation($input: IssueCreateInput!) { issueCreate(input: $input) { issue { id identifier url } } }`,
      { input },
    )
  } catch (error) {
    if (!input.assigneeId) throw error
    // App-actor tokens cannot always assign to a member; the issue matters more than the owner.
    log(`${candidate.key}: assignment failed (${short(error.message, 120)}); filing unassigned`)
    delete input.assigneeId
    created = await gql(
      `mutation($input: IssueCreateInput!) { issueCreate(input: $input) { issue { id identifier url } } }`,
      { input },
    )
  }
  filed += 1
  const issue = created.issueCreate.issue
  log(`${candidate.key}: filed ${issue.identifier} ${issue.url}`)

  // App tokens cannot set an assignee, so the owner is told instead of assigned. Comments are the
  // only place a mention notifies; the description's owner line is just documentation.
  const owner = assigneeId
    ? await gql(`query($id: String!) { user(id: $id) { displayName } }`, { id: assigneeId }).catch(() => null)
    : null
  const ownerName = owner?.user?.displayName
  if (ownerName) {
    await gql(
      `mutation($input: CommentCreateInput!) { commentCreate(input: $input) { success } }`,
      { input: { issueId: issue.id, body: `Owner: @${ownerName} — surfaced by the ${kind.noun} job${RUN_URL ? ` ([run](${RUN_URL}))` : ''}.` } },
    ).catch((error) => log(`${candidate.key}: owner comment failed (${short(error.message, 120)})`))
  }
}

log(`done: ${filed} filed, ${skipped} already tracked`)
