"""CLI commands (MF-025 to MF-027) and their help, errors, and exit codes (MF-030)."""

import ast
import json
import re

import pytest

from mlops_platform.cli import main
from mlops_platform.config import load_config


def run_cli(capsys, *args):
    """Run the CLI; return (exit code, stdout, stderr without ANSI codes)."""
    try:
        code = main(list(args))
    except SystemExit as exc:
        code = exc.code
    captured = capsys.readouterr()
    strip = re.compile(r"\x1b\[[0-9;]*m")
    return code, strip.sub("", captured.out), strip.sub("", captured.err)


def json_out(capsys, *args):
    code, out, err = run_cli(capsys, *args, "--output", "json")
    assert code == 0, err
    return json.loads(out)


@pytest.fixture
def trained_runs(capsys, project_config_path):
    data = json_out(capsys, "train", "--config", str(project_config_path))
    return project_config_path, data["runs"]


# ------------------------------------------------------------- init (MF-025)


def test_init_creates_valid_project_files(tmp_path, capsys):
    target = tmp_path / "churn-demo"

    code, out, _ = run_cli(capsys, "init", str(target))

    assert code == 0
    assert "Created" in out
    config = load_config(target / "mlops.yaml")
    assert config.project.name == "churn-demo"
    assert config.registry.model_name == "churn-demo-classifier"
    assert config.dataset.path == (target / "data/iranian_churn.csv").resolve()
    train_source = (target / "train.py").read_text()
    ast.parse(train_source)
    assert "run_training" in train_source
    requirements = (target / "requirements.txt").read_text()
    assert "mlops-platform==0.1.0" in requirements
    assert "scikit-learn==" in requirements


def test_init_refuses_to_overwrite_without_force(tmp_path, capsys):
    run_cli(capsys, "init", str(tmp_path), "--name", "first")

    code, _, err = run_cli(capsys, "init", str(tmp_path), "--name", "second")
    assert code == 2
    assert "--force" in err and "project_exists" in err
    assert load_config(tmp_path / "mlops.yaml").project.name == "first"

    code, _, _ = run_cli(capsys, "init", str(tmp_path), "--name", "second", "--force")
    assert code == 0
    assert load_config(tmp_path / "mlops.yaml").project.name == "second"


def test_init_rejects_invalid_project_name(tmp_path, capsys):
    code, _, err = run_cli(capsys, "init", str(tmp_path), "--name", "bad name!")
    assert code == 2
    assert "letters, numbers" in err


# ------------------------------------------------------------ train (MF-026)


def test_train_reports_run_ids_and_metrics(capsys, project_config_path):
    code, out, _ = run_cli(capsys, "train", "-c", str(project_config_path))

    assert code == 0
    assert "Trained 2 model(s)" in out
    assert re.search(r"logistic_regression\s+run [0-9a-f]{32}", out)
    assert "test_roc_auc=" in out


def test_train_seed_override_is_logged(capsys, project_config_path):
    data = json_out(capsys, "train", "-c", str(project_config_path), "--seed", "3")
    run_id = data["runs"][0]["run_id"]

    details = json_out(capsys, "runs", "show", run_id, "-c", str(project_config_path))
    assert details["params"]["random_seed"] == "3"


def test_train_reports_unreachable_tracking_server(capsys, project_config_path):
    code, _, err = run_cli(
        capsys,
        "train",
        "-c",
        str(project_config_path),
        "--tracking-uri",
        "http://127.0.0.1:9",
    )
    assert code == 3
    assert "Cannot reach the MLflow tracking server" in err
    assert "service_unavailable" in err


def test_train_reports_invalid_config_and_data(tmp_path, capsys, project_config_path):
    bad_config = tmp_path / "bad.yaml"
    bad_config.write_text("schema_version: 2\n")
    code, _, err = run_cli(capsys, "train", "-c", str(bad_config))
    assert code == 2 and "invalid_configuration" in err

    (tmp_path / "churn.csv").write_text("Churn\n1\n")
    code, _, err = run_cli(capsys, "train", "-c", str(project_config_path))
    assert code == 2 and "missing required columns" in err


