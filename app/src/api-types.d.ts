import type { SupabaseClient } from '@supabase/supabase-js'

// Shared response shapes for the dashboard API (serve.py, agent/api.py, catalog/api.py).
// Types only: nothing here is emitted or imported at runtime.

export interface ApiError {
  error: string
}

export interface ApiFailure extends ApiError {
  ok: false
}

export interface PubConfig {
  url: string
  anon_key: string
}

export interface AuthUser {
  id: string
  email?: string | null
  is_anonymous?: boolean
}

export interface AuthSession {
  access_token: string
  user: AuthUser
}

export interface IdentityBase {
  uid: string
  handle: string
}

export interface CloudIdentity extends IdentityBase {
  mode: 'cloud'
  client: SupabaseClient
  token: string
  email: string
  anonymous: boolean
}

export interface LocalIdentity extends IdentityBase {
  mode: 'local'
  client: null
  token?: undefined
  email?: undefined
  anonymous?: undefined
}

export type Identity = CloudIdentity | LocalIdentity

export type UserRole = 'guest' | 'learner' | 'team' | 'admin'

export interface Me {
  role: UserRole
  handle: string
  email: string
  signed_in: boolean
  can_save_under_own_name: boolean
  can_use_credits: boolean
  can_admin: boolean
  chatgpt_connected: boolean
  keys_held: string[]
}

// ── catalog / lectures ──────────────────────────────────────────────────────────────────

export type TranscriptState = 'pending' | 'done' | 'no_captions' | string

export interface CatalogCard {
  vid: string
  title: string
  channel_name: string | null
  duration_s: number | null
  views: number | null
  published: string | null
  summary: string | null
  key_points: string[] | null
  topic: string | null
  why: string | null
  content_type: string | null
  level: string | null
  shelf_life: string | null
  score: number | null
  quote: string | null
  recommenders: number | null
  channel_id: string | null
  tier: string | null
  transcript: TranscriptState
  sources: string[]
  edu_meter?: string | null
  edu_meter_tier?: string | null
}

export interface QualitySubscores {
  correctness: number
  interactivity: number
  usefulness: number
  coverage: number
}

export interface QualityWeights {
  correctness: number
  interactivity: number
  usefulness: number
  coverage: number
}

export interface QualityWidgets {
  total: number
  valid: number
  types: Record<string, number>
}

export interface QualityMoment {
  start: number
  end: number
  label: string
  reason?: string
  weight?: number
  covered: boolean
}

export interface QualityReport {
  ok: true
  vid: string
  edu_meter: string
  tier: string
  score: number
  rubric_version: string
  scored_at: string
  subscores: QualitySubscores
  weights: QualityWeights
  widgets: QualityWidgets
  important_moments: QualityMoment[]
  strengths: string[]
  issues: string[]
  judge_model: string
}

export interface CatalogCategoryRef {
  id: string
  name: string
  area: string
  area_name: string
}

export interface CatalogChannel {
  id: string
  source?: string
  name: string
  url: string | null
  tier: string | null
  tag: string | null
  blurb: string | null
  featured?: boolean
  videos?: number
  transcripts?: number
}

export interface CatalogMention {
  hn_comment_id: number
  author: string
  month: string
  story_title: string | null
  stance: string
  why: string | null
  quote: string | null
  body: string
}

export interface RelatedVideo {
  vid: string
  title: string
  channel_name: string | null
  duration_s: number | null
  shared: number
}

export interface CatalogJob {
  state: string
  attempts: number
  last_status: string | null
  last_attempt: string | null
}

export interface CatalogVideo extends CatalogCard {
  categories: CatalogCategoryRef[]
  channel: CatalogChannel | null
  mentions: CatalogMention[]
  related: RelatedVideo[]
  job: CatalogJob | null
}

export interface CatalogCategory {
  id: string
  name: string
  description: string | null
  videos: number
  transcripts: number
}

export interface CatalogArea {
  id: string
  name: string
  categories: CatalogCategory[]
  videos: number
}

export interface CatalogSource {
  id: string
  name: string
  url: string | null
  license: string | null
  attribution: string | null
  imported_at: string | null
  videos: number
  transcripts: number
}

export interface CatalogOverview {
  sources: CatalogSource[]
  areas: CatalogArea[]
  queue: Record<string, number>
}

export interface Chapter {
  start: number
  end?: number
  title: string
}

export interface TranscriptCue {
  start: number
  end?: number
  text: string
}

export interface TranscriptResponse {
  video: string
  cues: TranscriptCue[]
}

// ── concepts and widgets ────────────────────────────────────────────────────────────────

export interface Concept {
  widget: string
  title: string
  explanation: string
  params: Record<string, unknown>
  time: number
  frame?: string
  has_concept?: boolean
  id?: string
  owner?: string
  created_at?: string
  replaces_key?: string
  user_made?: boolean
  saved?: boolean
  save_error?: string
}

export interface WidgetPayload extends Concept {
  cloud?: true
  model?: string
  credits?: number
  cached?: true
  error?: undefined
  answer?: undefined
  need_account?: undefined
  need_credits?: undefined
  need_transcript?: undefined
  model_locked?: undefined
}

export interface WidgetAnswer {
  answer: string
  time: number
  model: string
  grounded: 'transcript'
  cloud?: true
  credits?: number
  widget?: undefined
  error?: undefined
  need_account?: undefined
  need_credits?: undefined
  need_transcript?: undefined
  model_locked?: undefined
}

export interface WidgetError extends ApiError {
  cloud?: true
  model?: string
  credits?: number
  need_account?: boolean
  need_credits?: boolean
  need_transcript?: boolean
  model_locked?: boolean
  widget?: undefined
  answer?: undefined
}

export type WidgetResponse = WidgetPayload | WidgetAnswer | WidgetError

// ── community artifacts ─────────────────────────────────────────────────────────────────

export interface Artifact {
  id: number
  owner: string
  video_id: string
  t_s: number
  widget: string
  title: string
  spec: Record<string, unknown>
  remixed_from: number | null
  created_at: string
  votes: number
}

export interface PubFeedOk {
  ok: true
  items: Artifact[]
}

export type PubFeedResponse = PubFeedOk | (ApiFailure & { items?: Artifact[] })

export type PubVoteResponse = { ok: true; votes: number } | ApiFailure

export type PubForkResponse = { ok: boolean; id: number | null } | ApiFailure

// Names component lanes reach for first; the concrete shapes above carry the detail.
export type Lecture = CatalogCard
export type Widget = WidgetPayload
export type Session = AuthSession
