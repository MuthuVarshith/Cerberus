"""The gate and the repair agent on a small .NET solution in real containers.

Skipped without Docker or the image: docker build -t cerberus-sandbox:dotnet10 -f sandbox/dotnet.Dockerfile sandbox/
"""
from __future__ import annotations

import pytest

from harness.languages.csharp import CSharpPack
from tests import csharp_fixtures as fx
from tests.language_checks import BREAKS, EXTRA, FIXED, WRONG, check_agent_tools, check_gate, check_repair_agent, gate, image_ready

pytestmark = pytest.mark.skipif(not image_ready(CSharpPack), reason=f"Docker engine or image {CSharpPack.image} not available")


@pytest.mark.parametrize("kind", [FIXED, WRONG, BREAKS, EXTRA])
def test_xunit(tmp_path, kind):
    check_gate(fx.project(), str(tmp_path), kind)


@pytest.mark.parametrize("framework", ["nunit", "mstest"])
def test_other_frameworks(tmp_path, framework):
    check_gate(fx.project(framework), str(tmp_path), FIXED)


def test_the_new_version_of_a_test_file_replaces_the_old_one(tmp_path):
    check_gate(fx.with_new_test(), str(tmp_path), FIXED)


def test_a_patch_that_does_not_compile_is_refused(tmp_path):
    project = fx.project()
    diff = project.patch(FIXED).replace("Math.Max(", "Math.Maximum(")
    result = gate(project, str(tmp_path), diff)
    assert result["final_state"] == "REFUSED" and result["refusal"]["code"] == "GREEN_NOT_REACHED"


def test_agent_tools_and_cleanup(tmp_path):
    check_agent_tools(fx.project(), str(tmp_path))


def test_the_repair_agent_fixes_a_bug(tmp_path):
    check_repair_agent(fx.project(), str(tmp_path))
