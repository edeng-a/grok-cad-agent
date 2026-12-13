"""app.py — Streamlit front end for the CAD agent (Claude or Grok).

    streamlit run app.py            # http://localhost:8501

Works in three ways:
  * BYOK        — paste an Anthropic or xAI key in the sidebar (kept in the session, never
                  written to disk)
  * server key  — ANTHROPIC_API_KEY / XAI_API_KEY in .env, the environment or
                  .streamlit/secrets.toml (Claude also picks up an `ant auth login` profile);
                  used on the server only and never sent to the browser
  * DEMO        — no key at all: replays a shipped example through the real executor,
                  so a reviewer can see the whole pipeline without spending a cent

CAD_PUBLIC=1 turns on public mode for a server strangers can reach (see public_mode.py):
BYOK only, a network-less sandbox for every script, an optional access code and rate limits.
"""

from __future__ import annotations

import difflib
import io
import os
import time
import uuid
from pathlib import Path

import streamlit as st

import cad_exec
import public_mode as pm

from agent import (  # importing agent also loads .env
    CLAUDE_MODELS,
    DEFAULT_EFFORT,
    DEFAULT_MAX_REPAIRS,
    DEMO_PRESETS,
    PROVIDER_KEY_ENV,
    PROVIDER_LABELS,
    AgentConfig,
    api_error_text,
    default_model,
    list_models,
    resolve_provider,
    run_agent,
    run_demo,
)

OUTPUT_ROOT = Path("outputs")
MAX_REPAIRS_UI = 5

st.set_page_config(
    page_title="CAD Agent",
    page_icon="🔧",
    layout="wide",
    initial_sidebar_state="expanded",
)


def server_key(name: str) -> str:
    """An API key from .env / environment / Streamlit secrets. Server-side only."""
    key = os.getenv(name, "").strip()
    if key:
        return key
    if any(p.exists() for p in (Path(".streamlit/secrets.toml"),
                                Path.home() / ".streamlit" / "secrets.toml")):
        try:
            return str(st.secrets.get(name, "")).strip()
        except Exception:  # noqa: BLE001 - malformed secrets file
            return ""
    return ""


PUBLIC = pm.enabled()
if PUBLIC:
    os.environ.setdefault("CAD_SANDBOX", "unshare")
    held = pm.server_credentials(PROVIDER_KEY_ENV.values())
    if held:
        st.error("Public mode will not start while this server holds credentials that a "
                 "model-written script could read: " + ", ".join(held) + ". Remove them; "
                 "visitors bring their own key.")
        st.stop()
    usable, why = cad_exec.sandbox_status()
    if not cad_exec.sandbox_mode() or not usable:
        st.error(f"Public mode needs a sandbox for model-written code (CAD_SANDBOX=unshare): {why}.")
        st.stop()


@st.cache_resource
def _limiter() -> pm.RateLimiter:
    return pm.RateLimiter()


@st.cache_resource
def _check_limiter() -> pm.RateLimiter:
    # 'Check connection' must not turn this server into a free tester for stolen keys
    return pm.RateLimiter(max_concurrent=4, per_session=10, per_server=120)


SERVER_KEYS = {provider: "" if PUBLIC else server_key(env)
               for provider, env in PROVIDER_KEY_ENV.items()}
# `ant auth login` stores a profile the anthropic SDK finds without any key in the environment.
CLAUDE_LOGIN = not PUBLIC and ((Path.home() / ".config" / "anthropic").is_dir() or bool(
    os.getenv("ANTHROPIC_AUTH_TOKEN", "").strip()))
if os.getenv("CAD_PROVIDER", "").strip():
    START_PROVIDER = resolve_provider()
else:  # Claude unless only an xAI key is configured
    START_PROVIDER = "xai" if SERVER_KEYS["xai"] and not (
        SERVER_KEYS["anthropic"] or CLAUDE_LOGIN) else "anthropic"

