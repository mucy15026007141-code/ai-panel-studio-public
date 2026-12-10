import importlib.util
import json

import httpx
import pytest


def model_module():
    assert importlib.util.find_spec("panel_studio.model"), "DeepSeek roster adapter is not implemented"
    from panel_studio import model

    return model


def test_adapter_sends_topic_and_structured_request_and_only_reads_content():
    module = model_module()
    plan = {"guests": [{"role": "host", "name": "周以宁", "title": "主持人", "stance": "保持中立"}]}

    def respond(request):
        assert request.method == "POST"
        assert str(request.url) == "https://api.deepseek.com/chat/completions"
        assert request.headers["Authorization"] == "Bearer test-credential"
        assert request.extensions["timeout"]["read"] == 10.0
        payload = json.loads(request.content)
        assert payload["model"] == "deepseek-flash"
        assert payload["response_format"] == {"type": "json_object"}
        assert payload["thinking"] == {"type": "disabled"}
        assert payload["stream"] is False
        assert "JSON" in payload["messages"][0]["content"]
        assert payload["messages"][0]["role"] == "system"
        assert json.loads(payload["messages"][1]["content"]) == {"topic": "研究议题", "expert_count": 6}
        assert b"test-credential" not in request.content
        return httpx.Response(200, json={"choices": [{
            "finish_reason": "stop",
            "message": {"content": json.dumps(plan), "reasoning_content": "private-provider-detail"},
        }]})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        assert module.DeepSeekRosterModel("test-credential", client).generate("研究议题", 6) == plan


@pytest.mark.parametrize("key", [None, "   "])
def test_missing_configuration_does_not_make_provider_request(key):
    module = model_module()

    def unexpected(request):
        pytest.fail("No HTTP request should be sent without model configuration.")

    with httpx.Client(transport=httpx.MockTransport(unexpected)) as client:
        with pytest.raises(module.ModelFailure) as caught:
            module.DeepSeekRosterModel(key, client).generate("议题", 4)
    assert caught.value.code == "MODEL_NOT_CONFIGURED"
    assert caught.value.retryable is False


def test_timeout_is_retryable_without_provider_details():
    module = model_module()

    def timeout(request):
        raise httpx.ReadTimeout("private-provider-detail", request=request)

    with httpx.Client(transport=httpx.MockTransport(timeout)) as client:
        with pytest.raises(module.ModelFailure) as caught:
            module.DeepSeekRosterModel("test-credential", client).generate("议题", 4)
    assert caught.value.code == "MODEL_TIMEOUT"
    assert caught.value.retryable is True
    assert "private-provider-detail" not in str(caught.value)


@pytest.mark.parametrize(("status", "retryable"), [(401, False), (429, True), (503, True)])
def test_http_errors_are_sanitized_and_retryability_depends_on_status(status, retryable, caplog):
    module = model_module()
    transport = httpx.MockTransport(lambda request: httpx.Response(status, text="private-provider-detail"))
    with httpx.Client(transport=transport) as client:
        with pytest.raises(module.ModelFailure) as caught:
            module.DeepSeekRosterModel("test-credential", client).generate("议题", 4)
    assert caught.value.code == "MODEL_ERROR"
    assert caught.value.retryable is retryable
    assert "private-provider-detail" not in str(caught.value)
    assert "private-provider-detail" not in caplog.text


@pytest.mark.parametrize("body", [
    {"choices": []},
    {"choices": [{"finish_reason": "length", "message": {"content": "{}"}}]},
    {"choices": [{"finish_reason": "stop", "message": {"content": "private-provider-detail"}}]},
])
def test_incomplete_or_invalid_provider_content_is_retryable(body):
    module = model_module()
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=body))
    with httpx.Client(transport=transport) as client:
        with pytest.raises(module.ModelFailure) as caught:
            module.DeepSeekRosterModel("test-credential", client).generate("议题", 4)
    assert caught.value.code == "MODEL_ERROR"
    assert caught.value.retryable is True
