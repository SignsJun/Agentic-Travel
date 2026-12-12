from unittest.mock import Mock, patch

import pytest
import requests

from travel_agent.client import ModelClient, ModelConfig


def good_response():
    response = Mock(ok=True)
    response.json.return_value = {"model": "test-model", "usage": {"total_tokens": 10},
        "choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}]}
    return response


def test_partial_http_body_retries_without_changing_messages():
    client = ModelClient(ModelConfig(), api_key="private-test-key")
    messages = [{"role": "user", "content": "request"}]
    client.session.post = Mock(side_effect=[requests.exceptions.ChunkedEncodingError("partial body"), good_response()])
    with patch("travel_agent.client.time.sleep"):
        message, meta = client.complete(messages, [])
    assert message["content"] == "ok" and meta["usage"]["total_tokens"] == 10
    assert client.session.post.call_count == 2
    assert messages == [{"role": "user", "content": "request"}]
    first, second = client.session.post.call_args_list
    assert first.kwargs["json"] == second.kwargs["json"]
    client.close()


def test_api_errors_redact_credentials():
    client = ModelClient(ModelConfig(), api_key="private-test-key")
    client.session.post = Mock(return_value=Mock(ok=False, status_code=401, text="bad private-test-key"))
    with pytest.raises(RuntimeError) as error:
        client.complete([], [])
    assert "private-test-key" not in str(error.value) and "REDACTED" in str(error.value)
    client.close()