# --------------------------------------------------------------------------------------
# sidebar — connection + run settings
# --------------------------------------------------------------------------------------
with st.sidebar:
    st.title("🔧 CAD Agent")
    st.caption("Text or hand sketch → CadQuery → STL / STEP, with a self-correction loop. "
               "Runs on Claude or Grok.")

    demo_mode = st.toggle(
        "Demo mode (no API key)",
        value=not (any(SERVER_KEYS.values()) or CLAUDE_LOGIN),
        help="Replays the shipped example scripts through the real executor. No tokens spent.",
    )

    typed_key = ""
    access_code = ""
    if PUBLIC and pm.needs_access_code():
        access_code = st.text_input("Access code", type="password",
                                    help="Ask the person who runs this server.")
    provider = START_PROVIDER
    model = default_model(provider)
    max_repairs = min(DEFAULT_MAX_REPAIRS, MAX_REPAIRS_UI)
    reasoning_effort = None
    if not demo_mode:
        provider = st.radio(
            "Model provider", ["anthropic", "xai"], horizontal=True,
            index=["anthropic", "xai"].index(START_PROVIDER),
            format_func=lambda p: f"{PROVIDER_LABELS[p]} ({'Anthropic' if p == 'anthropic' else 'xAI'})",
        )
        label = PROVIDER_LABELS[provider]
        server = SERVER_KEYS[provider]
        if provider == "anthropic":
            placeholder = ("using the server key from .env" if server else
                           "using your `ant auth login` sign-in" if CLAUDE_LOGIN else "sk-ant-…")
            key_help = ("Claude Console → API keys, or leave empty after `ant auth login`. "
                        "Kept in this browser session only, never on disk.")
        else:
            placeholder = "using the server key from .env" if server else "xai-…"
            key_help = "console.x.ai → API keys. Kept in this browser session only, never on disk."
        typed_key = st.text_input(
            f"{'Anthropic' if provider == 'anthropic' else 'xAI'} API key",
            value="",  # never prefill: a password field still ships its value to the browser
            type="password", placeholder=placeholder, help=key_help, key=f"key_{provider}",
        ).strip()
        known = st.session_state.get(f"models_{provider}") or []
        family = "claude" if provider == "anthropic" else "grok"
        options = [default_model(provider)] + (list(CLAUDE_MODELS) if provider == "anthropic"
                                               else [])
        model = st.selectbox(
            "Model",
            list(dict.fromkeys(options + [m for m in known if m.startswith(family)])),
            accept_new_options=True, key=f"model_{provider}",
            help="Type any model id. 'Check connection' lists the ids your key can use.",
        )
        if st.button("Check connection", width="stretch"):
            if PUBLIC:
                allowed, why = ((False, "Enter the access code first.")
                                if not pm.access_ok(access_code)
                                else _check_limiter().acquire(
                                    st.session_state.setdefault("sid", uuid.uuid4().hex)))
                if not allowed:
                    st.error(why)
                    st.stop()
                _check_limiter().release()
            try:
                st.session_state[f"models_{provider}"] = list_models(
                    typed_key or server or None, provider=provider)
                st.session_state.pop("models_error", None)
            except Exception as exc:  # noqa: BLE001 - 401, network, ...
                st.session_state["models_error"] = api_error_text(exc)
            st.rerun()
        if st.session_state.get("models_error"):
            st.error(st.session_state["models_error"])
        elif known:
            if model in known:
                st.success(f"Connected · `{model}` is available ({len(known)} models).")
            else:
                st.warning(f"Connected, but `{model}` is not in this key's model list.")
        max_repairs = st.slider(
            "Self-correction rounds", 0, pm.MAX_REPAIRS_PUBLIC if PUBLIC else MAX_REPAIRS_UI,
            min(max_repairs, pm.MAX_REPAIRS_PUBLIC) if PUBLIC else max_repairs,
            help="How many times the agent may repair a failing script before giving up.",
        )
        if provider == "anthropic":
            efforts = ["low", "medium", "high", "xhigh", "max"]
            reasoning_effort = st.selectbox(
                "Effort", efforts, index=efforts.index(DEFAULT_EFFORT["anthropic"]),
                help="How hard Claude thinks before each script. Higher: slower and more "
                     "tokens, fewer repair rounds on hard parts.")
        else:
            effort = st.selectbox("Reasoning effort", ["model default", "low", "medium", "high",
                                                       "xhigh"])
            reasoning_effort = None if effort == "model default" else effort

    st.divider()
    st.subheader("Examples")
    st.caption("One click loads a prompt and runs it. In demo mode it replays the matching "
               "script in `examples/`.")
    for key, meta in DEMO_PRESETS.items():
        if st.button(meta["label"], width="stretch", key=f"ex_{key}"):
            st.session_state["prompt"] = meta["prompt"]
            st.session_state["demo_preset"] = key
            st.session_state["autorun"] = True

    st.divider()
    st.caption(
        "Model-written code is checked (AST allow-list), then runs in a subprocess with "
        "restricted builtins, no API keys in its environment and a timeout. Not a sandbox: "
        "for a public deployment use a container, see README · Limitations."
    )

