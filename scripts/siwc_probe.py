"""Probe "Sign in with ChatGPT" plan usage.

    uv run python scripts/siwc_probe.py          # first accepting model only
    uv run python scripts/siwc_probe.py --all    # every slug, to see which can read a frame
    uv run python scripts/siwc_probe.py --fresh  # ignore the saved registration and re-register

Answers the three questions that decide whether 8kEdu can spend a learner's ChatGPT
subscription on frame analysis:

  1. does the token work at all               (a text request)
  2. which models does this plan expose       (the catalogue is per-account)
  3. will any of them accept an image         (every 8kEdu request carries a keyframe)

Question 3 is the gate, and --all answers the follow-up: which slugs may be offered as
vision-capable in the extension's model picker. A model that accepts an image but misreads
it is the worst failure mode here, so this scores the reply rather than just the HTTP status.

The flow itself lives in siwc.py, shared with the server, so the parameters proven here are
the ones that run in production.
"""
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, TypedDict, cast

sys.path.insert(0, str(Path(__file__).parent.parent))

import siwc  # noqa: E402

STATE_FILE = Path(__file__).parent / ".siwc.json"
FRAME = Path(__file__).parent.parent / "data/A5w-dEgIU1M/captures/c_1153_ba2f2bf115c5.jpg"
# Labels actually drawn on that frame. A model that is not really seeing the image cannot
# invent this set, so they separate "accepted the image" from "accepted and read it".
FRAME_LABELS = ["Price Probability", "Positive Return", "Negative Return", "option"]


class State(TypedDict, total=False):
    ext_agent_host_id: str
    client_id: str


def load_state() -> State:
    try:
        return cast(State, json.loads(STATE_FILE.read_text()))
    except OSError:
        return {}


def sign_in() -> dict[str, Any]:
    import webbrowser

    state = {} if "--fresh" in sys.argv else load_state()
    host_id = state.get("ext_agent_host_id") or siwc.new_host_id()
    issued = state.get("client_id")
    if issued is not None and issued != "":
        print(f"  reusing the registration from a previous run ({issued[:14]}…)")
        print("  if the browser shows an error instead of an OpenAI login, rerun with --fresh")
    challenge = siwc.new_challenge()

    url = siwc.authorize_url(challenge, host_id, issued)
    print("  opening your browser to authorize…")
    print(f"  if it does not open, paste this:\n\n{url}\n")
    if not webbrowser.open(url):
        print("  (could not open a browser for you — paste the URL above)")
    print("  ⏳ waiting up to 5 minutes for you to finish in the browser — do it now")

    try:
        back = siwc.capture_callback()
    except siwc.SiwcError:
        sys.exit("! nothing came back from the browser within 5 minutes.\n"
                 "  If the page showed an OpenAI error rather than a login, paste that text.\n"
                 "  If it showed a login you did not finish, just rerun.\n"
                 "  If the registration looks stale, rerun with --fresh.")
    error = back.get("error")
    if error is not None and error:
        sys.exit(f"! authorization refused: {error} {back.get('error_description','')}")
    if back.get("state") != challenge["state"]:
        sys.exit("! state mismatch — refusing the callback")

    client_id = back.get("client_id") or issued
    if not isinstance(client_id, str) or not client_id:
        sys.exit("! registration incomplete: no client_id returned")

    try:
        tokens = siwc.exchange(back["code"], challenge, client_id)
    except siwc.SiwcError as e:
        sys.exit(f"! {e}")

    # Only the registration identifiers are persisted — never the tokens themselves.
    STATE_FILE.write_text(json.dumps(
        {"ext_agent_host_id": host_id, "client_id": client_id}, indent=1))
    print(f"  granted scopes: {tokens.get('scope', '(none reported)')}")
    return tokens


def a_test_frame() -> bytes:
    """A capture a learner really dragged out of a lecture — the exact kind of input the
    extension sends, rather than a synthetic slide that might be unfairly easy."""
    if not FRAME.exists():
        sys.exit(f"! test frame missing: {FRAME}")
    return FRAME.read_bytes()


