"""app.py — Streamlit front end for the Grok CAD agent.

    streamlit run app.py            # http://localhost:8501

Works in three ways:
  * BYOK        — paste an xAI key in the sidebar (kept in the session, never written to disk)
  * env         — XAI_API_KEY in .env
  * DEMO        — no key at all: replays a shipped example through the real executor,
                  so a reviewer can see the whole pipeline without spending a cent
"""

from __future__ import annotations

import io
import os
import time
from pathlib import Path

import streamlit as st

from agent import (
    DEFAULT_MAX_REPAIRS,
    DEFAULT_MODEL,
    DEMO_PRESETS,
    AgentConfig,
    run_agent,
    run_demo,
)

OUTPUT_ROOT = Path("outputs")

st.set_page_config(
    page_title="Grok CAD Agent",
    page_icon="🔧",
    layout="wide",
    initial_sidebar_state="expanded",
)

# --------------------------------------------------------------------------------------
# sidebar — connection + run settings
# --------------------------------------------------------------------------------------
with st.sidebar:
    st.title("🔧 Grok CAD Agent")
    st.caption("Text or hand sketch → CadQuery → STL / STEP, with a self-correction loop.")

    demo_mode = st.toggle(
        "Demo mode (no API key)",
        value=not bool(os.getenv("XAI_API_KEY")),
        help="Runs the shipped example scripts through the real executor. No tokens spent.",
    )

    api_key = ""
    model = DEFAULT_MODEL
    max_repairs = DEFAULT_MAX_REPAIRS
    if not demo_mode:
        api_key = st.text_input(
            "xAI API key",
            value=os.getenv("XAI_API_KEY", ""),
            type="password",
            help="console.x.ai → API keys. Stored in this session only, never on disk.",
        )
        model = st.selectbox(
            "Model", [DEFAULT_MODEL, "grok-4", "grok-4-fast-non-reasoning"],
            help="grok-4.7 is the default: tool calling, 500k context, $2/$6 per Mtok.",
        )
        max_repairs = st.slider(
            "Self-correction rounds", 0, 3, DEFAULT_MAX_REPAIRS,
            help="How many times the agent may repair a failing script before giving up.",
        )

    st.divider()
    st.subheader("Examples")
    st.caption("Load a prompt a reviewer can run in one click.")
    for key, meta in DEMO_PRESETS.items():
        if st.button(meta["label"], width="stretch", key=f"ex_{key}"):
            st.session_state["prompt"] = meta["prompt"]
            st.session_state["demo_preset"] = key
            st.session_state["autorun"] = True

    st.divider()
    st.caption(
        "Model-written code runs in a subprocess with imports limited to cadquery/math/numpy. "
        "For a public deployment, put it in a container — see README · Limitations."
    )

# --------------------------------------------------------------------------------------
# main — input
# --------------------------------------------------------------------------------------
st.markdown("### Describe the part, or snap your sketch")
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
    show_edges = opt_col.checkbox("Show edges over the shading", value=False)

with right:
    sketch = st.file_uploader(
        "Hand sketch (optional)", type=["png", "jpg", "jpeg", "webp"],
        help="A photo of a dimensioned sketch is sent to the model as an image.",
    )
    if sketch is not None:
        st.image(sketch, caption="sketch input", width="stretch")

if st.session_state.get("autorun") and not run_now:
    run_now = True
    st.session_state["autorun"] = False

# --------------------------------------------------------------------------------------
# run
# --------------------------------------------------------------------------------------
def log_line(event: dict) -> str:
    kind = event["type"]
    if kind == "assistant_text":
        return f"**Grok** · {event['text']}"
    if kind == "repair":
        return f"🔁 **repair {event['attempt']}** · {event.get('rationale') or 're-running with the traceback'}"
    if kind == "tool_call":
        return f"⚙️ **execute_cadquery** (attempt {event['attempt']}, " \
               f"{len(event['code'].splitlines())} lines)"
    if kind == "tool_result":
        res = event["result"]
        if res["ok"]:
            g = res.get("geometry") or {}
            bb = (g.get("bounding_box_mm") or {})
            mesh = g.get("mesh") or {}
            return (f"✅ built in {res['duration_s']}s · bbox "
                    f"{bb.get('x')} × {bb.get('y')} × {bb.get('z')} mm · "
                    f"V {g.get('volume_mm3'):,} mm³ · watertight {mesh.get('watertight')}")
        return f"❌ **{res.get('error_type')}** · {res.get('error')}"
    if kind == "usage":
        return f"💸 {event['api_calls']} API calls · {event['usage']['total_tokens']} tokens " \
               f"· ~${event['cost_usd']}"
    return ""


def run_stream(prompt_text: str, image_path: str | None):
    if demo_mode:
        preset = st.session_state.get("demo_preset", "l_bracket")
        yield from run_demo(preset, out_dir=OUTPUT_ROOT / "demo")
        return
    cfg = AgentConfig(
        api_key=api_key or None,
        model=model,
        max_repairs=max_repairs,
        out_dir=OUTPUT_ROOT / time.strftime("%Y%m%d-%H%M%S"),
    )
    yield from run_agent(prompt_text, image_path, config=cfg)


