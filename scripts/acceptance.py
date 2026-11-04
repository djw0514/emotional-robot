"""Run the phone workflow against an isolated HTTP backend, without external models.

Run with the project's virtualenv Python. Standard output is one JSON report;
any failed check returns a nonzero exit code. This verifies the server side of
phone acceptance; it does not replace exercising the HarmonyOS UI on a device.
"""

import argparse
import asyncio
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

import httpx


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def expect(response, status=200):
    require(
        response.status_code == status,
        f"{response.request.method} {response.request.url.path}: "
        f"expected HTTP {status}, received {response.status_code}",
    )
    return response


def wait_until(check, label, seconds=10):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        time.sleep(0.05)
    raise AssertionError(f"Timed out waiting for {label}")


def stream_events(response):
    """Consume actual streamed UTF-8 SSE frames, rather than response.text."""
    name, data = "message", []
    for line in response.iter_lines():
        if not line:
            if data:
                yield name, json.loads("\n".join(data))
            name, data = "message", []
        elif line.startswith("event:"):
            name = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].removeprefix(" "))
    require(not data, "Response ended with an incomplete SSE frame")


def text_of(events):
    return "".join(payload["text"] for name, payload in events if name == "token")


class Workflow:
    def __init__(self, client, report):
        self.client, self.report = client, report

    @contextmanager
    def check(self, name):
        result = {"name": name, "status": "failed"}
        self.report["checks"].append(result)
        started = time.monotonic()
        try:
            yield
            result["status"] = "passed"
        except Exception as error:
            result["error"] = f"{type(error).__name__}: {error}"
            raise
        finally:
            result["duration_ms"] = round((time.monotonic() - started) * 1000, 1)

    def get(self, path):
        return expect(self.client.get(path)).json()

    def conversation(self, title):
        return expect(self.client.post("/v1/conversations", json={"title": title}), 201).json()[
            "id"
        ]

    def memories(self, status="active"):
        return self.get("/v1/memories?status=" + status)["items"]

    def idle(self):
        def drained():
            tasks = self.get("/v1/tasks")
            require(not any(t["status"] == "failed" for t in tasks), "A worker task failed")
            return all(t["status"] == "completed" for t in tasks)

        wait_until(drained, "durable worker to finish")

    def chat(self, conversation, content, client_id, *, remember=False):
        with self.client.stream(
            "POST",
            f"/v1/conversations/{conversation}/messages",
            json={"content": content, "client_id": client_id, "remember": remember},
        ) as response:
            expect(response)
            require(
                response.headers.get("content-type", "").startswith("text/event-stream"),
                "Chat did not use SSE",
            )
            events = list(stream_events(response))
        names = [name for name, _ in events]
        require(names[0] == "accepted" and names[-1] == "completed", "Chat did not complete")
        require("error" not in names, "Chat emitted an error event")
        require(names.count("completed") == 1, "Chat emitted more than one completed event")
        require(
            [payload["sequence"] for _, payload in events] == list(range(1, len(events) + 1)),
            "SSE sequence is not contiguous",
        )
        require(
            len({payload["request_id"] for _, payload in events}) == 1,
            "SSE frames do not belong to one request",
        )
        return events

    def disconnect_and_recover(self, after):
        conversation = self.conversation("断连验收-" + after)
        path = f"/v1/conversations/{conversation}/messages"
        body = {"content": "你好", "client_id": "interrupted", "remember": False}
        with self.client.stream("POST", path, json=body) as response:
            expect(response)
            for name, _ in stream_events(response):
                require(name != "completed", "Slow acceptance stream finished before cancellation")
                if name == after:
                    break
            else:
                raise AssertionError(f"Stream never emitted {after}")

        # Leaving the streaming context closes a real TCP response. The backend
        # needs a brief opportunity to observe that disconnect before the retry.
        def recovered():
            response = self.client.post(
                path, json={"content": "继续聊", "client_id": "recovered", "remember": False}
            )
            if response.status_code == 409:
                return False
            expect(response)
            require("event: completed" in response.text, "Chat failed after disconnect")
            return True

        wait_until(recovered, "conversation to recover after " + after)
        expect(self.client.post(path, json=body), 409)
        history = self.get(f"/v1/conversations/{conversation}/messages")
        require(
            [message["role"] for message in history] == ["user", "user", "assistant"],
            "Disconnect saved a partial assistant response or duplicated a user message",
        )

    def run(self):
        with self.check("authentication"):
            expect(self.client.get("/v1/me", headers={"Authorization": ""}), 401)
            expect(self.client.get("/v1/me", headers={"Authorization": "Bearer invalid"}), 401)
            require(self.get("/v1/me")["provider"] == "demo", "Expected isolated demo provider")

        with self.check("chinese_stream_and_memory_extraction"):
            first = self.conversation("称呼验收")
            events = self.chat(first, "请叫我小周", "name", remember=True)
            require(len([name for name, _ in events if name == "token"]) > 1, "No token streaming")
            require("我" in text_of(events), "Chinese response was corrupted")
            self.idle()
            nickname = next(m for m in self.memories() if m["predicate"] == "preferred_name")
            detail = self.get("/v1/memories/" + nickname["id"])
            require(detail["evidence"][0]["content"] == "请叫我小周", "Memory lost its source")

        with self.check("idempotent_message_retry"):
            replay = self.chat(first, "请叫我小周", "name", remember=True)
            require(replay[0][1]["replayed"], "Completed retry did not replay")
            require(text_of(replay) == text_of(events), "Replay changed the saved answer")
            expect(
                self.client.post(
                    f"/v1/conversations/{first}/messages",
                    json={"content": "另一条消息", "client_id": "name"},
                ),
                409,
            )
            require(
                len(self.get(f"/v1/conversations/{first}/messages")) == 2,
                "Retry duplicated messages",
            )

        with self.check("cross_conversation_recall"):
            recall = self.conversation("跨会话验收")
            answer = self.chat(recall, "我叫什么？", "recall")
            require("小周" in text_of(answer), "New conversation did not recall the nickname")
            require(
                nickname["id"] in answer[-1][1]["memory_ids"], "Recall omitted its memory reference"
            )

        with self.check("memory_correction_and_revision_conflict"):
            path = "/v1/memories/" + nickname["id"]
            corrected = expect(
                self.client.patch(
                    path, json={"revision": nickname["revision"], "content": "用户希望被称为小林"}
                )
            ).json()
            require(corrected["revision"] == 2, "Correction did not advance the revision")
            expect(self.client.patch(path, json={"revision": 1, "content": "过时的编辑"}), 409)
            require(len(self.get(path)["versions"]) == 2, "Correction lost version history")
            answer = text_of(
                self.chat(self.conversation("纠错召回验收"), "我叫什么？", "corrected")
            )
            require("小林" in answer and "小周" not in answer, "Correction did not change recall")

        with self.check("candidate_confirmation"):
            residence = self.conversation("候选确认验收")
            self.chat(residence, "我住在杭州", "old-home", remember=True)
            self.idle()
            self.chat(residence, "我现在住在上海", "new-home", remember=True)
            self.idle()
            candidate = next(m for m in self.memories("candidate") if m["predicate"] == "residence")
            require("上海" in candidate["content"], "Conflicting fact did not become a candidate")
            require(
                any("杭州" in m["content"] for m in self.memories()),
                "Unconfirmed candidate replaced active memory",
            )
            expect(
                self.client.patch(
                    "/v1/memories/" + candidate["id"],
                    json={
                        "revision": candidate["revision"],
                        "status": "active",
                        "reason": "confirmation",
                    },
                )
            )
            homes = [m for m in self.memories() if m["predicate"] == "residence"]
            require(
                len(homes) == 1 and "上海" in homes[0]["content"],
                "Confirmation did not replace old memory",
            )

        with self.check("delete_source_history_export_and_stale_replay"):
            path = "/v1/memories/" + nickname["id"]
            job = expect(self.client.delete(path), 202).json()
            expect(self.client.get(path), 404)
            self.idle()
            require(
                self.get("/v1/deletion-jobs/" + job["id"])["status"] == "completed",
                "Deletion did not finish",
            )
            require(
                all(m["id"] != nickname["id"] for m in self.memories("all")),
                "Deleted memory remains listed",
            )
            exported = json.dumps(self.get("/v1/memory-export"), ensure_ascii=False)
            require(
                "小周" not in exported and "小林" not in exported,
                "Export retained the deleted nickname",
            )
            for conversation in (first, recall):
                history = json.dumps(
                    self.get(f"/v1/conversations/{conversation}/messages"), ensure_ascii=False
                )
                require(
                    "小周" not in history and "小林" not in history,
                    "History retained deleted source or assistant echo",
                )
            expect(
                self.client.post(
                    f"/v1/conversations/{first}/messages",
                    json={"content": "请叫我小周", "client_id": "name"},
                ),
                409,
            )
            answer = text_of(self.chat(first, "我叫什么？", "after-delete"))
            require(
                "小周" not in answer and "小林" not in answer,
                "Old conversation resurrected deleted memory",
            )

        for event in ("accepted", "token"):
            with self.check("disconnect_after_" + event + "_and_recover"):
                self.disconnect_and_recover(event)