# -------------------------------------------------- runs and models (MF-027)


def test_runs_list_and_show(capsys, trained_runs):
    config_path, runs = trained_runs

    listed = json_out(capsys, "runs", "list", "-c", str(config_path))
    assert {r["run_id"] for r in listed} == {r["run_id"] for r in runs}

    code, out, _ = run_cli(capsys, "runs", "list", "-c", str(config_path))
    assert code == 0 and "test_roc_auc" in out.splitlines()[0]

    code, out, _ = run_cli(
        capsys, "runs", "show", runs[0]["run_id"], "-c", str(config_path)
    )
    assert code == 0
    assert "Status: FINISHED" in out
    assert "dataset_sha256:" in out
    assert "evaluation" in out


def test_models_register_list_show_and_promote(capsys, trained_runs):
    config_path, runs = trained_runs
    cfg = ["-c", str(config_path)]

    registered = json_out(capsys, "models", "register", runs[0]["run_id"], *cfg)
    assert registered == {
        **registered,
        "name": "test-churn",
        "version": "1",
        "source_run_id": runs[0]["run_id"],
    }

    code, out, _ = run_cli(capsys, "models", "promote", "test-churn", "1", *cfg)
    assert code == 0 and "is now champion" in out

    models = json_out(capsys, "models", "list", *cfg)
    assert models[0]["aliases"] == {"challenger": "1", "champion": "1"}

    shown = json_out(
        capsys, "models", "show", "test-churn", "--alias", "champion", *cfg
    )
    assert shown[0]["version"] == "1"
    assert shown[0]["source_run_id"] == runs[0]["run_id"]
    code, out, _ = run_cli(capsys, "models", "show", "test-churn", *cfg)
    assert code == 0 and "source run:" in out


def test_failed_quality_gate_exits_4_and_keeps_champion(capsys, trained_runs):
    config_path, runs = trained_runs
    config_path.write_text(
        config_path.read_text()
        + "quality_gates:\n  min_metrics:\n    test_roc_auc: 0.9999\n"
    )
    cfg = ["-c", str(config_path)]
    json_out(capsys, "models", "register", runs[0]["run_id"], *cfg)

    code, _, err = run_cli(capsys, "models", "promote", "test-churn", "1", *cfg)

    assert code == 4
    assert "FAIL min:test_roc_auc" in err
    assert "quality_gate_failed" in err
    code, _, err = run_cli(
        capsys, "models", "show", "test-churn", "--alias", "champion", *cfg
    )
    assert code == 5


def test_unknown_run_and_model_exit_5(capsys, trained_runs):
    config_path, _ = trained_runs
    cfg = ["-c", str(config_path)]

    assert run_cli(capsys, "runs", "show", "0" * 32, *cfg)[0] == 5
    assert run_cli(capsys, "models", "register", "0" * 32, *cfg)[0] == 5
    assert run_cli(capsys, "models", "show", "missing-model", "1", *cfg)[0] == 5


# --------------------------------------------- help and usage errors (MF-030)


@pytest.mark.parametrize(
    "command",
    [
        [],
        ["init"],
        ["train"],
        ["runs", "list"],
        ["runs", "show"],
        ["models", "register"],
        ["models", "promote"],
        ["models", "show"],
        ["deploy"],
        ["deployments", "status"],
        ["predict"],
        ["serve"],
        ["api"],
    ],
)
def test_every_command_has_help_with_examples(capsys, command):
    code, out, _ = run_cli(capsys, *command, "--help")
    assert code == 0
    assert "Usage: mlops" in out
    assert "Examples" in out and "$ mlops" in out


def test_usage_errors_exit_2(capsys):
    assert run_cli(capsys, "train", "--seed", "-1")[0] == 2
    assert run_cli(capsys, "train", "--output", "xml")[0] == 2
    assert run_cli(capsys, "models", "register")[0] == 2
    assert run_cli(capsys, "no-such-command")[0] == 2


