"""Front-end projects through the whole gate, in Docker.

Skipped without Docker or the image. Playwright and Karma need the one with a browser:
    docker build -t cerberus-sandbox:node22 -f sandbox/node.Dockerfile sandbox/
    docker build -t cerberus-sandbox:node22-browser -f sandbox/browser.Dockerfile sandbox/
"""
from __future__ import annotations

import os

import pytest

from harness.languages.javascript import BROWSER_IMAGE, JavaScriptPack
from tests import frontend_fixtures as fx
from tests.language_checks import BREAKS, EXTRA, FIXED, WRONG, check_agent_tools, check_gate, docker_image

OVERRIDE = os.environ.get("CERBERUS_SANDBOX_IMAGE_JAVASCRIPT")
node = pytest.mark.skipif(not docker_image(OVERRIDE or JavaScriptPack.image), reason="Docker or the Node.js image is not available")
browser = pytest.mark.skipif(not docker_image(OVERRIDE or BROWSER_IMAGE), reason="Docker or the browser image is not available")


@browser
@pytest.mark.parametrize("kind", [FIXED, WRONG, BREAKS, EXTRA])
def test_a_page_in_a_real_browser(tmp_path, kind):
    check_gate(fx.PAGE, str(tmp_path), kind)


@browser
def test_the_agent_can_repair_a_style_sheet(tmp_path):
    check_agent_tools(fx.PAGE, str(tmp_path))


@node
@pytest.mark.parametrize("kind", [FIXED, WRONG, BREAKS])
def test_react(tmp_path, kind):
    check_gate(fx.REACT, str(tmp_path), kind)


@node
@pytest.mark.parametrize("kind", [FIXED, WRONG, BREAKS])
def test_angular(tmp_path, kind):
    check_gate(fx.angular(22), str(tmp_path), kind)


@browser
@pytest.mark.parametrize("kind", [FIXED, WRONG, BREAKS])
def test_angular_with_karma(tmp_path, kind):
    check_gate(fx.angular(20), str(tmp_path), kind)
