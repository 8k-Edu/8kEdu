# Moment search: confusion → exact second

**Decision.** Build moment search deterministic-first: BM25 over ~20-second transcript windows,
injecting concept and chapter titles as candidates when present, and seeking to the best cue
inside the winning window. Use a text model only as a fallback reranker over the top candidate
windows. No embeddings or vector store in v1. Do not build the prerequisite graph as part of
this work.

Plan for 8KE-12 (spike) and 8KE-13 (build). No application code was changed.

## What the repo already has

- **Cues.** `transcript.json` is `[{start, end, text}]`, seconds with two decimals. Sample
  lectures run 1k–21k words; the 116-minute Karpathy lecture is 2,955 cues / 21,030 words.
  Cues are 2–5 s auto-caption fragments, so one cue rarely holds a whole idea.
- **Keyframes and concepts.** `ingest.py` samples at most 120 frames, at least 10 s apart, so a
  2-hour lecture gets one frame per minute. `concepts.json` times are frame times, not sentence
  times, and exist only for processed lectures. In the sample data, 2 of 9 video directories
  have `chapters.json`; only one has non-empty concepts.
- **Concept text is better than concept time.** One `"Softmax and Temperature"` concept sits at
  2501 s while the word "temperature" never appears in that lecture; a GELU concept sits at
  6398 s while the spoken "Galu" (likely GELU) is at 6488 s. Use concept text to find a region,
  then trust the transcript for the second.
- **Chapters.** Written only by `ingest.py` (`yt-dlp --print chapters`). The transcript grabber
  does not return chapters, so a collected-only lecture has none.
- **Existing search.** `searchTranscript` in `app/src/studyguide.js` scores 8-cue windows by
  exact significant-token overlap. Hits already render a clickable `Stamp` that seeks the
  player. The plumbing works; the ranking is the gap.
- **Graph.** `agent/kg.py` canonicalizes concept titles, links frames in `kg_frame_link`, adds
  `related` edges for concepts taught within 240 s in one video, and adds six hardcoded
  `prereq` pairs. It has no learned prerequisite direction.

A scratch BM25 prototype over the 2,955-cue lecture ran at ~3–4 ms per query in plain Python,
no index, no model. That is the right cost profile for a "jump" affordance.

## Options

| Approach | Latency / cost | Offline | Data needed | Main failure |
|---|---|---|---|---|
| **BM25 over cue windows** | ~3–10 ms, zero cost | Yes | Cues only | Vocabulary mismatch: "sqrt" vs "square root", paraphrase, ASR errors |
| **Embeddings / vector search** | Hosted query embed + ANN: tens–hundreds of ms; one-time index build | No, unless a local model is added | Cue vectors, storage, invalidation | Hits on passing mentions; still cue-level; new dependency the repo does not have |
| **LLM query → timestamp** | One call over ~6k tokens; 1–5 s (not measured) | No | Transcript + model | Hallucinated timestamps, playhead anchoring, cost, injection from transcript text |
| **Chapter / concept routing** | <5 ms when the data exists | Yes | Chapters or concepts | Missing on most lectures; concept times can be wrong |
| **Hybrid (recommended)** | ~3–10 ms typical; one call only on weak queries | Yes on the common path | Cues, concept titles; optional model | Tuning the fallback threshold; two code paths |

All five get the same query set below. The deciding slice differs: BM25 must carry verbatim and
concept-name queries, embeddings must carry paraphrase, the LLM must earn its place on weak
queries, and routing must show it still works when chapters are missing.

The repo has no embedding dependency. `mlx-vlm` is vision-only and macOS-only; production runs
Linux. A hosted embedding call puts a network round trip in front of a feature that should feel
instant, and adds index storage for a corpus small enough to scan. Embeddings are a reasonable
second step, not the first.

## Recommendation

1. Build per-video windows of 6 cues (~15–20 s). Score them with BM25: lowercase word tokens,
   stopwords removed, light suffix normalization.
2. Score query tokens against concept `title` + `explanation` and chapter `title`. A strong
   concept match injects the window containing the nearest cue to `concept.time`, not
   `concept.time` itself. Drop the candidate if the query terms do not occur in that
   neighbourhood — this protects against a wrong concept time.
3. Merge candidates, suppress overlaps within 30–45 s, return the top 3.
4. Inside each winning window, choose the cue with the highest query-term weight and seek
   there, so the stamp is the sentence, not the window start. For a concept-injected candidate,
   use the cue nearest the concept time.
5. If the top score is weak and a model is reachable, send the top 12 windows (index, time,
   text) and ask it to pick an index and quote it. Validate the index; never accept a raw
   model-generated timestamp. Without a model, return the deterministic hits with a
   low-confidence note.

**UI.** Enter seeks to the top hit; the other two stay on screen so a wrong jump costs one
click. Do not auto-seek from a weak match. The existing `Stamp` already does the seek.

**Why not LLM-first.** This is a jump, not an essay. 3 ms with no provider dependency is a
different product from 3 s behind a provider that can be down, and the deterministic pass gives
the model a baseline to beat. **Why not embeddings-first.** The failures are semantic, but the corpus is
tiny and concept titles are already a hand-built semantic layer. A title match plus an explicit
alias table ("sqrt" → "square root", "tril" → "trill", "bigram" → "Byram", "scores" → "logits")
can cover the cases visible in the sample, but that is a hypothesis for the eval, not a fact.