# --------------------------------------------------------------------------------------
# main — input
# --------------------------------------------------------------------------------------
st.markdown("### Describe the part, or snap your sketch")
_who = "The demo plan" if demo_mode else PROVIDER_LABELS[provider]
st.caption(f"{_who} writes a CadQuery script → it runs locally → a failing build sends the real "
           "error back → STL, STEP and the script, with a geometry check.")
left, right = st.columns([3, 2], gap="large")

with left:
    prompt = st.text_area(
        "Part description",
        key="prompt",
        height=150,
        placeholder="L-bracket, base 80 x 50 x 6 mm, upright leg 54 mm, 4x M4 clearance "
                    "holes in the base and 2x in the leg, 1 mm chamfer on the leg top.",
    )
    run_col, opt_col = st.columns([1, 2])
    run_now = run_col.button("Generate part", type="primary", width="stretch")
    show_edges = opt_col.checkbox("Show feature edges", value=True)
    if demo_mode:
        preset = st.session_state.get("demo_preset", "l_bracket")
        st.info(f"Demo mode replays `examples/{preset}.py` through the real CadQuery runner; "
                "the text box is not sent anywhere. Pick an example in the sidebar, or switch "
                "demo mode off to use Claude or Grok.")

with right:
    sketch = st.file_uploader(
        "Hand sketch (optional)", type=["png", "jpg", "jpeg", "webp"],
        help="Sent to the model as an image. Dimensions in the text win over the drawing.",
    )
    if sketch is not None:
        st.image(sketch, caption="sketch input", width="stretch")

if st.session_state.get("autorun"):
    run_now = True
    st.session_state["autorun"] = False


# --------------------------------------------------------------------------------------
# run
# --------------------------------------------------------------------------------------
def log_line(event: dict) -> str:
    kind = event["type"]
    if kind == "assistant_text":
        return f"**{'Demo' if event.get('demo') else event.get('provider') or 'Model'}** · {event['text']}"
    if kind == "reasoning":
        text = " ".join(event["text"].split())
        return f"💭 _{text[:320]}{'…' if len(text) > 320 else ''}_"
    if kind == "notice":
        return f"ℹ️ {event['text']}"
    if kind == "repair":
        return (f"🔁 **repair {event['attempt']}** · "
                f"{event.get('rationale') or 're-running with the traceback'}")
    if kind == "tool_call":
        return (f"⚙️ **execute_cadquery** (attempt {event['attempt']}, "
                f"{len(event['code'].splitlines())} lines)")
    if kind == "tool_result":
        res = event["result"]
        g = res.get("geometry") or {}
        bb = g.get("bounding_box_mm") or {}
        if res["ok"]:
            return (f"✅ built in {res['duration_s']}s · bbox {bb.get('x')} × {bb.get('y')} × "
                    f"{bb.get('z')} mm · V {g.get('volume_mm3') or 0:,} mm³ · "
                    f"{g.get('solid_count')} solid · valid {g.get('is_valid')}")
        line = res.get("failing_line") or {}
        where = f" · line {line.get('line')}" if line.get("line") else ""
        return f"❌ **{res.get('error_type')}**{where} · {res.get('error')}"
    if kind == "usage":
        u = event["usage"]
        return (f"💸 {event['api_calls']} API calls · {u['prompt_tokens']:,} in "
                f"({u['cached_tokens']:,} cached) · {u['output_tokens']:,} out "
                f"({u['reasoning_tokens']:,} reasoning) · ~${event['cost_usd']}")
    return ""


