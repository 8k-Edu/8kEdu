#!/usr/bin/env node
// Files one Linear issue per distinct console-error signature after a failing test run. The
// signature lives in the title, so a flaky failure that recurs files one issue, not one a night.
import { createHash } from 'node:crypto'
import { existsSync, readFileSync } from 'node:fs'

const ARTIFACT = process.env.QA_ARTIFACT || 'extension/test-results/console-errors.json'
const TEAM = process.env.QA_TEAM_ID || 'f5654686-8fef-463f-9841-abc068fcfda1'
const KEY = process.env.LINEAR_API_KEY || ''
const CLIENT_ID = process.env.LINEAR_CLIENT_ID || ''
const CLIENT_SECRET = process.env.LINEAR_CLIENT_SECRET || ''
const AUTHOR = (process.env.QA_PR_AUTHOR || '').toLowerCase()
const RUN_URL = process.env.QA_RUN_URL || ''

const log = (...args) => console.log('[qa]', ...args)
const short = (text, limit) => {
  const clean = String(text || '').replace(/```/g, "'''").replace(/\s+/g, ' ').trim()
  return clean.length > limit ? `${clean.slice(0, limit - 1)}…` : clean
}

if (!existsSync(ARTIFACT)) {
  log(`no artifact at ${ARTIFACT}; nothing to file`)
  process.exit(0)
}
const parsed = JSON.parse(readFileSync(ARTIFACT, 'utf8'))
const errors = Array.isArray(parsed) ? parsed : parsed.errors || []
if (!errors.length) {
  log('artifact holds no errors; nothing to file')
  process.exit(0)
}

const signature = (error) =>
  createHash('sha256').update(`${error.text || ''}|${error.url || ''}`).digest('hex').slice(0, 10)

const groups = new Map()
for (const error of errors) {
  const id = signature(error)
  if (!groups.has(id)) groups.set(id, [])
  groups.get(id).push(error)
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

if (process.env.QA_DRY_RUN === '1') {
  for (const [id, group] of groups) {
    log(`would file [qa-${id}] ${short(group[0].test || group[0].spec || 'a test', 80)}: ${short(group[0].text, 70)}`)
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


const owners = JSON.parse(readFileSync(new URL('./owners.json', import.meta.url), 'utf8'))
const assigneeId = owners[AUTHOR] || process.env.QA_DEFAULT_ASSIGNEE || null
if (AUTHOR && !owners[AUTHOR] && !process.env.QA_DEFAULT_ASSIGNEE) {
  log(`no Linear user mapped for GitHub @${AUTHOR}; filing unassigned (add them to owners.json)`)
}

// `ci` is a workspace label; team labels alone would miss it.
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
// Creating a label needs the `write` scope, which the app deliberately does not request. Attach an
// existing `ci` label when the team has one and file without it otherwise.
if (!existingLabels.has('ci')) log('team has no `ci` label; filing without one')

// Closed issues do not describe today's failure, so a recurrence refiles; only an open one dedupes.
const states = await gql(
  `query($team: String!) { team(id: $team) { states(first: 50) { nodes { id name type } } } }`,
  { team: TEAM },
)
const targetState =
  states.team.states.nodes.find((state) => state.name.toLowerCase() === 'todo') ||
  states.team.states.nodes.find((state) => state.type === 'unstarted')

const describe = (id, group) => {
  const first = group[0]
  const rows = group
    .map((error) => `- \`${short(error.kind || 'error', 24)}\` ${short(error.text, 300)}\n  ${error.url || ''}`)
    .join('\n')
  const stacks = group
    .map((error) => (error.stack ? `\n<details><summary>${short(error.text, 80)}</summary>\n\n\`\`\`\n${String(error.stack).slice(0, 4000)}\n\`\`\`\n</details>` : ''))
    .join('')
  return [
    `Filed from CI${RUN_URL ? ` ([run](${RUN_URL}))` : ''}.`,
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

let filed = 0
for (const [id, group] of groups) {
  const first = group[0]
  const title = `[qa-${id}] Console error in ${short(first.test || first.spec || 'a test', 80)}: ${short(first.text, 70)}`

  const found = await gql(
    `query($team: ID!, $q: String!) { issues(filter: { team: { id: { eq: $team } }, title: { contains: $q } }, first: 10) { nodes { identifier url state { type } } } }`,
    { team: TEAM, q: `[qa-${id}]` },
  )
  const open = found.issues.nodes.find((node) => !['completed', 'canceled'].includes(node.state.type))
  if (open) {
    log(`${id}: already open as ${open.identifier}; skipping`)
    continue
  }
  if (found.issues.nodes.length) log(`${id}: previous issue closed; filing again`)

  const input = {
    teamId: TEAM,
    ...(targetState ? { stateId: targetState.id } : {}),
    title,
    description: describe(id, group),
    ...(existingLabels.has('ci') ? { labelIds: [existingLabels.get('ci')] } : {}),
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
    log(`${id}: assignment failed (${short(error.message, 120)}); filing unassigned`)
    delete input.assigneeId
    created = await gql(
      `mutation($input: IssueCreateInput!) { issueCreate(input: $input) { issue { id identifier url } } }`,
      { input },
    )
  }
  filed += 1
  const issue = created.issueCreate.issue
  log(`${id}: filed ${issue.identifier} ${issue.url}`)

  // App tokens cannot set an assignee, so the owner is told instead of assigned. Comments are the
  // only place a mention notifies; the description's owner line is just documentation.
  const owner = assigneeId
    ? await gql(`query($id: String!) { user(id: $id) { displayName } }`, { id: assigneeId }).catch(() => null)
    : null
  const ownerName = owner?.user?.displayName
  if (ownerName) {
    await gql(
      `mutation($input: CommentCreateInput!) { commentCreate(input: $input) { success } }`,
      { input: { issueId: issue.id, body: `Owner: @${ownerName} — surfaced by CI${RUN_URL ? ` ([run](${RUN_URL}))` : ''}.` } },
    ).catch((error) => log(`${id}: owner comment failed (${short(error.message, 120)})`))
  }
}

log(`done: ${filed} filed, ${groups.size - filed} already tracked`)
