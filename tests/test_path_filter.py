from reviewer.path_filter import PathFilter, _translate


def test_no_rules_allows_everything():
    pf = PathFilter([])
    assert pf.check("any/file.py") is True


def test_exclusion_only():
    pf = PathFilter(["!**/*.lock", "!**/dist/**"])
    assert pf.check("src/app.py") is True
    assert pf.check("poetry.lock") is False
    assert pf.check("a/b/poetry.lock") is False
    assert pf.check("frontend/dist/bundle.js") is False


def test_inclusion_restricts():
    pf = PathFilter(["src/**/*.py"])
    assert pf.check("src/pkg/mod.py") is True
    assert pf.check("src/mod.py") is True
    assert pf.check("tests/test_mod.py") is False
    assert pf.check("README.md") is False


def test_inclusion_and_exclusion_combined():
    pf = PathFilter(["src/**/*.py", "!**/migrations/**"])
    assert pf.check("src/app/models.py") is True
    assert pf.check("src/app/migrations/0001.py") is False


def test_windows_paths_normalized():
    pf = PathFilter(["!**/dist/**"])
    assert pf.check("frontend\\dist\\bundle.js") is False


def test_double_star_matches_zero_segments():
    # '**/*.py' should match a top-level file too.
    pat = _translate("**/*.py")
    assert pat.match("a.py")
    assert pat.match("a/b/c.py")
    assert not pat.match("a/b/c.txt")


def test_single_star_does_not_cross_slash():
    pat = _translate("src/*.py")
    assert pat.match("src/a.py")
    assert not pat.match("src/sub/a.py")
