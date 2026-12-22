"""Contract tests for plugin/skills/claude-docs-audit/scripts/discover-config.sh.

The script lists which Claude Code config files exist (the configuration
directory and the home directory first, then the project) so the
config-auditor agent knows what to read. It checks existence only, runs no
external command, prints one path per line, and always exits 0. With
--parents after the project directory it lists instead the memory files in
the folders above the project. Every run here uses a fake $HOME and project
directory under tmp_path; the settings content is invented placeholder JSON.
"""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent.parent
SKILL_DIR = ROOT / "plugin" / "skills" / "claude-docs-audit"
SCRIPT = SKILL_DIR / "scripts" / "discover-config.sh"
SKILL = SKILL_DIR / "SKILL.md"
AGENT = ROOT / "plugin" / "agents" / "config-auditor.md"

# Absolute bash path for the runs that empty or replace PATH; the module is
# skipped when bash is missing, so the "bash" fallback only satisfies typing.
BASH = shutil.which("bash") or "bash"

pytestmark = pytest.mark.skipif(not shutil.which("bash"), reason="requires bash")

# Invented settings: an unknown hook event, an over-broad allow rule, and one
# ordinary block. Discovery must list the file without caring what is in it.
SETTINGS = {
    "hooks": {"BeforeWidgetSpin": [{"hooks": [{"type": "command", "command": "echo placeholder"}]}]},
    "permissions": {"allow": ["Bash(*)"], "deny": ["Read(./placeholder-secrets/**)"]},
    "model": "placeholder-model",
}
SENTINEL = "placeholder-sentinel-text"


def user_candidates(home: Path):
    return [home / ".claude" / "settings.json", home / ".claude" / "settings.local.json",
            home / ".claude" / "CLAUDE.md"]


def project_candidates(proj: Path):
    return [proj / ".claude" / "settings.json", proj / ".claude" / "settings.local.json",
            proj / "CLAUDE.md", proj / ".claude" / "CLAUDE.md", proj / "CLAUDE.local.md",
            proj / ".mcp.json"]


def project_dirs(proj: Path):
    return [proj / ".claude" / "agents", proj / ".claude" / "skills"]


def put_file(path: Path, text: str | None = None):
    path.parent.mkdir(parents=True, exist_ok=True)
    if text is None:
        text = json.dumps(SETTINGS) if path.suffix == ".json" else f"# {SENTINEL}\n"
    path.write_text(text)


def put_dir(path: Path):
    path.mkdir(parents=True, exist_ok=True)
    (path / "placeholder.md").write_text(f"{SENTINEL}\n")


def run(args, home, cwd=None, extra_env=None):
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin", **(extra_env or {})}
    return subprocess.run([str(SCRIPT), *map(str, args)], env=env, cwd=cwd,
                          capture_output=True, text=True, timeout=30)


def under(stdout: str, top: Path):
    """The printed lines inside `top`: a --parents walk goes on to "/", where a
    test machine may hold files of its own."""
    prefix = str(top.resolve()) + "/"
    return [ln for ln in stdout.splitlines() if ln.startswith(prefix)]


@pytest.fixture()
def dirs(tmp_path):
    home, proj = tmp_path / "home", tmp_path / "project"
    home.mkdir()
    proj.mkdir()
    return home, proj


def test_script_is_executable():
    assert os.access(SCRIPT, os.X_OK), "discover-config.sh must be executable (git mode 100755)"


