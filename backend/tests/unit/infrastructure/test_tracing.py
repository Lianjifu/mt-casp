"""链路追踪的单测（OBS-02）。"""

from __future__ import annotations

from mtcasp.infrastructure.observability.tracing import (
    TraceContext,
    bind_trace_context,
    current_trace_context,
    current_traceparent,
    parse_traceparent,
    span,
    trace_context_from_payload,
    unbind_trace_context,
)


def test_parse_traceparent_reads_a_valid_header() -> None:
    """标准 W3C 头能解析出来。"""
    context = parse_traceparent("00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01")

    assert context is not None
    assert context.trace_id == "4bf92f3577b34da6a3ce929d0e0e4736"
    assert context.span_id == "00f067aa0ba902b7"
    assert context.sampled is True


def test_malformed_headers_are_ignored() -> None:
    """畸形头当没有——不能因为一个坏头就让请求失败。"""
    assert parse_traceparent(None) is None
    assert parse_traceparent("") is None
    assert parse_traceparent("garbage") is None
    assert parse_traceparent("00-short-span-00f067aa0ba902b7-01") is None
    assert parse_traceparent("ff-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01") is None


def test_header_round_trip() -> None:
    """拼装与解析互逆。"""
    context = TraceContext(trace_id="a" * 32, span_id="b" * 16)

    parsed = parse_traceparent(context.to_header())

    assert parsed is not None
    assert parsed.trace_id == context.trace_id
    assert parsed.span_id == context.span_id


def test_child_keeps_trace_id_and_changes_span() -> None:
    """子 span 沿用 trace id——这就是链路串起来的方式。"""
    parent = TraceContext(trace_id="a" * 32, span_id="b" * 16)

    child = parent.child(name="dispatch")

    assert child.trace_id == parent.trace_id
    assert child.span_id != parent.span_id
    assert child.parent_span_id == parent.span_id


def test_binding_makes_context_current() -> None:
    """绑进日志上下文后能取回来。"""
    context = TraceContext(trace_id="a" * 32, span_id="b" * 16)
    bind_trace_context(context)
    try:
        assert current_trace_context() is not None
        assert current_traceparent() == context.to_header()
    finally:
        unbind_trace_context()

    assert current_trace_context() is None


def test_span_derives_from_current_context() -> None:
    """span 从当前上下文派生——没有上下文就开一条新链路。"""
    context = TraceContext(trace_id="a" * 32, span_id="b" * 16)
    bind_trace_context(context)
    try:
        with span("child") as child:
            assert child.trace_id == context.trace_id
            assert child.parent_span_id == context.span_id
    finally:
        unbind_trace_context()


def test_trace_context_from_payload() -> None:
    """从命令载荷里续上链路——跨进程只能靠载荷传递。"""
    header = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"

    context = trace_context_from_payload({"traceparent": header})

    assert context is not None
    assert context.trace_id == "4bf92f3577b34da6a3ce929d0e0e4736"
    assert trace_context_from_payload({}) is None
    assert trace_context_from_payload(None) is None
