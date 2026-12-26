"""#5477: a recreate takes the labels the base image owns from the NEW image.

`recreate_container_with_updated_config` copies the old container's labels, and
labels passed at creation override the image's own. A copied
``trinity.claude-code-version`` therefore hid the new image's value, and model
resolution kept treating a rebuilt agent as running the old CLI.

Related flow: docs/memory/feature-flows/agent-lifecycle.md
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent))  # `_ent1350_harness`

import pytest  # noqa: E402

from _ent1350_harness import (  # noqa: E402
    REAL_MODULES,
    Old,
    fake_db,
    msp,
    real_lifecycle,
    settings,
)

pytestmark = pytest.mark.unit

VERSION = "trinity.base-image-version"
CLAUDE = "trinity.claude-code-version"
OPENCODE = "trinity.opencode-model-source"

OLD_LABELS = {
    "trinity.ssh-port": "2222",
    "trinity.agent-type": "custom",
    VERSION: "1.0.0",
    CLAUDE: "2.1.322",
    OPENCODE: "1",
}


@pytest.fixture(autouse=True)
def _pinned(monkeypatch):
    for name, module in REAL_MODULES.items():
        monkeypatch.setitem(sys.modules, name, module)
    msp.clear_provider()
    monkeypatch.setattr(msp, "_edition_present", lambda: False)
    settings(monkeypatch)
    yield
    msp.clear_provider()


def _recreated_labels(monkeypatch, image_get) -> dict:
    """Run the real recreate and return the labels it hands to Docker."""
    mod = real_lifecycle
    captured = {}

    async def _provision(agent_name, **kwargs):
        captured.update(kwargs)
        return Old({})

    monkeypatch.setattr(mod, "_provision_folders_and_run_agent_container", _provision)
    monkeypatch.setattr(mod, "container_stop", AsyncMock())
    monkeypatch.setattr(mod, "container_remove", AsyncMock())
    monkeypatch.setattr(mod, "validate_base_image", MagicMock())
    monkeypatch.setattr(mod, "image_get", image_get)
    monkeypatch.setattr(mod, "get_anthropic_api_key", lambda: "sk-platform")
    monkeypatch.setattr(mod, "get_agent_full_capabilities", lambda: False)
    monkeypatch.setattr(mod, "get_agent_default_resources", lambda: {"cpu": "2", "memory": "4g"})
    monkeypatch.setattr(mod, "derive_agent_token", lambda name: f"tok-{name}")
    monkeypatch.setattr(mod, "_apply_git_env_from_db", lambda *a, **k: None)
    monkeypatch.setattr(mod, "_git_token_coverage", AsyncMock(return_value=False))
    monkeypatch.setattr(mod, "db", fake_db())

    old = Old({"AGENT_RUNTIME": "claude-code"})
    old.attrs["Config"]["Labels"] = dict(OLD_LABELS)
    asyncio.run(mod.recreate_container_with_updated_config("scout", old, "owner"))
    return captured["labels"]


def _image(**labels):
    return AsyncMock(return_value=SimpleNamespace(labels=labels or None))


def test_the_new_images_values_replace_the_copied_ones(monkeypatch):
    image = _image(**{VERSION: "1.1.0", CLAUDE: "2.1.355", OPENCODE: "2"})
    labels = _recreated_labels(monkeypatch, image)
    assert (labels[VERSION], labels[CLAUDE], labels[OPENCODE]) == ("1.1.0", "2.1.355", "2")
    # Labels the image does not own are still carried forward.
    assert labels["trinity.agent-type"] == "custom"


def test_a_capability_the_new_image_lacks_is_dropped(monkeypatch):
    """A rollback to an image from before the label must not keep the claim."""
    labels = _recreated_labels(monkeypatch, _image(**{VERSION: "0.9.0"}))
    assert CLAUDE not in labels and OPENCODE not in labels
    assert labels[VERSION] == "0.9.0"


def test_an_image_without_labels_keeps_only_the_copied_version(monkeypatch):
    labels = _recreated_labels(monkeypatch, _image())
    assert CLAUDE not in labels and OPENCODE not in labels
    assert labels[VERSION] == "1.0.0"


def test_an_unreadable_image_keeps_the_copied_labels(monkeypatch):
    image = AsyncMock(side_effect=RuntimeError("daemon unreachable"))
    labels = _recreated_labels(monkeypatch, image)
    assert (labels[VERSION], labels[CLAUDE], labels[OPENCODE]) == ("1.0.0", "2.1.322", "1")
