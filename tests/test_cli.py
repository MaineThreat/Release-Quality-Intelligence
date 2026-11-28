from rqi import cli


def test_validate(capsys):
    assert cli.main(["validate"]) == 0
    assert "8 tasks, 11 runs" in capsys.readouterr().out


def test_analyze_markdown_and_json(capsys, tmp_path):
    (tmp_path / "m.py").write_text("x = 1\n")
    assert cli.main(["analyze", str(tmp_path)]) == 0
    assert "Repository analysis" in capsys.readouterr().out
    assert cli.main(["analyze", str(tmp_path), "--json"]) == 0
    assert '"source_files": 1' in capsys.readouterr().out


def test_bench_exit_code_reflects_triage_accuracy(tmp_path, capsys):
    assert cli.main(["bench", "--out", str(tmp_path), "--attempts", "5"]) == 0
    assert (tmp_path / "REPORT.md").exists()
    assert "triage accuracy 11/11" in capsys.readouterr().out
