"""Bug videos as input: URL handling, report parsing, frame spacing, context selection, routing."""
import os

import httpx
import pytest

from github.issue_commands import extract_video_url
from github.video_download import VideoDownloadError, allowed_url, download_video
from repair.config import RepairConfig
from repair.llm.provider import LLMError
from repair.video.frames import frame_rate
from repair.video.report import BugReport, describe_frames, parse_report
from repair.video.repro import context_files, extract_code

ASSET = "https://github.com/user-attachments/assets/0b3c4e1a-1234-4abc-9def-0123456789ab"


def test_only_github_uploaded_videos_are_recognised():
    assert extract_video_url(f"Steps in the video:\n{ASSET}\nthanks") == ASSET
    assert extract_video_url("see https://evil.example.com/bug.mp4") is None
    assert extract_video_url("no video here") is None


def test_download_follows_only_github_hosts():
    assert allowed_url(ASSET)
    assert allowed_url("https://github-production-user-asset-6210df.s3.amazonaws.com/x.mp4")
    assert not allowed_url("http://github.com/user-attachments/assets/x")
    assert not allowed_url("https://169.254.169.254/latest/meta-data")

    def handler(request):
        return httpx.Response(302, headers={"location": "https://169.254.169.254/latest/meta-data"})

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)
    with pytest.raises(VideoDownloadError, match="refusing"):
        download_video(ASSET, os.devnull, client=client)


def test_download_is_capped_while_streaming(tmp_path):
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=b"x" * 5000)))
    with pytest.raises(VideoDownloadError, match="larger"):
        download_video(ASSET, str(tmp_path / "v.mp4"), max_bytes=1000, client=client)


def test_report_is_parsed_from_the_first_json_object():
    report = parse_report('Here you go:\n```json\n{"title": "Total shows NaN", "steps": ["open cart", "add 0 items"],'
                          ' "visible_errors": "ZeroDivisionError at shop/cart.py:41", "suspected_files": ["shop/cart.py",'
                          ' "rm -rf /"]}\n```')
    assert report.title == "Total shows NaN"
    assert report.steps == ["open cart", "add 0 items"]
    assert report.suspected_files == ["shop/cart.py"]  # not a path: dropped
    assert "ZeroDivisionError" in report.as_issue_body()
    with pytest.raises(LLMError):
        parse_report("I could not see a bug.")


def test_frames_are_spread_over_the_whole_video():
    assert frame_rate(60.0, 12) == pytest.approx(0.2)
    assert frame_rate(3.0, 12) == pytest.approx(4.0)


def test_context_files_come_from_the_report():
    files = ["shop/__init__.py", "shop/cart.py", "shop/tax.py", "tests/test_cart.py"]
    report = BugReport(title="t", visible_errors='File "/app/shop/cart.py", line 41', suspected_files=["tax.py"])
    assert context_files(report, files) == ["shop/tax.py", "shop/cart.py"]
    assert extract_code("```python\ndef test_x():\n    assert 1\n```") == "def test_x():\n    assert 1\n"


def test_vision_call_sends_frames_as_images(tmp_path):
    frame = tmp_path / "frame_01.jpg"
    frame.write_bytes(b"\xff\xd8fakejpeg")
    sent = {}

    class FakeVision:
        def _post(self, body):
            sent.update(body)
            return {"model": "some/vision:free", "usage": {"prompt_tokens": 900, "completion_tokens": 50},
                    "choices": [{"message": {"content": '{"title": "Crash on save"}'}}]}

    report = describe_frames([str(frame)], RepairConfig(provider="openrouter", model="m:free"), note="happens on save",
                             model=FakeVision())
    parts = sent["messages"][1]["content"]
    assert parts[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert "happens on save" in parts[0]["text"]
    assert report.title == "Crash on save" and report.input_tokens == 900 and report.frames == 1


def test_issue_with_a_bug_video_and_no_test_is_queued(tmp_path):
    from tests.test_github_app import FakeGitHub, _app

    app = _app(tmp_path, FakeGitHub(permissions={"alice": "write"}))
    payload = {
        "action": "labeled", "label": {"name": "cerberus-fix"}, "sender": {"login": "alice", "type": "User"},
        "installation": {"id": 5}, "repository": {"full_name": "acme/widgets", "default_branch": "main"},
        "issue": {"number": 9, "title": "Cart total crashes", "body": f"Recording:\n{ASSET}"},
    }
    response, job = app.route("issues", "d1", payload)
    assert response["status"] == "queued" and job.kind == "issue_fix"
