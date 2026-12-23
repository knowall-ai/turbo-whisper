from tools.check_pr import problems


def test_pr_evidence():
    pr = {"user": {"type": "User"}, "draft": False, "title": "Improve dictation", "body": ""}
    pr["body"] = "## Summary\n<!--placeholder-->\n## Test plan for QA\n\n## Evidence\n"
    assert len(problems(pr)) == 3
    pr["body"] = "Fix an input bug.\n## Test plan for QA\nTest hold.\n"
    assert len(problems(pr)) == 1
    for evidence in (
        "No visible change because this is a backend fix.",
        "![test](docs/screenshots/test.png)",
        '<img src="https://example.org/a.png">',
    ):
        assert not problems({**pr, "body": pr["body"] + evidence})
    assert not problems({**pr, "draft": True})
    assert not problems({**pr, "user": {"type": "Bot"}})
