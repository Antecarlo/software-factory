from factory_lib import deep_merge, glob_to_regex, matches_entry, matches_glob, sanitize


def test_glob_star_does_not_cross_slash():
    assert matches_glob("docs/tasks/t1/spec.md", ["docs/tasks/*/spec.md"])
    assert not matches_glob("docs/tasks/a/b/spec.md", ["docs/tasks/*/spec.md"])


def test_glob_double_star():
    assert matches_glob("a/b/c.test.ts", ["**/*.test.*"])
    assert matches_glob("c.test.ts", ["**/*.test.*"])
    assert matches_glob("src/db/migrations/001.sql", ["**/migrations/**"])
    assert not matches_glob("src/db/other/001.sql", ["**/migrations/**"])


def test_glob_regex_escapes_dots():
    assert not glob_to_regex("factory.json").match("factoryxjson")


def test_matches_entry_prefix_and_glob():
    entries = ["docs/decisions/", "factory.json", ".factory/"]
    assert matches_entry("docs/decisions/0001.md", entries)
    assert matches_entry("factory.json", entries)
    assert matches_entry(".factory/verify.py", entries)
    assert not matches_entry("docs/decisions.md", entries)


def test_deep_merge_replaces_lists():
    merged = deep_merge({"a": {"b": [1, 2], "c": 1}}, {"a": {"b": [3]}})
    assert merged == {"a": {"b": [3], "c": 1}}


def test_sanitize():
    assert sanitize("Task/My Feature_1") == "task-my-feature-1"
    assert sanitize("///") == "workspace"