class TestDiscovery:
    def test_lists_exactly_the_present_files(self, dirs):
        home, proj = dirs
        present = [home / ".claude" / "settings.json", home / ".claude" / "CLAUDE.md",
                   proj / ".claude" / "settings.json", proj / "CLAUDE.md"]
        for p in present:
            put_file(p)
        put_dir(proj / ".claude" / "agents")
        r = run([proj], home)
        assert r.returncode == 0 and r.stderr == ""
        assert r.stdout.splitlines() == [str(p) for p in present + [proj / ".claude" / "agents"]]

    def test_every_candidate_in_fixed_order(self, dirs):
        home, proj = dirs
        files = user_candidates(home) + project_candidates(proj)
        for p in files:
            put_file(p)
        for d in project_dirs(proj):
            put_dir(d)
        r = run([proj], home)
        assert r.returncode == 0
        assert r.stdout.splitlines() == [str(p) for p in files + project_dirs(proj)]

    def test_nothing_present_prints_nothing(self, dirs):
        home, proj = dirs
        r = run([proj], home)
        assert (r.returncode, r.stdout, r.stderr) == (0, "", "")

    def test_paths_with_spaces(self, tmp_path):
        home, proj = tmp_path / "my home", tmp_path / "my project dir"
        put_file(home / ".claude" / "settings.local.json")
        put_file(proj / ".mcp.json")
        put_dir(proj / ".claude" / "skills")
        r = run([proj], home)
        assert r.returncode == 0
        assert r.stdout.splitlines() == [str(home / ".claude" / "settings.local.json"),
                                         str(proj / ".mcp.json"), str(proj / ".claude" / "skills")]

    def test_default_project_is_the_working_directory(self, dirs):
        home, proj = dirs
        put_file(proj / "CLAUDE.md")
        r = run([], home, cwd=proj)
        assert r.returncode == 0
        # Absolute, so the list can be handed to a reader in another directory.
        assert r.stdout.splitlines() == [str((proj / "CLAUDE.md").resolve())]

    def test_trailing_slash_does_not_double(self, dirs):
        home, proj = dirs
        put_file(proj / "CLAUDE.md")
        r = run([f"{proj}/"], home)
        assert r.stdout.splitlines() == [str(proj / "CLAUDE.md")]

    def test_missing_project_dir_still_exits_zero(self, dirs):
        home, proj = dirs
        put_file(home / ".claude" / "settings.json")
        r = run([proj / "does-not-exist"], home)
        assert r.returncode == 0 and r.stderr == ""
        assert r.stdout.splitlines() == [str(home / ".claude" / "settings.json")]

    def test_empty_home_lists_the_project_only(self, dirs):
        # Empty rather than unset: an unset HOME may be filled in by the shell.
        _, proj = dirs
        put_file(proj / ".mcp.json")
        r = run([proj], "")
        assert r.returncode == 0 and r.stderr == ""
        assert r.stdout.splitlines() == [str(proj / ".mcp.json")]

    def test_kind_must_match(self, dirs):
        """A directory where a file belongs, or a file where a directory
        belongs, is not a config file and is not listed."""
        home, proj = dirs
        (proj / ".claude" / "settings.json").mkdir(parents=True)
        put_file(proj / ".claude" / "agents", "not a directory\n")
        r = run([proj], home)
        assert (r.returncode, r.stdout) == (0, "")

    def test_home_as_project_is_listed_once(self, dirs):
        home, _ = dirs
        put_file(home / ".claude" / "settings.json")
        put_file(home / "CLAUDE.md")
        r = run([home], home)
        assert r.stdout.splitlines() == [str(home / ".claude" / "settings.json"), str(home / "CLAUDE.md")]

    def test_home_with_trailing_slash_is_listed_once(self, dirs):
        home, _ = dirs
        put_file(home / ".claude" / "settings.json")
        r = run([home], f"{home}/")
        assert (r.returncode, r.stderr) == (0, "")
        assert r.stdout.splitlines() == [str(home / ".claude" / "settings.json")]

    def test_project_named_dash_is_not_oldpwd(self, dirs, tmp_path):
        """`cd -- -` means $OLDPWD; a project literally named "-" must still be
        read from ./- and printed as an absolute path."""
        home, _ = dirs
        work = tmp_path / "work"
        put_file(work / "-" / ".claude" / "settings.json")
        r = run(["-"], home, cwd=work, extra_env={"OLDPWD": str(tmp_path)})
        assert (r.returncode, r.stderr) == (0, "")
        assert r.stdout.splitlines() == [str(work / "-" / ".claude" / "settings.json")]

    def test_symlinked_file_is_listed_once(self, dirs):
        """A project file that is itself a symlink to a user file already
        printed is the same file: list it once, under the first spelling."""
        home, proj = dirs
        put_file(home / ".claude" / "CLAUDE.md")
        (proj / "CLAUDE.md").symlink_to(home / ".claude" / "CLAUDE.md")
        put_file(proj / ".mcp.json")
        r = run([proj], home)
        assert (r.returncode, r.stderr) == (0, "")
        assert r.stdout.splitlines() == [str(home / ".claude" / "CLAUDE.md"), str(proj / ".mcp.json")]

    def test_double_leading_slash_behaves_like_root(self):
        """cd and pwd keep a leading "//"; the script must not print "//" paths."""
        trace = subprocess.run([BASH, "-x", str(SCRIPT), "//"], env={"HOME": "//", "PATH": "/usr/bin:/bin"},
                               capture_output=True, text=True, timeout=30)
        assert trace.returncode == 0, trace.stderr
        # Top-level "+ '[' -f/-d ...]" lines are the candidate probes; canon's own
        # check of the raw input runs one level deeper ("++") and is expected.
        probed = [ln for ln in trace.stderr.splitlines() if re.match(r"\+ '\[' -[fd] ", ln)]
        assert probed and not any("//" in ln for ln in probed), probed

    def test_glob_characters_in_home_do_not_hide_a_sibling(self, tmp_path):
        """With globbing on, the dedupe loop would expand "h*" to the sibling
        project "hA" and drop its real file. set -f keeps paths literal."""
        home, proj = tmp_path / "h*", tmp_path / "hA"
        put_file(home / ".claude" / "settings.json")
        put_file(proj / ".claude" / "settings.json")
        r = run([proj], home)
        assert (r.returncode, r.stderr) == (0, "")
        assert r.stdout.splitlines() == [str(home / ".claude" / "settings.json"),
                                         str(proj / ".claude" / "settings.json")]

    def test_project_symlinked_to_home_is_listed_once(self, dirs, tmp_path):
        home, _ = dirs
        link = tmp_path / "link"
        link.symlink_to(home)
        put_file(home / ".claude" / "settings.json")
        r = run([link], home)
        assert (r.returncode, r.stderr) == (0, "")
        assert r.stdout.splitlines() == [str(home / ".claude" / "settings.json")]

    def test_home_symlinked_to_project_is_listed_once(self, dirs, tmp_path):
        home, _ = dirs
        link = tmp_path / "link"
        link.symlink_to(home)
        put_file(home / ".claude" / "settings.json")
        r = run([home], link)
        assert (r.returncode, r.stderr) == (0, "")
        # The first spelling seen wins: the user-scope line, through $HOME.
        assert r.stdout.splitlines() == [str(link / ".claude" / "settings.json")]

    def test_config_dir_replaces_home_claude(self, dirs, tmp_path):
        """With CLAUDE_CONFIG_DIR set, user settings and the user CLAUDE.md
        come from that directory; ~/.claude/settings.json is no longer user
        scope. The home directory's local-scope file keeps its place."""
        home, proj = dirs
        cfg = tmp_path / "config-dir"
        for p in user_candidates(home) + [cfg / "settings.json", cfg / "CLAUDE.md"]:
            put_file(p)
        r = run([proj], home, extra_env={"CLAUDE_CONFIG_DIR": f"{cfg}/"})
        assert (r.returncode, r.stderr) == (0, "")
        assert r.stdout.splitlines() == [str(cfg / "settings.json"),
                                         str(home / ".claude" / "settings.local.json"),
                                         str(cfg / "CLAUDE.md")]

    def test_config_dir_inside_the_project_is_listed_once(self, dirs):
        home, proj = dirs
        put_file(proj / ".claude" / "settings.json")
        r = run([proj], home, extra_env={"CLAUDE_CONFIG_DIR": str(proj / ".claude")})
        assert (r.returncode, r.stderr) == (0, "")
        assert r.stdout.splitlines() == [str(proj / ".claude" / "settings.json")]

    @pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root ignores directory modes")
    def test_unsearchable_project_dir_lists_user_scope(self, dirs):
        """A project directory that exists but cannot be entered must not stop
        the script: it still exits 0, quietly, with the user-scope files."""
        home, proj = dirs
        put_file(home / ".claude" / "settings.json")
        put_file(home / ".claude" / "CLAUDE.md")
        put_file(proj / "CLAUDE.md")
        proj.chmod(0o600)
        try:
            r = run([proj], home)
            trace = subprocess.run([BASH, "-x", str(SCRIPT), str(proj)],
                                   env={"HOME": str(home), "PATH": "/usr/bin:/bin"},
                                   capture_output=True, text=True, timeout=30).stderr
        finally:
            proj.chmod(0o755)
        assert (r.returncode, r.stderr) == (0, "")
        assert r.stdout.splitlines() == [str(home / ".claude" / "settings.json"),
                                         str(home / ".claude" / "CLAUDE.md")]
        # The project path is kept as given, not lost (which would probe "/").
        assert f"-f {proj}/CLAUDE.md" in trace

    def test_root_directories_never_double_the_slash(self):
        """A project or $HOME of "/" must yield "/CLAUDE.md", not "//CLAUDE.md".
        Nothing need exist under / for this: the xtrace shows every path the
        script tests."""
        r = subprocess.run([BASH, "-x", str(SCRIPT), "/"], env={"HOME": "/", "PATH": "/usr/bin:/bin"},
                           capture_output=True, text=True, timeout=30)
        assert r.returncode == 0, r.stderr
        assert "/CLAUDE.md" in r.stderr and "/.claude/settings.json" in r.stderr
        assert "//" not in r.stderr, [ln for ln in r.stderr.splitlines() if "//" in ln]

    def test_never_reads_contents(self, dirs):
        home, proj = dirs
        put_file(home / ".claude" / "CLAUDE.md")
        put_dir(proj / ".claude" / "agents")
        locked = proj / ".claude" / "settings.json"
        put_file(locked)
        locked.chmod(0)
        try:
            r = run([proj], home)
        finally:
            locked.chmod(0o644)
        assert r.returncode == 0 and r.stderr == ""
        assert SENTINEL not in r.stdout and "BeforeWidgetSpin" not in r.stdout
        # An unreadable file still exists, so it is still listed.
        assert str(locked) in r.stdout.splitlines()

    def test_early_closing_reader_is_quiet(self, dirs):
        home, proj = dirs
        for p in project_candidates(proj):
            put_file(p)
        r = subprocess.run(["bash", "-c", 'set -o pipefail; "$0" "$1" | head -n 1', str(SCRIPT), str(proj)],
                           env={"HOME": str(home), "PATH": "/usr/bin:/bin"},
                           capture_output=True, text=True, timeout=30)
        assert (r.returncode, r.stderr) == (0, "")
        assert r.stdout.splitlines() == [str(proj / ".claude" / "settings.json")]

    def test_closed_pipe_is_quiet(self, dirs):
        """Deterministic broken pipe: the reader is closed before the script
        starts, so every write fails. The script must still exit 0, quietly."""
        home, proj = dirs
        for p in project_candidates(proj):
            put_file(p)
        rfd, wfd = os.pipe()
        os.close(rfd)
        try:
            # restore_signals (the default) gives the child the default SIGPIPE
            # action, so only the script's own handling keeps it alive.
            p = subprocess.Popen([str(SCRIPT), str(proj)], stdout=wfd, stderr=subprocess.PIPE,
                                 env={"HOME": str(home), "PATH": "/usr/bin:/bin"}, text=True)
        finally:
            os.close(wfd)
        _, err = p.communicate(timeout=30)
        assert (p.returncode, err) == (0, "")