def test_version_and_alias_together_are_rejected(capsys, project_config_path):
    code, _, err = run_cli(
        capsys,
        "models",
        "show",
        "m",
        "1",
        "--alias",
        "champion",
        "-c",
        str(project_config_path),
    )
    assert code == 2 and "not both" in err


# ------------------------------------- deploy, status, predict (MF-036)


@pytest.fixture
def fake_runtime(monkeypatch, tmp_path, registered_models):
    from tests.fakes import InProcessBackend

    uri, _ = registered_models
    backend = InProcessBackend(uri)
    monkeypatch.setenv("MLOPS_HOME", str(tmp_path / "home"))
    monkeypatch.setattr("mlops_platform.deployments.DockerBackend", lambda: backend)
    monkeypatch.setattr("mlops_platform.deployments._get_json", backend.call)
    monkeypatch.setattr(
        "mlops_platform.deployments._post_json",
        lambda url, payload: backend.call(url, payload),
    )
    return backend


def test_deploy_status_predict_and_stop(capsys, project_config_path, fake_runtime):
    from tests.conftest import sample_instance

    cfg = ["-c", str(project_config_path)]
    deployed = json_out(capsys, "deploy", "test-churn", "1", *cfg)
    assert deployed["status"] == "healthy"
    deployment_id = deployed["id"]

    statuses = json_out(capsys, "deployments", "status")
    assert [(s["id"], s["status"]) for s in statuses] == [(deployment_id, "healthy")]

    payload = json.dumps({"instances": [sample_instance()]})
    code, out, _ = run_cli(capsys, "predict", deployment_id, "--input", payload)
    assert code == 0
    assert "test-churn v1" in out and "probability=" in out

    rows = project_config_path.parent / "rows.json"
    rows.write_text(json.dumps([sample_instance(), sample_instance()]))
    body = json_out(capsys, "predict", deployment_id, "--input-file", str(rows))
    assert len(body["predictions"]) == 2

    bad = json.dumps({"instances": [dict(sample_instance(), Age="x")]})
    code, _, err = run_cli(capsys, "predict", deployment_id, "--input", bad)
    assert code == 2 and "Age" in err

    stopped = json_out(capsys, "deployments", "stop", deployment_id)
    assert stopped["status"] == "stopped"
    code, _, err = run_cli(capsys, "predict", deployment_id, "--input", payload)
    assert code == 4 and "stopped" in err


def test_deploy_and_predict_errors(capsys, project_config_path, fake_runtime):
    cfg = ["-c", str(project_config_path)]
    assert run_cli(capsys, "deploy", "test-churn", "9", *cfg)[0] == 5
    assert run_cli(capsys, "deployments", "status", "nope")[0] == 5
    code, _, err = run_cli(capsys, "predict", "nope")
    assert code == 2 and "exactly one" in err
    code, _, err = run_cli(capsys, "predict", "nope", "--input", "{bad")
    assert code == 2 and "valid JSON" in err


# ------------------------------------------------------------- auth (MF-042)


def test_auth_token_commands(capsys, tmp_path, monkeypatch):
    monkeypatch.setenv("MLOPS_HOME", str(tmp_path / "home"))

    code, out, _ = run_cli(capsys, "auth", "create-token", "ci", "--role", "operator")
    assert code == 0
    token = out.strip().splitlines()[-1]
    assert token.startswith("mlops_")

    tokens = json_out(capsys, "auth", "list-tokens")
    assert tokens == [
        {**tokens[0], "name": "ci", "role": "operator", "revoked_at": None}
    ]
    assert token not in json.dumps(tokens)

    assert run_cli(capsys, "auth", "create-token", "ci")[0] == 4  # duplicate
    assert run_cli(capsys, "auth", "create-token", "x", "--role", "root")[0] == 2
    assert run_cli(capsys, "auth", "revoke-token", "ci")[0] == 0
    assert run_cli(capsys, "auth", "revoke-token", "ci")[0] == 5
