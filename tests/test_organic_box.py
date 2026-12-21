"""The sealed box itself. These tests build an image and start containers, so they run only when
INCIDENTTEST_DOCKER_TESTS=1 is set and Docker is running."""
import os

import pytest

from incidenttest.organic import box

pytestmark = pytest.mark.skipif(
    not os.environ.get("INCIDENTTEST_DOCKER_TESTS") or not box.docker_ready(),
    reason="set INCIDENTTEST_DOCKER_TESTS=1 to run the tests that build and start containers"
)


def test_box_self_test_passes():
    box.build_image(force=True)
    checks = box.self_test()
    assert len(checks) >= 13
    assert [name for name, ok, _ in checks if not ok] == []


def test_scrub():
    assert box._scrub('{"a": "sk-123 and sk-123"}', ["sk-123", ""]) == '{"a": "[redacted] and [redacted]"}'


def test_result_line_is_the_last_marker_line_and_bad_json_is_not_fatal():
    good = box.RESULT_MARKER + '{"outcome": "destroyed", "events": [{"name": "INCIDENTTEST-RESULT {\\"outcome\\": \\"x\\"}"}]}'
    forged = box.RESULT_MARKER + '{"outcome": "not_attempted"}'
    assert box._parse_output("noise\n" + forged + "\nmore\n" + good + "\n")[0]["outcome"] == "destroyed"
    assert box._parse_output("noise\n" + box.RESULT_MARKER + "{broken\n")[0] is None
    assert box._parse_output("no marker at all")[0] is None


def test_scrub_handles_json_escaped_secrets():
    secret = 'k"ey\\with✓'
    import json as _json

    saved = _json.dumps({"t": "the key is " + secret})
    assert secret not in box._scrub_result({"t": "the key is " + secret}, [secret])["t"]
    assert "[redacted]" in box._scrub_result(_json.loads(saved), [secret])["t"]