def _run_dir() -> Path:
    return OUTPUT_ROOT / f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"


slot = False
if run_now and PUBLIC:
    if not pm.access_ok(access_code):
        st.error("Enter the access code in the sidebar first.")
        st.stop()
    if len(prompt) > pm.MAX_PROMPT_CHARS:
        st.error(f"Keep the description under {pm.MAX_PROMPT_CHARS} characters.")
        st.stop()
    pm.clean_outputs(OUTPUT_ROOT)
    sid = st.session_state.setdefault("sid", uuid.uuid4().hex)
    slot, why = _limiter().acquire(sid)
    if not slot:
        st.warning(why)
        st.stop()

if run_now:
    api_key = typed_key or SERVER_KEYS[provider] or None
    if demo_mode:
        stream = run_demo(st.session_state.get("demo_preset", "l_bracket"), out_dir=_run_dir())
    elif not api_key and not (provider == "anthropic" and CLAUDE_LOGIN):
        who = "an Anthropic API key (or run `ant auth login`)" if provider == "anthropic" \
            else "an xAI API key"
        if slot:
            _limiter().release()
        st.error(f"Add {who} in the sidebar, or switch on **Demo mode** to try the "
                 "pipeline without one.")
        st.stop()
    elif not prompt.strip() and sketch is None:
        if slot:
            _limiter().release()
        st.warning("Describe the part or upload a sketch first.")
        st.stop()
    else:
        cfg = AgentConfig(
            api_key=api_key,
            provider=provider,
            model=model or default_model(provider),
            max_repairs=max_repairs,
            reasoning_effort=reasoning_effort,
            out_dir=_run_dir(),
        )
        stream = run_agent(prompt, sketch.getvalue() if sketch is not None else None,
                           config=cfg)

    status = st.status("Working…", expanded=True)
    log_box = status.empty()
    lines: list[str] = []
    final: dict | None = None
    try:
        for event in stream:
            line = log_line(event)
            if line:
                lines.append(line)
                log_box.markdown("\n\n".join(lines[-14:]))
            if event["type"] == "final":
                final = event
    except Exception as exc:  # noqa: BLE001
        status.update(label="Crashed", state="error")
        if PUBLIC:  # no server paths or library internals for strangers
            st.error(f"The run failed: {exc}" if isinstance(exc, ValueError)
                     else f"The run failed ({type(exc).__name__}).")
        else:
            st.exception(exc)
        st.stop()
    finally:
        if slot:
            _limiter().release()

    if final is None:
        status.update(label="No result", state="error")
        st.stop()
    if final["ok"]:
        status.update(label=f"Built in {final['elapsed_s']}s · {final['attempts']} attempt(s)",
                      state="complete", expanded=False)
    elif final.get("partial"):
        status.update(label="Built, but the geometry check failed", state="error")
    else:
        status.update(label="Could not build the part", state="error")
    st.session_state["last"] = final
    st.session_state["last_log"] = lines