if run_now:
    if not demo_mode and not (api_key or os.getenv("XAI_API_KEY")):
        st.error("Add an xAI API key in the sidebar, or switch on **Demo mode** to try the "
                 "pipeline without one.")
        st.stop()

    image_path = None
    if sketch is not None:
        tmp_dir = OUTPUT_ROOT / "_input"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        image_path = tmp_dir / f"sketch{Path(sketch.name).suffix.lower()}"
        image_path.write_bytes(sketch.getbuffer())

    status = st.status("Working…", expanded=True)
    log_box = status.empty()
    lines: list[str] = []
    final: dict | None = None

    try:
        for event in run_stream(prompt, str(image_path) if image_path else None):
            line = log_line(event)
            if line:
                lines.append(line)
                log_box.markdown("\n\n".join(lines[-14:]))
            if event["type"] == "final":
                final = event
    except Exception as exc:  # noqa: BLE001
        status.update(label="Crashed", state="error")
        st.exception(exc)
        st.stop()

    if final is None:
        status.update(label="No result", state="error")
        st.stop()

    if final["ok"]:
        status.update(label=f"Built in {final['elapsed_s']}s · {final['attempts']} attempt(s)",
                      state="complete")
    else:
        status.update(label="Could not build the part", state="error")
    st.session_state["last"] = final

# --------------------------------------------------------------------------------------
# result
# --------------------------------------------------------------------------------------
@st.cache_data(show_spinner=False)
def mesh_arrays(stl_bytes: bytes):
    import trimesh

    mesh = trimesh.load(io.BytesIO(stl_bytes), file_type="stl", force="mesh")
    return mesh.vertices.tolist(), mesh.faces.tolist()


def mesh_figure(stl_bytes: bytes, edges: bool = False):
    import plotly.graph_objects as go

    v, f = mesh_arrays(stl_bytes)
    xs, ys, zs = zip(*v)
    i, j, k = zip(*f)

    traces = [
        go.Mesh3d(
            x=xs, y=ys, z=zs, i=i, j=j, k=k,
            color="#7d8ea8",
            flatshading=True,
            lighting=dict(ambient=0.45, diffuse=0.75, specular=0.22,
                          roughness=0.5, fresnel=0.12),
            lightposition=dict(x=1500, y=-1200, z=2500),
            name="part",
        )
    ]
    if edges:
        traces.append(
            go.Mesh3d(x=xs, y=ys, z=zs, i=i, j=j, k=k, color="#10151c",
                      flatshading=True, opacity=0.12, name="edges")
        )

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
            camera=dict(eye=dict(x=1.5, y=-1.6, z=1.1)),
            bgcolor="white",
        ),
    )
    return fig


final = st.session_state.get("last")
if final:
    st.divider()
    if final["ok"] and final.get("files", {}).get("stl"):
        stl_path = Path(final["files"]["stl"])
        step_path = Path(final["files"]["step"]) if final["files"].get("step") else None
        stl_bytes = stl_path.read_bytes()

        view_col, info_col = st.columns([3, 2], gap="large")
        with view_col:
            st.plotly_chart(mesh_figure(stl_bytes, show_edges),
                            width="stretch",
                            config={"displaylogo": False, "scrollZoom": True})
        with info_col:
            g = final.get("geometry") or {}
            bb = g.get("bounding_box_mm") or {}
            mesh = g.get("mesh") or {}
            st.markdown("**Geometry check**")
            st.dataframe(
                {
                    "quantity": ["bounding box X / Y / Z", "volume", "surface area",
                                 "solids", "BRep valid", "mesh watertight",
                                 "mesh Δ volume"],
                    "value": [
                        f"{bb.get('x')} × {bb.get('y')} × {bb.get('z')} mm",
                        f"{g.get('volume_mm3'):,} mm³",
                        f"{g.get('surface_area_mm2'):,} mm²",
                        str(g.get("solid_count")),
                        str(g.get("is_valid")),
                        str(mesh.get("watertight")),
                        f"{mesh.get('volume_delta_pct')} %",
                    ],
                },
                hide_index=True,
                width="stretch",
            )

            st.download_button("⬇ STL", stl_bytes, file_name=stl_path.name,
                               mime="model/stl", width="stretch")
            if step_path and step_path.exists():
                st.download_button("⬇ STEP", step_path.read_bytes(), file_name=step_path.name,
                                   mime="application/step", width="stretch")
            st.download_button("⬇ CadQuery .py", (final.get("code") or "").encode("utf-8"),
                               file_name="part.py", mime="text/x-python",
                               width="stretch")

            meta_bits = [f"{final['attempts']} attempt(s)",
                         f"{final['elapsed_s']}s"]
            if not final.get("demo"):
                meta_bits += [f"{final['api_calls']} API call(s)",
                              f"~${final['cost_usd']}"]
            else:
                meta_bits.append("demo · no API call")
            st.caption(" · ".join(meta_bits))

        with st.expander("CadQuery source", expanded=False):
            st.code(final.get("code") or "", language="python")

        if final.get("text"):
            st.info(final["text"])
    else:
        st.error(final.get("error") or final.get("text") or "No model was built.")
        if final.get("result"):
            with st.expander("Last execution report"):
                st.code(final["result"].get("traceback") or "", language="text")
        if final.get("code"):
            with st.expander("Last script"):
                st.code(final["code"], language="python")
else:
    st.info("Press **Generate part**, or pick an example in the sidebar. Demo mode needs no "
            "API key and shows the three reference parts in `examples/`.")
