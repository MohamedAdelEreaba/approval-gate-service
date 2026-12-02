#!/usr/bin/env python3
"""Pipeline simulator — push builds at the gate.

Stands in for the pipeline half of the Azure DevOps contract: it builds a
release-preview payload in the shape the pipeline's release_preview.py emits and
sends it to POST /api/checks over real HTTP, with the X-Gate-Token header. The
intake path is exercised for real, not stubbed.

This lives OUTSIDE the service on purpose — the service ships no build-injection
endpoint. Run it against a running gate.

Examples
--------
  # one build, defaults, no auth token
  python scripts/push_builds.py

  # five builds into a specific env/branch, with the intake token
  python scripts/push_builds.py --url http://localhost:8080 --token dev-intake-token \\
      --pipeline app-a --environment demoTest --branch test --count 5

  # point the run's callback at a local receiver (see ado_callback_server.py)
  python scripts/push_builds.py --token dev-intake-token \\
      --callback-url http://localhost:9000 --auth-token cb-secret

Zero third-party dependencies (stdlib only).
"""
import argparse
import json
import random
import sys
import urllib.error
import urllib.request

try:                                  # never crash on a legacy console codepage
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

SERVICES = ["auth-api", "profile-api", "api-gateway", "notifications", "audit-svc",
            "payments-api", "document-store", "search-indexer"]
PEOPLE = ["Dev One", "Dev Two", "Dev Three", "Dev Four", "Dev Five"]
BUMPS = ["MAJOR", "MINOR", "PATCH"]
WORK_TYPES = ["User Story", "Bug", "Feature", "Task"]


def _next_version(current, bump):
    major, minor, patch = (int(p) for p in current.split("-")[0].split("."))
    if bump == "MAJOR":
        major, minor, patch = major + 1, 0, 0
    elif bump == "MINOR":
        minor, patch = minor + 1, 0
    else:
        patch += 1
    return f"{major}.{minor}.{patch}-beta.0"


def build_payload(rnd, service_count):
    chosen = rnd.sample(SERVICES, min(service_count, len(SERVICES)))
    services = []
    for name in chosen:
        bump = rnd.choice(BUMPS)
        current = f"{rnd.randint(0,4)}.{rnd.randint(0,9)}.{rnd.randint(0,9)}-beta.{rnd.randint(0,9)}"
        services.append({"name": name, "buildtype": bump, "current": current,
                         "next": _next_version(current, bump), "image": name,
                         "path": f"services/{name}"})
    work_items = [{
        "id": str(rnd.randint(4000, 5999)),
        "title": rnd.choice(["Refresh-token rotation", "Fix null profile email",
                             "Drop v1 gateway routes", "Session audit trail",
                             "Retry on 503", "Tighten CORS policy"]),
        "type": rnd.choice(WORK_TYPES), "state": rnd.choice(["Done", "Closed"]),
        "url": f"https://azuredevops.example/_workitems/edit/{rnd.randint(4000,5999)}",
    } for _ in range(rnd.randint(0, 3))]
    author = rnd.choice(PEOPLE)
    pr_id = str(rnd.randint(100, 999))
    pr = {"id": pr_id,
          "title": f"feat({chosen[0]}): {rnd.choice(['harden auth', 'add audit trail', 'drop legacy routes'])}",
          "url": f"https://azuredevops.example/_git/app/pullrequest/{pr_id}",
          "createdBy": author, "completedBy": rnd.choice(PEOPLE),
          "description": "## Why\nSimulated pull request for local testing.\n\n- No real change here"}
    commits = [{"id": f"{rnd.getrandbits(64):016x}", "shortId": f"{rnd.getrandbits(28):07x}",
                "message": rnd.choice(["feat: add audit events", "fix: guard null email",
                                       "chore: bump base image", "refactor: split handler"]),
                "author": rnd.choice(PEOPLE)} for _ in range(rnd.randint(1, 4))]
    return {"services": services, "workItems": work_items, "pr": pr, "commits": commits}


def build_body(args, rnd):
    build_id = str(rnd.randint(1000, 9999))
    plan_id = f"plan-{build_id}"
    who = rnd.choice(PEOPLE)
    callback = {}
    if args.callback_url:
        callback = {"planUrl": args.callback_url.rstrip("/"), "projectId": "PROJ",
                    "hubName": "build", "planId": plan_id, "jobId": "job-1",
                    "taskInstanceId": "task-1"}
        if args.auth_token:
            callback["authToken"] = args.auth_token
    return {
        "externalKey": f"{plan_id}:job-1:task-1",
        "pipeline": args.pipeline, "repo": f"ORG/{args.pipeline}", "buildId": build_id,
        "runUrl": f"https://azuredevops.example/ORG/PROJ/_build/results?buildId={build_id}",
        "branch": args.branch, "environment": args.environment,
        "triggeredBy": who, "triggeredByEmail": f"{who.split()[0].lower()}@example.com",
        "policyKey": args.policy_key,
        "payload": build_payload(rnd, args.service_count),
        "callback": callback,
    }


def post(url, body, token):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Gate-Token"] = token
    req = urllib.request.Request(url.rstrip("/") + "/api/checks",
                                 data=json.dumps(body).encode(), headers=headers,
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()[:300]
    except urllib.error.URLError as exc:
        return None, str(exc)


def main():
    p = argparse.ArgumentParser(description="Push simulated builds at the approval gate.")
    p.add_argument("--url", default="http://localhost:8080", help="gate base URL")
    p.add_argument("--token", default="", help="X-Gate-Token (INTAKE_TOKEN)")
    p.add_argument("--pipeline", default="app-a")
    p.add_argument("--environment", default="demoTest")
    p.add_argument("--branch", default="test")
    p.add_argument("--service-count", type=int, default=2)
    p.add_argument("--policy-key", default="", help="force a specific policy")
    p.add_argument("--count", type=int, default=1, help="how many builds to push")
    p.add_argument("--callback-url", default="",
                   help="planUrl for the run's callback, e.g. http://localhost:9000")
    p.add_argument("--auth-token", default="", help="Bearer token sent with the callback")
    p.add_argument("--seed", type=int, default=None, help="deterministic payloads")
    args = p.parse_args()

    rnd = random.Random(args.seed)
    ok = 0
    for _ in range(max(1, args.count)):
        status, data = post(args.url, build_body(args, rnd), args.token)
        if status == 200:
            ok += 1
            stages = data.get("stages", [])
            print(f"  pushed #{data['id']:<4} -> {len(stages)} stage(s) via policy "
                  f"'{data['policy']}'")
        else:
            print(f"  FAILED ({status}): {data}", file=sys.stderr)
    print(f"\n{ok}/{args.count} pushed to {args.url}")
    sys.exit(0 if ok == args.count else 1)


if __name__ == "__main__":
    main()
