# no_more_lec

RVC Transcripts is a local Streamlit app that downloads HKUST course recordings and generates timestamped transcripts.

On a Mac with Chrome, FFmpeg, and uv installed, double-click **Open RVC Transcripts.command**. The launcher installs the app dependencies on first use and opens Streamlit in your browser. If you already use Homebrew, `brew install ffmpeg uv` installs the two command-line prerequisites.

Paste one HKUST Canvas recording page or RVC player link per line. Click **Open Chrome to sign in**, sign in through the university page, then click **I’m logged in** in Streamlit. Keep the Chrome window open. If playback needs a click, press Play when the recording appears.

The app saves each original video, an Opus audio file, and a timestamped UTF-8 transcript in its own folder under **Downloads/RVC Transcripts**. Results appear in the app as each recording finishes. The first transcription can download the Whisper base model. Speech recognition runs locally.

Each person launches the app on their own computer. Each batch gets a fresh browser session. Chrome handles university sign-in and MFA. Closing the launcher stops the app.
