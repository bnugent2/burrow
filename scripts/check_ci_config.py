"""Check repository-owned job stages and dependencies before GitLab CI Lint."""

from pathlib import Path

import yaml

SPECIAL = {"default", "include", "stages", "variables", "workflow"}
pipeline = yaml.safe_load(Path(".gitlab-ci.yml").read_text(encoding="utf-8"))
jobs = {
    name: job for name, job in pipeline.items() if name not in SPECIAL and not name.startswith(".")
}
stages = pipeline["stages"]
for name, job in jobs.items():
    if job.get("stage", "test") not in stages:
        raise SystemExit(f"{name}: unknown stage.")
    for need in job.get("needs", []):
        dependency = need if isinstance(need, str) else need.get("job")
        if dependency not in jobs:
            raise SystemExit(f"{name}: unknown dependency {dependency}.")
print("GitLab job stages and dependencies are valid.")
