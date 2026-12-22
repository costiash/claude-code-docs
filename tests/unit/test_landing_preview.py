"""Exercise the landing page with local metadata and a disposable browser profile."""

import html
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

INDEX_HTML = Path(__file__).resolve().parents[2] / "index.html"


def _static(text, element_id):
    """Read a plain-text field from either the snapshot or the rendered DOM."""
    match = re.search(rf'id="{element_id}"[^>]*>([^<]*)<', text)
    assert match, f"missing #{element_id}"
    return html.unescape(match.group(1))


# Use a disposable profile and local responses only. No browser driver or
# network access is needed. Static page contracts still run without Chrome.
BROWSER = shutil.which("google-chrome") or shutil.which("chromium")
STAMP = "2025-01-01T12:00:00.123456Z"


def _render(tmp_path, manifest, actions="", index=None):
    if not BROWSER:
        pytest.skip("install Chrome or Chromium to exercise the inline browser script")
    page = INDEX_HTML.read_text()
    page = re.sub(r'<link [^>]*href="https://fonts\.[^>]*>', "", page)
    page = page.replace("<head>", """<head><meta http-equiv="Content-Security-Policy"
                       content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:">""")
    fixtures = json.dumps({"paths_manifest.json": manifest, "search_index.json": index}).replace("<", r"\u003c")
    before = """
    <script>
      const fixtures = FIXTURES;
      window.fetch = async name => {
        const data = fixtures[name];
        if (!data) throw new Error("offline");
        return {ok: true, json: async () => data};
      };
    </script>
    """.replace("FIXTURES", fixtures)
    path = tmp_path / "preview.html"
    path.write_text(page.replace("<body>", "<body>" + before).replace("</body>", actions + "</body>"))
    return subprocess.run(
        [BROWSER, "--headless", "--no-first-run", "--disable-background-networking", "--disable-component-update",
         f"--user-data-dir={tmp_path / 'profile'}", "--virtual-time-budget=1000", "--dump-dom", path.as_uri()],
        text=True, capture_output=True, check=True, timeout=20,
    ).stdout


def _manifest(*statuses):
    return {"schema_version": 2, "generated_at": STAMP,
            "pages": [{"id": str(i), "category": "agent_sdk", "fetch_status": s} for i, s in enumerate(statuses)]}


@pytest.mark.parametrize("fresh,stale,failed", [(3, 0, 0), (1567, 2, 1), (0, 1, 1)])
def test_browser_reports_exact_upstream_counts(tmp_path, fresh, stale, failed):
    manifest = _manifest(*(["ok"] * fresh + ["stale"] * stale + ["failed"] * failed))
    text = _render(tmp_path, manifest)
    assert _static(text, "st-pages").replace(",", "") == str(fresh + stale + failed)
    assert _static(text, "st-ok").replace(",", "") == str(fresh)
    assert _static(text, "st-problems") == f"{stale} stale · {failed} failed"
    assert _static(text, "st-updated") == STAMP[:10]
    for marker in ("st-updated-lbl", "foot-generated", "cov-src"):
        assert "snapshot" not in _static(text, marker)
    assert "live" not in _static(text, "nav-version")
    assert "Upstream fetch statistics" in text


@pytest.mark.parametrize("manifest", [
    None, {}, _manifest(), _manifest(None), _manifest("unknown"),
    {**_manifest("ok"), "pages": [{"fetch_status": "ok"}]},
    {**_manifest("ok"), "generated_at": "not a date"},
    {**_manifest("ok"), "generated_at": "2024-02-31T01:00:00Z"},
    {**_manifest("ok"), "generated_at": "2999-01-01T01:00:00Z"},
])
def test_browser_preserves_dated_fallback_on_invalid_or_missing_data(tmp_path, manifest):
    text = _render(tmp_path, manifest)
    for marker in ("st-pages", "st-ok", "st-problems", "st-updated", "st-updated-lbl",
                   "foot-generated", "cov-src", "nav-version"):
        assert _static(text, marker) == _static(INDEX_HTML.read_text(), marker)


def test_browser_retry_keyboard_and_literal_results(tmp_path):
    # Retry a failed request without editing the query. Unsafe rows must not
    # create links, markup in a title/category must be shown as ordinary text.
    page = {"title": "Sessions <b>&amp;</b>", "category": "<i>SDK</i>", "id": "sdk/sessions",
            "url": "https://code.claude.com/docs/en/agent-sdk/sessions", "headings": [], "terms": {}}
    bad = ["http://code.claude.com/docs/en/hooks", "https://code.claude.com.example.org/docs/en/hooks",
           "javascript:void(0)", "https://user@code.claude.com/docs/en/hooks", "https://platform.claude.com/account"]
    index = {"schema_version": 2, "generated_at": STAMP, "pages": [page, None, {}, *[dict(page, url=u) for u in bad]]}
    actions = """
    <script>
      window.addEventListener("load", async () => {
        const wait = () => new Promise(resolve => setTimeout(resolve, 0));
        const q = document.querySelector("#q");
        const results = document.querySelector("#results");
        const index = fixtures["search_index.json"];
        fixtures["search_index.json"] = null;
        document.querySelector('.trial [data-q="agent sdk sessions"]').click();
        await wait();
        const retry = document.querySelector("#retry");
        if (!retry || retry.hidden) throw new Error("no retry");
        fixtures["search_index.json"] = index;
        retry.click();
        await wait();
        if (!results.querySelector("a") || !retry.hidden) throw new Error("retry failed");
        q.value = "zzzznomatch";
        q.dispatchEvent(new Event("input"));
        await wait();
        if (results.querySelector("a") || !results.textContent.includes("No pages")) throw new Error("no recovery");
        q.value = "sessions SESSIONS";
        q.dispatchEvent(new Event("input"));
        await wait();
        q.dispatchEvent(new KeyboardEvent("keydown", {key: "ArrowDown"}));
        if (document.activeElement === results.querySelector("a")) results.dataset.focused = "true";
      });
    </script>
    """
    rendered = _render(tmp_path, _manifest("ok"), actions, index)
    results = re.search(r'<ul [^>]*id="results"[^>]*>.*?</ul>', rendered, re.S).group(0)
    assert 'data-focused="true"' in results
    assert re.findall(r'<a [^>]*href="([^"]+)"', results) == [page["url"]]
    literal = html.unescape(re.sub(r"<[^>]+>", "", results))
    assert page["title"] in literal and page["category"] in literal
