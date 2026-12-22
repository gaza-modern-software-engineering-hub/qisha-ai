"""Read-only GitHub evidence gate; execute only from the trusted main checkout."""
import json
import os
import re
import urllib.request
try:
    from .verify_delivery_evidence import verify
except ImportError:
    from verify_delivery_evidence import verify


def get(path):
    request = urllib.request.Request("https://api.github.com/" + path, headers={"Authorization": "Bearer " + os.environ["GITHUB_TOKEN"], "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def main():
    repository = os.environ["GITHUB_REPOSITORY"]
    pr = int(os.environ["DELIVERY_PR"])
    source = os.environ.get("DELIVERY_EVIDENCE_REPOSITORY", "")
    revision = os.environ.get("DELIVERY_EVIDENCE_COMMIT", "")
    publisher = os.environ.get("DELIVERY_EVIDENCE_PUBLISHER", "")
    if os.environ.get("GITHUB_REF") != "refs/heads/main" or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", source) or source == repository or not re.fullmatch(r"[0-9a-f]{40}", revision) or not publisher:
        raise ValueError("trusted main/source/publisher/immutable revision not configured")
    target = get(f"repos/{repository}/pulls/{pr}")
    head = target["head"]["sha"]
    if target["state"] != "open" or target["base"]["ref"] != "main":
        raise ValueError("unexpected integration target")
    commit = get(f"repos/{source}/commits/{revision}")
    if commit.get("committer", {}).get("login") != publisher or not commit.get("commit", {}).get("verification", {}).get("verified"):
        raise ValueError("evidence publisher or verified commit mismatch")
    # Git blob endpoint binds content to the pinned independent source commit.
    import base64
    def document(name):
        item = get(f"repos/{source}/contents/{name}?ref={revision}")
        if item.get("encoding") != "base64" or item.get("type") != "file":
            raise ValueError("invalid evidence document")
        return json.loads(base64.b64decode(item["content"], validate=False))
    policy = document(f"pulls/{pr}/{head}/policy.json")
    evidence = document(f"pulls/{pr}/{head}/evidence.json")
    if policy.get("trusted_source") != source or policy.get("trusted_publishers") != [publisher]:
        raise ValueError("policy source substitution")
    errors = verify(policy, evidence, repository=repository, pr=pr, head=head)
    # Validate CI independently of the evidence's declarations; paginate fully.
    required = policy.get("required_ci", [])
    if not required:
        errors.append("required CI inventory missing")
    runs = []
    for page in range(1, 101):
        batch = get(f"repos/{repository}/commits/{head}/check-runs?per_page=100&page={page}")["check_runs"]
        runs.extend(batch)
        if len(batch) < 100:
            break
    else:
        raise ValueError("incomplete CI pagination")
    for expected in required:
        matching = [run for run in runs if run.get("name") == expected["name"] and run.get("app", {}).get("id") == expected["app_id"] and run.get("head_sha") == head]
        latest = max(matching, key=lambda run: run["id"], default={})
        if latest.get("status") != "completed" or latest.get("conclusion") != "success":
            errors.append("required CI missing/failed/untrusted")
            continue
        run_url = latest.get("details_url", "")
        match = re.fullmatch(r"https://github.com/" + re.escape(repository) + r"/actions/runs/([0-9]+)(?:/job/[0-9]+)?", run_url)
        if not match:
            errors.append("untrusted workflow origin")
            continue
        workflow_run = get(f"repos/{repository}/actions/runs/{match[1]}")
        if (workflow_run.get("workflow_id"), workflow_run.get("head_sha"), workflow_run.get("check_suite_id"), workflow_run.get("event")) != (expected.get("workflow_id"), head, latest.get("check_suite", {}).get("id"), expected.get("event")):
            errors.append("workflow identity mismatch")
        if workflow_run.get("head_repository", {}).get("full_name") != repository or workflow_run.get("status") != "completed" or workflow_run.get("conclusion") != "success" or workflow_run.get("path") != expected.get("workflow_path"):
            errors.append("workflow repository/path/result mismatch")
        workflow_path = expected.get("workflow_path", "")
        if not re.fullmatch(r"\.github/workflows/[A-Za-z0-9_.-]+\.ya?ml", workflow_path) or not re.fullmatch(r"[0-9a-f]{40}", expected.get("workflow_blob", "")):
            errors.append("trusted workflow content pin missing")
        else:
            workflow_file = get(f"repos/{repository}/contents/{workflow_path}?ref={head}")
            if workflow_file.get("sha") != expected["workflow_blob"]:
                errors.append("workflow content substitution")
    if get(f"repos/{repository}/pulls/{pr}")["head"]["sha"] != head:
        errors.append("head changed during verification")
    if errors:
        raise ValueError("; ".join(errors))
    print(f"PASS: independently published evidence and CI for {head}; no merge performed")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        # Do not print remote payloads or credentials.
        print("BLOCKED: delivery gate could not verify all controls (" + type(error).__name__ + ")")
        raise SystemExit(1)