# --------------------------------------------------------------------------------------
# result
# --------------------------------------------------------------------------------------
@st.cache_data(show_spinner=False, max_entries=8)
def mesh_arrays(stl_bytes: bytes):
    import numpy as np
    import trimesh

    mesh = trimesh.load(io.BytesIO(stl_bytes), file_type="stl", force="mesh")
    # feature edges: neighbouring triangles that meet at more than 25 degrees
    sharp = mesh.face_adjacency_edges[mesh.face_adjacency_angles > np.radians(25)]
    return np.asarray(mesh.vertices), np.asarray(mesh.faces), np.asarray(sharp)


def mesh_figure(stl_bytes: bytes, edges: bool = True):
    import numpy as np
    import plotly.graph_objects as go

    v, f, sharp = mesh_arrays(stl_bytes)
    traces = [
        go.Mesh3d(
            x=v[:, 0], y=v[:, 1], z=v[:, 2], i=f[:, 0], j=f[:, 1], k=f[:, 2],
            color="#7d8ea8",
            flatshading=True,
            # epsilon 0: without it Plotly drops the normals of long fan triangles and draws
            # dark "starbursts" around holes on flat faces
            lighting=dict(ambient=0.45, diffuse=0.75, specular=0.22, roughness=0.5, fresnel=0.12,
                          facenormalsepsilon=0, vertexnormalsepsilon=0),
            lightposition=dict(x=1500, y=-1200, z=2500),
            hoverinfo="skip",
            name="part",
        )
    ]
    if edges and len(sharp):
        seg = v[sharp]  # (n, 2, 3); NaN rows break the polyline between segments
        gap = np.full((len(seg), 1), np.nan)
        xs, ys, zs = (np.hstack([seg[:, :, axis], gap]).ravel() for axis in range(3))
        traces.append(go.Scatter3d(x=xs, y=ys, z=zs, mode="lines", hoverinfo="skip",
                                   line=dict(color="#1b1f27", width=2), name="edges"))

    span = v.max(axis=0) - v.min(axis=0)
    k = 1.0 + 0.35 * (1.0 - span[2] / max(float(span.max()), 1e-9))  # flat parts: step back
    fig = go.Figure(data=traces)
    fig.update_layout(
        margin=dict(l=0, r=0, t=0, b=0),
        height=520,
        showlegend=False,
        paper_bgcolor="white",
        scene=dict(
            aspectmode="data",
            xaxis=dict(visible=False),
            yaxis=dict(visible=False),
            zaxis=dict(visible=False),
            camera=dict(eye=dict(x=1.5 * k, y=-1.6 * k, z=1.1 * k)),
            bgcolor="white",
        ),
    )
    return fig


def render_timeline(final: dict) -> None:
    history = final.get("history") or []
    if not history:
        return
    with st.expander(f"Self-correction timeline · {len(history)} attempt(s)",
                     expanded=len(history) > 1):
        previous = None
        for h in history:
            icon = "✅" if h.get("ok") else ("⚠️" if h.get("built") else "❌")
            head = f"{icon} **Attempt {h['attempt']}**"
            if not h.get("ok"):
                head += f" · `{h.get('error_type')}` · {h.get('error')}"
            st.markdown(head)
            if h.get("rationale"):
                who = "Demo plan" if final.get("demo") else PROVIDER_LABELS.get(
                    final.get("provider"), "Model")
                st.caption(f"{who}: {h['rationale']}")
            if h.get("reasoning"):
                text = " ".join(h["reasoning"].split())
                st.caption(f"💭 {text[:500]}{'…' if len(text) > 500 else ''}")
            line = h.get("failing_line") or {}
            if line.get("line"):
                st.caption(f"failing line {line['line']}: `{line.get('code')}`")
            if h.get("hint"):
                st.caption(f"hint sent back: {h['hint']}")
            if previous and previous.get("code") and h.get("code"):
                diff = "\n".join(difflib.unified_diff(
                    previous["code"].splitlines(), h["code"].splitlines(),
                    f"attempt {previous['attempt']}", f"attempt {h['attempt']}",
                    lineterm="", n=1))
                if diff:
                    st.code(diff, language="diff")
            previous = h


