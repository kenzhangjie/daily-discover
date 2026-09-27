"""Asklear 客户端的 429 处理。规矩来自官方错误页 agent.error.rate_limited:
等 Retry-After 后重试一次,禁止立即或并行重试。"""
import io
import json
import os
import sys
import urllib.error

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import linkedin  # noqa: E402


def _http_error(code, retry_after=None):
    headers = {"Retry-After": str(retry_after)} if retry_after is not None else {}
    body = io.BytesIO(json.dumps({"error": {"code": "rate_limited"}}).encode())
    return urllib.error.HTTPError("https://api.asklear.cn/x", code, "err", headers, body)


class _Resp:
    def __init__(self, payload):
        self._b = json.dumps(payload).encode()

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeOpener:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    def open(self, req, timeout=None):
        self.calls += 1
        o = self.outcomes.pop(0)
        if isinstance(o, Exception):
            raise o
        return _Resp(o)


class FakeClock:
    """sleep 推进 clock,测试不真等。"""

    def __init__(self):
        self.t = 1000.0
        self.slept = []

    def now(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


def _client(opener, clock):
    return linkedin.Asklear(api_key="k", opener=opener, sleep=clock.sleep, clock=clock.now)


def test_429_waits_retry_after_then_retries_once():
    clock = FakeClock()
    opener = FakeOpener(_http_error(429, retry_after=7), {"ok": 1})
    assert _client(opener, clock)._call("POST", "/v1/collections/jobs", {}) == {"ok": 1}
    assert opener.calls == 2
    assert clock.slept == [7.0]


def test_second_429_gives_up_instead_of_hammering():
    clock = FakeClock()
    opener = FakeOpener(_http_error(429, retry_after=3), _http_error(429, retry_after=3))
    with pytest.raises(linkedin.AsklearError, match="429"):
        _client(opener, clock)._call("POST", "/v1/collections/jobs", {})
    assert opener.calls == 2


def test_missing_retry_after_uses_default_and_is_capped():
    assert linkedin._retry_after({}) == linkedin.RETRY_AFTER_DEFAULT
    assert linkedin._retry_after({"Retry-After": "9999"}) == linkedin.RETRY_AFTER_MAX
    assert linkedin._retry_after({"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}) == \
        linkedin.RETRY_AFTER_DEFAULT


def test_gate_is_shared_across_callers():
    # 一个调用吃到 429 关上闸后,另一个调用在闸开之前不能发请求
    clock = FakeClock()
    opener = FakeOpener(_http_error(429, retry_after=5), {"a": 1}, {"b": 2})
    c = _client(opener, clock)
    c._call("POST", "/x", {})
    assert clock.slept == [5.0]
    c._close_gate(4)                  # 模拟另一个线程刚吃到 429
    c._call("GET", "/y")
    assert clock.slept == [5.0, 4.0]  # 第二个调用先等闸开,才发请求


def test_other_4xx_still_not_retried():
    clock = FakeClock()
    opener = FakeOpener(_http_error(400))
    with pytest.raises(linkedin.AsklearError, match="400"):
        _client(opener, clock)._call("POST", "/x", {})
    assert opener.calls == 1 and clock.slept == []