def serve(port):
    """Pace the test provider so closing a response reliably interrupts a run."""
    import uvicorn
    from emotional_robot.app import create_app
    from emotional_robot.config import Settings
    from emotional_robot.providers import DemoProvider
    from fastapi import Header, HTTPException

    class PacedDemoProvider(DemoProvider):
        async def stream(self, history, memories):
            async for token in super().stream(history, memories):
                await asyncio.sleep(0.02)
                yield token

    # No .env values are used by the isolated acceptance process.
    settings = Settings(_env_file=None)
    app = create_app(settings, provider=PacedDemoProvider())
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, access_log=False, log_level="warning")
    )

    @app.post("/_acceptance/shutdown", include_in_schema=False)
    def shutdown(authorization: str = Header(default="")):
        expected = "Bearer " + settings.demo_token.get_secret_value()
        if not secrets.compare_digest(authorization, expected):
            raise HTTPException(401, "Invalid acceptance credential")
        server.should_exit = True
        return {"status": "stopping"}

    server.run()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serve-port", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.serve_port:
        serve(args.serve_port)
        return 0

    started = time.monotonic()
    report = {
        "status": "failed",
        "scope": "isolated_real_http_demo",
        "physical_phone_validated": False,
        "real_model_called": False,
        "checks": [],
    }
    root = Path(__file__).resolve().parents[1]
    private = root / "data/private"
    private.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix="acceptance-", dir=private) as directory:
            temporary = Path(directory)
            require(
                temporary.resolve().parent == private.resolve(), "Unexpected temporary data path"
            )
            with socket.socket() as reservation:
                reservation.bind(("127.0.0.1", 0))
                port = reservation.getsockname()[1]
            token = secrets.token_urlsafe(32)
            # Remove inherited ROBOT_* values, including credentials, instead of
            # letting local development configuration affect acceptance results.
            env = {
                key: value
                for key, value in os.environ.items()
                if not key.upper().startswith("ROBOT_")
            }
            env.update(
                ROBOT_DATABASE_URL=f"sqlite:///{temporary / 'acceptance.db'}",
                ROBOT_DEMO_TOKEN=token,
                ROBOT_DEMO_MODE="true",
                ROBOT_PROVIDER="demo",
                ROBOT_AUTO_WORKER="true",
                ROBOT_WORKER_POLL_SECONDS="0.05",
                ROBOT_EMBEDDING_PROVIDER="none",
                ROBOT_DELETION_LEDGER_PATH=str(temporary / "deletions.sqlite"),
            )
            with (temporary / "server.log").open("w+b") as log:
                server = subprocess.Popen(
                    [sys.executable, str(Path(__file__).resolve()), "--serve-port", str(port)],
                    cwd=root,
                    env=env,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                )
                try:
                    with httpx.Client(
                        base_url=f"http://127.0.0.1:{port}",
                        headers={"Authorization": "Bearer " + token},
                        timeout=10,
                        trust_env=False,
                    ) as client:
                        workflow = Workflow(client, report)

                        def ready():
                            if server.poll() is not None:
                                raise RuntimeError("Isolated backend exited before becoming ready")
                            try:
                                return client.get("/healthz").is_success
                            except httpx.TransportError:
                                return False

                        with workflow.check("isolated_backend_startup"):
                            wait_until(ready, "isolated backend startup", seconds=30)
                        workflow.run()
                        report["status"] = "passed"
                finally:
                    if server.poll() is None:
                        try:
                            httpx.post(
                                f"http://127.0.0.1:{port}/_acceptance/shutdown",
                                headers={"Authorization": "Bearer " + token},
                                timeout=2,
                                trust_env=False,
                            )
                        except httpx.TransportError:
                            server.terminate()
                    try:
                        server.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        server.kill()
                        server.wait(timeout=5)
                    if report["status"] != "passed":
                        log.seek(0)
                        report["server_log_tail"] = log.read().decode("utf-8", errors="replace")[
                            -4000:
                        ]
    except Exception as error:
        report["status"] = "failed"
        report["error"] = f"{type(error).__name__}: {error}"
    report["duration_ms"] = round((time.monotonic() - started) * 1000, 1)
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