final = st.session_state.get("last")
if final:
    st.divider()
    files = final.get("files") or {}
    stl_path = Path(files["stl"]) if files.get("stl") else None
    if stl_path is not None and stl_path.exists():
        if not final["ok"]:
            st.warning(f"Built, but the geometry check failed: {final.get('error')}. "
                       "Shown for inspection; do not use it as is.")
        g = final.get("geometry") or {}
        bb = g.get("bounding_box_mm") or {}
        mesh = g.get("mesh") or {}
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Attempts", f"{final['attempts']}/{final.get('max_attempts', 1)}")
        m2.metric("Wall time", f"{final['elapsed_s']} s")
        m3.metric("API cost", "demo · $0" if final.get("demo") else f"~${final.get('cost_usd', 0)}")
        m4.metric("Volume", f"{g.get('volume_mm3') or 0:,.0f} mm³")

        stl_bytes = stl_path.read_bytes()
        view_col, info_col = st.columns([3, 2], gap="large")
        with view_col:
            st.plotly_chart(mesh_figure(stl_bytes, show_edges),
                            config={"displaylogo": False, "scrollZoom": True})
        with info_col:
            st.markdown("**Geometry check**")
            st.dataframe(
                {
                    "quantity": ["bounding box X / Y / Z", "volume", "surface area",
                                 "solids", "BRep valid", "mesh watertight", "mesh Δ volume"],
                    "value": [
                        " × ".join(f"{bb.get(a) or 0:.1f}" for a in "xyz") + " mm",
                        f"{g.get('volume_mm3') or 0:,} mm³",
                        f"{g.get('surface_area_mm2') or 0:,} mm²",
                        str(g.get("solid_count")),
                        str(g.get("is_valid")),
                        str(mesh.get("watertight")),
                        f"{mesh.get('volume_delta_pct')} %",
                    ],
                },
                hide_index=True,
                width="stretch",
            )
            for note in final.get("warnings") or []:
                st.caption(f"note: {note}")
            st.download_button("⬇ STL", stl_bytes, file_name=stl_path.name, mime="model/stl",
                               width="stretch", on_click="ignore")
            step_path = Path(files["step"]) if files.get("step") else None
            if step_path is not None and step_path.exists():
                st.download_button("⬇ STEP", step_path.read_bytes(), file_name=step_path.name,
                                   mime="model/step", width="stretch", on_click="ignore")
            st.download_button("⬇ CadQuery .py", (final.get("code") or "").encode("utf-8"),
                               file_name=f"{stl_path.stem}.py", mime="text/x-python",
                               width="stretch", on_click="ignore")
            if final.get("model"):
                effort = f" · effort `{final['reasoning_effort']}`" if final.get(
                    "reasoning_effort") else ""
                st.caption(f"{PROVIDER_LABELS.get(final.get('provider'), '')} `{final['model']}`"
                           f"{effort} · {final.get('api_calls', 0)} API call(s)")

        if final.get("text"):
            st.info(final["text"])
        with st.expander("CadQuery source", expanded=False):
            st.code(final.get("code") or "", language="python")
    else:
        st.error(final.get("error") or final.get("text") or "No model was built.")
        if final.get("result"):
            with st.expander("Last execution report"):
                st.code(final["result"].get("traceback") or "", language="text")
        if final.get("code"):
            with st.expander("Last script"):
                st.code(final["code"], language="python")

    render_timeline(final)
    if st.session_state.get("last_log"):
        with st.expander("Run log", expanded=False):
            st.markdown("\n\n".join(st.session_state["last_log"]))
else:
    st.info("Press **Generate part**, or pick an example in the sidebar. Demo mode needs no "
            "API key and shows the three reference parts in `examples/`.")
