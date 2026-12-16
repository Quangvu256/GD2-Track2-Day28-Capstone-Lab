import os
from pathlib import Path

import httpx

KEYS = {
    "agent-api": {
        "models": ["llm", "embed"],
        "max_budget": 1.0,
        "object_permission": {"mcp_servers": ["data", "knowledge", "actions"]},
    },
    "research-agent": {"models": ["llm"], "max_budget": 0.5},
    "knowledge": {"models": ["embed"], "max_budget": 0.1},
    "pipeline": {"models": ["embed"], "max_budget": 0.1},
}


def main():
    with httpx.Client(
        base_url=os.environ["LITELLM_URL"],
        headers={"Authorization": "Bearer " + os.environ["LITELLM_MASTER_KEY"]},
        timeout=30,
    ) as client:
        for alias, options in KEYS.items():
            directory = Path("/keyrings") / alias
            directory.mkdir(parents=True, exist_ok=True)
            destination = directory / alias
            if destination.is_file() and destination.stat().st_size:
                continue
            payload = {"key_alias": alias, **options}
            response = client.post("/key/generate", json=payload)
            if response.status_code == 400:
                client.post("/key/delete", json={"key_aliases": [alias]})
                response = client.post("/key/generate", json=payload)
            if response.is_error:
                raise SystemExit(
                    f"LiteLLM key creation failed for {alias} (HTTP {response.status_code}): {response.text}"
                )
            temporary = destination.with_suffix(".tmp")
            temporary.write_text(response.json()["key"], encoding="ascii")
            temporary.chmod(0o444)
            os.chown(temporary, 65534, 65534)
            temporary.replace(destination)
            print(f"Provisioned key for {alias}", flush=True)


if __name__ == "__main__":
    main()
