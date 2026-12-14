"""Bug videos as an input to Cerberus.

A screen recording of a bug goes through four steps, and only the last two touch the repository:

1. frames.py   - a few still frames are cut from the video with ffmpeg (local files only).
2. report.py   - a free vision model turns the frames (and an optional note) into a written bug report.
3. repro.py    - a free model writes a reproduction test from that report; it is kept only if the
                 RED gate accepts it (fails three times, for the reported reason, on the base commit).
4. pipeline.py - the normal repair agent runs with that test; every patch still passes the full gate.

The video and everything a model says about it are untrusted input, like any issue text.
"""
