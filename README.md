# centaur-overlay

Organization-specific [Centaur](https://github.com/paradigmxyz/centaur) overlay:
tools, workflows, skills, personas, and sandbox prompt overrides packaged as an
image and mounted into the Centaur API and sandbox pods — without forking the
base repo.

## Layout

```text
centaur-overlay/
├── Dockerfile                          # copies this tree into /overlay
├── tools/                              # API-loaded — discovered via TOOL_DIRS
│   └── example_warehouse/
│       ├── __init__.py
│       ├── client.py
│       └── pyproject.toml
├── workflows/                          # API-loaded — discovered via WORKFLOW_DIRS
│   └── overlay_smoke.py
├── .agents/
│   └── skills/                         # sandbox-loaded — copied into the agent workspace
│       └── overlay-example/
│           └── SKILL.md
└── services/
    └── sandbox/
        └── SYSTEM_PROMPT.md            # sandbox-loaded — overlay prompt block
```

Only include the directories your deployment needs. Empty extension points can
be removed.

## Mount paths

The same image is mounted in two places:

| Runtime | Mount | Used for |
|---------|-------|----------|
| API     | `/app/overlay/org`          | Tools, workflows, overlay migrations, API-side prompt assembly |
| Sandbox | `/home/agent/overlay/org`   | Skills, persona files, sandbox prompt overlay, runtime files |

Later directories shadow earlier ones, so an overlay can intentionally replace a
base tool or workflow of the same name:

```text
TOOL_DIRS=/app/tools:/app/overlay/org/tools
WORKFLOW_DIRS=/app/workflows:/app/overlay/org/workflows
```

## Build & push

```bash
docker build -t <registry>/centaur-overlay:sha-$(git rev-parse --short HEAD) .
docker push  <registry>/centaur-overlay:sha-...
```

## Wire into the chart

```yaml
overlay:
  image:
    repository: <registry>/centaur-overlay
    tag: sha-...
    pullPolicy: IfNotPresent
    sourcePath: /overlay
```

Then `helm upgrade` the release.

## Verify

```bash
# Runtime payload for a thread
curl -s "$CENTAUR_API_URL/agent/runtime?key=$THREAD_KEY" \
  -H "X-Api-Key: $CENTAUR_API_KEY" | jq '.overlay'

# API-loaded extensions
kubectl exec -n centaur-system deploy/centaur-centaur-api -- \
  sh -lc 'echo "$TOOL_DIRS"; echo "$WORKFLOW_DIRS"; ls -la /app/overlay/org'

# Sandbox-loaded extensions (from inside a sandbox)
ls "$CENTAUR_OVERLAY_DIR" "$CENTAUR_OVERLAY_DIR/.agents/skills"
```
