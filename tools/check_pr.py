"""Check PR evidence without executing the body or fetching links."""

import json
import os
import re
from pathlib import Path


def problems(pr):
    if pr["draft"] or pr["user"]["type"] == "Bot":
        return []
    errors = []
    if len(pr["title"].strip()) < 10:
        errors.append("Give this change a descriptive title.")
    body = re.sub(r"<!--.*?(?:-->|\Z)", "", pr["body"] or "", flags=re.S).replace("\r", "")
    summary = re.split(
        r"^## (?:Test plan|Evidence|Verification)\b", body, maxsplit=1, flags=re.I | re.M
    )[0]
    if not re.search(r"^(?!#|\s*$).*\w", summary, re.M):
        errors.append("Explain the change and its purpose before the test plan.")
    plan = re.search(r"^## Test plan\b[^\n]*\n(.*?)(?=^## |\Z)", body, re.I | re.M | re.S)
    if not plan or not re.search(r"\w", plan[1]):
        errors.append("Provide a test plan under ## Test plan for QA.")
    evidence = (
        r"!\[[^\]\n]*\]\(<?(?:https://|docs/screenshots/)\S+",
        r"""<(?:img|video)\b[^>]*\bsrc\s*=\s*['"]https://[^\s'"]+""",
        r"https://github\.com/user-attachments/assets/[\w-]+",
        r"^No visible change because[ \t]+[^\n]*\w",
    )
    if not any(re.search(pattern, body, re.M | re.I) for pattern in evidence):
        errors.append(
            "Attach visual evidence or give a reason starting with No visible change because"
        )
    return errors


if __name__ == "__main__":
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    issues = problems(event["pull_request"])
    for message in issues:
        print(f"::error::{message}")
    raise SystemExit(bool(issues))
