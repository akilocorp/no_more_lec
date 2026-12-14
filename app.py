import subprocess
import sys
from queue import Empty

import streamlit as st
from recordings import Batch, recording_links

st.set_page_config(page_title="RVC Transcripts", page_icon="🎧", layout="centered")
st.markdown("""<style>
.block-container {max-width:54rem;padding-top:3.8rem}
h1,h2,h3 {font-family:Inter,Arial,sans-serif;letter-spacing:-.035em}
[data-testid=stVerticalBlockBorderWrapper] {background:white;border-radius:1rem}
textarea {font-family:Inter,Arial,sans-serif!important}
</style>""", unsafe_allow_html=True)
st.title("Recording transcripts")
st.write("Turn HKUST Canvas recordings into timestamped transcripts. Your video, audio, and text are saved on this computer.")

if "batch" not in st.session_state:
    st.session_state.update(batch=None, phase="idle", status="", results=[], error="")


def start():
    try:
        links = recording_links(st.session_state.links)
    except ValueError as exc:
        st.session_state.error = str(exc)
        return
    batch = Batch(links)
    st.session_state.update(batch=batch, phase="opening", results=[], error="", status="Opening Chrome…")
    batch.start()


busy = st.session_state.batch is not None
with st.container(border=True):
    st.text_area("Recording links", placeholder="https://canvas.ust.hk/courses/…/pages/…",
                 help="Paste one HKUST Canvas recording page or RVC player link per line.",
                 key="links", height=100, disabled=busy)
    st.button("Open Chrome to sign in", type="primary", on_click=start, disabled=busy)


def confirm_login():
    st.session_state.batch.confirm.set()
    st.session_state.update(phase="working", status="Checking the recording…")


@st.fragment(run_every=1 if busy else None)
def show_progress():
    state = st.session_state
    if state.batch is not None:
        while True:
            try:
                kind, value = state.batch.events.get_nowait()
            except Empty:
                break
            if kind == "login":
                state.phase = "login"
            elif kind == "status":
                state.status = value
            elif kind == "result":
                state.results.append(value)
                st.rerun()
            elif kind == "error":
                state.error = value
            elif kind == "done":
                state.batch = None
                state.phase = "idle"
                st.rerun()
    if state.error:
        st.error(state.error)
    if state.phase == "login":
        with st.container(border=True):
            st.subheader("Sign in to Canvas")
            st.write("Finish signing in in the Chrome window. When you can see the recording page, return here.")
            yes, no = st.columns([1, 2])
            yes.button("I’m logged in", type="primary", key="confirm", on_click=confirm_login)
            if no.button("Cancel sign-in", key="cancel"):
                state.batch.cancel_login.set()
    elif state.phase in ("opening", "working"):
        st.info(state.status)


show_progress()

for index, result in enumerate(st.session_state.results):
    with st.container(border=True):
        st.subheader(result.name)
        if result.error:
            st.error(result.error)
        if result.video:
            st.caption(f"Saved in {result.directory}")
            audio = result.video.with_suffix(".opus")
            transcript = result.video.with_suffix(".txt")
            if transcript.is_file():
                content = transcript.read_text(encoding="utf-8")
                st.download_button("Download transcript", content, file_name=transcript.name,
                                   mime="text/plain", key=f"txt-{index}", on_click="ignore")
                with st.expander("Read transcript"):
                    st.text(content)
            if audio.is_file():
                with audio.open("rb") as data:
                    st.download_button("Download audio", data, file_name=audio.name,
                                       mime="audio/ogg", key=f"audio-{index}", on_click="ignore")
            if sys.platform == "darwin" and st.button("Show video in Finder", key=f"video-{index}"):
                subprocess.run(["open", "-R", str(result.video)], check=False)
