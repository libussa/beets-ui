"""Convert a single serial proof/review.py log to an isolated report directory."""

import argparse
import json
from pathlib import Path


def convert(lines):
    jobs = []
    job = None
    for line_no, line in enumerate(lines, 1):
        event = json.loads(line)
        kind = event["event"]
        if kind == "no_task":
            continue
        if kind in ("import_task_start", "source_changed"):
            job = {
                "id": f"proof-{line_no:08d}",
                "source": event["source"],
                "fingerprint": event["fingerprint"],
                "history": [],
            }
            jobs.append(job)
        if not job or (event["source"], event["fingerprint"]) != (
            job["source"],
            job["fingerprint"],
        ):
            raise ValueError(f"Unpaired event at line {line_no}")
        reason = None
        if kind == "import_task_start":
            job.update(
                decision="manual" if event["requested"] else "automatic",
                release_id=event["requested"],
            )
            status = "matching"
        elif kind == "import_task_choice":
            job.update(
                recommendation=event["recommendation"],
                candidates=[
                    {
                        "artist": c["artist"],
                        "title": c["album"],
                        "release_id": c["release"],
                        "distance": c["distance"],
                        "tracks": len(c["mapping"]) + len(c["missing_tracks"]),
                        "penalties": [
                            {"name": name, "weight": weight}
                            for name, weight in c["penalties"].items()
                        ],
                        "mapping": [
                            {**m, "penalties": list(m["penalties"])}
                            for m in c["mapping"]
                        ],
                        "missing": [{"index": n} for n in c["missing_tracks"]],
                        "extra": [{"file": name} for name in c["extra_files"]],
                    }
                    for c in event["candidates"]
                ],
            )
            if event["action"] == "SKIP":
                status, reason = "needs_review", event["reason"]
            else:
                status = "importing"
        elif kind == "album_imported":
            status = "imported"
            job.update(album_id=event["album_id"], release_id=event["release"])
        elif kind == "duplicate":
            status = reason = "duplicate"
            job.update(duplicates=event["albums"])
        elif kind == "provider_failure":
            status, reason = "failed", kind
        elif kind == "source_changed":
            status, reason = "needs_review", kind
        else:
            raise ValueError(f"Unknown event at line {line_no}")
        job["history"].append({"status": status, "reason": reason})
        if status not in ("matching", "importing"):
            job = None
    return jobs


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    jobs = convert(args.log.read_bytes().splitlines())
    args.out.mkdir()
    for job in jobs:
        (args.out / (job["id"] + ".json")).write_text(json.dumps(job))
