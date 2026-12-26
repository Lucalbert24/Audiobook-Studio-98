"""Opt-in real release check. Supply a local, rights-cleared EPUB, PDF or TXT."""
from hashlib import file_digest
from http.cookiejar import CookieJar
import json
from pathlib import Path
import subprocess
import sys
import time
from urllib.request import build_opener, HTTPCookieProcessor, Request
from urllib.parse import urlencode

from studio98.runtime import ROOT


def main():
    source, directory = map(Path, sys.argv[1:])
    desktop = directory / "delivery"
    desktop.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen([str(ROOT / "installer/studio"), "serve", "--state", str(directory / "job-state"),
                             "--local-cache", str(directory / "broker"), "--desktop", str(desktop)],
                            stdout=subprocess.PIPE, text=True)
    try:
        launch = proc.stdout.readline().strip().split()[-1]
        base, token = launch.split("/launch#")
        client = build_opener(HTTPCookieProcessor(CookieJar()))

        def request(route, data=None, headers=None):
            options = {"Content-Type": "application/json"} if isinstance(data, dict) else {}
            if data is not None:
                options["Origin"] = base
            options.update(headers or {})
            body = json.dumps(data).encode() if isinstance(data, dict) else data
            with client.open(Request(base + "/api/v1/" + route, data=body, headers=options), timeout=120) as result:
                return json.load(result) if result.headers.get_content_type() == "application/json" else None

        request("session", b"", {"Authorization": f"Bearer {token}"})
        health = request("health")
        assert health["executionMode"] == "local"
        query = urlencode({"name": source.name, "language": "en"})
        upload = request("uploads?" + query, source.read_bytes(), {"Content-Type": "application/octet-stream"})
        ident = upload["jobId"]
        analysis = request(f"jobs/{ident}/analysis")
        print(json.dumps({"analysis": {k: analysis["analysis"][k] for k in ("included_words", "completeness_verified")},
                          "chapters": len(analysis["analysis"]["chapters"])}), flush=True)
        started = request("jobs", {"uploadId": ident, "analysisSha256": analysis["metadata"]["analysisSha256"]})
        assert started["jobId"] == ident
        previous = None
        deadline = time.monotonic() + 1800
        while time.monotonic() < deadline:
            response = request(f"jobs/{ident}")
            job = response.get("job", response)
            state = job["status"]
            if state != previous:
                print(state, flush=True)
                previous = state
            if state in {"failed", "cancelled", "needs_review"}:
                raise RuntimeError(json.dumps({"status": state, "error": job.get("error"),
                                                "diagnostics": job.get("diagnostics"),
                                                "jobId": ident}, ensure_ascii=False))
            if state == "completed_verified":
                output = Path(job["delivery"]["outputPath"])
                with output.open("rb") as file:
                    digest = file_digest(file, "sha256").hexdigest()
                assert output.parent == desktop and output.stat().st_size == job["artifact"]["size"]
                assert job["delivery"]["sha256"] == digest
                print(json.dumps({"jobId": ident, "title": job["title"], "author": job["author"],
                                  "seconds": job["artifact"]["durationSeconds"], "chapters": job["artifact"]["chapters"],
                                  "bytes": output.stat().st_size, "sha256": digest}, ensure_ascii=False), flush=True)
                return
            time.sleep(2)
        raise TimeoutError("Conversion did not finish in 30 minutes. Check the retained job.")
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=10)


if __name__ == "__main__":
    main()