class TestReadsNothing:
    """Discovery checks existence only: it never opens a candidate file."""

    # Commands that could read a file; each is replaced by a shim that records
    # the call. The script must run none of them (it needs no external command).
    READERS = ["cat", "head", "tail", "less", "more", "jq", "sed", "awk", "gawk", "grep", "egrep",
               "od", "xxd", "hexdump", "strings", "cut", "tr", "wc", "sort", "uniq", "tee", "cp",
               "dd", "python", "python3", "perl", "ruby", "base64", "file", "stat", "readlink",
               "realpath", "dirname", "basename", "ls", "find", "git", "md5sum", "shasum", "cmp", "diff"]

    def test_runs_no_external_command(self, dirs, tmp_path):
        home, proj = dirs
        shims, log = tmp_path / "shims", tmp_path / "calls.log"
        shims.mkdir()
        for name in self.READERS:
            shim = shims / name
            shim.write_text(f'#!/bin/sh\necho "{name} $*" >> "{log}"\n')
            shim.chmod(0o755)
        files = user_candidates(home) + project_candidates(proj)
        for p in files:
            put_file(p)
        r = subprocess.run([BASH, str(SCRIPT), str(proj)],
                           env={"HOME": str(home), "PATH": str(shims)},
                           capture_output=True, text=True, timeout=30)
        assert (r.returncode, r.stderr) == (0, "")
        assert r.stdout.splitlines() == [str(p) for p in files]
        assert not log.exists(), log.read_text()

    def test_source_has_no_reading_construct(self):
        """No input redirection, no `read`, no sourcing: the builtins that
        could read a file without an external command."""
        code = []
        for line in SCRIPT.read_text().splitlines():
            line = re.sub(r"(^|\s)#.*$", "", line)  # comments; "${1##*/}" survives
            if line.strip():
                code.append(line)
        assert code, "comment stripping removed everything"
        body = "\n".join(code)
        assert "<" not in body
        for pattern in (r"\bread\b", r"\bsource\b", r"\bmapfile\b", r"\breadarray\b", r"(^|[\s;&|(])\.\s"):
            assert not re.search(pattern, body, re.M), pattern


