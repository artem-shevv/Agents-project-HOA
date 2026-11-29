"""Create only the requested separate private project repository; GCM token stays in memory."""

import argparse
import json
import os
import ssl
import subprocess
import urllib.error
import urllib.request

import certifi


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--create", action="store_true")
    args = parser.parse_args()
    credential = subprocess.run(
        ["git", "credential", "fill"],
        input="protocol=https\nhost=github.com\nusername=artem-shevv\n\n",
        capture_output=True,
        text=True,
        timeout=30,
        env=dict(os.environ, GCM_INTERACTIVE="Never", GIT_TERMINAL_PROMPT="0"),
    )
    if credential.returncode:
        raise SystemExit("Git Credential Manager не предоставил авторизацию")
    fields = dict(line.split("=", 1) for line in credential.stdout.splitlines() if "=" in line)
    token = fields.get("password")
    if not token:
        raise SystemExit("В GCM нет GitHub-токена")

    def request(path, data=None):
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "HOA-course-project",
            "Authorization": "Bearer " + token,
        }
        body = json.dumps(data).encode() if data is not None else None
        if body is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request("https://api.github.com" + path, data=body, headers=headers)
        try:
            with urllib.request.urlopen(
                req, timeout=30, context=ssl.create_default_context(cafile=certifi.where())
            ) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as exc:
            return exc.code, {}

    status, user = request("/user")
    if status != 200 or user.get("login") != "artem-shevv":
        raise SystemExit("Авторизация ожидаемого аккаунта не подтверждена")
    path = "/repos/artem-shevv/Agents-project-HOA"
    status, repo = request(path)
    if args.create and status == 404:
        status, repo = request(
            "/user/repos",
            {
                "name": "Agents-project-HOA",
                "private": True,
                "description": "Тихий двор: HOA management agent, Google ADK, Streamlit, SQLite and Qdrant",
                "auto_init": False,
                "has_wiki": False,
                "has_projects": False,
            },
        )
    if status not in {200, 201}:
        raise SystemExit(f"GitHub: HTTP {status}")
    print(json.dumps({"url": repo["html_url"], "private": repo["private"], "created": status == 201}))


if __name__ == "__main__":
    main()
