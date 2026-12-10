import os
import re

import pytest

from generate import copy_scripts as copy_resolved, resolve_scripts


def copy_scripts(paths, config_dir, output):
    return copy_resolved(resolve_scripts(paths, config_dir), config_dir, output)


def make_config_dir(tmp_path):
    config_dir = tmp_path / "project"
    (config_dir / "js").mkdir(parents=True)
    (config_dir / "batch.js").write_text('import "./js/table.js";\n')
    (config_dir / "js" / "table.js").write_text("export {};\n")
    output = tmp_path / "out"
    output.mkdir()
    return config_dir, output


def test_copies_scripts_keeping_relative_paths(tmp_path):
    config_dir, output = make_config_dir(tmp_path)

    urls = copy_scripts(["batch.js", "js/table.js", "batch.js"], str(config_dir), str(output))

    assert list(urls) == ["batch.js", "js/table.js"]
    match = re.fullmatch(r"(scripts\.[0-9a-f]{12})/batch\.js", urls["batch.js"])
    assert match
    scripts_dir = match.group(1)
    assert urls["js/table.js"] == f"{scripts_dir}/js/table.js"
    assert (output / scripts_dir / "batch.js").read_text() == 'import "./js/table.js";\n'
    assert (output / scripts_dir / "js" / "table.js").read_text() == "export {};\n"


def test_directory_name_changes_with_contents_and_old_ones_are_removed(tmp_path):
    config_dir, output = make_config_dir(tmp_path)
    unrelated = output / "static.abc"
    unrelated.mkdir()

    first = copy_scripts(["batch.js"], str(config_dir), str(output))["batch.js"]
    assert copy_scripts(["batch.js"], str(config_dir), str(output))["batch.js"] == first

    (config_dir / "batch.js").write_text("// changed\n")
    second = copy_scripts(["batch.js"], str(config_dir), str(output))["batch.js"]
    assert second != first
    assert not (output / first.split("/")[0]).exists()
    assert (output / second).exists()
    assert unrelated.exists()

    assert copy_scripts([], str(config_dir), str(output)) == {}
    assert not any(p.name.startswith("scripts.") for p in output.iterdir())


def test_urls_are_quoted(tmp_path):
    config_dir, output = make_config_dir(tmp_path)
    (config_dir / "my batch.js").write_text("")

    url = copy_scripts(["my batch.js"], str(config_dir), str(output))["my batch.js"]

    assert url.endswith("/my%20batch.js")


def test_scripts_outside_the_config_directory_are_rejected(tmp_path):
    config_dir, output = make_config_dir(tmp_path)
    (tmp_path / "secret.js").write_text("")

    with pytest.raises(SystemExit, match="inside the configuration file's directory"):
        copy_scripts(["../secret.js"], str(config_dir), str(output))
    with pytest.raises(SystemExit, match="inside the configuration file's directory"):
        copy_scripts([str(tmp_path / "secret.js")], str(config_dir), str(output))


def test_missing_scripts_are_reported(tmp_path):
    config_dir, output = make_config_dir(tmp_path)

    with pytest.raises(SystemExit, match="not found"):
        copy_scripts(["nope.js"], str(config_dir), str(output))


def test_bare_config_directory(tmp_path, monkeypatch):
    config_dir, output = make_config_dir(tmp_path)
    monkeypatch.chdir(config_dir)

    urls = copy_scripts(["batch.js"], "", str(output))

    assert urls["batch.js"].endswith("/batch.js")


def test_resolving_checks_paths_without_writing(tmp_path):
    config_dir, output = make_config_dir(tmp_path)
    (output / "scripts.old").mkdir()

    assert resolve_scripts(["batch.js", "./js/table.js"], str(config_dir)) == {
        "batch.js": "batch.js",
        "./js/table.js": os.path.join("js", "table.js"),
    }
    with pytest.raises(SystemExit, match="not found"):
        resolve_scripts(["batch.js", "nope.js"], str(config_dir))
    assert (output / "scripts.old").exists()