class TestParents:
    """With --parents, the memory files Claude Code also loads from the folders
    above the project: CLAUDE.md, .claude/CLAUDE.md and CLAUDE.local.md, nearest
    folder first. The audit reads none of them; its Scope line names them."""

    @staticmethod
    def parents(proj, home, **kw):
        return run([proj, "--parents"], home, **kw)

    def test_default_output_is_unchanged_below_a_repository(self, dirs, tmp_path):
        home, _ = dirs
        repo = tmp_path / "repo"
        (repo / ".git").mkdir(parents=True)
        put_file(repo / "CLAUDE.md")
        proj = repo / "services" / "api"
        put_file(proj / ".claude" / "settings.json")
        r = run([proj], home)
        assert (r.returncode, r.stderr) == (0, "")
        assert r.stdout.splitlines() == [str(proj / ".claude" / "settings.json")]

    def test_every_memory_file_above_nearest_first(self, dirs, tmp_path):
        home, _ = dirs
        top, mid = tmp_path / "top", tmp_path / "top" / "mid"
        proj = mid / "proj"
        expected = [mid / "CLAUDE.md", mid / ".claude" / "CLAUDE.md", mid / "CLAUDE.local.md",
                    top / "CLAUDE.local.md"]
        for p in expected + [proj / "CLAUDE.md", proj / "CLAUDE.local.md"]:
            put_file(p)
        r = self.parents(proj, home)
        assert (r.returncode, r.stderr) == (0, "")
        assert under(r.stdout, tmp_path) == [str(p.resolve()) for p in expected]

    def test_nothing_above_prints_nothing(self, dirs, tmp_path):
        home, proj = dirs
        put_file(proj / "CLAUDE.md")
        r = self.parents(proj, home)
        assert (r.returncode, r.stderr, under(r.stdout, tmp_path)) == (0, "", [])

    @pytest.mark.parametrize("config_dir", [False, True])
    def test_user_memory_is_not_a_parent(self, tmp_path, config_dir):
        """Only the user memory file the main mode lists is skipped; with
        CLAUDE_CONFIG_DIR set, ~/.claude/CLAUDE.md is a parent file like any other."""
        home = tmp_path / "home"
        proj = home / "work" / "proj"
        proj.mkdir(parents=True)
        put_file(home / ".claude" / "CLAUDE.md")
        put_file(home / "CLAUDE.md")
        env = {}
        expected = [home / "CLAUDE.md"]
        if config_dir:
            env["CLAUDE_CONFIG_DIR"] = str(home / "work" / ".claude")
            put_file(home / "work" / ".claude" / "CLAUDE.md")
            expected.append(home / ".claude" / "CLAUDE.md")
        r = self.parents(proj, home, extra_env=env)
        assert (r.returncode, r.stderr) == (0, "")
        assert under(r.stdout, tmp_path) == [str(p.resolve()) for p in expected]

    @pytest.mark.parametrize("config_dir", [False, True])
    def test_home_memory_file_is_listed_by_exactly_one_mode(self, tmp_path, config_dir):
        """CLAUDE_CONFIG_DIR elsewhere once hid ~/.claude/CLAUDE.md from both modes."""
        home, other = tmp_path / "home", tmp_path / "other"
        proj = home / "work" / "proj"
        proj.mkdir(parents=True)
        memory = home / ".claude" / "CLAUDE.md"
        put_file(memory)
        put_file(other / "CLAUDE.md")
        env = {"CLAUDE_CONFIG_DIR": str(other)} if config_dir else {}
        main = run([proj], home, extra_env=env)
        above = self.parents(proj, home, extra_env=env)
        assert (main.returncode, above.returncode) == (0, 0)
        found = [mode for mode, r in (("main", main), ("parents", above))
                 if str(memory) in r.stdout.splitlines()
                 or str(memory.resolve()) in r.stdout.splitlines()]
        assert found == (["parents"] if config_dir else ["main"])

    def test_walks_the_physical_path(self, dirs, tmp_path):
        home, _ = dirs
        real = tmp_path / "real" / "proj"
        real.mkdir(parents=True)
        put_file(tmp_path / "real" / "CLAUDE.md")
        put_file(tmp_path / "links" / "CLAUDE.md")
        (tmp_path / "links" / "proj").symlink_to(real)
        r = self.parents(tmp_path / "links" / "proj", home)
        assert under(r.stdout, tmp_path) == [str((tmp_path / "real" / "CLAUDE.md").resolve())]

    def test_names_with_spaces_and_accents(self, dirs, tmp_path):
        home, _ = dirs
        top = tmp_path / "work area" / "\u00e9quipe repo"
        proj = top / "packages" / "caf\u00e9 cr\u00e8me app"
        proj.mkdir(parents=True)
        put_file(top / "CLAUDE.md")
        r = self.parents(proj, home)
        assert under(r.stdout, tmp_path) == [str((top / "CLAUDE.md").resolve())]

    def test_kind_must_match(self, dirs, tmp_path):
        home, proj = dirs
        (tmp_path / "CLAUDE.md").mkdir()
        r = self.parents(proj, home)
        assert (r.returncode, under(r.stdout, tmp_path)) == (0, [])

    def test_root_and_missing_projects_print_nothing(self, dirs):
        home, proj = dirs
        for target in ("/", proj / "does-not-exist"):
            r = self.parents(target, home)
            assert (r.returncode, r.stdout, r.stderr) == (0, "", ""), target

    def test_parent_status_disambiguates_empty_and_unavailable(self, dirs):
        home, proj = dirs
        for target, status in [("/", "complete"), (proj / "missing", "unavailable")]:
            r = run([target, "--parents", "--status"], home)
            assert (r.returncode, r.stdout, r.stderr) == (0, f"parent discovery: {status}\n", "")

    @pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root ignores directory modes")
    def test_inaccessible_parent_config_keeps_visible_paths(self, dirs, tmp_path):
        home, proj = dirs
        put_file(tmp_path / "CLAUDE.md")
        put_file(tmp_path / ".claude" / "CLAUDE.md")
        (tmp_path / ".claude").chmod(0o600)
        try:
            legacy = self.parents(proj, home)
            r = run([proj, "--parents", "--status"], home)
        finally:
            (tmp_path / ".claude").chmod(0o700)
        assert (r.returncode, r.stderr) == (0, "")
        assert r.stdout == legacy.stdout + "parent discovery: incomplete\n"
        assert under(r.stdout, tmp_path) == [str((tmp_path / "CLAUDE.md").resolve())]
        assert SENTINEL not in r.stdout

    def test_default_project_is_the_working_directory(self, dirs, tmp_path):
        home, proj = dirs
        put_file(tmp_path / "CLAUDE.md")
        r = run([".", "--parents"], home, cwd=proj)
        assert under(r.stdout, tmp_path) == [str((tmp_path / "CLAUDE.md").resolve())]

    def test_a_lone_flag_is_still_a_project_name(self, dirs, tmp_path):
        """Only a second argument selects the mode, so a folder named
        --parents is still a project like "-" or "--help"."""
        home, _ = dirs
        put_file(tmp_path / "--parents" / ".mcp.json")
        put_file(tmp_path / "CLAUDE.md")
        r = run(["--parents"], home, cwd=tmp_path)
        assert (r.returncode, r.stderr) == (0, "")
        assert r.stdout.splitlines() == [str(tmp_path / "--parents" / ".mcp.json")]

    def test_runs_no_external_command(self, dirs, tmp_path):
        home, _ = dirs
        proj = tmp_path / "top" / "proj"
        proj.mkdir(parents=True)
        put_file(tmp_path / "top" / "CLAUDE.md")
        shims, log = tmp_path / "shims", tmp_path / "calls.log"
        shims.mkdir()
        for name in TestReadsNothing.READERS:
            shim = shims / name
            shim.write_text(f'#!/bin/sh\necho "{name} $*" >> "{log}"\n')
            shim.chmod(0o755)
        r = subprocess.run([BASH, str(SCRIPT), str(proj), "--parents"],
                           env={"HOME": str(home), "PATH": str(shims)},
                           capture_output=True, text=True, timeout=30)
        assert (r.returncode, r.stderr) == (0, "")
        assert under(r.stdout, tmp_path) == [str((tmp_path / "top" / "CLAUDE.md").resolve())]
        assert not log.exists(), log.read_text()