## Concept graph

Moment search needs only canonical concept names, aliases, and a timestamp link
(`kg_frame_link` already has video, `t_s`, concept). It does not need `kg_edge`.

The prerequisite graph is a separate feature; the six hardcoded pairs are curated examples, not
a plan. To derive candidates from existing data:

- Order each video's concept moments by `t_s`.
- Propose A → B when A appears at least ~45 s before B and either B's transcript window mentions
  an alias of A, or A precedes B in the same order in at least two lectures.
- Weight by the number of lectures supporting the pair; keep the evidence, not just a score.
- Label them `prereq-candidate`. Watching order is not dependency order: teachers digress, skip
  prerequisites, and revisit topics.

Review candidates by hand: cross-video support, whether the later transcript mentions the
earlier concept, and whether teachers reverse the order. Build this after moment search ships.
A wrong "you need this first" is worse than no answer, and there are no ground-truth labels.

## Build order

1. **Eval fixture + runner.** The 12 moment queries below, 5 off-topic/action queries, a few
   more paraphrases, expected windows, and the current `searchTranscript` as baseline. No
   ranking work starts without it.
2. **`/api/moment-search`.** Cached BM25 window index, best-cue seek target, top-3 response.
   Pure Python, no model, tests on fixture transcripts.
3. **Concept/chapter candidate injection** and a small explicit alias table. No fuzzy matching
   yet: a scratch test showed `bigram` matching `diagram` and `sqrt` matching `sort`.
4. **Wire the assistant and extension** to the endpoint. Enter seeks the top hit; log query,
   top timestamp, and whether the learner accepted the jump.
5. **LLM rerank fallback** behind a flag, bounded to candidate windows, with a timeout.
6. **Graph candidates** in a separate issue; does not block 1–5.

## Evaluation

Twelve moments to start, chosen because the answers are unambiguous:

| Query | Lecture | Expected |
|---|---|---|
| why divide by the square root of the head size | `kCc8FmEb1nY` | 4633–4665 |
| why do the attention scores blow up before softmax | `kCc8FmEb1nY` | 4653–4705 |
| what is the tril trick | `kCc8FmEb1nY` | 3294–3326 |
| how does the model know where a token is | `kCc8FmEb1nY` | 3633–3694 |
| why can't a token look at later tokens | `kCc8FmEb1nY` | 4517–4533 |
| what is layer norm | `kCc8FmEb1nY` | 5578–5650 |
| why does validation loss start rising | `kCc8FmEb1nY` | 5547–5560 |
| what is a bigram model | `kCc8FmEb1nY` | 1339–1365 |
| what does dropout do | `kCc8FmEb1nY` | 5887–5921 |
| why is the image only 28 by 28 pixels | `aircAruvnKk` | 6–11 |
| what do weights and biases do | `aircAruvnKk` | 531–571 |
| what does the sigmoid do | `aircAruvnKk` | 886–896 |

Add five off-topic/action queries ("capital of France", "cook rice", "summarize this video",
"make me a quiz", "who won the 2018 world cup"). They should return no moment or an explicit
low-confidence result, not the least-bad sentence.

Metrics: Hit@1 and Hit@3, where a hit is a returned timestamp within ±15 s (strict) or ±30 s
(lenient) of the expected range; MRR; median timestamp offset; no-answer accuracy on off-topic
queries; p50/p95 latency; cost per query. Slice by
vocabulary regime: verbatim, paraphrase, ASR-broken ("bigram"/"Byram"), concept name, off-topic.
Without slices, a good average hides the only case that matters.

Proposed v1 bar: Hit@3 lenient ≥ 0.8, Hit@1 lenient ≥ 0.55, off-topic no-answer ≥ 0.8, p95 <
150 ms, zero cost on the common path. These are guesses for the first run, not measurements.
The set is too small to tune against; expand from real queries once the event log exists.

**Reverse the decision if:**

- Deterministic Hit@3 on the paraphrase + ASR slice stays below ~0.6 after concept injection,
  while an embedding prototype clears ~0.8. Then add embeddings, precomputed per lecture.
- Real query logs show mostly multi-sentence confusion statements with no concept or teacher
  vocabulary, and deterministic Hit@1 stays below ~0.4. Then make LLM reranking primary, still
  bounded to candidate windows.
- ASR errors affect more than ~20% of real queries. Then fix transcripts before spending more
  on ranking; no ranker finds "bigram" when the lecture says "Byram".
- Wrong jumps become common and learners stop trusting them. Then drop auto-seek and return
  candidates only; the interaction, not the ranker, is the problem.

## Non-goals

- No embeddings, vector database, or new model dependency in v1.
- No cross-lecture search here; the concept index already covers "which teacher explains this".
- No new page or separate search box; this lives in the existing assistant.
- No transcript cleaning or chapter backfill in this issue.
- No generated prerequisite graph presented as fact.
- No model-only answers; every result lands on a transcript cue.

## Uncertainties

- No query logs, so the eval set is invented. Paraphrase coverage is a guess.
- LLM and embedding latency/cost ranges are estimates, not measurements from this repo.
- Chapter coverage in production is unknown; the collector never writes them.
- Concept times are approximate by construction. Treat them as hints to a region, never the
  answer.
