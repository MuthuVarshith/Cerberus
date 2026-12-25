"""A small Java project with one bug: merge() drops the end of a contained interval. Maven, Maven with modules, or Gradle."""
from __future__ import annotations

from tests.language_checks import Project

SOURCE = """package org.example;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;

public final class Intervals {
    private Intervals() {
    }

    public static List<int[]> merge(List<int[]> intervals) {
        List<int[]> sorted = new ArrayList<>(intervals);
        sorted.sort(Comparator.comparingInt(i -> i[0]));
        List<int[]> out = new ArrayList<>();
        for (int[] next : sorted) {
            int[] last = out.isEmpty() ? null : out.get(out.size() - 1);
            if (last != null && next[0] <= last[1]) {
                last[1] = next[1];
            } else {
                out.add(next.clone());
            }
        }
        return out;
    }

    public static int total(List<int[]> intervals) {
        return merge(intervals).stream().mapToInt(i -> i[1] - i[0]).sum();
    }
}
"""
BUGGY = "                last[1] = next[1];\n"

SUITE = """package org.example;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;

import java.util.List;
import org.junit.jupiter.api.Test;

class IntervalsTest {
    @Test
    void joinsOverlappingIntervals() {
        assertArrayEquals(new int[] {1, 6}, Intervals.merge(List.of(new int[] {1, 4}, new int[] {3, 6})).get(0));
    }

    @Test
    void addsUpTheLengths() {
        assertEquals(6, Intervals.total(List.of(new int[] {1, 4}, new int[] {3, 6}, new int[] {8, 9})));
    }
}
"""
# Named like the project's own test class, as in a pull request that extends it.
REPRODUCTION = """package org.example;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;

import java.util.List;
import org.junit.jupiter.api.Test;

public class IntervalsTest {
    @Test
    void keepsTheEndOfTheOuterInterval() {
        assertArrayEquals(new int[] {1, 10}, Intervals.merge(List.of(new int[] {1, 10}, new int[] {2, 3})).get(0));
    }
}
"""

_HEAD = """<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
"""
_PROPERTIES = """  <properties>
    <maven.compiler.release>17</maven.compiler.release>
    <project.build.sourceEncoding>UTF-8</project.build.sourceEncoding>
  </properties>
"""
_JUNIT = """  <dependencies>
    <dependency>
      <groupId>org.junit.jupiter</groupId>
      <artifactId>junit-jupiter</artifactId>
      <version>5.11.4</version>
      <scope>test</scope>
    </dependency>
  </dependencies>
"""
_SUREFIRE = """  <build>
    <plugins>
      <plugin>
        <artifactId>maven-surefire-plugin</artifactId>
        <version>3.5.2</version>
      </plugin>
    </plugins>
  </build>
"""
_ID = "  <groupId>org.example</groupId>\n  <artifactId>{}</artifactId>\n  <version>1</version>\n"
POM = _HEAD + _ID.format("intervals") + _PROPERTIES + _JUNIT + _SUREFIRE + "</project>\n"
PARENT = _HEAD + _ID.format("parent") + "  <packaging>pom</packaging>\n  <modules>\n    <module>base</module>\n    <module>core</module>\n  </modules>\n" \
    + _PROPERTIES + _JUNIT + _SUREFIRE + "</project>\n"
_CHILD = _HEAD + "  <parent>\n    <groupId>org.example</groupId>\n    <artifactId>parent</artifactId>\n    <version>1</version>\n  </parent>\n  <artifactId>{}</artifactId>\n"
GRADLE = """plugins { id 'java' }
repositories { mavenCentral() }
dependencies {
    testImplementation 'org.junit.jupiter:junit-jupiter:5.11.4'
    testRuntimeOnly 'org.junit.platform:junit-platform-launcher:1.11.4'
}
test { useJUnitPlatform() }
"""


def project(kind: str = "maven") -> Project:
    inside = "core/" if kind == "modules" else ""
    source, test = f"{inside}src/main/java/org/example/Intervals.java", f"{inside}src/test/java/org/example/IntervalsTest.java"
    files = {source: SOURCE, test: SUITE, ".gitignore": "target/\nbuild/\n.gradle/\n"}
    if kind == "maven":
        files["pom.xml"] = POM
    elif kind == "gradle":
        files.update({"build.gradle": GRADLE, "settings.gradle": "rootProject.name = 'intervals'\n"})
    else:
        base = "  <dependencies>\n    <dependency>\n      <groupId>org.example</groupId>\n      <artifactId>base</artifactId>\n      <version>1</version>\n    </dependency>\n  </dependencies>\n"
        files.update({"pom.xml": PARENT, "base/pom.xml": _CHILD.format("base") + "</project>\n", "core/pom.xml": _CHILD.format("core") + base + "</project>\n",
                      "base/src/main/java/org/example/base/Names.java": "package org.example.base;\n\npublic interface Names {\n}\n"})
    return Project(
        title="merge() loses the end of an interval that contains the next one",
        body="`Intervals.merge` of [1, 10] and [2, 3] returns [1, 3]. It should return [1, 10].",
        files=files, source=source, test_path=test, reproduction=REPRODUCTION, reproduction_name="IntervalsTest.java", symbol="merge", buggy=BUGGY,
        fixed="                last[1] = Math.max(last[1], next[1]);\n",
        wrong="                last[1] = Math.min(last[1], next[1]);\n",
        breaks="                last[1] = 10;\n",
        extra_files={f"{inside}src/main/java/org/example/Extra.java": "package org.example;\n\npublic class Extra {\n}\n"},
    )