class TestSkillWiring:
    """The audit skill quotes a command that runs and names the shipped agent."""

    def quoted_command(self, parents=False):
        cmds = re.findall(r"^bash (~/\.claude-code-docs/\S*discover-config\.sh.*)$", SKILL.read_text(), re.M)
        cmds = [c for c in cmds if c.endswith(" --parents --status") == parents]
        assert len(cmds) == 1, cmds
        return cmds[0]

    def test_quoted_command_runs(self, dirs, tmp_path):
        home, proj = dirs
        root = tmp_path / "docs-root"
        root.mkdir()
        (root / "plugin").symlink_to(ROOT / "plugin")
        put_file(home / ".claude" / "settings.json")
        put_file(proj / ".mcp.json")
        cmd = self.quoted_command().replace("~/.claude-code-docs", str(root))
        cmd = cmd.replace("'<project-dir>'", '"$1"')
        r = subprocess.run(["bash", "-c", f"bash {cmd}", "_", str(proj)],
                           env={"HOME": str(home), "PATH": "/usr/bin:/bin"},
                           capture_output=True, text=True, timeout=30)
        assert r.returncode == 0, r.stderr
        assert r.stdout.splitlines() == [str(home / ".claude" / "settings.json"), str(proj / ".mcp.json")]

    def test_quoted_parents_command_runs(self, dirs, tmp_path):
        home, proj = dirs
        root = tmp_path / "docs-root"
        root.mkdir()
        (root / "plugin").symlink_to(ROOT / "plugin")
        put_file(tmp_path / "CLAUDE.md")
        put_file(proj / "CLAUDE.md")
        cmd = self.quoted_command(parents=True).replace("~/.claude-code-docs", str(root))
        cmd = cmd.replace("'<project-dir>'", '"$1"')
        r = subprocess.run(["bash", "-c", f"bash {cmd}", "_", str(proj)],
                           env={"HOME": str(home), "PATH": "/usr/bin:/bin"},
                           capture_output=True, text=True, timeout=30)
        assert (r.returncode, r.stderr) == (0, "")
        assert under(r.stdout, tmp_path) == [str((tmp_path / "CLAUDE.md").resolve())]
        assert r.stdout.splitlines()[-1] in ("parent discovery: complete", "parent discovery: incomplete")
        assert SENTINEL not in r.stdout

    def config_dir_line(self):
        blocks = re.findall(r'```bash\n(d="\$\{CLAUDE_CONFIG_DIR:-.*?)```', SKILL.read_text(), re.S)
        assert len(blocks) == 1, blocks
        return blocks[0]

    def test_config_dir_line_prints_nothing_without_home(self, tmp_path):
        r = subprocess.run([BASH, "-c", self.config_dir_line()], env={"PATH": "/usr/bin:/bin"},
                           cwd=tmp_path, capture_output=True, text=True, timeout=30)
        assert (r.returncode, r.stdout, r.stderr) == (0, "", "")

    def test_config_dir_line_with_root_home_has_no_double_slash(self, tmp_path):
        """HOME=/ must give /.claude, the spelling the script probes, not //.claude."""
        r = subprocess.run([BASH, "-c", self.config_dir_line()], env={"HOME": "/", "PATH": "/usr/bin:/bin"},
                           cwd=tmp_path, capture_output=True, text=True, timeout=30)
        assert r.returncode == 0, r.stderr
        assert r.stdout in ("/.claude\n",), r.stdout
        trace = subprocess.run([BASH, "-x", str(SCRIPT), str(tmp_path)], env={"HOME": "/", "PATH": "/usr/bin:/bin"},
                               capture_output=True, text=True, timeout=30).stderr
        assert "/.claude/settings.json" in trace and "//.claude" not in trace

    @pytest.mark.parametrize("case", ["default", "relative-with-cdpath", "trailing-slash", "missing", "dash",
                                      "double-slash"])
    def test_config_dir_line_matches_the_script(self, dirs, tmp_path, case):
        """The skill hands the auditor the configuration directory; it must be
        spelled the way discover-config.sh spells the paths it lists."""
        home, proj = dirs
        work = tmp_path / "work"
        work.mkdir()
        env = {"HOME": str(home), "PATH": "/usr/bin:/bin"}
        if case == "default":
            cfg = home / ".claude"
        elif case == "relative-with-cdpath":
            decoy = tmp_path / "decoy"
            (decoy / "rel").mkdir(parents=True)
            cfg = work / "rel"
            env.update(CLAUDE_CONFIG_DIR="rel", CDPATH=str(decoy))
        elif case == "trailing-slash":
            cfg = tmp_path / "cfg"
            env.update(CLAUDE_CONFIG_DIR=f"{cfg}/")
        elif case == "double-slash":
            cfg = tmp_path / "cfg2"
            env.update(CLAUDE_CONFIG_DIR=f"/{cfg}")  # "//tmp/...": cd and pwd keep a leading //
        elif case == "dash":
            cfg = work / "-"  # "cd -" would mean $OLDPWD
            env.update(CLAUDE_CONFIG_DIR="-", OLDPWD=str(tmp_path))
        else:
            cfg = tmp_path / "no-such-cfg"
            env.update(CLAUDE_CONFIG_DIR=f"{cfg}/")
        if case != "missing":
            put_file(cfg / "settings.json")
        printed = subprocess.run([BASH, "-c", self.config_dir_line()], env=env, cwd=work,
                                 capture_output=True, text=True, timeout=30)
        assert printed.returncode == 0, printed.stderr
        if case == "missing":
            assert printed.stdout == f"{cfg}\n"
            return
        listed = subprocess.run([BASH, str(SCRIPT), str(proj)], env=env, cwd=work,
                                capture_output=True, text=True, timeout=30).stdout.splitlines()
        assert listed and listed[0] == f"{printed.stdout.rstrip(chr(10))}/settings.json", (listed, printed.stdout)
        assert printed.stdout == f"{cfg}\n"

    @pytest.mark.skipif(not shutil.which("git"), reason="requires git")
    def test_git_layout_check_tells_the_cases_apart(self, tmp_path):
        """The skill's git command must separate a repository root, a
        subdirectory, and a linked worktree as its prose says, and must not
        call a submodule or a separate-git-dir repository a worktree."""
        line = re.findall(r"^(git -C '<project-dir>' rev-parse .*)$", SKILL.read_text(), re.M)
        assert len(line) == 1, line
        env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "GIT_CONFIG_NOSYSTEM": "1"}
        git = lambda *a, cwd=None: subprocess.run(["git", *a], cwd=cwd, env=env, check=True,
                                                   capture_output=True, text=True)
        repo = tmp_path / "repo"
        git("init", "-q", str(repo))
        git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q",
            "--allow-empty", "-m", "placeholder", cwd=repo)
        (repo / "sub").mkdir()
        git("worktree", "add", "-q", str(tmp_path / "wt"), cwd=repo)
        sup = tmp_path / "super"
        git("init", "-q", str(sup))
        git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q",
            "--allow-empty", "-m", "placeholder", cwd=sup)
        git("-c", "protocol.file.allow=always", "submodule", "add", "-q", str(repo), "child", cwd=sup)
        git("init", "-q", f"--separate-git-dir={tmp_path / 'sepgit'}", str(tmp_path / "sep"))

        def probe(d):
            r = subprocess.run([BASH, "-c", line[0].replace("'<project-dir>'", '"$1"'), "_", str(d)],
                               env=env, capture_output=True, text=True, timeout=30)
            assert r.returncode == 0, r.stderr
            top, git_dir, common = r.stdout.splitlines()
            physical = str(Path(d).resolve())
            return top != physical, git_dir != common

        assert probe(repo) == (False, False)              # repository root
        assert probe(repo / "sub") == (True, False)       # subdirectory
        assert probe(tmp_path / "wt") == (False, True)    # linked worktree
        assert probe(sup / "child") == (False, False)     # submodule
        assert probe(tmp_path / "sep") == (False, False)  # separate git dir


