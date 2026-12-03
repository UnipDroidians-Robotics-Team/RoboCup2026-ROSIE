"""Qwen transport failures must not escape ROS subscription callbacks."""

import io
import json
from http.client import IncompleteRead, RemoteDisconnected
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

import pytest

from rosie_interaction.interaction_pipeline import processar_texto
from rosie_interaction.llm_client import request_completion
from rosie_interaction.question_response import responder_pergunta
from test_interaction_llm_http_malformed import _Response


def response(content):
    return _Response(json.dumps({"choices": [{"message": {"content": content}}]}).encode())


@pytest.mark.parametrize("failure", [
    TimeoutError("timed out"), URLError(TimeoutError("timed out")),
    ConnectionResetError("connection reset"), RemoteDisconnected("closed"),
    IncompleteRead(b"partial", 50),
])
@pytest.mark.parametrize("client", [request_completion, responder_pergunta])
@pytest.mark.parametrize("phase", ["open", "read"])
def test_transport_failure_returns_none_and_recovers(failure, client, phase):
    body = response("The capital of Brazil is Brasília.")
    if phase == "read":
        body.read = Mock(side_effect=failure)
        options = {"return_value": body}
    else:
        options = {"side_effect": failure}
    argument = ([{"role": "user", "content": "test"}]
                if client is request_completion else "What is the capital of Brazil?")
    with patch("urllib.request.urlopen", **options):
        assert client(argument) is None
    if phase == "read":
        assert body.closed
    with patch("urllib.request.urlopen", return_value=response("Recovered.")):
        assert client(argument) == "Recovered."


def test_pick_command_timeout_does_not_dispatch_and_next_command_can_succeed():
    pick = json.dumps({"intent": "manipulate_object", "data": {
        "operation": "pick", "object_name": "bottle"}})
    on_guide = Mock()
    with patch("urllib.request.urlopen", side_effect=[
            TimeoutError("timed out"), response(pick)]) as http, patch(
            "rosie_interaction.interaction_pipeline.executar_guide",
            return_value="Dispatched by test stub.") as dispatch:
        assert processar_texto("pick up the bottle.", on_guide=on_guide) is None
        dispatch.assert_not_called()
        on_guide.assert_not_called()
        assert http.call_count == 1  # No automatic retry of a physical command.
        assert http.call_args.kwargs["timeout"] == 20
        assert processar_texto("pick up the bottle.", on_guide=on_guide) == "Dispatched by test stub."
        dispatch.assert_called_once()
        on_guide.assert_called_once()


def test_broken_http_error_body_does_not_crash_client():
    body = io.BytesIO()
    body.read = Mock(side_effect=TimeoutError("error body timed out"))
    failure = HTTPError("http://localhost", 503, "Busy", {}, body)
    with patch("urllib.request.urlopen", side_effect=failure):
        assert request_completion([]) is None
    assert body.closed
