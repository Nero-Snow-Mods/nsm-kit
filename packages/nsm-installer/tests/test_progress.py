"""The count of steps done, as the meter gives it and as the window's page shows it: over every unit's build, with one
total from the start, never going down."""
import html
import json
import re
import subprocess
import time
from importlib import resources

import pytest

from nsm_installer import window
from nsm_installer.meter import Meter


def several_units():
    """Every event of an install of three units: the second starts once the first is built, steps run again, the build
    adds a step nobody planned, and one planned step isn't needed after all."""
    events = []
    m = Meter(events.append)
    steps = lambda *ns: [{"n": n, "what": f"step{n}.py", "expect": 5} for n in ns]     # noqa: E731
    m.plan([{"kind": "build", "unit": "a", "title": "A", "steps": steps(1, 2), "total": 2},
            {"kind": "build", "unit": "b", "title": "B", "steps": steps(1, 2, 3), "total": 3},
            {"kind": "build", "unit": "c", "title": "C", "steps": steps(2, 3), "total": 4},
            {"kind": "install", "unit": "a", "title": "A", "files": None}])

    def run(unit, *ns):
        for n in ns:
            m.step(unit, n, "start")
            m.step(unit, n, "done", 5)
    m.part("build", "a", "start")
    m.set_steps("a", steps(1, 2), 2)
    run("a", 1, 2, 1)
    m.part("build", "a", "done")
    m.part("build", "b", "start")
    run("b", 1)
    m.part("build", "c", "start")
    run("c", 2)
    m.set_steps("c", steps(4), 4)
    run("c", 4, 2)
    run("b", 2, 1, 3)
    m.part("build", "b", "done")
    m.part("build", "c", "done")
    m.part("install", "a", "start")
    m.files("a", 3, 3)
    m.part("install", "a", "done")
    m.finish(ok=True)
    return events


def test_the_count_covers_the_whole_run_and_never_goes_down():
    counts = [e["count"] for e in several_units()]
    done = [d for d, _ in counts]
    assert {total for _, total in counts} == {7}
    assert done == sorted(done) and done[0] == 0 and done[-1] == 7


def drawn(file, tmp_path):
    """What the page left in #shown once headless Edge has drawn it (Edge itself may take minutes to end)."""
    dom = tmp_path / "dom.html"
    with open(dom, "wb") as out:
        edge = subprocess.Popen([window.edge(), "--headless=new", "--disable-gpu", "--no-first-run", "--dump-dom",
                                 f"--user-data-dir={tmp_path / 'profile'}", file.as_uri()], stdout=out,
                                stderr=subprocess.DEVNULL)
        try:
            end, found = time.monotonic() + 60, None
            while not found and time.monotonic() < end:
                time.sleep(0.2)
                found = re.search(r'<pre id="shown">(.*?)</pre>', dom.read_text(encoding="utf-8", errors="replace"), re.S)
        finally:
            edge.kill()
            edge.wait(30)
    assert found, "the page didn't draw"
    return found.group(1)


def test_the_page_shows_that_count(tmp_path):
    """The window's own page and script, in headless Edge with no server behind them, given those events."""
    if not window.edge():
        pytest.skip("no Edge on this PC")
    page = resources.files("nsm_installer.window").joinpath("index.html").read_text(encoding="utf-8")
    offline = "<script>window.fetch = () => new Promise(() => {});</script>"
    replay = f"""<script>
      env = {{text: {json.dumps(window.default_text())}, name: "Demo"}};
      prog = {{running: {{}}, fraction: 0}};
      const shown = {json.dumps(several_units())}.map(e => {{ onEvent(e); return $("p-steps").textContent; }});
      document.body.innerHTML = '<pre id="shown"></pre>';
      $("shown").textContent = JSON.stringify(shown);
    </script>"""
    assert page.count("<head>") == 1 and page.count("</body>") == 1
    file = tmp_path / "page.html"
    file.write_text(page.replace("<head>", "<head>" + offline).replace("</body>", replay + "</body>"), encoding="utf-8")
    lines = json.loads(html.unescape(drawn(file, tmp_path)))
    counts = [tuple(map(int, m.groups())) for line in lines if (m := re.search(r"(\d+) of (\d+) steps done", line))]
    assert len(counts) > 20 and {total for _, total in counts} == {7}, lines
    assert [d for d, _ in counts] == sorted(d for d, _ in counts), lines


def test_a_step_that_names_its_items_as_it_goes_isnt_nearly_done_after_the_first():
    clock, events = [0.0], []
    m = Meter(events.append, lambda: clock[0])
    m.plan([{"kind": "build", "unit": "a", "title": "A", "steps": [{"n": 1, "what": "a.py", "expect": 100}]}])
    m.part("build", "a", "start")
    m.step("a", 1, "start")
    m.items("a", 1, {"items": 2, "what": "maps"})
    clock[0] = 10.0
    m.items("a", 1, {"tick": 2, "what": "maps"})
    assert events[-1]["items"] == {"maps": [2, 2]} and events[-1]["fraction"] == 0.2
    clock[0] = 60.0
    m.items("a", 1, {"items": 8, "what": "textures"})
    m.items("a", 1, {"tick": 6, "what": "textures"})
    assert events[-1]["fraction"] == 0.8
