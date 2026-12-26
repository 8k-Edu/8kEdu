# Recursive intelligence — design

The widget pipeline already turns each frame into a concept — `{widget, title, explanation, params}` at a video and timestamp. Recursive intelligence keeps that work: it builds a cross-teacher concept graph as a byproduct, then reuses it so later lectures cost less.

## The core idea

- The concept behind a frame becomes a graph node.
- The same concept taught by different teachers collapses onto one node; each frame is a cross-teacher *exemplar*.
- Processing a new lecture retrieves known nodes instead of regenerating them, so the agent gets faster and better sequenced the more it runs.

The graph is at once the knowledge graph, the compressed episodic memory (past frames distilled into nodes), and the substrate for retrieval (serve a known concept's exemplar instead of re-inferring it).

## Data model (`supabase/migrations/`)

| Table | Holds |
|---|---|
| `kg_concept` | canonical nodes per topic, with an exemplar count and a default-exemplar pointer |
| `kg_frame_link` | every frame that teaches a concept — video, timestamp, channel, widget, quality |
| `kg_edge` | `prereq` and `related` relationships between concepts |
| `kg_widget_prior` | which widget kind has validated for which concept |
| `topic_runs` | one row per processing run, the metric log |

It reuses the existing `concepts` (frame → widget spec) and `runs` tables rather than rewriting them.

## How processing uses it

`kg_build(topic)` in `agent/kg.py` canonicalizes concepts with deterministic aliases plus fuzzy matching, links frames to nodes, and derives edges from concepts that co-occur within a video. It is idempotent, so the curator can re-run it as lectures are added.

For a new lecture under a topic:

- **Frame ranking** scores transcript windows against known concepts, keeps separated high-confidence matches, and reserves 12.5% of the frame set for exploration. Cold is a full sweep; warm is retrieval plus exploration.
- **Concept retrieval** reuses the best validated exemplar for a known moment at its new timestamp; exploration frames take the full vision path and feed valid output back into the graph.
- **Widget prior** records tried and valid widget kinds.
- **Logging** writes frames analyzed, model calls, widgets new and reused, novel and known concepts, build time, and yield to `topic_runs`.

## Measuring it

A run's delta comes from real overlap, so model calls, elapsed time, yield, and cross-teacher coverage are logged per run and a run with no overlap is reported as no improvement. `agent/paired.py` executes the same target cold and warm inside a fresh topic so the two conditions are auditable side by side. The viewer at `?view=graph` renders the persisted graph and the run rows.

## Endpoints (`agent/api.py`)

- `GET /agent/graph?topic=` → `{nodes, edges, exemplars}`
- `POST /agent/kg/build` → build a topic from supplied video IDs
- `GET /agent/recursion?topic=` → `topic_runs` rows
- `POST /agent/recursion/replay` → record one cold/warm replay, optionally admit the target
- `python -m agent.paired` → execute a fresh isolated cold/warm pair
