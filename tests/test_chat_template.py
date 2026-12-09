"""Tests for --chat-template support (engine_args["chat_template"])."""

from unittest import mock

import pytest
from fastapi import HTTPException

# Reuse the import dance from test_failure_classification (both the client and
# the backend ship a regular package named `app`).
from tests.test_failure_classification import client_main

TEMPLATE = (
    "{% for message in messages %}"
    "<|{{ message['role'] }}|>\n{{ message['content'] }}\n"
    "{% endfor %}"
    "{% if add_generation_prompt %}<|assistant|>\n{% endif %}"
)


@pytest.fixture
def templates_dir(tmp_path):
    d = tmp_path / ".chat-templates"
    with mock.patch.object(client_main, "_CHAT_TEMPLATES_DIR", d):
        yield d


class TestChatTemplateArgs:
    @pytest.mark.parametrize("engine_args", [None, {}, {"chat_template": None}, {"chat_template": ""}])
    def test_absent_means_no_flag_and_no_dir(self, templates_dir, engine_args):
        assert client_main._chat_template_args(engine_args) == []
        assert not templates_dir.exists()

    def test_writes_file_and_returns_container_path(self, templates_dir):
        args = client_main._chat_template_args({"chat_template": TEMPLATE})
        assert args[0] == "--chat-template"
        container_path = args[1]
        assert container_path.startswith(client_main._CONTAINER_CHAT_TEMPLATES_MOUNT + "/")
        assert container_path.endswith(".jinja")
        host_file = templates_dir / container_path.rsplit("/", 1)[1]
        assert host_file.read_text(encoding="utf-8") == TEMPLATE
        # No temp files left behind.
        assert [p.name for p in templates_dir.iterdir()] == [host_file.name]

    def test_content_addressed(self, templates_dir):
        a = client_main._chat_template_args({"chat_template": TEMPLATE})
        b = client_main._chat_template_args({"chat_template": TEMPLATE})
        c = client_main._chat_template_args({"chat_template": TEMPLATE + " "})
        assert a == b
        assert a != c
        assert len(list(templates_dir.iterdir())) == 2

    def test_non_ascii_round_trips(self, templates_dir):
        text = "{{ bos_token }}Système: «{{ messages[0]['content'] }}» 你好"
        args = client_main._chat_template_args({"chat_template": text})
        host_file = templates_dir / args[1].rsplit("/", 1)[1]
        assert host_file.read_text(encoding="utf-8") == text

    def test_non_string_rejected(self, templates_dir):
        with pytest.raises(HTTPException) as excinfo:
            client_main._chat_template_args({"chat_template": {"path": "/x.jinja"}})
        assert excinfo.value.status_code == 400
        assert not templates_dir.exists()

    def test_oversize_rejected(self, templates_dir):
        too_big = "x" * (client_main._CHAT_TEMPLATE_MAX_BYTES + 1)
        with pytest.raises(HTTPException) as excinfo:
            client_main._chat_template_args({"chat_template": too_big})
        assert excinfo.value.status_code == 400
        assert not templates_dir.exists()

    def test_not_emitted_as_raw_engine_flag(self):
        # The template text must never be passed inline by the generic
        # engine-arg translation; only _chat_template_args handles it.
        tokens = client_main._engine_args_to_cli(
            {"chat_template": TEMPLATE, "max_model_len": 4096}
        )
        assert tokens == ["--max-model-len", "4096"]


class TestChatTemplateVolume:
    def test_mounted_read_only_when_present(self, templates_dir):
        client_main._chat_template_args({"chat_template": TEMPLATE})
        volumes = client_main._volumes()
        assert volumes[str(templates_dir)] == {
            "bind": client_main._CONTAINER_CHAT_TEMPLATES_MOUNT,
            "mode": "ro",
        }

    def test_not_mounted_when_absent(self, templates_dir):
        volumes = client_main._volumes()
        assert str(templates_dir) not in volumes