def sq(value):
    """A value written the skill's way: in single quotes, a ' inside as '\\''."""
    return "'" + value.replace("'", "'\\''") + "'"


# Names that would run a command if a template put them in double quotes.
HOSTILE_NAMES = ["proj $(touch PWNED) x", "proj `touch PWNED` x", "it's $HOME"]


class TestSkillQuotesThePath:
    """The audit skill writes the project path in single quotes, so a name
    holding $( ), backticks, $VAR or a ' reaches each command unchanged."""

    def skill_commands(self):
        text = SKILL.read_text()
        cmds = re.findall(r"^((?:bash ~/\.claude-code-docs/\S*discover-config\.sh|git -C) '<project-dir>'.*)$", text, re.M)
        cmds += re.findall(r"`(\[ -d '<project-dir>' \])`", text)
        cmds += re.findall(r"`(cd '<project-dir>' && pwd -P)`", text)
        assert len(cmds) == 6, cmds
        return cmds

    @pytest.mark.parametrize("name", HOSTILE_NAMES)
    def test_every_command_takes_the_name_literally(self, tmp_path, name):
        home, proj = tmp_path / "home", tmp_path / name
        home.mkdir()
        put_file(proj / ".mcp.json")
        put_file(tmp_path / "CLAUDE.md")
        root = tmp_path / "docs-root"
        root.mkdir()
        (root / "plugin").symlink_to(ROOT / "plugin")
        env = {"HOME": str(home), "PATH": "/usr/bin:/bin", "GIT_CEILING_DIRECTORIES": str(tmp_path)}
        for cmd in self.skill_commands():
            filled = cmd.replace("~/.claude-code-docs", str(root)).replace("'<project-dir>'", sq(str(proj)))
            filled = filled.replace("'<path-1>' '<path-2>'", sq(str(proj / ".mcp.json")))
            r = subprocess.run([BASH, "-c", filled], env=env, cwd=tmp_path, capture_output=True, text=True,
                               timeout=30)
            if cmd.endswith(" --parents --status"):
                assert under(r.stdout, tmp_path) == [str((tmp_path / "CLAUDE.md").resolve())], (filled, r.stderr)
            elif "discover-config.sh" in cmd:
                assert r.stdout.splitlines() == [str(proj / ".mcp.json")], (filled, r.stderr)
            elif cmd.startswith(("[ -d", "cd ")):
                assert r.returncode == 0, (filled, r.stderr)
            assert not (tmp_path / "PWNED").exists(), filled
        assert not list(tmp_path.rglob("PWNED"))

    def test_a_tilde_path_is_printed_then_written_in_full(self):
        text = " ".join(SKILL.read_text().split())
        assert "write a path in single quotes, so the shell expands nothing in it" in text
        assert "first print your home directory with `printf '%s\\n' \"$HOME\"`" in text
        assert "neither `~` nor `$HOME` expands inside single quotes" in text


