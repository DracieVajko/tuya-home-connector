# Tuya Home — OpenClaw skill variant

Drop the `tuya-home/` folder into your OpenClaw skills directory. Set `TUYA_API_KEY` in the environment.

This local variant is a minimal smoke tester. Tuya's official OpenClaw skill
library is at <https://github.com/tuya/tuya-openclaw-skills> (MIT): it ships the
full Python SDK, the WebSocket device-event client, IPC cloud capture and the
API reference documents. It is third-party content, so it is linked here and
not copied into this repository.

See `tuya-home/SKILL.md` for usage.

Requirements: Python 3 and the `requests` package (`pip install requests`), which
the scripts under `tuya-home/scripts/` use for the HTTPS calls. The Cindy plugin
and the MCP variant need no third-party packages.
