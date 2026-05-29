from reviewer.repo_config import RepoConfig, load_repo_config


def test_empty_returns_defaults():
    cfg = load_repo_config(None)
    assert cfg == RepoConfig()
    assert load_repo_config("   ") == RepoConfig()


def test_parses_valid_config():
    text = """
    min_severity: major
    max_files: 40
    instructions: |
      Focus on security and money rounding.
    path_filters:
      - "src/**/*.py"
      - "!**/migrations/**"
    """
    cfg = load_repo_config(text)
    assert cfg.min_severity == "major"
    assert cfg.max_files == 40
    assert "security" in cfg.instructions
    assert cfg.path_filters == ["src/**/*.py", "!**/migrations/**"]


def test_invalid_min_severity_falls_back_to_defaults():
    cfg = load_repo_config("min_severity: bogus")
    assert cfg == RepoConfig()


def test_non_mapping_yaml_falls_back():
    assert load_repo_config("- just\n- a\n- list") == RepoConfig()


def test_unknown_keys_ignored():
    cfg = load_repo_config("nonsense_key: 1\nmin_severity: minor")
    assert cfg.min_severity == "minor"
