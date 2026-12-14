# Bug videos as input

Cerberus can take a screen recording of a bug instead of a written reproduction test. It cuts still
frames from the video, has a free vision model write a bug report from them, has a free model write
a reproduction test from that report, and starts the normal repair only if that test passes the
RED gate: it must fail three times, for the reported reason, on the unchanged code. From there it
is the usual Cerberus run: every patch goes through BASELINE, GREEN, REGRESSION, SCOPE and
ADMISSION, and a PR is only opened after `/cerberus approve`.

The video never changes what counts as fixed. A model's reading of the video only proposes a test;
the gate decides whether that test really reproduces a bug in the repository.

## What it can and cannot fix

The gate holds every fix to a Python test, so a video helps when the bug can be shown by calling
Python code: a traceback in a terminal or a log, a wrong number or text produced by a function, a
CLI or API returning the wrong thing. A purely visual bug (a misaligned button, a wrong colour, a
browser-only interaction) cannot be turned into a pytest test, and Cerberus reports
`NOT_REPRODUCED` instead of guessing.

## On the laptop

Needs ffmpeg on PATH (Windows: `winget install ffmpeg`), Docker with the sandbox image, and a free
model that accepts images:

```
LLM_PROVIDER=openrouter
LLM_MODEL=<a :free model for the code and the test>
LLM_VISION_MODEL=<a :free model that accepts images>
```
Only free models run (see `CERBERUS_FREE_MODELS_ONLY` in `docs/how-to-run-on-a-laptop.md`). If
`LLM_VISION_MODEL` is not set, `LLM_MODEL` is used for the video too, which fails if it cannot read
images. Gemini's free tier (`LLM_PROVIDER=gemini`) reads images as well.

From `autonomous-pr-fixer/`:
```
python main.py agent video --repo path/to/repo --video bug.mp4 --note "crashes when the cart is empty"
python main.py agent video --repo path/to/repo --video bug.mp4 --reproduce-only
```
Everything lands in `artifacts/video/<run id>/`: the frames, `bug_report.json`, `reproduction.json`,
`test_reproduce.py` (if one was written), `summary.json`, and the repair run under `repair/`.

Model use per video: one vision call (up to 12 frames, at most 1024 px wide), up to 3 calls for the
test, then the normal repair (15 to 40 requests on the free tier). Video limits: 200 MB, 10 minutes,
`.mp4 .mov .webm .mkv .avi .m4v .gif`.

## On GitHub (the App)

Label an issue `cerberus-fix` (or comment `/cerberus fix`) when its body has a video uploaded to
GitHub (drag the file into the issue; the link looks like
`https://github.com/user-attachments/assets/<id>`) and no reproduction test. The App downloads the
video, writes and gate-checks a test, and reports `NOT_REPRODUCED` in the issue if it cannot. A
written reproduction test in the issue always takes precedence over a video.

Limits:
- Only GitHub upload links are used, and every redirect is checked against GitHub's upload hosts;
  any other link in the issue is ignored.
- Uploads on private repositories need a signed-in browser session, so the App cannot download them
  (the run ends with a clear error). Use the CLI with a local copy of the video instead.
- The server needs ffmpeg. The AWS bootstrap script does not install it (Amazon Linux 2023 has no
  ffmpeg package in its default repositories).

## Security notes

- The video, the frames' text and the model's report are untrusted, like any issue text. The prompts
  say so, and nothing a model writes runs outside the Docker sandbox.
- ffmpeg reads the video on the host, restricted to the local file (`-protocol_whitelist file`) and
  to the size and duration limits above. A malformed video could still exploit an ffmpeg bug; keep
  ffmpeg updated.
- Measured so far: nothing. No real bug video has been run through this path yet; the first runs
  should record how often the RED gate accepts the generated test.
