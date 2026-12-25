"""The gate and the agent on Java projects in real containers: Maven, Maven with modules, and Gradle.

Skipped without Docker or the image: docker build -t cerberus-sandbox:java21 -f sandbox/java.Dockerfile sandbox/
"""
from __future__ import annotations

import pytest

from harness.languages.java import JavaPack
from tests import java_fixtures as fx
from tests.language_checks import BREAKS, EXPECTED, FIXED, check_agent_tools, check_gate, check_repair_agent, gate, image_ready

pytestmark = pytest.mark.skipif(not image_ready(JavaPack), reason=f"Docker engine or image {JavaPack.image} not available")


@pytest.mark.parametrize("kind", EXPECTED)
def test_maven(tmp_path, kind):
    check_gate(fx.project(), str(tmp_path), kind)


@pytest.mark.parametrize("build, kind", [("modules", FIXED), ("modules", BREAKS), ("gradle", FIXED), ("gradle", BREAKS)])
def test_modules_and_gradle(tmp_path, build, kind):
    check_gate(fx.project(build), str(tmp_path), kind)


@pytest.mark.parametrize("build", ["maven", "gradle"])
def test_a_patch_that_does_not_compile_is_refused(tmp_path, build):
    project = fx.project(build)
    project.wrong = "                last[1] = missing;\n"
    result = gate(project, str(tmp_path), project.patch("wrong"))
    assert (result["final_state"], result["refusal"]["code"]) == ("REFUSED", "GREEN_NOT_REACHED")


@pytest.mark.parametrize("old, new, code", [
    ("Intervals.merge(", "Intervals.mergeAll(", "RED_UNVERIFIABLE"),
    ("    @Test\n", "    @org.junit.jupiter.api.BeforeEach\n    void prepare() { throw new IllegalStateException(); }\n\n    @Test\n", "RED_INVALID_TEST"),
    ("        assertArrayEquals(", "        if (true) { throw new IllegalStateException(); }\n        assertArrayEquals(", "RED_WRONG_REASON"),
])
def test_a_broken_reproduction_test_is_refused(tmp_path, old, new, code):
    project = fx.project()
    project.reproduction = project.reproduction.replace(old, new, 1)
    result = gate(project, str(tmp_path), project.patch(FIXED))
    assert (result["final_state"], result["refusal"]["code"]) == ("REFUSED", code)


def test_agent_tools(tmp_path):
    check_agent_tools(fx.project(), str(tmp_path))


def test_repair_agent(tmp_path):
    check_repair_agent(fx.project(), str(tmp_path))
