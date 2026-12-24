"""The server's own sentences to a visitor (agent/messages.py)."""

import json
from pathlib import Path

import pytest

from lix_api.agent.messages import MESSAGES
from lix_core.paths import get_project_root

CATALOGUES = Path(get_project_root()) / "web" / "messages"


@pytest.mark.parametrize("lang", MESSAGES)
def test_a_conversation_that_is_over_names_the_button_for_a_new_one(lang):
    """They said to reload the page, from before the button; it is named as the page has it."""
    button = json.loads((CATALOGUES / f"{lang}.json").read_text())["SidePanel"]["newConversation"]
    named = {key for key, text in MESSAGES[lang].items() if f"“{button}”" in text}
    assert named == {"budget_short", "session_limit", "conversation_limit"}
    of_reloading = ("reload", "ail-lwyth", "ath-luchd", "athlódáil")
    assert not [
        k for k, text in MESSAGES[lang].items() if any(w in text.lower() for w in of_reloading)
    ]
