# Discord Stream Alert Bot (Twitch + Kick)
(c) 2025 ViraUp (viraup.com) - All rights reserved.

- Commands: `!addstreamer <link> @member`, `!delstreamer <link> @member`, `!liststreamers`
- Announce once on start (@here), no end message; role auto add/remove.
- Kick uses official Public API (App Access Token); Twitch uses Helix.

## Quick start
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python bot.py