def main() -> None:
    every = "--all" in sys.argv
    if not siwc.port_is_free():
        sys.exit(f"! port {siwc.PORT} is busy — close whatever holds it and retry")

    print("\n[1/4] sign in")
    tokens = sign_in()
    token = tokens["access_token"]
    print("  got an access token")

    print("\n[2/4] models this plan exposes")
    try:
        listed = siwc.list_models(token)
    except Exception as e:  # noqa: BLE001 - probe reports rather than raises
        sys.exit(f"! model list failed: {siwc.detail(e)}")
    for m in listed:
        print(f"  {m.get('slug') or m.get('id'):<34} {m.get('display_name', '')}")
    if not listed:
        sys.exit("! no models listed for this account")
    slugs = [slug for m in listed
             if isinstance(slug := (m.get("slug") or m.get("id")), str)]
    if not slugs:
        sys.exit("! no usable model ids in this account's model list")

    print("\n[3/4] text inference")
    try:
        print(f"  reply: {siwc.stream_text(token, slugs[0], 'Say exactly: hello')[:80]!r}")
    except Exception as e:  # noqa: BLE001 - step 4 is the gate, so never exit before it
        print(f"  {slugs[0]} failed on text — {siwc.detail(e)[:220]}")

    print("\n[4/4] IMAGE inference — the gate")
    content = siwc.image_content(
        "This is a frame from a lecture. List every text label drawn on it, "
        "then say in one sentence what it plots.", a_test_frame())

    readers: list[str] = []
    for slug in slugs:
        try:
            reply = siwc.stream_text(token, slug, content, timeout=180)
        except Exception as e:  # noqa: BLE001
            print(f"  {slug:<34} rejected it — {siwc.detail(e)[:220]}")
            continue
        read = [label for label in FRAME_LABELS if label.lower() in reply.lower()]
        print(f"  {slug:<34} ACCEPTED · read {len(read)}/{len(FRAME_LABELS)} labels")
        if len(read) >= 3:
            readers.append(slug)
        if not every:
            print(f"\n  reply: {reply.strip()[:400]}")
            break

    if not readers:
        print("\n  → No model read the frame. BYOS would be text-only here.")
        return
    print(f"\n  → BYOS is viable. Vision-capable: {', '.join(readers)}")
    if not every:
        print(f"  → run with --all to see which of the other slugs can read a frame too")
        return
    print(f"  → set siwc.VISION_DEFAULT to one of these (currently {siwc.VISION_DEFAULT})")
    spec_check(token, readers)


def spec_check(token: str, slugs: list[str]) -> None:
    """Steps 1-4 prove the plumbing, but none of them send what the product sends: the real
    system prompt, a 768px downscale, and a demand for spec JSON. This runs the actual
    backend, so it also answers whether json_schema is accepted on this route."""
    from analyze import ResponsesBackend, extract_json, valid

    max_px = int(os.environ.get("KEDU_MAX_PX", "768"))
    print(f"\n[5/5] the real request — {max_px}px, system prompt, spec JSON")
    tiers = {1: "json_schema", 2: "json_object", 3: "plain"}
    for slug in slugs:
        backend = ResponsesBackend(lambda: token, slug)
        t0 = time.perf_counter()
        try:
            raw = backend.ask(FRAME, "the payoff of a call option", max_px=max_px)
        except Exception as e:  # noqa: BLE001
            print(f"  {slug:<34} failed — {siwc.detail(e)[:160]}")
            continue
        spec = extract_json(raw)
        print(f"  {slug:<34} {time.perf_counter() - t0:5.1f}s · "
              f"{tiers.get(backend.call_count, '?'):<12} · "
              f"valid spec: {valid(spec)} · widget: {(spec or {}).get('widget', '—')}")


if __name__ == "__main__":
    main()