class TestStaleCloneCheck:
    """An upgraded plugin can run with a docs clone that could not update and
    lacks the discovery script; the skill stops before the auditor starts."""

    def command(self):
        blocks = re.findall(r"```bash\n(jq -rn --slurpfile p .*?)\n```", SKILL.read_text(), re.S)
        assert len(blocks) == 1, blocks
        return blocks[0]

    def run_check(self, tmp_path, plugin_version, clone_version, script=True):
        home, plugin = tmp_path / "home", tmp_path / "installed-plugin"
        (plugin / ".claude-plugin").mkdir(parents=True)
        (plugin / ".claude-plugin" / "plugin.json").write_text(json.dumps({"version": plugin_version}))
        meta = home / ".claude-code-docs" / "plugin" / ".claude-plugin"
        meta.mkdir(parents=True)
        meta_json = {"version": clone_version} if clone_version else {}
        (meta / "plugin.json").write_text(json.dumps(meta_json))
        if script:
            put_file(home / ".claude-code-docs" / "plugin" / "skills" / "claude-docs-audit" / "scripts"
                     / "discover-config.sh", "")
        cmd = self.command().replace("${CLAUDE_PLUGIN_ROOT}", str(plugin))
        # The jq the skipif found, not whichever one /usr/bin holds.
        path = os.pathsep.join([os.path.dirname(shutil.which("jq") or "/usr/bin/jq"), "/usr/bin", "/bin"])
        return subprocess.run([BASH, "-c", cmd], env={"HOME": str(home), "PATH": path},
                              capture_output=True, text=True, timeout=30)

    @pytest.mark.skipif(not shutil.which("jq"), reason="requires jq")
    @pytest.mark.parametrize("plugin_version,clone_version,script,older", [
        ("3.0.0", "2.0.3", False, True),   # the 2.0.3 clone an offline session kept
        ("3.1.0", "3.0.0", True, True),
        ("3.10.0", "3.9.0", True, True),   # numeric, not text, order
        ("3.0.0", None, True, True),       # a clone plugin.json with no version
        ("3.0.0", "3.0.0", True, False),
        ("3.0.0", "3.0.1", True, False),   # the clone may run ahead of the plugin
    ])
    def test_reports_an_older_clone(self, tmp_path, plugin_version, clone_version, script, older):
        r = self.run_check(tmp_path, plugin_version, clone_version, script)
        assert ("docs clone is older" in r.stdout) is older, (r.stdout, r.stderr)
        if not script:
            assert "discover-config.sh is missing" in r.stdout

    def test_skill_stops_before_the_auditor(self):
        text = " ".join(SKILL.read_text().split())
        step1 = text.split("## Step 1:", 1)[1].split("## Step 2:", 1)[0]
        assert "${CLAUDE_PLUGIN_ROOT}/.claude-plugin/plugin.json" in step1
        assert "If the output says `docs clone is older`" in step1
        assert "Only the words `docs clone is older` stop the audit" in step1
        assert "go on to Step 2" in step1
        assert "Then stop. Do not run a copy of the discovery script from anywhere else" in step1
        assert "do not start the auditor" in step1
